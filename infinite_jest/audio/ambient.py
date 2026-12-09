"""AmbientSynth: the INFINITE JEST generative ambient / dark engine.

A drop-in for TechnoSynth in the audio worker (same constructor, `B`,
`set_state`, `set_sensor`, `wipe`, `volume`, `mg`, `mg_target`, `close` and
`render_block()` -> int16 (B, 2) at 48 kHz).

The piece alternates, over minutes and with slow crossfades, between

  AMBIENT  warm detuned wavetable pads on slowly changing modal chords, a
           gentle tape wobble on every pitch, a soft FM bell now and then,
           a very long hall, no drums;
  DARK     heavy sub, slow sparse low pulses on an irregular cell (never a
           4/4 beat), detuned glassy FM tones through a bit crusher,
           pitched-down / reversed grains of the music itself, stutters,
           crackle and the occasional hard silence.

Layers per block (everything is a handful of numpy array operations):
  pad      12 voices x 2 detuned wavetable oscillators, resonant low-pass
  tones    8 two-operator FM voices (bells in ambient, glass in dark)
  sub      a gliding sine on the chord root + up to 3 pitch-dropping pulses
  grains   6 grains read from a 5.5 s ring of the pad/tone signal
  noise    air (ambient) and sparse crackle (dark) through one band-pass
  hall     8-line FDN with 43..146 ms lines (T60 up to ~17 s), ping-pong delay
  master   soft saturation, mono low end, stutter / gap, DC, glue, limiter

Nothing is recorded, read from disk or sent anywhere; the only inputs are the
small state dicts described in `set_state`.

Over all of it runs a slow tide: waves of 2.5 to 6 minutes (a long build, a
plateau, a quick fall and an almost bare ebb), each with its own height and
its own material. If the show sends `duet.arc` the tide follows that instead.

    python3 -m infinite_jest.audio.ambient --demo OUT.wav --seconds 360
"""
import math
import os
import random
import sys
import time

import numpy as np

from .dsp import (SR, TWO_PI, Glue, Limiter, MonoLow, OnePole, PingPong, Reso,
                  _hadamard, _halfband, lp_coef)

HS = SR // 2              # the synthesis runs at 24 kHz and is brought up 2x before the master

PHASES = ("idle", "approach", "profiling", "hook", "release", "wipe")
# level, density of events
_PH = {"idle": (0.9, 0.35), "approach": (0.8, 0.6), "profiling": (0.88, 0.8),
       "hook": (1.0, 1.0), "release": (0.8, 0.6), "wipe": (0.9, 0.35)}
# warm -> cold
SCALES = ((0, 2, 4, 6, 7, 9, 11),      # lydian
          (0, 2, 4, 5, 7, 9, 11),      # ionian
          (0, 2, 4, 5, 7, 9, 10),      # mixolydian
          (0, 2, 3, 5, 7, 9, 10),      # dorian
          (0, 2, 3, 5, 7, 8, 10),      # aeolian
          (0, 1, 3, 5, 7, 8, 10),      # phrygian
          (0, 1, 3, 5, 6, 8, 10))      # locrian
# slow irregular pulse cells, in beats at 46..76 bpm
CELLS = ((3.0, 2.5, 2.5), (4.0, 1.5, 2.5), (2.0, 2.0, 1.0, 3.0), (5.0, 3.0), (3.5, 0.5, 4.0),
         (2.5, 2.5, 3.0, 0.75, 3.25))
TS = 8192                 # wavetable size
NV, NT, NP, NG = 12, 6, 3, 6
GR = 1 << 18              # grain ring (5.5 s), at least
SN = 1 << 15              # stutter ring (0.68 s), at least
WIPE_S = 6.0              # sink + hold; then the level comes back over a few seconds
OUT_TRIM = 1.0


def _num(v, d=0.0, lo=0.0, hi=1.0):
    """float(v) clamped to [lo, hi]; d for anything that is not a finite number."""
    try:
        v = float(v)
    except Exception:
        return d
    if not math.isfinite(v):
        return d
    return lo if v < lo else hi if v > hi else v


def _table(harm, seed):
    ph = np.arange(TS) / float(TS)
    rng = np.random.default_rng(seed)
    y = np.zeros(TS)
    for h, a in harm:
        y += a * np.sin(TWO_PI * (h * ph + rng.random()))
    return y / np.sqrt(np.mean(y * y))


def _banded(harm, seed):
    """Three copies of a wavetable with harmonics up to 20 / 8 / 4, for low, middle and high
    notes, so that nothing folds back above the 12 kHz Nyquist of the 24 kHz synthesis."""
    return np.concatenate([_table([(h, a) for h, a in harm if h <= lim], seed) for lim in (20, 8, 4)])


TAB_WARM = _banded([(h, h ** -1.35) for h in range(1, 21)], 5)
TAB_GLASS = _banded([(1, 1.0), (2, 0.2), (3, 0.5), (4, 0.1), (5, 0.4), (7, 0.35), (9, 0.25),
                     (11, 0.2), (13, 0.15), (16, 0.12), (19, 0.1)], 6)
_NOISE = np.random.default_rng(99).standard_normal((2, 1 << 17))
FEATS = ("shimmer", "arp", "swells", "rain")      # one more voice type per wave
# the tide: build to 65 % of the wave, plateau, quick fall, then an almost bare ebb
W_BUILD, W_PEAK, W_FALL = 0.65, 0.79, 0.87


def wave_shape(u):
    if u < W_BUILD:
        return (u / W_BUILD) ** 1.4
    if u < W_PEAK:
        return 1.0
    if u < W_FALL:
        x = (u - W_PEAK) / (W_FALL - W_PEAK)
        return 1.0 - x * x * (3.0 - 2.0 * x)
    return 0.0


class Hall:
    """Long hall: a sparse pre-diffusion FIR per channel into an 8-line FDN.

    Lines are 43..146 ms (all longer than a block, so each block is read and
    written in one step, as plain slices) with a slowly moving block-constant
    fractional delay, Hadamard mixing and a 2-tap damping filter per line.
    """

    D0 = np.array([2053, 2647, 3251, 3923, 4603, 5347, 6101, 6997])

    def __init__(self, block, seed=11, sr=SR):
        rng = np.random.default_rng(seed)
        self.B = B = int(block)
        self.sr = float(sr)
        self.depth = 6.0 * sr / SR
        D0 = self.D0 * (sr / float(SR))
        sc = max(1.0, (B + 2 * self.depth + 8) / float(D0.min()))
        self.D = (D0 * sc).astype(int) | 1
        self.N = int(self.D.max() + self.depth + 4)
        self.buf = np.zeros((8, self.N + 16 * B))
        self.wp = self.N
        self.H = _hadamard(8)
        self.rate = rng.uniform(0.05, 0.23, 8)
        self.ph = rng.uniform(0, TWO_PI, 8)
        self.t = 0.0
        self.last = np.zeros(8)
        self.inlp = OnePole(2)
        sg = rng.choice([-1.0, 1.0], 8) * 0.5
        self.inj = np.zeros((8, 2))
        self.inj[0::2, 0] = sg[0::2]
        self.inj[1::2, 1] = sg[1::2]
        self.outm = np.stack([np.array([1, -1, 1, -1, 1, -1, 1, -1], float),
                              np.array([1, 1, -1, -1, 1, 1, -1, -1], float)]) / np.sqrt(8)
        self.outm = np.array([[1.0, 0.3], [0.3, 1.0]]) @ self.outm / math.sqrt(1.09)   # a little narrower
        nt = 8
        self.taps = np.sort((rng.integers(40, 3400, nt) * sr / SR).astype(int))
        self.taps[0] = 0
        tg = rng.choice([-1.0, 1.0], nt) * np.exp(-self.taps / (2600.0 * sr / SR))
        tg /= np.sqrt((tg ** 2).sum())
        self.NE = int(self.taps.max()) + 1
        self.eb = np.zeros((2, self.NE + 16 * B))
        self.ep = self.NE
        self.es = [int(v) for v in self.taps]
        self.tgl = [float(v) for v in tg]
        self.ramp = np.arange(1, B + 1) / float(B)
        self.d = self.D.astype(np.float64)
        self.a = np.zeros((8, B))
        self.b = np.zeros((8, B))

    def process(self, x, t60=8.0, damp=0.3):
        """x: (2, n) send. Returns (2, n) wet."""
        B = self.B
        x = x - self.inlp.process(x, lp_coef(130.0, self.sr))
        eb = self.eb
        ep = self.ep
        if ep + B > eb.shape[1]:
            eb[:, :self.NE] = eb[:, ep - self.NE:ep].copy()
            ep = self.NE
        eb[:, ep:ep + B] = x
        e = x * self.tgl[0]
        for s, g in zip(self.es[1:], self.tgl[1:]):
            e += g * eb[:, ep - s:ep - s + B]
        self.ep = ep + B
        self.t += B / self.sr
        if self.t > 3600.0:                       # keep the LFO argument small over days
            self.ph = (self.ph + TWO_PI * self.rate * self.t) % TWO_PI
            self.t = 0.0
        # modulated delay, gliding linearly inside the block. It stays within
        # one integer step per block (the glide stops at the step and carries
        # on from there in the next block), so two taps are always enough.
        d0 = self.d
        d1 = self.D + self.depth * np.sin(self.ph + TWO_PI * self.rate * self.t)
        di = np.where(d1 < d0, np.ceil(d0) - 1.0, np.floor(d0))
        d1 = np.clip(d1, di, di + 1.0)
        self.d = d1
        F = (d0 - di)[:, None] + (d1 - d0)[:, None] * self.ramp
        buf = self.buf
        wp = self.wp
        if wp + B > buf.shape[1]:
            buf[:, :self.N] = buf[:, wp - self.N:wp].copy()
            wp = self.N
        self.wp = wp + B
        a, b = self.a, self.b
        for i in range(8):
            s = wp - int(di[i])
            a[i] = buf[i, s:s + B]
            b[i] = buf[i, s - 1:s - 1 + B]
        out = a + F * (b - a)
        g = 10.0 ** (-3.0 * self.D / (max(0.3, t60) * self.sr))
        prev = np.empty_like(out)
        prev[:, 0] = self.last
        prev[:, 1:] = out[:, :-1]
        self.last = out[:, -1].copy()
        filt = (out - damp * (out - prev)) * g[:, None]
        buf[:, wp:wp + B] = self.H @ filt + self.inj @ e
        return self.outm @ out


class Up2:
    """2x upsampler (31-tap halfband, polyphase: one 16-tap convolution per channel)."""

    def __init__(self, channels):
        h = _halfband()
        self.he = 2.0 * h[0::2]
        self.hc = 2.0 * float(h[len(h) // 2])
        self.hx = np.zeros((channels, 15))

    def process(self, x):
        ch, n = x.shape
        ext = np.concatenate([self.hx, x], axis=1)
        self.hx = ext[:, -15:].copy()
        up = np.empty((ch, 2 * n))
        for i in range(ch):
            up[i, 0::2] = np.convolve(ext[i], self.he, "valid")
        up[:, 1::2] = self.hc * ext[:, 8:8 + n]
        return up


class AmbientSynth:
    def __init__(self, block=1024, seed=0, volume=0.9, threaded=False, internal=1, helper=True, **_kw):
        # threaded / internal / helper are accepted for TechnoSynth compatibility:
        # this synth builds nothing ahead of time, so it needs no helper process.
        self.B = B = max(128, int(block) // 128 * 128)
        self.H = H = B // 2
        self.k = B / float(SR)
        self.user_seed = int(seed) if seed else 0
        s = self.user_seed or ((time.time_ns() ^ (os.getpid() << 20)) & 0x7FFFFFFF) or 1
        self.seed = s
        self.r = random.Random(s)
        self.rng = np.random.default_rng(s)
        self.volume = float(volume)
        self.mg = 0.0
        self.mg_target = 1.0
        self.helper = None
        self.threaded = bool(threaded)
        self.errors = 0
        self.auto_sections = True        # False: only bursts / reveal / force_section change section
        self.ar = np.arange(B)
        self.n1 = np.arange(1, B + 1, dtype=np.float64)
        self.q1 = self.n1 * (self.n1 + 1.0) / (2.0 * B)
        self.ramp = self.n1 / B
        self.ari = np.arange(H)
        self.arh = 2.0 * np.arange(H)                 # 48 kHz sample index of each 24 kHz step
        self.n1h = 2.0 * np.arange(1, H + 1)
        self.q1h = self.n1h * (self.n1h + 1.0) / (2.0 * B)
        self.ramph = self.n1h / B
        self.zh = np.zeros(H)
        self.n0h = 0
        self.st_strong = False
        # ---- show state (raw targets) ----
        self.phase = "idle"
        self.in_phase = "idle"
        self.last_state = None
        self.t_I = 0.15
        self.t_sx = self.t_sy = self.t_shake = 0.0
        self.t_mood = dict(dark=0.5, pace=0.5, warm=0.5, glitch=0.5)
        self.mood_seed = None
        self.mood_name = ""
        self.tv = "black"
        self.t_wake = self.t_progress = 0.0
        self.gl_ext = False
        self.gl_on_t = 0.0
        self._heard_armed = self._burst_armed = True
        self._ev_heard = self._ev_burst = False
        self.reveal = False
        self.arc = None                  # duet.arc: the show's own tide, when it sends one
        self.listening = False
        self.tide_hold = None            # test hook: pin the tide to a value
        # ---- smoothed ----
        self.tide = 0.3
        self.lg = 1.0                    # listening duck
        self.I = 0.15
        self.lv, self.dens = _PH["idle"]
        self.sx = self.sy = self.shake = 0.0
        self.m_dark = self.m_pace = self.m_warm = self.m_glitch = 0.5
        self.wake = self.progress = 0.0
        self.rv = 0.0                   # reveal amount
        self.hv = 0.0                   # heard envelope (reverb swell)
        self.sw = self.sw_t = 0.0       # burst swell
        self.wiping = False
        self.wipe_t = 0.0
        self.wg = 1.0
        self.time = 0.0
        # ---- composition ----
        self.sec = "ambient"
        self.sec_t = 0.0
        self.sec_left = self.r.uniform(30.0, 90.0)
        self.dk = 0.0
        self.dk_rate = 1.0 / 15.0
        self.key_seed = None
        self.pc = self.r.randrange(12)
        self.scale = SCALES[3]
        self.deg = 0
        self.cbase = 36
        self.chord_left = 0.0
        self.fade_tau = 4.0
        self.fast_left = 0.0
        self.pending = []
        self.wave_i = -1
        self.wave_peak = 0.0
        self.reg = 0
        self.arc_hi = False
        self.feat_order = self.r.sample(FEATS, len(FEATS))
        self.arp_left = self.rain_left = 1.0
        self._alloc()
        self._new_palette()
        self._new_wave(first=True)
        self._new_chord()
        self.sf = self.sf_t
        self.bell_left = self.r.uniform(2.0, 6.0)
        self.glass_left = self.r.uniform(1.0, 4.0)
        self.pulse_left = 1.0
        self.swell_left = self.r.uniform(4.0, 12.0)

    # ------------------------------------------------------------------ setup
    def _alloc(self):
        """All DSP state (also used to recover if anything ever goes non-finite)."""
        B, H = self.B, self.H
        # pad voices
        self.vf = np.full(NV, 110.0)
        self.vg = np.zeros(NV)
        self.vt = np.zeros(NV)
        self.vnote = np.full(NV, -1)
        self.vidx = np.zeros(NV)
        self.vph = self.rng.random((2, NV))
        self.vdet = self.rng.uniform(0.0016, 0.0034, NV)
        self.vpan = np.full(NV, 0.5)
        self.vbr = self.rng.uniform(0.04, 0.12, NV)
        self.vbp = self.rng.uniform(0, TWO_PI, NV)
        # FM tones
        self.tf = np.zeros(NT)
        self.tr = np.ones(NT)
        self.ti = np.zeros(NT)
        self.tit = np.ones(NT)
        self.ta = np.zeros(NT)
        self.ttau = np.ones(NT)
        self.tatt = np.ones(NT)
        self.tage = np.zeros(NT)
        self.tpan = np.full(NT, 0.5)
        self.tcr = np.zeros(NT)
        self.tph = np.zeros((2, NT))
        # pulses
        self.pa = np.zeros(NP)
        self.pf0 = np.zeros(NP)
        self.pf1 = np.zeros(NP)
        self.ptp = np.ones(NP)
        self.pta = np.ones(NP)
        self.page = np.zeros(NP)
        # grains
        self.GR = -(-GR // (2 * H)) * H   # ring sizes are multiples of the block: writes are slices
        self.SN = -(-SN // B) * B
        self.gring = np.zeros(self.GR)
        self.gw = 0                      # absolute write position
        self.ga = np.zeros(NG)
        self.gp = np.zeros(NG)
        self.grate = np.ones(NG)
        self.glen = np.ones(NG)
        self.gage = np.zeros(NG)
        self.gpan = np.full(NG, 0.5)
        # sub
        self.sph = 0.0
        self.sf = 55.0
        self.sf_t = 55.0
        # wobble
        self.wm = 1.0
        self.drift = 0.0
        # crusher
        self.cr_hold = np.zeros(2)
        self.cr_live = False
        self.cr_lp = OnePole(2)
        # stutter / gap
        self.sring = np.zeros((2, self.SN))
        self.swp = 0
        self.st_on = False
        self.st_g = 0.0
        self.st_left = 0.0
        self.st_loop = np.zeros((2, 64))
        self.st_amp = 0.01
        self.st_p = 0
        self.gap_left = 0.0
        self.gap_g = 1.0
        # fx / master
        self.padlp = Reso(2, sr=HS)
        self.nbp = Reso(2, sr=HS)
        self.hall = Hall(H, seed=11, sr=HS)
        self.delay = PingPong(H)
        self.mono = MonoLow(220.0)       # = 110 Hz at 24 kHz
        self.up = Up2(2)
        self.dc = OnePole(2)
        self.dc2 = OnePole(2)
        self.glue = Glue(thr_db=-14.0, ratio=2.0, att=0.02, rel=0.35)
        self.lim = Limiter()
        self._g = {}
        self._vol_s = self.volume
        self._mg_prev = self.mg

    def close(self):
        self.helper = None

    def silence(self):
        return np.zeros((self.B, 2), np.int16)

    # ------------------------------------------------------------------ input
    def set_state(self, state):
        try:
            self._set_state(state)
        except Exception:
            self.errors += 1

    def _set_state(self, state):
        if not isinstance(state, dict):
            return
        self.last_state = state
        self._mood(state.get("mood"))
        ph = state.get("phase")
        d = state.get("duet")
        self.flow = isinstance(d, dict) and bool(d.get("flow"))
        if self.flow:
            # one continuous piece (2026-11-25): no sections, no wipe, no way back to a start. How far
            # the room is turned towards someone ("attention") is all that is left of the phases.
            try:
                att = float(d.get("attention", 0.0) or 0.0)
            except (TypeError, ValueError):
                att = 0.0
            ph = "hook" if att > 0.6 else "profiling" if att > 0.3 else "approach" if att > 0.12 else "idle"
        if isinstance(ph, str) and ph in PHASES:
            if ph == "wipe" and self.in_phase != "wipe":
                self.wipe()
            self.in_phase = ph
            if ph != "wipe" and not self.wiping:
                self.phase = ph
        if self.wiping or self.in_phase == "wipe":
            self.gl_ext = False
            self.arc = None
            self.listening = False
            return                      # the visitor is gone: nothing of theirs steers the music
        if "intensity" in state:
            self.t_I = _num(state.get("intensity"), self.t_I)
        self._steer(state)
        h = _num(state.get("heard"), 0.0)
        if h > 0.5 and self._heard_armed:
            self._heard_armed = False
            self._ev_heard = True
        elif h < 0.25:
            self._heard_armed = True
        g = _num(state.get("glitch"), 0.0)
        self.gl_ext = g > 0.5
        d = state.get("duet")
        if isinstance(d, dict):
            tv = d.get("tv")
            if isinstance(tv, str):
                self.tv = tv
            self.t_wake = _num(d.get("wake"), self.t_wake)
            self.t_progress = _num(d.get("progress"), self.t_progress)
            arc = _num(d.get("arc"), -1.0, -1.0, 1.0)
            self.arc = arc if arc >= 0.0 else None
            self.listening = _num(d.get("listening"), 0.0) > 0.5
            b = _num(d.get("burst"), 0.0)
            if b > 0.5 and self._burst_armed:
                self._burst_armed = False
                self._ev_burst = True
            elif b < 0.25:
                self._burst_armed = True
        else:
            self.arc = None
            self.listening = False
            if "duet" in state:
                self.tv = "black"

    def _mood(self, m):
        if not isinstance(m, dict):
            return
        for key in ("dark", "pace", "warm", "glitch"):
            if key in m:
                self.t_mood[key] = _num(m.get(key), 0.5)
        if "seed" in m:
            try:
                self.mood_seed = int(m.get("seed")) & 0x7FFFFFFF
            except Exception:
                pass
        nm = m.get("name")
        if isinstance(nm, str):
            self.mood_name = nm[:40]

    def _steer(self, d):
        s = d.get("steer")
        if isinstance(s, dict):
            self.t_sx = _num(s.get("x"), self.t_sx, -1.0, 1.0)
            self.t_sy = _num(s.get("y"), self.t_sy, -1.0, 1.0)
            if "shake" in s:
                self.t_shake = _num(s.get("shake"), self.t_shake)
        if "shake" in d:
            self.t_shake = _num(d.get("shake"), self.t_shake)

    def set_sensor(self, data):
        try:
            if isinstance(data, dict) and not (self.wiping or self.in_phase == "wipe"):
                self._steer(data)
        except Exception:
            self.errors += 1

    def wipe(self):
        """Sink to near-nothing for a few seconds, forget the visitor, return as idle."""
        if getattr(self, "flow", False):
            return                       # the continuous piece never sinks and starts over
        if not self.wiping:
            self.wiping = True
            self.wipe_t = 0.0
            self.gl_ext = False
            self._ev_heard = self._ev_burst = False
            self.pending = []
            self.arc = None
            self.listening = False

    def _finish_wipe(self):
        self.wiping = False
        self.phase = "idle"
        self.t_I = 0.15
        self.t_sx = self.t_sy = self.t_shake = 0.0
        self.t_wake = self.t_progress = 0.0
        self.tv = "black"
        self.reveal = False
        self._heard_armed = self._burst_armed = True
        self._new_chord()
        st = self.last_state
        if isinstance(st, dict) and st.get("phase") not in (None, "wipe"):
            self._set_state(st)

    def force_section(self, kind, fade_s=3.0, hold_s=None):
        """Test / demo hook: go to "ambient" or "dark" now, crossfading over fade_s."""
        self._set_section("dark" if kind == "dark" else "ambient", max(0.2, float(fade_s)))
        if hold_s is not None:
            self.sec_left = float(hold_s)

    # ------------------------------------------------------------ composition
    def _apply_key(self):
        ks = self.mood_seed if self.mood_seed is not None else self.seed
        warm = self.t_mood["warm"]
        key = (ks, round(warm * 6.0))
        if key != self.key_seed:
            self.key_seed = key
            kr = random.Random(ks)
            self.pc = kr.randrange(12)
            j = kr.choice((-1, 0, 0, 1))
            self.scale = SCALES[min(6, max(0, int(round((1.0 - warm) * 5.0)) + j))]

    def _new_wave(self, first=False):
        """The next long wave: its own length and height, and new material (chord set,
        register, one more voice type), so that wave 3 does not sound like wave 1."""
        r = self.r
        self.wave_i += 1
        self.wave_len = r.uniform(150.0, 360.0)          # seconds at pace 0.5
        pk = r.uniform(0.72, 1.0)
        if abs(pk - self.wave_peak) < 0.08:
            pk = 0.72 + (pk - 0.72 + 0.14) % 0.28
        self.wave_peak = pk
        self.wave_u = r.uniform(0.15, 0.4) if first else 0.0
        i = self.wave_i
        self.feats = {self.feat_order[i % 4]}
        if i % 3 == 2:
            self.feats.add(self.feat_order[(i + 1) % 4])
        if not first and r.random() < 0.7:
            self.reg = 1 - self.reg
        self.chord_order = r.sample(range(7), 7)
        if not first:
            self._new_palette()
            self._new_chord()

    def _deg(self, step):
        return 12 * (step // 7) + self.scale[step % 7]

    def _fifth_ok(self, d):
        return self._deg(d + 4) - self._deg(d) == 7

    def _new_chord(self, fast=False, tender=False):
        r = self.r
        self._apply_key()
        if tender:
            deg = 0
            for d in (0, 3, 4, 5, 2, 6, 1):
                if self._fifth_ok(d) and self._deg(d + 2) - self._deg(d) == 4:
                    deg = d
                    break
        else:
            # each wave works with its own three chords
            cset = [d for d in self.chord_order if self._fifth_ok(d)][:3] or [0]
            cand = [d for d in cset if d != self.deg] or cset
            deg = r.choice(cand)
        self.deg = deg
        dark = self.sec == "dark" and not self.reveal
        # the tide brings these in one by one, from the root up
        steps = [0, 4, 7, 8, 11, 14] if dark else [0, 4, 8, 9, 13, 16]
        if self.reg and not dark:
            steps = steps[:2] + [x + 7 for x in steps[2:]]       # this wave sits an octave higher
        if "shimmer" in self.feats:
            steps.append(steps[-1] + 4)
        base = 36 + self.pc
        if base + self._deg(deg) > 50:
            base -= 12
        self.cbase = base
        notes = [base + self._deg(deg + s) for s in steps]
        amps = (1.0, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3)
        pans = (0.5, 0.3, 0.7, 0.2, 0.8, 0.4, 0.6)
        want = {n: (amps[i], pans[i], i) for i, n in enumerate(notes)}
        for v in range(NV):                    # voices already on a wanted note stay (or come back)
            n = int(self.vnote[v])
            if n in want and (self.vt[v] > 0.0 or self.vg[v] > 0.0):
                self.vt[v], _, self.vidx[v] = want.pop(n)
            else:
                self.vt[v] = 0.0
        # the rest take the quietest released voices. A voice keeps its phase and
        # its (tiny) gain when it changes note, so re-using one never clicks.
        free = sorted((v for v in range(NV) if self.vt[v] == 0.0), key=lambda v: -self.vg[v])
        for n, (a, p, i) in want.items():
            if not free or self.vg[free[-1]] > 0.03:
                break
            v = free.pop()
            self.vnote[v] = n
            self.vf[v] = 440.0 * 2.0 ** ((n - 69) / 12.0)
            self.vt[v] = a
            self.vidx[v] = i
            if self.vg[v] == 0.0:
                self.vpan[v] = p
        pcs = (self.pc + self.scale[deg % 7]) % 12
        m = 26 + ((pcs - 2) % 12)                    # 36.7 .. 69.3 Hz
        self.sf_t = 440.0 * 2.0 ** ((m - 69) / 12.0)
        self.chord_left = r.uniform(18.0, 45.0) * (1.5 if dark else 1.0)
        if fast:
            self.fast_left = 3.0
        self.motif = [r.choice((7, 8, 9, 11, 13, 14, 16)) for _ in range(r.randint(3, 5))]
        self.motif_i = 0

    def _new_palette(self):
        r = self.r
        self.bell_ratio = r.choice((1.0, 2.0, 3.0, 3.5, 3.5))
        self.bell_tau = r.uniform(1.1, 2.2)
        self.glass_ratios = r.sample((1.414, 2.76, 3.53, 5.19, 0.5, 7.07), 3)
        self.cell = list(r.choice(CELLS))
        self.cell_i = 0
        self.beat_j = r.uniform(0.9, 1.1)
        self.delay_s = r.choice((0.375, 0.5, 0.75)) * r.uniform(0.9, 1.15)
        self.cr_k = r.randint(2, 5)
        self.cr_q = r.uniform(0.006, 0.03)
        self.air_fc = r.uniform(1800.0, 4200.0)

    def _set_section(self, kind, fade):
        r = self.r
        self.sec = kind
        self.sec_t = 0.0
        d = self.t_mood["dark"]
        dur = r.uniform(60.0, 240.0) * ((0.5 + d) if kind == "dark" else (1.5 - d))
        self.sec_left = min(240.0, max(45.0, dur))
        self.dk_rate = 1.0 / max(0.2, fade)
        self._new_palette()
        self._new_chord(fast=fade < 6.0)
        self.pulse_left = min(self.pulse_left, 0.5 * fade)

    def _next_section(self):
        d = self.t_mood["dark"]
        if self.sec == "ambient":
            go = self.r.random() < min(1.0, max(0.05, 2.2 * d))
            kind = "dark" if go else "ambient"
        else:
            go = self.r.random() < min(1.0, max(0.05, 2.2 * (1.0 - d)))
            kind = "ambient" if go else "dark"
        self._set_section(kind, self.r.uniform(10.0, 24.0) / (0.7 + 0.6 * self.t_mood["pace"]))

    # ----------------------------------------------------------------- voices
    def _tone(self, off, f, ratio, idx, itau, amp, tau, att, pan, crush):
        age = self.tage
        lvl = np.where(age > 0, self.ta * np.exp(-np.maximum(age, 0.0) / self.ttau), self.ta)
        v = int(np.argmin(lvl))
        if lvl[v] > 0.02:
            return
        f = min(float(f), 9000.0)
        self.tf[v] = f
        self.tr[v] = ratio
        self.ti[v] = min(idx, 9000.0 / (f * max(ratio, 0.25)))
        self.tit[v] = itau * SR
        self.ta[v] = amp
        self.ttau[v] = tau * SR
        self.tatt[v] = max(48.0, att * SR)
        self.tage[v] = -float(off)
        self.tpan[v] = min(0.95, max(0.05, pan))
        self.tcr[v] = crush
        self.tph[:, v] = 0.0

    def _note(self, step):
        return 440.0 * 2.0 ** ((self.cbase + self._deg(self.deg + step) - 69) / 12.0)

    def _bell(self, off=0, amp=None, step=None, tau=None):
        r = self.r
        if step is None:
            step = self.motif[self.motif_i % len(self.motif)]
            self.motif_i += 1
        f = self._note(step + 7 * self.reg)
        a = (0.16 + 0.1 * self.I) * r.uniform(0.7, 1.0) if amp is None else amp
        self._tone(off, f, self.bell_ratio, (0.9 + 1.4 * self.I) * r.uniform(0.7, 1.1), 0.3,
                   a, self.bell_tau * r.uniform(0.8, 1.3) if tau is None else tau, 0.006,
                   0.5 + 0.3 * r.uniform(-1, 1) + 0.2 * self.sx, 0.0)

    def _glass(self, off=0, amp=None):
        r = self.r
        f = self._note(r.choice((4, 7, 8, 11, 12, 14)) + r.choice((7, 7, 14)))
        slow = r.random() < 0.3
        a = (0.16 + 0.09 * self.I) * r.uniform(0.6, 1.0) if amp is None else amp
        ratio = r.choice(self.glass_ratios)
        cents = r.uniform(7.0, 24.0) * (1.6 - self.m_warm)
        tau = r.uniform(0.7, 2.4)
        pan = r.uniform(0.15, 0.85)
        for sgn in (-1.0, 1.0):
            self._tone(off, f * 2.0 ** (sgn * cents / 2400.0), ratio, r.uniform(2.0, 4.5), r.uniform(0.3, 0.9),
                       a * (0.6 if slow else 1.0), tau, r.uniform(0.25, 0.6) if slow else 0.002,
                       pan + 0.25 * sgn + 0.15 * self.sx, r.uniform(0.5, 1.0))

    def _pulse(self, off=0, amp=0.6, long=False, short=False):
        lvl = np.where(self.page > 0, self.pa * np.exp(-np.maximum(self.page, 0.0) / self.pta), self.pa)
        v = int(np.argmin(lvl))
        if lvl[v] > 0.05:
            return
        r = self.r
        self.pa[v] = amp
        self.pf1[v] = self.sf_t * (2.0 if self.sf_t < 46.0 else 1.0)
        self.pf0[v] = self.pf1[v] * r.uniform(2.2, 3.4)
        self.ptp[v] = r.uniform(0.03, 0.06) * SR
        self.pta[v] = (r.uniform(0.2, 0.3) if short else r.uniform(1.2, 1.9) if long else r.uniform(0.45, 1.0)) * SR
        self.page[v] = -float(off)

    def _grain(self, off, dur, rate, amp, pan):
        free = np.flatnonzero(self.ga == 0.0)
        if len(free) == 0:
            return
        v = int(free[0])
        L = dur * HS                                 # the ring holds 24 kHz samples
        hi = self.gw - self.H - 8 + min(0.0, (1.0 - rate) * L)
        lo = self.gw - self.GR + 2 * self.H + 8 + max(0.0, (1.0 - rate) * L)
        if hi <= lo:
            return
        self.ga[v] = amp
        self.gp[v] = self.r.uniform(max(lo, hi - 2.5 * HS), hi)
        self.grate[v] = rate
        self.glen[v] = L
        self.gage[v] = -float(off // 2)
        self.gpan[v] = pan

    def _stutter(self, dur, strong=False):
        if self.st_left <= 0.0:
            self.st_left = dur
            self.st_strong = bool(strong)

    def _gap(self, dur):
        if not self.gl_ext:
            self.gap_left = max(self.gap_left, dur)

    # ---------------------------------------------------------------- control
    def _heard(self):
        dks = self.dks
        if dks < 0.6:
            self._bell(0, amp=0.42 * (1.0 - 0.5 * dks), step=self.r.choice((7, 8, 11)))
            self.hv = 1.0
        if dks > 0.4:
            self._pulse(0, amp=0.85, long=True)
            self._stutter(self.r.uniform(0.16, 0.3))
            self._glass(int(0.06 * SR) % self.B, amp=0.16)

    def _burst(self):
        r = self.r
        crest = self.tide > 0.7                      # a burst near the top of a wave is its crest
        self.sw_t = 1.0 + 0.6 * self.tide
        toggle = (not self.reveal) and self.sec_t > 25.0
        if toggle:
            self._set_section("ambient" if self.sec == "dark" else "dark", 2.5)
        else:
            self._new_chord(fast=True)
        if self.sec == "dark" and not self.reveal:
            self._pulse(0, amp=1.0, long=True)
            self._grain(0, r.uniform(2.0, 3.0), 0.5, 0.9, 0.5)
            self.pending.append([0.35, "glass", None])
            if crest:
                self.pending.append([0.7, "pulse", 0.9])
                self.pending.append([0.9, "glass", None])
        else:
            for i, st in enumerate((7, 9, 11, 14, 16, 18) if crest else (7, 9, 11, 14)):
                self.pending.append([0.02 + 0.17 * i, "bell", (0.3, st)])

    def _fire(self, kind, arg, off):
        if kind == "bell":
            self._bell(off, *(arg or ()))
        elif kind == "glass":
            self._glass(off)
        elif kind == "gap":
            self._gap(arg)
        elif kind == "pulse":
            self._pulse(off, arg)

    def _control(self):
        k, r, B = self.k, self.r, self.B
        self.time += k

        def c(tau):
            return 1.0 - math.exp(-k / tau)

        # wipe and master fade
        if self.wiping:
            self.wipe_t += k
            if self.wipe_t >= WIPE_S:
                self._finish_wipe()
        wt = 0.03 if self.wiping else 1.0
        self.wg += (wt - self.wg) * (c(0.6) if wt < self.wg else c(2.5))
        step = k / (2.0 if self.mg_target < self.mg else 3.0)
        self.mg = max(self.mg - step, self.mg_target) if self.mg_target < self.mg \
            else min(self.mg + step, self.mg_target)
        # smoothing
        gone = self.wiping or self.in_phase == "wipe"
        lv, dn = _PH.get(self.phase, _PH["idle"])
        self.lv += (lv - self.lv) * c(2.5)
        self.dens += (dn - self.dens) * c(2.5)
        self.I += ((0.1 if gone else self.t_I) - self.I) * c(1.5)
        a = c(0.12)
        self.sx += ((0.0 if gone else self.t_sx) - self.sx) * a
        self.sy += ((0.0 if gone else self.t_sy) - self.sy) * a
        self.shake += ((0.0 if gone else self.t_shake) - self.shake) * c(0.3)
        a = c(5.0)
        tm = self.t_mood
        self.m_dark += (tm["dark"] - self.m_dark) * a
        self.m_pace += (tm["pace"] - self.m_pace) * a
        self.m_warm += (tm["warm"] - self.m_warm) * a
        self.m_glitch += (tm["glitch"] - self.m_glitch) * a
        self.wake += ((0.0 if gone else self.t_wake) - self.wake) * c(2.0)
        self.progress += ((0.0 if gone else self.t_progress) - self.progress) * c(3.0)
        self.hv *= math.exp(-k / 1.6)
        self.sw_t *= math.exp(-k / 2.5)
        self.sw += (self.sw_t - self.sw) * c(0.25)
        self.fast_left = max(0.0, self.fast_left - k)
        pace = 0.6 + 0.8 * self.m_pace
        hold = self.listening and not gone           # the room waits for an answer: quiet, nothing new
        self.lg += ((0.4 if hold else 1.0) - self.lg) * c(0.3)

        # reveal: a tender ending, whatever the mood
        rev = (self.tv == "reveal") and not gone
        if rev and not self.reveal:
            self.reveal = True
            self.dk_rate = 1.0 / 5.0
            self._new_chord(fast=True, tender=True)
            self.sw_t = max(self.sw_t, 0.6)
            self.bell_ratio = 2.0
            self.bell_left = 1.2
        elif not rev and self.reveal:
            self.reveal = False
            self.dk_rate = 1.0 / 12.0
        self.rv += ((1.0 if rev else 0.0) - self.rv) * c(3.0)

        # the tide: the show's arc when it sends one, otherwise our own long waves
        idle = gone or self.phase == "idle"
        if self.tide_hold is not None:
            tt = float(self.tide_hold)
        elif self.arc is not None and not gone:
            tt = self.arc
            if tt > 0.55:
                self.arc_hi = True
            elif tt < 0.15 and self.arc_hi:          # the show's wave has ebbed: new material
                self.arc_hi = False
                self._new_wave()
        else:
            if not hold:
                self.wave_u += k * (0.7 + 0.6 * self.m_pace) * (0.5 if idle else 1.0) / self.wave_len
                if self.wave_u >= 1.0:
                    self._new_wave()
            tt = self.wave_peak * wave_shape(self.wave_u)
            if idle:
                tt = 0.3 + 0.3 * tt                  # an empty room: lower, slower waves
        tt += (0.5 - tt) * self.rv
        self.tide += (tt - self.tide) * c(2.0)
        T = self.tide
        bare = T < 0.1 or hold

        # sections
        self.sec_t += k
        if self.auto_sections and not self.reveal and not hold:
            self.sec_left -= k * pace
            if self.sec_left <= 0.0:
                self._next_section()
        tgt = 1.0 if (self.sec == "dark" and not self.reveal) else 0.0
        dstep = k * self.dk_rate
        self.dk = min(tgt, self.dk + dstep) if self.dk < tgt else max(tgt, self.dk - dstep)
        dk = self.dk
        self.dks = dks = dk * dk * (3.0 - 2.0 * dk)
        amb = 1.0 - dks

        # events from the room
        if self._ev_heard:
            self._ev_heard = False
            if not gone and not hold:
                self._heard()
        if self._ev_burst:
            self._ev_burst = False
            if not gone:
                self._burst()
        # external glitch (video glitch on the wall); a stuck flag lets go after 2 s
        if self.gl_ext:
            self.gl_on_t += k
        else:
            self.gl_on_t = 0.0
        self.gl_now = self.gl_ext and self.gl_on_t < 2.0
        if self.gl_now:
            self.st_left = 0.0           # nothing of our own may outlast the wall's glitch
            self.gap_left = 0.0          # ... or silence it

        # chords
        if not hold:
            self.chord_left -= k * pace * (0.5 + T)
        if self.chord_left <= 0.0 or (self.key_seed is not None and self.mood_seed is not None
                                      and self.key_seed[0] != self.mood_seed and self.chord_left > 4.0):
            if self.chord_left > 0.0:
                self.chord_left = 4.0            # a new day: move to its key soon, not abruptly
            else:
                self._new_chord(tender=self.reveal and r.random() < 0.5)

        # pending one-shots
        if self.pending:
            keep = []
            for ev in self.pending:
                if ev[0] <= k:
                    self._fire(ev[1], ev[2], min(B - 1, max(0, int(ev[0] * SR))))
                else:
                    ev[0] -= k
                    keep.append(ev)
            self.pending = keep[-24:]

        dens = self.dens * (0.5 + self.I) * (0.15 + 1.3 * T)
        beat = 60.0 / (46.0 + 30.0 * self.m_pace) * self.beat_j
        if bare:
            return                                   # the ebb: sub, air and what still rings
        # ambient bells
        self.bell_left -= k * (0.35 + dens) * pace * (amb + 0.15) * (1.0 + 0.6 * self.rv)
        if self.bell_left <= 0.0:
            self.bell_left = r.uniform(2.5, 8.0)
            if amb > 0.3:
                self._bell(r.randrange(B))
                if r.random() < 0.35:
                    self.pending.append([r.uniform(0.3, 0.9), "bell", None])
        # what this wave adds once it has risen
        fe = self.feats
        if "arp" in fe and T > 0.45:                 # a steady figure on the motif
            self.arp_left -= k
            if self.arp_left <= 0.0:
                off = min(B - 1, max(0, int((self.arp_left + k) * SR)))
                self.arp_left += 0.5 * beat
                if dks > 0.5:
                    self._glass(off, amp=0.05 + 0.07 * T)
                else:
                    self._bell(off, amp=0.05 + 0.09 * T, tau=0.35)
        if "rain" in fe and T > 0.5:                 # high, thin drops
            self.rain_left -= k * (0.5 + T)
            if self.rain_left <= 0.0:
                self.rain_left = r.uniform(0.6, 2.4)
                self._tone(r.randrange(B), self._note(r.choice((14, 16, 18, 21))) * 2.0, 3.53, 1.2, 0.2,
                           0.035 + 0.04 * T, r.uniform(0.5, 1.1), 0.004, r.random(), 0.5 * dks)
        if "swells" in fe and T > 0.35 and dks <= 0.12:
            self.swell_left -= k * pace * (0.5 + T)
            if self.swell_left <= 0.0:
                self.swell_left = r.uniform(6.0, 14.0)
                self._grain(0, r.uniform(2.0, 3.4), r.choice((0.5, 0.5, 2.0)), 0.7, r.uniform(0.3, 0.7))
        # dark: pulses on the irregular cell, glass tones, grains, swells, stutters, gaps
        if dks > 0.12:
            self.pulse_left -= k
            if self.pulse_left <= 0.0:
                off = min(B - 1, max(0, int((self.pulse_left + k) * SR)))
                if T > 0.72 and dks > 0.5:           # the top of a dark wave: a driving low pulse
                    self.pulse_left += 0.5 * beat
                    self.cell_i += 1
                    self._pulse(off, amp=(0.5 + 0.2 * (self.cell_i % 4 == 0)) * dks, short=True)
                else:
                    self.pulse_left += self.cell[self.cell_i % len(self.cell)] * beat
                    self.cell_i += 1
                    if r.random() < 0.45 + 0.6 * dens:
                        acc = 1.0 if self.cell_i % len(self.cell) == 1 else r.uniform(0.55, 0.85)
                        self._pulse(off, amp=0.75 * acc * dks, long=acc == 1.0 and r.random() < 0.4)
                        if r.random() < 0.3:
                            self.pending.append([0.5 * beat, "glass", None])
            self.glass_left -= k * (0.3 + dens) * pace * dks
            if self.glass_left <= 0.0:
                self.glass_left = r.uniform(2.0, 7.0)
                self._glass(r.randrange(B))
            lam = dks * (0.6 * T + 4.0 * dens + 6.0 * self.shake + 3.0 * self.m_glitch * T)
            if r.random() < lam * k:
                self._grain(r.randrange(B), r.uniform(0.03, 0.22), r.choice((0.5, 0.5, 1.0, 2.0, -1.0, 0.25)),
                            r.uniform(0.3, 0.8), r.random())
            self.swell_left -= k * pace * dks * (0.3 + T)
            if self.swell_left <= 0.0:
                self.swell_left = r.uniform(9.0, 24.0)
                self._grain(0, r.uniform(1.8, 3.2), r.choice((0.5, 0.5, 0.25)), 1.0, r.uniform(0.3, 0.7))
            if not self.reveal:
                if r.random() < dks * (0.012 + 0.03 * self.m_glitch) * self.dens * (0.3 + T) * k:
                    self._gap(r.uniform(0.15, 0.8))
        elif amb > 0.5 and r.random() < 0.05 * k:        # a rare slow shadow of the pad, an octave down
            self._grain(0, r.uniform(2.0, 3.5), 0.5, 0.35, r.uniform(0.3, 0.7))
        if not self.reveal and self.st_left <= 0.0 and not self.gl_now:
            lam = (self.m_glitch * (0.012 * amb + 0.22 * dks) * (0.4 + 0.6 * self.dens)
                   + 0.3 * self.shake * dks) * (0.3 + T)
            if r.random() < lam * k:
                d = r.uniform(0.1, 0.5)
                self._stutter(d)
                if dks > 0.5 and r.random() < 0.3:
                    self.pending.append([d, "gap", r.uniform(0.12, 0.5)])

    def _rg(self, name, v, ramp=None):
        """Per-sample ramp from the previous block's value of `name` to v."""
        p = self._g.get(name, v)
        self._g[name] = v
        if p == v:
            return v
        return p + (v - p) * (self.ramph if ramp is None else ramp)

    # ----------------------------------------------------------------- render
    def render_block(self):
        try:
            out = self._render()
            if out is not None:
                return out
        except Exception as e:
            if self.errors < 5:
                print("[audio] ambient render error: %r" % (e,), file=sys.stderr)
        self.errors += 1
        try:
            self._alloc()               # rebuild every filter / buffer, fade back in
            self.mg = 0.0
            self._mg_prev = 0.0
        except Exception:
            pass
        return self.silence()

    def _crush(self, x, k, q):
        """Sample-and-hold every k samples (aligned to the global sample count) + quantise."""
        ar = self.ari
        h = (self.n0h + ar) % k == 0
        idx = np.maximum.accumulate(np.where(h, ar, -1))
        y = np.where(idx >= 0, x[:, np.maximum(idx, 0)], self.cr_hold[:, None])
        self.cr_hold = y[:, -1].copy()
        return np.round(y / q) * q

    def _render(self):
        self._control()
        B, H, k, r, rng = self.B, self.H, self.k, self.r, self.rng
        ari, arh = self.ari, self.arh
        dks = self.dks
        amb = 1.0 - dks
        I = self.I
        warm = self.m_warm
        shade = self.m_dark
        T = self.tide

        # ---- tape wobble: one pitch multiplier for everything tonal ----
        t = self.time
        self.drift += (r.uniform(-1.0, 1.0) * 0.0012 - self.drift) * 0.02
        depth = (0.0016 + 0.0016 * self.shake) * (1.0 - 0.5 * dks)
        m1 = 1.0 + depth * math.sin(TWO_PI * 0.31 * t) + 0.5 * depth * math.sin(TWO_PI * 0.83 * t + 1.3) \
            + 0.00025 * math.sin(TWO_PI * 5.3 * t) + self.drift
        m0 = self.wm
        self.wm = m1
        cumW = (m0 * self.n1h + (m1 - m0) * self.q1h) * (1.0 / SR)      # seconds of "tape" per step

        # ---- pad ----
        fast = self.fast_left > 0.0
        ca = 1.0 - math.exp(-k / (0.7 if fast else (4.5 * amb + 3.0 * dks)))
        cr = 1.0 - math.exp(-k / (0.6 if fast else 2.2))
        g0 = self.vg
        # the tide brings the chord in voice by voice; at the ebb only the root is left
        lay = np.clip(T * (5.4 + 1.0 * I + 0.8 * self.progress) + 1.0 - self.vidx, 0.0, 1.0)
        tg = self.vt * lay * (0.8 + 0.2 * np.sin(self.vbp + TWO_PI * self.vbr * t))
        g1 = g0 + (tg - g0) * np.where(tg > g0, ca, cr)
        g1[(g1 < 1e-3) & (self.vt == 0.0)] = 0.0        # -60 dB under the chord: let go
        self.vg = g1
        act = np.flatnonzero((g0 > 0.0) | (g1 > 0.0))
        if len(act):
            det = self.vdet[act] * (1.0 + 1.6 * dks + 0.6 * (1.0 - warm))
            f = self.vf[act]
            fr = np.stack([f * (1.0 - det), f * (1.0 + det)])                 # (2, n)
            ph = self.vph[:, act]
            self.vph[:, act] = (ph + fr * cumW[-1]) % 1.0
            idx = ((ph * TS)[:, :, None] + (fr * TS)[:, :, None] * cumW).astype(np.int64) & (TS - 1)
            idx += np.where(f < 560.0, 0, np.where(f < 1400.0, TS, 2 * TS))[:, None]      # band-limited copy
            if dks < 0.004:
                w = TAB_WARM[idx]                                              # (2, n, H)
            elif dks > 0.996:
                w = TAB_GLASS[idx]
            else:
                wa = TAB_WARM[idx]
                w = wa + (TAB_GLASS[idx] - wa) * dks
            w *= (g0[act, None] + (g1[act] - g0[act])[:, None] * self.ramph)
            pr = self.vpan[act]
            pl = 1.0 - pr
            pad = np.stack([(0.75 * pl) @ w[0] + (0.25 * pl) @ w[1],
                            (0.25 * pr) @ w[0] + (0.75 * pr) @ w[1]])
        else:
            pad = np.zeros((2, H))
        fa = 800.0 * 4.0 ** warm * (0.7 + 0.9 * I + 0.3 * self.wake) * (1.0 - 0.45 * shade)
        fd = 420.0 * 3.0 ** warm * (0.8 + 0.9 * I)
        fc = fa ** amb * fd ** dks * 2.0 ** (1.3 * self.sy) * (1.0 + 0.9 * self.sw) * (1.0 + 0.3 * self.rv)
        fc = min(9000.0, max(110.0, fc * 2.0 ** (2.3 * T - 1.6)))
        pad = self.padlp.glide(pad, fc, 0.7 + 1.1 * dks * (1.2 - warm), "lp")
        bal = self._rg("pad", (0.16 * amb + 0.15 * dks) * (1.0 + 0.35 * self.sw))
        pad[0] *= bal * self._rg("bl", 1.0 - 0.4 * max(0.0, self.sx))
        pad[1] *= bal * self._rg("br", 1.0 - 0.4 * max(0.0, -self.sx))

        # ---- FM tones (bells / glass) ----
        clean = None
        crin = None
        act = np.flatnonzero(self.ta > 0.0)
        if len(act):
            tp = np.maximum(self.tage[act, None] + arh, 0.0)
            env = np.exp(-tp / self.ttau[act, None])
            env -= 0.012                                   # reaches zero after 4.4 tau
            np.maximum(env, 0.0, out=env)
            env *= self.ta[act, None] * np.minimum(1.0, tp / self.tatt[act, None])
            ix = self.ti[act, None] * np.exp(-tp / self.tit[act, None])
            f = self.tf[act]
            fm = f * self.tr[act]
            pc = self.tph[0, act]
            pm = self.tph[1, act]
            self.tph[0, act] = (pc + f * cumW[-1]) % 1.0
            self.tph[1, act] = (pm + fm * cumW[-1]) % 1.0
            y = env * np.sin((TWO_PI * pc)[:, None] + (TWO_PI * f)[:, None] * cumW
                             + ix * np.sin((TWO_PI * pm)[:, None] + (TWO_PI * fm)[:, None] * cumW))
            pr = self.tpan[act]
            cr = self.tcr[act]
            clean = np.stack([((1.0 - pr) * (1.0 - cr)) @ y, (pr * (1.0 - cr)) @ y])
            if cr.any():
                crin = np.stack([((1.0 - pr) * cr) @ y, (pr * cr) @ y])
            self.tage[act] += B
            self.ta[act[self.tage[act] > 4.43 * self.ttau[act]]] = 0.0

        # ---- grains of the recent past (pitched down / reversed) ----
        GRN = self.GR
        gi = self.gw % GRN
        src = 0.5 * (pad[0] + pad[1])
        if clean is not None:
            src += clean[0] + clean[1]
        self.gring[gi:gi + H] = src
        self.gw += H
        grs = None
        act = np.flatnonzero(self.ga > 0.0)
        if len(act):
            tt = self.gage[act, None] + ari
            win = np.sin(np.pi * np.clip(tt / self.glen[act, None], 0.0, 1.0))
            win *= win * self.ga[act, None]
            pos = self.gp[act, None] + self.grate[act, None] * np.maximum(tt, 0.0)
            y = self.gring[pos.astype(np.int64) % GRN] * win
            pr = self.gpan[act]
            grs = np.stack([(1.0 - pr) @ y, pr @ y]) * (1.6 + 1.0 * dks)
            self.gage[act] += H
            self.ga[act[self.gage[act] >= self.glen[act]]] = 0.0
        if self.gw > (1 << 40):                     # keep positions exact over very long runs
            sh = GRN * ((1 << 39) // GRN)
            self.gw -= sh
            self.gp -= float(sh)

        # ---- crusher bus: glass tones + part of the grains ----
        crushed = None
        if grs is not None and dks > 0.02:
            gpart = grs * (0.6 * dks)
            crin = gpart if crin is None else crin + gpart
            grs = grs * (1.0 - 0.6 * dks)
        if crin is not None or self.cr_live:
            self.cr_live = crin is not None
            if crin is None:
                crin = np.zeros((2, H))
            crushed = self.cr_lp.process(self._crush(crin, self.cr_k, self.cr_q),
                                         lp_coef(3000.0 + 4500.0 * I, HS))

        # ---- air and crackle ----
        o = r.randrange((1 << 17) - H)
        nz = _NOISE[:, o:o + H] * (0.02 * amb * (1.2 - 0.6 * warm) + 0.006)
        crk = dks * (1.5 + 30.0 * self.m_glitch * (0.3 + I)) + 25.0 * self.shake * dks
        if crk > 0.01:
            hit = rng.random((2, H)) < (crk / HS)
            if hit.any():
                nz = nz + hit * rng.uniform(-1.0, 1.0, (2, H)) ** 3 * 1.2
        mix = self.nbp.process(nz, self.air_fc, 1.1, "bp")

        # ---- space ----
        vin = mix * 0.5 + pad * (0.55 * amb + 0.3 * dks + 0.4 * self.sw)
        mix += pad
        if clean is not None:
            vin += clean * 0.7
            mix += clean
            dsend = clean[0] + clean[1]
        else:
            dsend = self.zh
        if grs is not None:
            vin += grs * 0.6
            mix += grs
        if crushed is not None:
            vin += crushed * 0.4
            mix += crushed
            dsend = dsend + 0.6 * (crushed[0] + crushed[1])
        t60 = (7.0 + 6.0 * warm) * amb + 4.0 * dks + 4.0 * self.rv
        mix += self.hall.process(vin, t60, 0.22 + 0.2 * dks + 0.12 * (1.0 - warm)) \
            * self._rg("wet", (0.62 * amb + 0.4 * dks) * (1.0 + 0.8 * self.hv * amb + 0.6 * self.sw))
        mix += self.delay.process(dsend * 0.5, int(self.delay_s * HS), 0.48, 5200.0) * 0.45
        mix = self.mono.process(mix)

        # ---- sub and pulses (mono) ----
        sf0 = self.sf
        sf1 = sf0 + (self.sf_t - sf0) * (1.0 - math.exp(-k / 1.5))
        self.sf = sf1
        sp = self.sph + (sf0 * self.n1h + (sf1 - sf0) * self.q1h) * (1.0 / SR)
        self.sph = float(sp[-1] % 1.0)
        sg = ((0.04 + 0.03 * shade) * amb + 0.15 * dks) * (0.85 + 0.15 * math.sin(TWO_PI * 0.043 * t)) \
            * (0.8 + 0.3 * I) * (0.7 + 0.4 * T)
        s1 = np.sin(TWO_PI * sp)
        if dks > 0.01:
            s1 += (0.22 * dks) * s1 * np.abs(s1)
        low = s1 * self._rg("sub", sg)
        act = np.flatnonzero(self.pa > 0.0)
        if len(act):
            tt = np.maximum(self.page[act, None] + arh, 0.0)
            tp_ = self.ptp[act, None]
            ph = (self.pf1[act, None] * tt + ((self.pf0[act] - self.pf1[act])[:, None] * tp_)
                  * (1.0 - np.exp(-tt / tp_))) * (TWO_PI / SR)
            env = self.pa[act, None] * np.exp(-tt / self.pta[act, None]) * np.minimum(1.0, tt / 160.0)
            low += np.tanh((env * np.sin(ph)).sum(axis=0) * 1.6) * 0.4
            self.page[act] += B
            age = self.page[act]
            self.pa[act[(age > 0) & (self.pa[act] * np.exp(-age / self.pta[act]) < 2e-4)]] = 0.0
        mix += low
        drive = 1.1 + 0.7 * dks + 0.4 * I + 1.3 * T * T * dks       # the top of a dark wave bites
        mix = np.tanh(mix * drive)
        mix *= 1.0 / drive
        mix -= self.dc.process(mix, lp_coef(8.0, HS))
        self.n0h += H
        # everything above ran at 24 kHz; the master runs at 48 kHz
        mix = self.up.process(mix)

        # ---- stutter (buffer repeat), crackle, silence gaps ----
        want = self.gl_now or self.st_left > 0.0
        if self.st_left > 0.0:
            self.st_left -= k
        if want and not self.st_on:
            L = int(r.choice((0.021, 0.031, 0.042, 0.063, 0.083, 0.125)) * SR)
            loop = self.sring[:, (self.swp - L + np.arange(L)) % self.SN]
            if self.gl_now or self.st_strong:
                kk = r.randint(3, 8)
                loop = np.round(np.repeat(loop[:, ::kk], kk, axis=1)[:, :L] * 24.0) / 24.0
            e = np.minimum(1.0, np.minimum(np.arange(L), L - 1 - np.arange(L)) / 48.0)
            self.st_loop = loop * e
            self.st_amp = 0.01 + 0.35 * float(np.abs(loop).max())     # crackle in proportion to the loop
            self.st_p = 0
            self.st_on = True
        self.sring[:, self.swp:self.swp + B] = mix
        self.swp = (self.swp + B) % self.SN
        if self.st_on:
            L = self.st_loop.shape[1]
            rep = self.st_loop[:, (self.st_p + self.ar) % L]
            self.st_p = (self.st_p + B) % L
            g1 = 1.0 if want else 0.0
            g = np.clip(self.st_g + (g1 - self.st_g) * (self.n1 / 128.0), 0.0, 1.0) if g1 != self.st_g else g1
            self.st_g = g1
            mix = mix * (1.0 - g) + rep * g
            if self.gl_now:
                hit = rng.random((2, B)) < (220.0 / SR)
                mix += hit * rng.uniform(-1.0, 1.0, (2, B)) * (g * self.st_amp)
            if not want:
                self.st_on = False
                self.st_strong = False
        if self.gap_left > 0.0 or self.gap_g < 1.0:
            g1 = 0.0 if self.gap_left > 0.0 else 1.0
            self.gap_left = max(0.0, self.gap_left - k)
            g = np.clip(self.gap_g + (g1 - self.gap_g) * (self.n1 / 256.0), 0.0, 1.0) if g1 != self.gap_g else g1
            self.gap_g = g1
            mix = mix * g

        # ---- master ----
        mix = self.glue.process(mix)
        v0 = self._vol_s
        self._vol_s = v0 + (self.volume - v0) * 0.3
        mg0 = self._mg_prev
        self._mg_prev = self.mg
        level = self.lv * (0.72 + 0.4 * I) * (1.0 + 0.3 * self.sw + 0.35 * self.rv) * (2.8 - 0.55 * dks) * OUT_TRIM
        level *= 1.12 * 10.0 ** (-0.45 * (1.0 - T) ** 1.2) * self.lg      # the tide: 9 dB of level on top of the layers
        mix *= self._rg("lvl", level * self.wg, self.ramp) * (v0 + (self._vol_s - v0) * self.ramp) \
            * (mg0 + (self.mg - mg0) * self.ramp)
        mix = self.lim.process(mix)
        mix -= self.dc2.process(mix, lp_coef(2.5))       # the limiter's gain riding can leave a little DC
        np.clip(mix, -0.999, 0.999, out=mix)
        if not np.isfinite(mix).all():
            return None
        return (mix.T * 32767.0).astype(np.int16)


# ---------------------------------------------------------------------- demo
DEMO_S = 360.0
# the show's tide in the demo: two full waves (build, plateau, quick fall, bare ebb)
_ARC_T = (30, 40, 118, 140, 152, 172, 262, 288, 300, 320)
_ARC_V = (0.25, 0.1, 0.9, 0.9, 0.0, 0.0, 1.0, 1.0, 0.05, 0.05)


def demo_state(t, scale=1.0):
    """The scripted 6-minute show state at time t (seconds); scale = seconds / 360.

    0-30 s idle (the synth's own low tide), then a visit of two waves driven by
    duet.arc. Bursts sit on the two crests (125 s: into the dark passage, 270 s:
    out of it), the room listens at 200-206 s, reveal at 320 s, wipe at 345 s.
    """
    u = t / scale

    def pulse(times, tau):
        return max([math.exp(-(u - t0) / tau) for t0 in times if u >= t0] or [0.0])

    if u < 30:
        ph, I, tv = "idle", 0.15, "black"
    elif u < 36:
        ph, I, tv = "approach", 0.35, "hello"
    elif u < 60:
        ph, I, tv = "profiling", 0.55, "hello"
    elif u < 320:
        ph, I, tv = "hook", 0.8, "face"
    elif u < 345:
        ph, I, tv = "release", 0.4, "reveal"
    else:
        ph, I, tv = "wipe", 0.1, "gone"
    dark = float(np.interp(u, [0, 90, 130, 260, 300, 360], [0.2, 0.2, 0.9, 0.9, 0.3, 0.3]))
    gl = any(a <= t < a + d for a, d in ((135 * scale, 0.3), (250 * scale, 0.5), (295 * scale, 0.2)))
    duet = {"tv": tv, "wake": min(1.0, max(0.0, (u - 30) / 20.0)),
            "progress": min(1.0, max(0.0, (u - 60) / 260.0)),
            "burst": pulse((125, 270), 1.0 / scale),
            "listening": 1.0 if 200 <= u < 206 else 0.0}
    if 30 <= u < 345:
        duet["arc"] = float(np.interp(u, _ARC_T, _ARC_V))
    return {"phase": ph, "intensity": I,
            "heard": pulse((45, 70, 100, 130, 235, 280), 0.6 / scale),
            "steer": {"x": 0.6 * math.sin(u * 0.21), "y": 0.5 * math.sin(u * 0.13 + 1.0),
                      "shake": 0.7 if 255 <= u < 259 else 0.0},
            "duet": duet,
            "glitch": 1.0 if gl else 0.0,
            "mood": {"name": "demo", "dark": dark, "pace": 0.55, "warm": 0.6, "glitch": 0.45, "seed": 20261124}}


def render_demo(path=None, seconds=DEMO_S, seed=1, volume=0.9):
    """Render the scripted demo; returns the int16 (n, 2) array (and writes path if given).

    Sections only change on the scripted bursts, so both moods and both waves
    are heard at known times.
    """
    synth = AmbientSynth(seed=seed, volume=volume)
    synth.auto_sections = False
    scale = float(seconds) / DEMO_S
    n = int(seconds * SR / synth.B)
    out = np.empty((n * synth.B, 2), np.int16)
    for i in range(n):
        synth.set_state(demo_state(i * synth.B / SR, scale))
        out[i * synth.B:(i + 1) * synth.B] = synth.render_block()
    if path:
        import wave
        with wave.open(path, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(out.astype("<i2").tobytes())
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="INFINITE JEST ambient engine demo render")
    ap.add_argument("--demo", metavar="OUT.wav", required=True)
    ap.add_argument("--seconds", type=float, default=DEMO_S)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--volume", type=float, default=0.9)
    a = ap.parse_args(argv)
    t0 = time.perf_counter()
    out = render_demo(a.demo, a.seconds, a.seed, a.volume)
    dt = time.perf_counter() - t0
    print("wrote %s: %.0f s, %.2f ms per 1024-sample block" % (a.demo, len(out) / SR, dt / (len(out) / 1024) * 1e3))


if __name__ == "__main__":
    main()
