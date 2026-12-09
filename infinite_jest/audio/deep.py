"""DeepSynth: the INFINITE JEST deep, dark, industrial techno engine.

A drop-in for AmbientSynth / TechnoSynth in the audio worker (same constructor,
`B`, `set_state`, `set_sensor`, `wipe`, `volume`, `mg`, `mg_target`, `close`
and `render_block()` -> int16 (B, 2) at 48 kHz).

One long piece that never starts over. What it plays is decided step by step
by chance, inside a few musical habits, so no two minutes are the same:

  MACHINE  a deep, tuned kick on the floor, a rumble made of the kick's own
           echo, metallic hats, a rolling bass, minor ninth chord stabs
           thrown into a dub delay, claps and pipe hits as it rises;
  DREAM    the drums thin out or fall away; slow chords, a soft drifting
           melody that never plays the same line twice, long delay and hall,
           the sub holding the floor.

The room decides how hard it goes: alone, the music is low and the drums are
heard as if through a wall; when someone comes in the wall opens over half a
minute, the bass and hats come in and it builds with the show's tide
(`duet.arc`), then ebbs again. Dream passages come and go by chance (more of
them when the room is empty or the mood is light).

There are no bells: every tone is a wavetable saw, sine or noise.

Cost: drums, bass notes and chord stabs are short samples made once per chord
or per kit (well under a millisecond each) and only mixed per block; the live
parts are a 6-voice pad, one melody voice, a sine sub and two small reverbs,
all at 24 kHz.

    python3 -m infinite_jest.audio.deep --demo OUT.wav --seconds 300
"""
import math
import os
import random
import sys
import time

import numpy as np

from .dsp import (SR, TWO_PI, Glue, Limiter, MonoLow, OnePole, PingPong, Reso,
                  fft_filter, lp_coef)
from .ambient import Hall, Up2, TS, _num, _table

HS = SR // 2

PHASES = ("idle", "approach", "profiling", "hook", "release", "wipe")
# dark scales only: dorian (the warmest it gets), aeolian, phrygian
SCALES = ((0, 2, 3, 5, 7, 9, 10), (0, 2, 3, 5, 7, 8, 10), (0, 1, 3, 5, 7, 8, 10))
NV = 6                    # pad voices
SN = 1 << 15              # stutter ring
WIPE_S = 6.0
OUT_TRIM = 1.0
BASE_LEVEL = 0.4          # base and melancholy: 40 % of full scale (speaker volume set to full)
STORM_LEVEL = 1.1         # a full storm: full scale, the limiter just catching the top
# Which melancholy and storm (the everyday music is the same in all three):
#   1 noir      melancholy: lush brass-string pads with seventh and ninth chords, a breathy sax-like
#               voice, no drums.  storm: hard dark industrial techno, faster, a distorted bass riff, claps.
#   2 cathedral melancholy: a choir pad, a high pure voice, a soft heartbeat kick.
#               storm: fast driving techno, rolling offbeat bass, choir stabs.
#   3 rain      melancholy: slow electric-piano chords in soft rain, a quiet voice.
#               storm: thunder that grows a hard, faster beat.
# Overridable with the environment variable IJ_MUSIC_FLAVOR.
MODE_FLAVOR = 1


def _band(harm, seed, lims=(24, 10, 5)):
    return np.concatenate([_table([(h, a) for h, a in harm if h <= lim], seed) for lim in lims])


# saw for bass and stabs (bright) and a soft triangle-ish table (dull); three bands each
TAB_SAW = _band([(h, 1.0 / h) for h in range(1, 25)], 21)
TAB_SOFT = _band([(h, (1.0 / h) ** 1.8) for h in range(1, 25)], 22)
TAB_PAD = _band([(h, h ** -1.5) for h in range(1, 25)], 23)
_NOISE = np.random.default_rng(77).standard_normal((2, 1 << 17))


def _bandidx(f):
    """Which band copy of a table to read for a note at f Hz (24 kHz synthesis)."""
    return 0 if f < 440.0 else TS if f < 1050.0 else 2 * TS


def _smooth(x, a, b):
    """0 below a, 1 above b, smooth in between."""
    if b <= a:
        return 1.0 if x >= b else 0.0
    u = min(1.0, max(0.0, (x - a) / (b - a)))
    return u * u * (3.0 - 2.0 * u)


def _hz(m):
    return 440.0 * 2.0 ** ((m - 69) / 12.0)


def _euclid(k, n, rot):
    return [((i + rot) * k) % n < k for i in range(n)]


class DeepSynth:
    FLAVOR = None              # 1, 2 or 3 in the music_a / music_b / music_c modules
    def __init__(self, block=1024, seed=0, volume=0.9, threaded=False, internal=1, helper=True, **_kw):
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
        self.errors = 0
        self.auto_sections = True
        self.ar = np.arange(B)
        self.n1 = np.arange(1, B + 1, dtype=np.float64)
        self.ramp = self.n1 / B
        self.ari = np.arange(H)
        self.arh = 2.0 * np.arange(H)
        self.n1h = 2.0 * np.arange(1, H + 1)
        self.q1h = self.n1h * (self.n1h + 1.0) / (2.0 * B)
        self.ramph = self.n1h / B
        # ---- show state ----
        self.phase = "idle"
        self.in_phase = "idle"
        self.flow = False
        self.last_state = None
        self.t_I = 0.15
        self.t_att = 0.0
        self.t_sx = self.t_sy = self.t_shake = 0.0
        self.t_mood = dict(dark=0.5, pace=0.5, warm=0.5, glitch=0.5)
        self.mood_seed = None
        self.arc = None
        self.listening = False
        self.gl_ext = False
        self.gl_on_t = 0.0
        self.t_storm = 0.0         # glitch storm on the screens (state["storm"] / duet.storm), 0..1
        # Baby 2026-12-01: storm and melancholy are degrees of the same music: state["storm"] and
        # state["melancholy"], 0..1, ramped by the engine, may overlap. Both 0 = the 8566a1a sound.
        self.t_mel = 0.0
        self.Ms = 0.0
        self.Mm = 0.0
        self.mel_phrase = []       # the ballad line: [(aeolian step over the tonic, sixteenths), ...]
        self.mel_oct = 12
        self.br = random.Random(s * 7 + 3)              # the modes' own dice: the base never notices them
        self.trng = np.random.default_rng(s * 7 + 5)
        self.th = 0.0              # thunder: a rolling low rumble that swells on every gust
        self.th_t = 0.0
        self.th_tau = 3.0
        self.thlp = OnePole(2)
        self.thlp2 = OnePole(2)
        self.thmod = 0.0
        try:
            self.flavor = int(self.FLAVOR or os.environ.get("IJ_MUSIC_FLAVOR", MODE_FLAVOR))
        except ValueError:
            self.flavor = MODE_FLAVOR
        if self.flavor not in (1, 2, 3):
            self.flavor = 1
        self.padsw = 1.0           # pad swell after each melancholy chord (noir)
        self.lage = 0.0            # age of the current melancholy note (vibrato comes in late)
        self.brbp = Reso(2, sr=HS)
        self.leadlp2 = OnePole(2)
        self.fm1 = Reso(2, sr=HS)  # choir formants (cathedral)
        self.fm2 = Reso(2, sr=HS)
        self.fm3 = Reso(2, sr=HS)
        self.rainlp = OnePole(2)
        self.gpat = [None] * 16    # the storm bass riff
        self.grit_cache = {}
        self.choir = None
        self.choir_deg = None
        self.ep_cache = {}
        self.ep_arp = []
        self.storm = 0.0           # smoothed: up fast, down over several seconds
        self.storm_hit = 0.0       # time to the next noise burst inside a storm
        self._heard_armed = self._burst_armed = True
        self._ev_heard = self._ev_burst = False
        self.tide_hold = None
        self.att_hold = None
        # ---- smoothed ----
        self.E = 0.1               # energy (the tide)
        self.A = 0.0               # attention: is someone here
        self.I = 0.15
        self.D = 0.0               # dream amount
        self.sx = self.sy = self.shake = 0.0
        self.m_dark = self.m_pace = self.m_warm = self.m_glitch = 0.5
        self.lg = 1.0
        self.dg = 1.0              # drum duck while the room listens
        self.wiping = False
        self.wipe_t = 0.0
        self.wg = 1.0
        self.time = 0.0
        self.g = {}
        # ---- own tide when the show sends none ----
        self.wave_u = self.r.uniform(0.1, 0.4)
        self.wave_len = self.r.uniform(150.0, 330.0)
        self.wave_peak = self.r.uniform(0.75, 1.0)
        # ---- composition ----
        self.key_seed = None
        self.pc = self.r.randrange(12)
        self.scale = SCALES[1]
        self.dream = False
        self.talk = 0.0
        self.sec_left = self.r.uniform(40.0, 90.0)
        self.bpm = self.t_bpm = 124.0
        self.to_step = 0.0
        self.step = 0
        self.phrase_bars = 8
        self.deg = 0
        self.chord_bars = 4
        self.drop_bars = 0         # bars without kick (a breath before it comes back)
        self.riser_due = False
        self.mel_deg = 0
        self.mel_left = 0
        self.mel_notes = 0
        self.kit_phrases = 0
        self.halftime = True
        self._alloc()
        self._apply_key()
        self.jobs = []                   # slow work (a new kit, the next chord) spread over blocks
        self.prep = None
        self.chord_id = 0
        self.chord_due = False
        for _ in self._kit_gen(full=True):
            pass
        self._new_patterns(all_new=True)
        for _ in self._chord_gen(self._pick_chord()):
            pass
        self._apply_chord()

    # ------------------------------------------------------------------ setup
    def _alloc(self):
        B, H = self.B, self.H
        self.vf = np.full(NV, 110.0)
        self.vg = np.zeros(NV)
        self.vt = np.zeros(NV)
        self.vnote = np.full(NV, -1)
        self.vph = self.rng.random((2, NV))
        self.vdet = self.rng.uniform(0.0018, 0.0036, NV)
        self.vpan = np.linspace(0.25, 0.75, NV)
        self.vbr = self.rng.uniform(0.03, 0.1, NV)
        self.vbp = self.rng.uniform(0, TWO_PI, NV)
        self.hits = []             # [buf48 (2,n), buf24 (n,) send or None, pos, gain, bus]
        self.kage = 1e9
        self.sph = 0.0
        self.sf = self.sf_t = 55.0
        self.lf = self.lf_t = 220.0
        self.lph = np.zeros(2)
        self.la = 0.0
        self.la_t = 0.0
        self.wm = 1.0
        self.drift = 0.0
        self.padlp = Reso(2, sr=HS)
        self.stablp = Reso(2, sr=HS)
        # the techno bass: a held, detuned, beating saw pair + sine on the root, pumping with the kick
        self.dbf = self.dbf_t = 55.0
        self.dbph = self.rng.random(3)
        self.dblp = Reso(1, sr=HS)
        # horns: three low brass voices that swell and fall over several seconds
        self.hf = np.full(3, 110.0)
        self.hf_t = np.full(3, 110.0)
        self.ha = np.zeros(3)
        self.ha_t = np.zeros(3)
        self.hph = self.rng.random((2, 3))
        self.hlp = Reso(2, sr=HS)
        self.horn_bars = 0
        self.horn_env = 0.0
        self.drumlp = Reso(2)
        self.leadlp = OnePole(2)
        self.nbp = Reso(2, sr=HS)
        self.nlp = OnePole(2)
        self.crlp = OnePole(2)
        self.rumlp = OnePole(1)
        self.rumlp2 = OnePole(1)
        self.hall = Hall(H, seed=11, sr=HS)
        self.rum = Hall(H, seed=29, sr=HS)
        self.delay = PingPong(H)
        self.mono = MonoLow(220.0)
        self.up = Up2(2)
        self.dc = OnePole(2)
        self.dc2 = OnePole(2)
        self.glue = Glue(thr_db=-15.0, ratio=2.5, att=0.008, rel=0.2)
        self.lim = Limiter()
        self.SN = -(-SN // B) * B
        self.sring = np.zeros((2, self.SN))
        self.swp = 0
        self.st_on = False
        self.st_g = 0.0
        self.st_left = 0.0
        self.st_loop = np.zeros((2, 64))
        self.st_p = 0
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
        if isinstance(ph, str) and ph in PHASES:
            if ph == "wipe" and self.in_phase != "wipe":
                self.wipe()
            self.in_phase = ph
            if ph != "wipe" and not self.wiping:
                self.phase = ph
        if self.wiping or self.in_phase == "wipe":
            self.arc = None
            self.listening = False
            self.gl_ext = False
            return
        if "intensity" in state:
            self.t_I = _num(state.get("intensity"), self.t_I)
        self._steer(state)
        h = _num(state.get("heard"), 0.0)
        if h > 0.5 and self._heard_armed:
            self._heard_armed = False
            self._ev_heard = True
        elif h < 0.25:
            self._heard_armed = True
        self.gl_ext = _num(state.get("glitch"), 0.0) > 0.5
        st = state.get("storm")
        if st is None and isinstance(d, dict):
            st = d.get("storm")
        self.t_storm = _num(st, 0.0)
        ml = state.get("melancholy")
        if ml is None and isinstance(d, dict):
            ml = d.get("melancholy")
        self.t_mel = _num(ml, 0.0)
        if isinstance(d, dict):
            arc = _num(d.get("arc"), -1.0, -1.0, 1.0)
            self.arc = arc if arc >= 0.0 else None
            if "attention" in d:
                self.t_att = _num(d.get("attention"), self.t_att)
            else:
                self.t_att = _num(d.get("wake"), 0.0)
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
            # an older show without duet: the phase says whether someone is here
            self.t_att = {"idle": 0.0, "approach": 0.4, "profiling": 0.7, "hook": 1.0,
                          "release": 0.5}.get(self.phase, 0.0)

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
        if self.flow:
            return                       # the continuous piece never sinks and starts over
        if not self.wiping:
            self.wiping = True
            self.wipe_t = 0.0
            self.gl_ext = False
            self._ev_heard = self._ev_burst = False
            self.arc = None
            self.listening = False

    def _finish_wipe(self):
        self.wiping = False
        self.phase = "idle"
        self.t_I = 0.15
        self.t_att = 0.0
        self.t_sx = self.t_sy = self.t_shake = 0.0
        self._heard_armed = self._burst_armed = True
        st = self.last_state
        if isinstance(st, dict) and st.get("phase") not in (None, "wipe"):
            self._set_state(st)

    def force_section(self, kind, fade_s=3.0, hold_s=None):
        """Test / demo hook: "dream" (or "ambient") or "machine" (or "dark") now."""
        self.dream = kind in ("dream", "ambient")
        if hold_s is not None:
            self.sec_left = float(hold_s)

    # ------------------------------------------------------------ composition
    def _apply_key(self):
        ks = self.mood_seed if self.mood_seed is not None else self.seed
        warm, dark = self.t_mood["warm"], self.t_mood["dark"]
        key = (ks, round(warm * 4.0), round(dark * 4.0))
        if key != self.key_seed:
            self.key_seed = key
            kr = random.Random(ks)
            self.pc = kr.randrange(12)
            self.scale = SCALES[2]          # always phrygian: the darkest of the three, nothing bright

    def _deg(self, step):
        if step >= 100:                      # a ballad chord (melancholy): 100 + 2 * semitones + major
            return (step - 100) // 2
        return 12 * (step // 7) + self.scale[step % 7]

    @staticmethod
    def _third(step):
        return 4 if step >= 100 and step & 1 else 3

    @staticmethod
    def _seventh(step):
        """Major seventh on major chords, minor seventh on minor ones and on the dominant (V7)."""
        if step >= 100 and step & 1 and (step - 100) // 2 != 7:
            return 11
        return 10

    # melancholy only: a walk through natural minor with its major chords, the Neapolitan and
    # the major dominant; made fresh at every chord, never a fixed progression
    BALLAD = {0: (8, 5, 3, 10, 8), 8: (3, 10, 5, 1, 7), 3: (10, 8, 5, 8),
              10: (3, 0, 8, 5), 5: (0, 10, 1, 7, 8), 1: (0, 7, 0), 7: (0, 0, 8)}
    BMAJ = {0: 0, 8: 1, 3: 1, 10: 1, 5: 0, 1: 1, 7: 1}

    def _ballad_chord(self):
        r = self.br
        cur = (self.deg - 100) // 2 if self.deg >= 100 else 0
        nxt = r.choice(self.BALLAD.get(cur, (0,)))
        return 100 + 2 * nxt + self.BMAJ[nxt]

    def _pick_chord(self):
        r = self.r
        # only the minor chords of phrygian (i, iv, vii), mostly the home chord: no major chord ever
        if self.Mm > 0.3:
            return self._ballad_chord()
        pool = (0, 0, 0, 3, 6)
        c = [d for d in pool if d != self.deg] or [0]
        return r.choice(c)

    def _chord_gen(self, deg):
        """Make the stabs for the next chord, one per block; the chord changes when they are ready."""
        self.chord_id += 1
        cid = self.chord_id
        self._apply_key()
        notes = self._stab_notes(deg)
        stabs = []
        for length, br in ((0.32, 0.9), (0.7, 0.5), (1.2, 0.25)):
            out = None
            for i in range(len(notes)):
                out = self._make_stab(notes, length, br, out, i)
                yield
            stabs.append(out / (np.abs(out).max() + 1e-9))
        if cid == self.chord_id:
            self.prep = (deg, stabs)

    def _apply_chord(self):
        deg, stabs = self.prep
        self.prep = None
        self._set_chord(deg)
        self.stabs = stabs
        self.chord_due = False
        self.jobs.append(self._chord_gen(self._pick_chord()))

    def _stab_notes(self, deg):
        base = 48 + self.pc
        if base + self._deg(deg) > 57:
            base -= 12
        root = base + self._deg(deg)
        sr = root + 12 if root + 12 < 62 else root
        return [sr + i for i in (-12, 0, self._third(deg), 7, 12)]          # a bare minor chord, low: no 7ths or 9ths

    def _set_chord(self, deg):
        """Chord on scale degree `deg`: pad voicing, the sub and the bass root."""
        self._apply_key()
        self.deg = deg
        base = 48 + self.pc
        if base + self._deg(deg) > 57:
            base -= 12
        self.cbase = base
        root = base + self._deg(deg)
        # pad: low and bare: root, fifth, octave, minor third, and a minor second rubbing against it
        notes = [root - 12, root - 5, root, root + 3, root + 7, root + 1]
        if deg >= 100:                       # ballad: open and warm, the added ninth instead of the rub
            notes = [root - 12, root - 5, root, root + self._third(deg), root + 7, root + 14]
            if self.flavor in (1, 3):        # noir: sevenths and ninths, the night-city colour
                notes = [root - 12, root, root + self._third(deg), root + 7, root + self._seventh(deg), root + 14]
            self.padsw = 0.0
        amps = (0.9, 0.8, 0.7, 0.55, 0.45, 0.22)
        want = {n: a for n, a in zip(notes, amps)}
        for v in range(NV):
            n = int(self.vnote[v])
            if n in want and (self.vt[v] > 0.0 or self.vg[v] > 0.0):
                self.vt[v] = want.pop(n)
            else:
                self.vt[v] = 0.0
        free = sorted((v for v in range(NV) if self.vt[v] == 0.0), key=lambda v: -self.vg[v])
        for n, a in want.items():
            if not free:
                break
            v = free.pop()
            self.vnote[v] = n
            self.vf[v] = _hz(n)
            self.vt[v] = a
        # the sub on the root, between 36 and 69 Hz
        m = root
        while m > 37 + 12:
            m -= 12
        while m < 26 + 12:
            m += 12
        self.bass_root = m - 12 if _hz(m - 12) > 34.0 else m
        self.sf_t = _hz(self.bass_root)
        self.dbf_t = _hz(self.bass_root + 12 if self.bass_root < 33 else self.bass_root)
        if getattr(self, "horn_bars", 0) > 0:
            self._horn_notes(root)
        self.bass_cache = {}

    def _kit_gen(self, full=False):
        """A drum kit: kick, hats, clap, pipes (and at start crash and riser). A new one every few
        minutes, made one sound per block so that no block waits; it is swapped in whole at the end."""
        r, rng = self.r, self.rng
        kit = {}
        n48 = lambda s: int(s * SR)
        # kick: a tuned sine falling from a punch to the floor, a click, some drive
        n = n48(0.5)
        t = np.arange(n) / SR
        f1 = r.uniform(43.0, 52.0)
        f0 = r.uniform(150.0, 230.0)
        tp = r.uniform(0.025, 0.045)
        ph = TWO_PI * (f1 * t + (f0 - f1) * tp * (1.0 - np.exp(-t / tp)))
        ta = r.uniform(0.11, 0.17)
        env = np.exp(-t / ta) * np.minimum(1.0, t / 0.0015)
        body = np.sin(ph) * env
        nz = rng.standard_normal(n + 1)
        click = (nz[1:] - nz[:-1]) * 0.5 * np.exp(-t / 0.004) * r.uniform(0.1, 0.25)
        k = np.tanh((body + click) * r.uniform(1.2, 1.8))
        k *= np.clip((0.5 - t) / 0.12, 0.0, 1.0)
        k /= np.abs(k).max()
        kit['s_kick'] = self._one(k, send=True)
        yield
        # hats: six detuned squares (metal) plus noise, high-passed
        base = r.uniform(300.0, 420.0)
        rat = (1.0, 1.483, 1.932, 2.546, 2.630, 3.897)
        n = n48(0.3)
        t = np.arange(n) / SR
        metal = sum(np.sign(np.sin(TWO_PI * base * q * t + r.random() * 6.28)) for q in rat) / 6.0
        nz = rng.standard_normal(n)
        mix = r.uniform(0.3, 0.6)
        raw = fft_filter(metal * (1.0 - mix) + nz * mix * 0.5, hp=r.uniform(6500.0, 8500.0), order=4)
        raw /= np.abs(raw).max()
        ch = raw * np.exp(-t / r.uniform(0.018, 0.035))
        ch[n48(0.15):] = 0.0
        kit['s_hat'] = self._one(ch[:n48(0.15)], send=False)
        yield
        oh = raw * np.exp(-t / r.uniform(0.045, 0.08))
        oh[-1500:] *= np.linspace(1.0, 0.0, 1500)
        kit['s_ohat'] = self._one(oh, send=True, sendgain=0.3)
        yield
        sh = fft_filter(nz, hp=5000.0, lp=12000.0) * np.exp(-((t - 0.02) / 0.025) ** 2)
        kit['s_shaker'] = self._one(sh[:n48(0.12)] / np.abs(sh).max(), send=False)
        yield
        # clap: three quick noise slaps and a tail, or an industrial snare
        n = n48(0.3)
        t = np.arange(n) / SR
        env = np.zeros(n)
        for i, d in enumerate((0.0, 0.011, 0.023)):
            m = t >= d
            env[m] += np.exp(-(t[m] - d) / 0.0045) * (0.7 + 0.15 * i)
        m = t >= 0.03
        env[m] += 0.6 * np.exp(-(t[m] - 0.03) / r.uniform(0.05, 0.09))
        cl = fft_filter(rng.standard_normal(n), hp=r.uniform(700.0, 1100.0), lp=r.uniform(3500.0, 6000.0)) * env
        env *= np.clip((0.3 - t) / 0.05, 0.0, 1.0)
        if r.random() < 0.4:      # snare body
            cl += 0.5 * np.sin(TWO_PI * r.uniform(170.0, 230.0) * t) * np.exp(-t / 0.05) * np.clip((0.3 - t) / 0.05, 0.0, 1.0)
        kit['s_clap'] = self._one(cl / np.abs(cl).max(), send=True, sendgain=0.35)
        yield
        # pipe: a short, dull struck-metal tom, pitched later by choosing among three
        kit['s_pipe'] = []
        for semis in (0, 3, 7):
            n = n48(0.22)
            t = np.arange(n) / SR
            f = _hz(self.pc + 45 + semis)
            y = (np.sin(TWO_PI * f * t + 2.0 * np.exp(-t / 0.01)) * np.exp(-t / 0.05)
                 + 0.4 * np.sin(TWO_PI * f * 2.31 * t) * np.exp(-t / 0.02)
                 + 0.3 * fft_filter(rng.standard_normal(n), hp=900.0, lp=4000.0) * np.exp(-t / 0.012))
            y[-600:] *= np.linspace(1.0, 0.0, 600)
            kit['s_pipe'].append(self._one(np.tanh(y * 1.5) / 1.2, send=True, sendgain=0.6))
            yield
        kit['swing'] = r.uniform(0.0, 0.07)
        kit['kick_gain'] = r.uniform(0.85, 1.0)
        kit['delay_beats'] = r.choice((0.75, 0.75, 0.5, 1.5))
        self.__dict__.update(kit)
        if not full:
            return
        # crash: long noise wash, dark
        n = n48(2.5)
        t = np.arange(n) / SR
        cr = fft_filter(rng.standard_normal(n), hp=2500.0, lp=11000.0) * np.exp(-t / 0.7)
        cr[-4000:] *= np.linspace(1.0, 0.0, 4000)
        self.s_crash = self._one(cr / np.abs(cr).max(), send=True, sendgain=0.5)
        # distant thunder crack (storm only): a dark tearing burst that rolls off into the low end
        tr = self.trng
        n = n48(3.5)
        t = np.arange(n) / SR
        tear = np.abs(fft_filter(tr.standard_normal(n), lp=12.0)) * 8.0
        crack = fft_filter(tr.standard_normal(n), hp=120.0, lp=1800.0) * np.exp(-t / 0.18) * (0.4 + tear)
        roll = fft_filter(tr.standard_normal(n), hp=25.0, lp=160.0) * np.minimum(1.0, t / 0.15) * np.exp(-t / 1.2)
        roll *= 0.6 + np.abs(fft_filter(tr.standard_normal(n), lp=6.0)) * 10.0
        y = crack / (np.abs(crack).max() + 1e-9) * 0.6 + roll / (np.abs(roll).max() + 1e-9)
        y[-6000:] *= np.linspace(1.0, 0.0, 6000)
        self.s_crack = self._one(np.tanh(y * 1.4) / 1.2, send=True, sendgain=0.7)
        # riser: noise opening up over two seconds
        n = n48(2.4)
        u = np.linspace(0.0, 1.0, n)
        nz = rng.standard_normal(n)
        lo = fft_filter(nz, hp=200.0, lp=1200.0)
        mid = fft_filter(nz, hp=1200.0, lp=4000.0)
        hi = fft_filter(nz, hp=4000.0, lp=12000.0)
        ri = (lo * np.clip(1.5 - 2.0 * u, 0, 1) + mid * np.clip(1.0 - abs(u - 0.55) * 2.5, 0, 1)
              + hi * np.clip(2.0 * u - 0.8, 0, 1)) * u ** 1.5
        ri[-200:] *= np.linspace(1.0, 0.0, 200)
        self.s_riser = self._one(ri / np.abs(ri).max(), send=True, sendgain=0.6)

    def _one(self, y, send=True, sendgain=1.0):
        """A one-shot sample: the 48 kHz mono sound and its 24 kHz copy for the reverb sends."""
        y = np.asarray(y, np.float64)
        s24 = (0.5 * (y[0::2][:len(y) // 2] + y[1::2][:len(y) // 2]) * sendgain) if send else None
        return (y, s24)

    def _make_stab(self, notes, length, bright, out=None, only=None):
        """A chord stab at 24 kHz, stereo: detuned saws whose top fades faster than the body.
        With `only`, adds just that note to `out` (so a chord can be made over several blocks)."""
        n = int(length * HS)
        t = np.arange(n) / HS
        att = np.minimum(1.0, t / 0.004)
        body = np.exp(-t / (0.32 * length)) * att
        top = np.exp(-t / (0.08 + 0.12 * length * bright)) * att
        if out is None:
            out = np.zeros((2, n))
        for i, m in enumerate(notes):
            if only is not None and i != only:
                continue
            f = _hz(m)
            b = _bandidx(f * 1.6)
            a = 1.0 / (1.0 + 0.15 * i)
            for c, det in enumerate((0.9965, 1.0035)):
                ph = (self.r.random() + f * det * t) % 1.0
                idx = (ph * TS).astype(np.int64) + b
                out[c] += a * (TAB_SAW[idx] * top * bright + TAB_SOFT[idx] * body)
        if only is None or only == len(notes) - 1:
            out[:, -200:] *= np.linspace(1.0, 0.0, 200)
        return out if only is not None else out / (np.abs(out).max() + 1e-9)

    def _bass_note(self, m, length):
        """A bass note at 24 kHz, mono: saw + sine, the top closing quickly (a plucked filter)."""
        key = (m, round(length, 2))
        s = self.bass_cache.get(key)
        if s is not None:
            return s
        n = int(length * HS)
        t = np.arange(n) / HS
        f = _hz(m)
        ph = (f * t) % 1.0
        idx = (ph * TS).astype(np.int64)
        top = np.exp(-t / (0.04 + 0.05 * self.m_warm))
        env = np.minimum(1.0, t / 0.003) * np.exp(-t / (0.6 * length))
        y = (TAB_SAW[idx] * (0.25 + 0.75 * top) * 0.55 + np.sin(TWO_PI * ph)) * env
        y = np.tanh(y * 1.6)
        y[-150:] *= np.linspace(1.0, 0.0, 150)
        if len(self.bass_cache) > 32:
            self.bass_cache.clear()
        self.bass_cache[key] = y
        return y

    def _new_patterns(self, all_new=False):
        """Fresh drum, bass and stab figures, or a few changes to the current ones."""
        r = self.r
        if all_new or not hasattr(self, "hat"):
            self.hat = [0.0] * 16
            self.ohat = [False] * 16
            self.bassp = [None] * 16
            self.stabp = [None] * 32
            self.perc = [False] * 16
            self.clap = [False] * 16
            nchg = 16
        else:
            nchg = r.randint(2, 5)
        E = self.E
        if all_new or r.random() < 0.15:
            off = r.random() < 0.9
            for i in range(16):
                self.ohat[i] = off and i % 4 == 2
                self.hat[i] = 0.0 if (i % 4 == 2 and off) or r.random() < 0.35 else \
                    r.uniform(0.3, 0.9) * (0.5 if i % 4 == 0 else 1.0)
            nchg = 0
        # hats: the offbeat (an open hat) and a 16th grid of changing velocities
        for _ in range(nchg):
            i = r.randrange(16)
            if i % 4 == 2:
                self.ohat[i] = r.random() < 0.92
                self.hat[i] = 0.0
            else:
                self.hat[i] = 0.0 if r.random() < 0.3 else r.uniform(0.25, 0.9) * (0.6 if i % 4 == 0 else 1.0)
        # bass: rolling off the kick
        fam = r.choice(("offbeat", "sparse", "sparse")) if all_new or r.random() < 0.3 else None
        if fam:
            self.bassp = [None] * 16
            for i in range(16):
                if i % 4 == 0:
                    continue
                p = {"offbeat": 0.6 if i % 4 == 2 else 0.0,
                     "sparse": 0.5 if i in (3, 6, 10, 14) else 0.0}[fam]
                if r.random() < p:
                    self.bassp[i] = self._bass_step(i)
        else:
            for _ in range(nchg // 2 + 1):
                i = r.randrange(16)
                if i % 4:
                    self.bassp[i] = self._bass_step(i) if r.random() < 0.7 else None
        # stabs: two bars, sparse, mostly off the beat
        if all_new or r.random() < 0.5:
            self.stabp = [None] * 32
            for _ in range(r.randint(1, 3)):
                i = r.choice((3, 6, 10, 14, 19, 22, 27, 30))
                self.stabp[i] = (r.choice((1, 2, 2)), r.uniform(0.5, 1.0))
        # pipe hits: an euclidean figure
        k = r.randint(3, 7)
        self.perc = _euclid(k, 16, r.randrange(16))
        self.perc_pitch = [r.randrange(3) for _ in range(16)]
        # clap: back beat, or only the 4th, or an off-grid snare
        c = r.random()
        self.clap = [False] * 16
        if c < 0.6:
            self.clap[4] = self.clap[12] = True
        elif c < 0.85:
            self.clap[12] = True
        else:
            self.clap[r.choice((7, 10, 11, 15))] = self.clap[12] = True

    def _bass_step(self, i):
        r = self.r
        iv = r.choice((0, 0, 0, 0, 12, 7, 10, -2 if r.random() < 0.5 else 3))
        ln = r.choice((0.3, 0.45, 0.7))
        return (iv, ln, r.uniform(0.6, 1.0) if i % 4 != 2 else 1.0)

    def _next_section(self):
        """Dream or machine next, by chance: more dream in an empty room or a light mood."""
        r = self.r
        p = 0.4 + 0.3 * (1.0 - self.t_mood["dark"]) + 0.35 * (1.0 - min(1.0, self.A * 2.0))
        if self.E > 0.7:
            p *= 0.6
        if self.dream:
            p *= 0.6                     # a dream does not last forever
        self.dream = r.random() < min(0.85, p)
        pace = 0.7 + 0.6 * self.t_mood["pace"]
        self.sec_left = (r.uniform(45.0, 120.0) if self.dream else r.uniform(70.0, 200.0)) / pace

    # ----------------------------------------------------------------- clock
    def _hit(self, smp, off, gain, bus, pan=0.5):
        if gain < 0.004:
            return
        if len(self.hits) > 24:
            self.hits.pop(0)
        self.hits.append([smp[0], smp[1], -int(off), float(gain), bus, float(pan)])

    def _on_step(self, off, s):
        """Everything that happens on one 16th step, `off` samples into the block (48 kHz)."""
        r = self.r
        s16 = s % 16
        bar = s // 16
        G = self.g
        if s16 == 0:
            self._on_bar(bar)
        if s % 4 == 0:
            self._melody(off)
        kick_on = self.drop_bars == 0
        # kick: four on the floor, half time when it is just waking up
        gk = G["kick"] * self.dg
        if kick_on and gk > 0.01 and s16 % 4 == 0:
            half = G["half"]
            if not (half and s16 % 8 == 4):
                a = gk * self.kick_gain * (1.0 if s16 == 0 else 0.93)
                self._hit(self.s_kick, off, a, "kick")
                self.koffs.append(off)
        elif kick_on and gk > 0.3 and s16 == 15 and self.fill and r.random() < 0.5:
            self._hit(self.s_kick, off, gk * 0.5, "kick")
        gh = G["hat"] * self.dg
        sw = int(self.swing * self.step_len) if s16 % 2 else 0
        if gh > 0.01:
            if self.ohat[s16] and G["ohat"] > 0.01:
                self._hit(self.s_ohat, off + sw, gh * G["ohat"] * 0.85, "hat", 0.5 + 0.25 * self.sx)
            v = self.hat[s16]
            if v > 0.0 and r.random() < 0.35 + 0.65 * G["hat16"]:
                v *= r.uniform(0.75, 1.1)
                self._hit(self.s_hat, off + sw, gh * v * 1.5, "hat", 0.5 + 0.2 * r.uniform(-1, 1) + 0.25 * self.sx)
            elif G["shaker"] > 0.01 and s16 % 2 == 1:
                self._hit(self.s_shaker, off + sw, G["shaker"] * r.uniform(0.25, 0.5), "hat", r.uniform(0.3, 0.7))
        gc = G["clap"] * self.dg
        if gc > 0.01 and (self.clap[s16] or (self.Ms > 0.4 and s16 in (4, 12))) and kick_on:
            self._hit(self.s_clap, off, gc * 0.55, "clap", 0.5)
        if self.fill and gc > 0.2 and s16 >= 12 and r.random() < 0.35:
            self._hit(self.s_clap, off + sw, gc * r.uniform(0.15, 0.35), "clap", r.uniform(0.35, 0.65))
        gp = G["perc"] * self.dg
        if gp > 0.01 and self.perc[s16]:
            self._hit(self.s_pipe[self.perc_pitch[s16]], off + sw, gp * r.uniform(0.15, 0.28), "perc", r.uniform(0.2, 0.8))
        gb = G["bass"]
        st = self.bassp[s16]
        if gb > 0.01 and st is not None and kick_on:
            iv, ln, v = st
            y = self._bass_note(self.bass_root + 12 + iv if self.bass_root < 40 else self.bass_root + iv,
                                ln * (120.0 / self.bpm))
            self.hits.append([None, y, -int(off), gb * v, "bass", 0.5])
        if self.Ms > 0.001 or self.Mm > 0.001:
            self._flavor_step(off, s16, kick_on)
        gs = G["stab"]
        sp = self.stabp[s % 32]
        if gs > 0.01 and sp is not None:
            kind, v = sp
            if self.dream:
                kind = max(1, kind)
            self.hits.append([None, self.stabs[kind], -int(off), gs * v, "stab", 0.5])

    def _flavor_step(self, off, s16, kick_on):
        G = self.g
        gg = G.get("grit", 0.0)
        if gg > 0.01 and kick_on:
            st = self.gpat[s16]
            if st is not None:
                iv, ln, v = st
                y = self._grit_note(self.bass_root + 12 + iv, ln * 60.0 / self.bpm)
                self.hits.append([None, y, -int(off), gg * v, "bass", 0.5])
        if self.flavor == 2 and self.Ms > 0.3 and s16 in self.syncop:   # the chord stabs in a 3-3-2 push
            self.hits.append([None, self.stabs[0], -int(off), 0.4 * self.Ms * (1.1 if s16 == 0 else 0.85), "stab", 0.5])
        ge = G.get("ep", 0.0)
        if ge > 0.01 and self.ep_arp and self.ep_arp[0][0] <= s16:
            _, m, v = self.ep_arp.pop(0)
            self.hits.append([None, self._ep_note(m), -int(off), ge * v * 0.5, "stab", 0.5])

    def _flavor_bar(self, bar):
        """Once a bar while a mode is up: new riffs, choir stabs, electric-piano chords."""
        r, G = self.br, self.g
        if G.get("grit", 0.0) > 0.01 and (bar % 2 == 0 or all(x is None for x in self.gpat)):
            self._new_riff()
        gc = 0.0
        if self.choir_deg != self.deg and self.flavor == 2 and max(self.Ms, self.Mm) > 0.05:
            self.choir_deg = self.deg
            self.jobs.append(self._choir_gen(self.deg))
        if gc > 0.05 and self.choir is not None and bar % 2 == 0 and r.random() < 0.7:
            self.hits.append([None, self.choir, 0, 0.55 * gc, "stab", 0.5])
        if G.get("ep", 0.0) > 0.01 and (bar % 2 == 0 or not self.ep_arp):
            root = 48 + self.pc + self._deg(self.deg)
            while root > 55:
                root -= 12
            notes = [root - 12, root + self._third(self.deg), root + 7, root + self._seventh(self.deg), root + 14]
            if r.random() < 0.5:                         # a broken chord, slow, or a soft block chord
                pos = sorted(r.sample(range(0, 16, 2), len(notes)))
            else:
                pos = [0] * len(notes)
                pos[0] = 0
            self.ep_arp = [(p, m, r.uniform(0.6, 1.0)) for p, m in zip(pos, notes)]

    syncop = (0, 3, 6, 10, 13)

    def _new_riff(self):
        """A new storm bass riff, two bars long at most: offbeat sixteenths around the root."""
        r = self.br
        pat = [None] * 16
        if self.flavor == 2:                             # rolling: every offbeat sixteenth
            for i in range(16):
                if i % 4:
                    iv = 0 if r.random() < 0.8 else r.choice((12, 7, 1))
                    pat[i] = (iv, 0.2, 0.75 + 0.25 * (i % 4 == 2))
        else:                                            # hard and broken
            dens = 0.55 if self.flavor == 1 else 0.35
            for i in range(16):
                if i % 4 and r.random() < dens + 0.3 * (i % 4 == 2):
                    iv = r.choice((0, 0, 0, 0, 12, 1, 7, 6, -2))
                    pat[i] = (iv, r.choice((0.15, 0.2, 0.25, 0.4)), r.uniform(0.7, 1.0))
        self.gpat = pat

    def _grit_note(self, m, length):
        """Distorted storm bass at 24 kHz: two detuned saws and a sub, the top closing fast, overdriven."""
        key = (m, round(length, 2), self.flavor)
        y = self.grit_cache.get(key)
        if y is not None:
            return y
        n = int(length * HS)
        t = np.arange(n) / HS
        f = _hz(m)
        top = np.exp(-t / (0.035 if self.flavor != 2 else 0.06))
        y = np.zeros(n)
        for det in (0.993, 1.007):
            idx = ((f * det * t) % 1.0 * TS).astype(np.int64)
            y += TAB_SAW[idx] * top + TAB_SAW[idx + 2 * TS] * (1.0 - top)
        y += 1.2 * np.sin(TWO_PI * f * 0.5 * t)
        env = np.minimum(1.0, t / 0.002) * np.exp(-t / (0.5 * length))
        y = np.tanh(y * env * (3.5 if self.flavor == 1 else 2.2)) * 0.7
        y[-120:] *= np.linspace(1.0, 0.0, 120)
        if len(self.grit_cache) > 40:
            self.grit_cache.clear()
        self.grit_cache[key] = y
        return y

    def _choir_gen(self, deg):
        """A choir chord (cathedral): detuned saws through three vowel formants, made over blocks."""
        r = self.br
        root = 48 + self.pc + self._deg(deg)
        while root > 57:
            root -= 12
        notes = [root, root + self._third(deg), root + 7, root + 12, root + 12 + self._third(deg)]
        n = 1 << 15                                      # ~1.4 s, a power of two for quick filtering
        t = np.arange(n) / HS
        env = np.minimum(1.0, t / 0.04) * np.exp(-t / 0.55)
        out = np.zeros((2, n))
        for m in notes:
            f = _hz(m)
            for c in (0, 1):
                for det in (0.994, 1.0, 1.006):
                    idx = ((r.random() + f * det * (1.0 + 0.003 * np.sin(TWO_PI * 5.0 * t + r.random() * 6.0)) * t)
                           % 1.0 * TS).astype(np.int64) + _bandidx(f * 2.0)
                    out[c] += TAB_SAW[idx]
                yield
        v = np.zeros_like(out)
        for c in (0, 1):
            for fc, g in ((700.0, 1.0), (1150.0, 0.6), (2700.0, 0.25)):
                v[c] += fft_filter(out[c], hp=fc * 0.8, lp=fc * 1.2, sr=HS) * g
                yield
        v *= env
        v[:, -200:] *= np.linspace(1.0, 0.0, 200)
        self.choir = v / (np.abs(v).max() + 1e-9)

    def _ep_note(self, m):
        """An electric piano note (rain): a soft FM tine, stereo, cached."""
        y = self.ep_cache.get(m)
        if y is not None:
            return y
        n = int(2.0 * HS)
        t = np.arange(n) / HS
        f = _hz(m)
        idx = 2.2 * np.exp(-t / 0.35) + 0.4
        y = np.sin(TWO_PI * f * t + idx * np.sin(TWO_PI * f * t)) * np.exp(-t / 1.3)
        if f * 14.0 < 10000.0:
            y += 0.12 * np.sin(TWO_PI * f * 14.0 * t) * np.exp(-t / 0.04)
        y *= np.minimum(1.0, t / 0.002)
        y[-300:] *= np.linspace(1.0, 0.0, 300)
        pan = 0.5 + 0.35 * math.sin(m * 1.7)
        y = np.stack([y * (1.0 - pan) * 1.4, y * pan * 1.4])
        if len(self.ep_cache) > 48:
            self.ep_cache.clear()
        self.ep_cache[m] = y
        return y

    def _on_bar(self, bar):
        r = self.r
        if self.drop_bars > 0:
            self.drop_bars -= 1
            if self.drop_bars == 0 and self.g["kick"] > 0.2:
                self._hit(self.s_crash, 0, 0.35 * self.g["kick"], "fx")
        if self.drop_bars == 1 and self.riser_due:
            self.riser_due = False
            self._hit(self.s_riser, int(self.step_len * 16 - 2.4 * SR) if self.step_len * 16 > 2.4 * SR else 0,
                      0.32 * max(0.4, self.g["kick"]), "fx")
        if self.horn_bars > 0:
            self.horn_bars -= 1
            if self.horn_bars == 0:
                self.ha_t[:] = 0.0
        elif self.g.get("horn", 0.0) > 0.02 and r.random() < 0.22:
            self.horn_bars = r.choice((2, 4, 4, 6, 8))
            self._horn_notes(self.cbase + self._deg(self.deg))
        if bar % self.chord_bars == 0:
            self.chord_due = True
        if self.chord_due and self.prep is not None:
            self._apply_chord()
            if self.Mm > 0.3:
                self.chord_bars = self.br.choice((2, 2, 4))
            else:
                self.chord_bars = r.choice((4, 8, 8)) if self.dream else r.choice((2, 4, 4, 8))
        pb = self.phrase_bars
        self.fill = bar % pb == pb - 1
        if bar % pb == 0:
            self._new_patterns()
            self.phrase_bars = r.choice((8, 8, 16))
            self.halftime = r.random() < 0.6
            self.kit_phrases += 1
            if self.kit_phrases > r.randint(6, 14):
                self.kit_phrases = 0
                self.jobs.append(self._kit_gen())
            # sometimes a breath: one or two bars without the kick, a riser into the return
            if self.g["kick"] > 0.4 and r.random() < 0.18 and self.drop_bars == 0:
                self.drop_bars = r.choice((1, 2, 2))
                self.riser_due = self.drop_bars == 2 or r.random() < 0.5
        if self.Ms > 0.001 or self.Mm > 0.001:
            self._flavor_bar(bar)

    def _horn_notes(self, root):
        """Root an octave down, the fifth, and the minor third or the octave above: a low brass chord."""
        r = self.r
        m = root
        while m > 45:
            m -= 12
        while m < 33:
            m += 12
        top = r.choice((3, 3, 1, 6))          # minor third, minor second or tritone on top: dark, never sweet
        notes = (m, m + 7, m + top)
        self.hf_t[:] = [_hz(n) for n in notes]
        if self.horn_env < 0.05:
            self.hf[:] = self.hf_t
        self.ha_t[:] = (1.0, 0.75, r.uniform(0.35, 0.6))

    AEOL = (0, 2, 3, 5, 7, 8, 10)

    def _melody_sad(self):
        """The ballad line, called every quarter note; it counts in sixteenths, so it moves by 4."""
        if self.mel_left > 0:
            self.mel_left -= 4
            if self.mel_left > 0:
                return
        if not self.mel_phrase:
            self.mel_phrase = self._sad_phrase()
        step, dur = self.mel_phrase.pop(0)
        if step is None:
            self.la_t = 0.0
        else:
            p = 12 * (step // 7) + self.AEOL[step % 7]
            if dur >= 12:                      # long notes lean into the chord underneath
                root = self._deg(self.deg)
                tones = [root + x for x in (0, self._third(self.deg), 7)]
                if self.deg >= 100:
                    tones.append(root + 2)
                best = min((abs(q - p), q) for t_ in tones for q in (t_ % 12 + 12 * (p // 12 + o) for o in (-1, 0, 1)))
                if best[0] <= 2:
                    p = best[1]
            t0 = 45 + (self.pc + 3) % 12              # the tonic between A2 and G#3; the voice sings an octave up
            new = _hz(t0 + self.mel_oct + p)
            if self.flavor == 1 and (self.la_t == 0.0 or abs(new / self.lf_t - 1.0) > 0.1) and self.br.random() < 0.5:
                self.lf = new * 0.944                # a scoop up into the note, like a horn player
            self.lf_t = new
            self.lage = 0.0
            self.la_t = 1.0
        self.mel_left = dur

    def _sad_phrase(self):
        """A new ballad phrase: it rises, holds a high note, sighs down and lands. Question and answer:
        the first half stays open, the second comes home. Made fresh every time from a few habits."""
        r = self.br
        self.mel_half = 1 - getattr(self, "mel_half", 1)
        ans = self.mel_half == 1
        s0 = r.choice((0, 2, 4, -3, 0))
        peak = s0 + r.choice((3, 4, 5, 5, 6, 7))
        ph = [(s0, r.choice((4, 6, 8)))]
        if r.random() < 0.5:                       # climb step by step
            x = s0
            while x < peak - 1:
                x += r.choice((1, 1, 2))
                if x >= peak:
                    break
                ph.append((x, r.choice((2, 4, 4, 6))))
        elif r.random() < 0.5:                     # or one wide leap, a sixth or more
            ph.append((s0 + 2, r.choice((4, 6))))
        ph.append((peak, r.choice((12, 16, 20, 24))))
        if r.random() < 0.6:                       # the sigh: a note above falling onto the one below
            ph.append((peak - 1, r.choice((6, 8))))
            ph.append((peak - 2, r.choice((10, 12))))
            x = peak - 2
        else:
            x = peak
        end = r.choice((0, 0, 2, -3)) if ans else r.choice((1, 4, 4, 3))
        while x - 1 > end:
            x -= r.choice((1, 1, 1, 2))
            if x <= end:
                break
            ph.append((x, r.choice((3, 4, 4, 6, 8))))
        ph.append((end, r.choice((20, 24, 28, 32)) if ans else r.choice((14, 16, 20))))
        ph.append((None, r.choice((8, 12, 16, 24)) if ans else r.choice((4, 4, 8))))
        return ph

    def _melody(self, off):
        """The dream line: a soft voice that wanders the scale, never the same twice."""
        r = self.r
        if self.Mm > 0.3:
            return self._melody_sad()
        gl = self.g["lead"]
        if self.mel_left > 0:
            self.mel_left -= 1
            if self.mel_left == 0:
                self.la_t = 0.0
            return
        if gl < 0.02:
            self.la_t = 0.0
            return
        rest = self.mel_notes >= r.randint(3, 7)
        if rest or r.random() < 0.18:
            self.mel_notes = 0 if rest else self.mel_notes
            self.la_t = 0.0
            self.mel_left = r.choice((2, 4, 4, 6, 8))
            return
        # a low lament: small steps among root, minor second, minor third, fifth, minor sixth
        tones = (0, 1, 3, 7, 8, 12)
        step = r.choice((-1, -1, 1, 1, -2, 2))
        d = self.mel_deg + step
        if d > 5 or d < 0:
            d = self.mel_deg - step
        if self.mel_notes == 0:
            d = r.choice((0, 0, 2, 3))
        self.mel_deg = max(0, min(5, d))
        self.lf_t = _hz(self.cbase + self._deg(self.deg) + tones[self.mel_deg])
        self.la_t = 1.0
        self.mel_notes += 1
        self.mel_left = r.choice((2, 3, 4, 4, 6, 8, 8))

    # ---------------------------------------------------------------- control
    def _control(self):
        k, r = self.k, self.r
        self.time += k

        def c(tau):
            return 1.0 - math.exp(-k / tau)

        if self.wiping:
            self.wipe_t += k
            if self.wipe_t >= WIPE_S:
                self._finish_wipe()
        wt = 0.03 if self.wiping else 1.0
        self.wg += (wt - self.wg) * (c(0.6) if wt < self.wg else c(2.5))
        step = k / (2.0 if self.mg_target < self.mg else 3.0)
        self.mg = max(self.mg - step, self.mg_target) if self.mg_target < self.mg \
            else min(self.mg + step, self.mg_target)
        gone = self.wiping or self.in_phase == "wipe"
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
        att = 0.0 if gone else (self.att_hold if self.att_hold is not None else self.t_att)
        self.A += (att - self.A) * c(4.0)
        hold = self.listening and not gone
        self.lg += ((0.5 if hold else 1.0) - self.lg) * c(0.4)
        self.dg += ((0.35 if hold else 1.0) - self.dg) * c(0.4)

        # energy: the show's tide when it sends one, otherwise our own long waves
        if self.tide_hold is not None:
            tt = float(self.tide_hold)
        elif self.arc is not None and not gone:
            tt = self.arc
        else:
            idle = self.A < 0.1
            self.wave_u += k * (0.7 + 0.6 * self.m_pace) * (0.5 if idle else 1.0) / self.wave_len
            if self.wave_u >= 1.0:
                self.wave_u = 0.0
                self.wave_len = r.uniform(150.0, 330.0)
                self.wave_peak = r.uniform(0.7, 1.0)
            u = self.wave_u
            y = 0.08 + 0.92 * (u / 0.62) ** 1.6 if u < 0.62 else 1.0 if u < 0.78 else \
                1.0 - 0.92 * ((u - 0.78) / 0.12) ** 0.7 if u < 0.9 else 0.08
            tt = y * self.wave_peak * (0.4 + 0.6 * self.A)
        self.E += (min(1.0, tt + 0.08 * self.A) - self.E) * c(2.0)
        E, A = self.E, self.A

        # dream / machine, by chance, crossfading over ~15 s
        # Baby 2026-11-30: the same deep sound the whole visit; it changes only because of the person.
        # While someone talks with the room (or it waits for their answer) the drums fall back and the
        # dream layers come up under the voices; otherwise horns, bass, noise and pulse, led by the tide.
        self.talk *= math.exp(-k / 12.0)
        if hold:
            self.talk = 1.0
        if self.auto_sections:
            self.dream = self.talk > 0.3 and A > 0.2
        self.D += ((1.0 if self.dream else 0.0) - self.D) * c(9.0 / (0.7 + 0.6 * self.m_pace))
        D = self.D

        # storm and melancholy follow the engine's two numbers (already ramped; a little extra smoothing)
        gone_ = self.wiping or self.in_phase == "wipe"
        self.Ms += ((0.0 if gone_ else self.t_storm) - self.Ms) * c(1.0)
        self.Mm += ((0.0 if gone_ else self.t_mel) - self.Mm) * c(1.0)
        Ms, Mm = self.Ms, self.Mm

        # tempo: 108 .. 118, slow and heavy, drifting with the mood, only ever gliding
        fl = self.flavor
        self.t_bpm = 109.0 + 7.0 * self.m_pace + 2.0 * E - 3.0 * D + 6.0 * Ms - 5.0 * Mm
        if Ms > 0.001 or Mm > 0.001:         # storm picks the beat up; melancholy slows right down
            self.t_bpm += (12.0, 16.0, 8.0)[fl - 1] * Ms - (9.0, 5.0, 7.0)[fl - 1] * Mm
        self.bpm += (self.t_bpm - self.bpm) * c(30.0)

        # how much of each layer; the wall opens when someone is here
        here = _smooth(A, 0.03, 0.5)
        mach = 1.0 - D
        G = self.g
        G["kick"] = _smooth(E, 0.3, 0.6) * (1.0 - 0.9 * D) * (0.4 + 0.6 * here) * 0.85
        G["half"] = self.halftime or E < 0.55       # mostly a slow pulse, the full floor only at the top
        G["hat"] = _smooth(E, 0.45, 0.8) * (1.0 - 0.9 * D) * here * 0.45
        G["hat16"] = 0.0
        G["ohat"] = _smooth(E, 0.6, 0.85)
        G["shaker"] = 0.0
        G["clap"] = 0.0
        G["perc"] = _smooth(E, 0.65, 0.9) * mach * here * 0.35
        G["bass"] = _smooth(E, 0.35, 0.6) * (1.0 - 0.6 * D) * (0.2 + 0.8 * here) * 0.3
        G["stab"] = _smooth(E, 0.25, 0.5) * (0.5 + 0.3 * D) * (0.4 + 0.6 * here) * 0.4
        G["lead"] = D * (0.35 + 0.65 * _smooth(E, 0.05, 0.4)) * 0.09
        G["pad"] = 0.09 + 0.08 * D
        G["rumble"] = _smooth(E, 0.15, 0.5) * (1.0 - 0.3 * D) * (0.6 + 0.4 * here) * 1.4
        G["sub"] = (0.07 + 0.1 * D + 0.06 * (1.0 - here)) * (0.6 + 0.4 * E)
        G["dbass"] = (0.12 + 0.5 * _smooth(E, 0.2, 0.7)) * (0.35 + 0.65 * here) * (1.0 - 0.4 * D)
        G["horn"] = (0.25 + 0.75 * _smooth(E, 0.15, 0.6)) * (0.4 + 0.6 * here)
        G["noise"] = (0.025 + 0.1 * E) * (0.6 + 0.4 * here) * (0.8 + 0.5 * self.m_glitch)
        G["wall"] = 0.62 * here          # drum low-pass: 260 Hz alone, about 3 kHz with someone: always deep
        # storm: the beat drives (full floor, hats, pipes), the wall opens further, noise up
        if Ms > 0.001:
            G["kick"] += (max(G["kick"], 0.85) * 1.15 - G["kick"]) * Ms
            G["half"] = G["half"] and Ms < 0.5
            G["hat"] += (0.55 - G["hat"]) * Ms
            G["ohat"] = max(G["ohat"], Ms)
            G["perc"] += (0.3 - G["perc"]) * Ms
            G["bass"] += (0.35 - G["bass"]) * Ms
            G["noise"] *= 1.0 + 1.0 * Ms
            G["wall"] += (0.85 - G["wall"]) * Ms
            G["lead"] *= 1.0 - Ms
        # melancholy: the drums fall far back, the pad opens a little, the line sings
        if Mm > 0.001:
            for key in ("kick", "hat", "perc", "ohat"):
                G[key] *= 1.0 - 0.75 * Mm
            G["half"] = True if Mm > 0.4 else G["half"]
            G["stab"] *= 1.0 - 0.6 * Mm
            G["pad"] += 0.09 * Mm
            G["horn"] *= 1.0 - 0.7 * Mm
            G["dbass"] *= 1.0 - 0.75 * Mm
            G["rumble"] *= 1.0 - 0.5 * Mm
            G["noise"] *= 1.0 - 0.92 * Mm
            G["lead"] += (0.5 - G["lead"]) * Mm
        G["grit"] = G["choir"] = G["ep"] = G["rain"] = 0.0
        if Ms > 0.001 or Mm > 0.001:
            self._flavor_gains(G, Ms, Mm)
        # events from the room
        if self._ev_burst:
            self._ev_burst = False
            if not gone:
                self._burst()
        if self._ev_heard:
            self._ev_heard = False
            self.talk = 1.0
            if not gone and not hold and G["stab"] > 0.01:
                self.hits.append([None, self.stabs[2], 0, 0.6, "stab", 0.5])
        # glitch storm: rises within half a second, settles over ~6 s after the screens calm down
        ts = 0.0 if gone else self.t_storm
        self.storm += (ts - self.storm) * (c(0.4) if ts > self.storm else c(6.0))
        Sg = self.storm
        if Sg > 0.15:
            self.storm_hit -= k * (0.5 + 2.5 * Sg)
            if self.storm_hit <= 0.0:          # a gust: a burst of noise, a stutter, sometimes a hole
                self.storm_hit = r.uniform(0.6, 2.2) * (2.0 if self.flavor == 3 else 4.0)
                if r.random() < 0.35:              # a distant crack, far off and dark
                    self._hit(self.s_crack, r.randrange(self.B),
                              (0.2 + 0.3 * Sg) * r.uniform(0.5, 1.0) * (1.0 if self.flavor == 3 else 0.5), "fx",
                              r.uniform(0.2, 0.8))
                # and the thunder rolls in: swells over a moment, rolls away over seconds
                self.th_t = max(self.th_t, (0.5 + 0.5 * Sg) * r.uniform(0.6, 1.0))
                self.th_tau = r.uniform(1.8, 4.5)
                if self.st_left <= 0.0 and r.random() < (0.3 + 0.5 * Sg) * (0.5 if self.flavor == 3 else 0.25):
                    self.st_left = r.choice((0.125, 0.25, 0.5)) * 60.0 / self.bpm * r.choice((1, 2))
                    self.st_strong = True
                if r.random() < 0.15 * Sg * (1.0 if self.flavor == 3 else 0.3):
                    self.drop_bars = max(self.drop_bars, 1)
        if self.gl_ext:
            self.gl_on_t += k
        else:
            self.gl_on_t = 0.0
        self.gl_now = self.gl_ext and self.gl_on_t < 2.0
        if self.gl_now:
            self.st_left = 0.0
        elif self.st_left <= 0.0 and not hold:
            lam = (self.m_glitch * 0.05 * mach * E + 0.4 * self.shake) * (0.3 + E)
            if r.random() < lam * k:
                self.st_left = r.choice((0.5, 1.0)) * 60.0 / self.bpm * r.choice((0.5, 1.0))
                self.st_strong = r.random() < 0.3

    def _flavor_gains(self, G, Ms, Mm):
        """The three options for melancholy and storm, on top of the shared mode changes above."""
        fl = self.flavor
        if fl == 1:      # noir / hard industrial techno
            for key in ("kick", "hat", "perc", "ohat", "stab", "bass"):
                G[key] *= 1.0 - Mm
            G["dbass"] *= 1.0 - 0.6 * Mm
            G["pad"] += 0.05 * Mm
            G["lead"] += 0.1 * Mm
            G["grit"] = 0.45 * _smooth(Ms, 0.2, 0.7)
            G["clap"] = max(G["clap"], 0.75 * _smooth(Ms, 0.3, 0.7))
            G["bass"] *= 1.0 - 0.8 * Ms
            G["hat"] += (0.6 - G["hat"]) * Ms
            G["ohat"] *= 1.0 - 0.5 * Ms
            G["noise"] *= 1.0 - 0.75 * Ms
            G["dbass"] *= 1.0 - 0.75 * Ms
            G["rumble"] *= 1.0 - 0.6 * Ms
            G["sub"] *= 1.0 - 0.6 * Ms
            G["wall"] += (0.98 - G["wall"]) * Ms
        elif fl == 2:    # cathedral / fast driving techno
            G["kick"] = max(G["kick"], 0.32 * Mm) if Ms < 0.2 else G["kick"]
            for key in ("hat", "perc", "ohat", "stab", "bass"):
                G[key] *= 1.0 - Mm
            G["pad"] += 0.06 * Mm
            G["choir"] = Mm
            G["stab"] += (0.5 - G["stab"]) * _smooth(Ms, 0.3, 0.8)
            G["grit"] = 0.45 * _smooth(Ms, 0.2, 0.7)
            G["clap"] = max(G["clap"], 0.6 * _smooth(Ms, 0.3, 0.7))
            G["bass"] *= 1.0 - 0.8 * Ms
            G["hat"] += (0.65 - G["hat"]) * Ms
            G["noise"] *= 1.0 - 0.7 * Ms
            G["dbass"] *= 1.0 - 0.75 * Ms
            G["rumble"] *= 1.0 - 0.6 * Ms
            G["sub"] *= 1.0 - 0.6 * Ms
            G["wall"] += (0.95 - G["wall"]) * Ms
        else:            # rain / thunder that grows a beat
            for key in ("kick", "hat", "perc", "ohat", "stab"):
                G[key] *= 1.0 - 0.8 * Mm
            G["pad"] *= 1.0 - 0.45 * Mm
            G["lead"] *= 1.0 - 0.45 * Mm
            G["ep"] = Mm
            G["rain"] = Mm
            # the storm breathes in waves: half time, then the full floor, then everything doubled
            wv = 0.5 + 0.5 * math.sin(TWO_PI * self.time / 36.0 + self.seed % 7)
            if Ms > 0.3:
                G["half"] = wv < 0.25
                G["hat16"] = max(G.get("hat16", 0.0), wv)
                G["clap"] = max(G["clap"], 0.6 * _smooth(wv, 0.35, 0.7) * Ms)
                G["perc"] += (0.6 * wv - G["perc"]) * Ms
                G["ohat"] *= wv
            G["grit"] = 0.3 * _smooth(Ms, 0.4, 0.9) * (0.3 + 0.7 * wv)
            G["noise"] *= 1.0 - 0.5 * Ms
            G["dbass"] *= 1.0 - 0.5 * Ms

    def _burst(self):
        """The show's crest: the kick drops away for a bar, a riser, then it slams back."""
        r = self.r
        if self.g["kick"] > 0.25 and self.drop_bars == 0:
            self.drop_bars = 2
            self.riser_due = True
        self.prep = None
        self.jobs.append(self._chord_gen(self._pick_chord()))
        self.chord_due = True

    def _rg(self, name, v, ramp=None):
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
                print("[audio] deep render error: %r" % (e,), file=sys.stderr)
        self.errors += 1
        try:
            self._alloc()
            self.mg = 0.0
            self._mg_prev = 0.0
        except Exception:
            pass
        return self.silence()

    def _render(self):
        self._control()
        B, H, k, r = self.B, self.H, self.k, self.r
        G = self.g
        E, D, A = self.E, self.D, self.A
        warm = self.m_warm
        if self.jobs:
            try:
                next(self.jobs[0])
            except StopIteration:
                self.jobs.pop(0)
            if len(self.jobs) > 4:
                self.jobs = self.jobs[-4:]
        t = self.time

        # ---- the clock: fire every 16th step that falls in this block ----
        self.step_len = SR * 60.0 / self.bpm / 4.0
        self.koffs = []
        p = self.to_step
        while p < B:
            self._on_step(int(p), self.step)
            self.step += 1
            p += self.step_len
        self.to_step = p - B

        # ---- mix the one-shots: drums at 48 kHz, tones and sends at 24 kHz ----
        drums = np.zeros((2, B))
        kick = np.zeros(B)
        send = np.zeros(H)               # into the hall
        rsend = np.zeros(H)              # into the rumble
        bass = np.zeros(H)
        stab = np.zeros((2, H))
        dsend = np.zeros(H)              # into the delay
        keep = []
        for h in self.hits:
            b48, b24, pos, gain, bus, pan = h
            if b48 is not None:
                n = len(b48)
                a0 = max(0, -pos)
                s0 = max(0, pos)
                m = min(B - a0, n - s0)
                if m > 0:
                    seg = b48[s0:s0 + m] * gain
                    if bus == "kick":
                        kick[a0:a0 + m] += seg
                    else:
                        drums[0, a0:a0 + m] += seg * (1.0 - pan) * 1.4
                        drums[1, a0:a0 + m] += seg * pan * 1.4
                if b24 is not None:
                    p2 = pos // 2 if pos >= 0 else -((-pos + 1) // 2)
                    a0 = max(0, -p2)
                    s0 = max(0, p2)
                    m = min(H - a0, len(b24) - s0)
                    if m > 0:
                        seg = b24[s0:s0 + m] * gain
                        if bus == "kick":
                            rsend[a0:a0 + m] += seg
                        else:
                            send[a0:a0 + m] += seg * (0.5 if bus == "hat" else 1.0)
                            if bus == "perc":
                                dsend[a0:a0 + m] += seg * 0.4
                pos += B
                alive = pos < n
            else:                         # tonal one-shots, 24 kHz only
                p2 = pos // 2 if pos >= 0 else -((-pos + 1) // 2)
                a0 = max(0, -p2)
                s0 = max(0, p2)
                n = b24.shape[-1]
                m = min(H - a0, n - s0)
                if m > 0:
                    if bus == "bass":
                        bass[a0:a0 + m] += b24[s0:s0 + m] * gain
                    else:
                        stab[:, a0:a0 + m] += b24[:, s0:s0 + m] * gain
                pos += B
                alive = pos // 2 < n
            if alive:
                h[2] = pos
                keep.append(h)
        self.hits = keep

        # ---- sidechain: everything tonal breathes around the kick ----
        age = self.kage + self.arh
        for o in self.koffs:
            age = np.where(self.arh >= o, self.arh - o, age)
        self.kage = float(age[-1]) + 2.0
        depth = 0.55 * G["kick"] * (1.0 - 0.5 * D) * (1.0 - 0.8 * self.Mm)   # a ballad does not pump
        if self.Ms > 0.001:                          # storm: the kick owns the low end
            depth += (0.9 * G["kick"] - depth) * self.Ms
        kenv = np.exp(-age / (0.16 * SR))
        duck = 1.0 - depth * kenv

        # ---- tape drift for the dreamy parts ----
        self.drift += (r.uniform(-1.0, 1.0) * 0.001 - self.drift) * 0.02
        dep = 0.0012 * (0.3 + D)
        m1 = 1.0 + dep * math.sin(TWO_PI * 0.27 * t) + 0.5 * dep * math.sin(TWO_PI * 0.71 * t + 1.1) + self.drift
        m0 = self.wm
        self.wm = m1
        cumW = (m0 * self.n1h + (m1 - m0) * self.q1h) * (1.0 / SR)

        # ---- pad ----
        ca = 1.0 - math.exp(-k / 3.0)
        cr = 1.0 - math.exp(-k / 2.0)
        g0 = self.vg
        tg = self.vt * (0.8 + 0.2 * np.sin(self.vbp + TWO_PI * self.vbr * t))
        g1 = g0 + (tg - g0) * np.where(tg > g0, ca, cr)
        g1[(g1 < 1e-3) & (self.vt == 0.0)] = 0.0
        self.vg = g1
        act = np.flatnonzero((g0 > 0.0) | (g1 > 0.0))
        if len(act):
            det = self.vdet[act] * (1.8 + 0.8 * D)
            f = self.vf[act]
            fr = np.stack([f * (1.0 - det), f * (1.0 + det)])
            ph = self.vph[:, act]
            self.vph[:, act] = (ph + fr * cumW[-1]) % 1.0
            idx = ((ph * TS)[:, :, None] + (fr * TS)[:, :, None] * cumW).astype(np.int64) & (TS - 1)
            idx += np.where(f < 440.0, 0, np.where(f < 1050.0, TS, 2 * TS))[:, None]
            w = TAB_PAD[idx]
            w *= (g0[act, None] + (g1[act] - g0[act])[:, None] * self.ramph)
            pr = self.vpan[act]
            pl = 1.0 - pr
            pad = np.stack([(0.75 * pl) @ w[0] + (0.25 * pl) @ w[1], (0.25 * pr) @ w[0] + (0.75 * pr) @ w[1]])
        else:
            pad = np.zeros((2, H))
        fc = 260.0 * 2.5 ** warm * (0.6 + 1.0 * E + 0.6 * D) * 2.0 ** (1.2 * self.sy)
        Mm, flv = self.Mm, self.flavor
        if Mm > 0.001 and flv == 1:            # noir: the brass-string pad opens slowly on every chord
            self.padsw += (1.0 - self.padsw) * (1.0 - math.exp(-k / 2.2))
            fc *= 1.0 + Mm * (0.8 + 2.6 * self.padsw)
        pad = self.padlp.glide(pad, min(6000.0, max(120.0, fc)), 0.8 + 1.2 * Mm * (flv == 1), "lp")
        gch = G.get("choir", 0.0)
        if gch > 0.001:                       # cathedral: the pad sings on an open vowel
            v = (self.fm1.glide(pad, 720.0, 4.0, "bp") + 0.6 * self.fm2.glide(pad, 1150.0, 5.0, "bp")
                 + 0.3 * self.fm3.glide(pad, 2650.0, 6.0, "bp"))
            pad = pad * (1.0 - 0.7 * gch) + v * 2.2 * gch
        pad *= self._rg("pad", G["pad"]) * duck

        # ---- the dream line ----
        lead = None
        self.la += (self.la_t - self.la) * (1.0 - math.exp(-k / (0.25 if self.la_t > self.la else 0.9)))
        if self.la > 1e-3 or self.la_t > 0.0:
            f0 = self.lf
            f1 = f0 + (self.lf_t - f0) * (1.0 - math.exp(-k / (0.08 + 0.07 * self.Mm)))
            self.lf = f1
            vib = 1.0 + (0.004 + 0.004 * self.Mm) * math.sin(TWO_PI * (5.1 - 0.4 * self.Mm) * t) * min(1.0, self.la * 1.5)
            if Mm > 0.001 and flv != 3:        # the voice: vibrato blooms late on long notes
                self.lage += k
                bloom = min(1.0, max(0.0, self.lage - 0.35) / 0.8)
                vr, vd = (4.7, 0.010) if flv == 1 else (4.3, 0.007)
                vib = 1.0 + (0.002 + vd * bloom * Mm) * math.sin(TWO_PI * vr * t)
            fr = np.array([0.997, 1.003]) * vib
            fl = (f0 + (f1 - f0) * self.ramph)
            phs = self.lph[:, None] + fr[:, None] * np.cumsum(fl * m1) / HS
            self.lph = phs[:, -1] % 1.0
            b = _bandidx(f1)
            li = ((phs % 1.0) * TS).astype(np.int64) + b
            lead = TAB_SOFT[li] * self._rg("lead", G["lead"] * self.la)
            if Mm > 0.001 and flv == 1:        # noir: a reedy, breathy horn of a voice
                gl_ = self._rg("lead", G["lead"] * self.la)
                lead = lead * (1.0 - 0.4 * Mm) + TAB_SAW[li] * gl_ * 0.35 * Mm
                o3 = (int(t * 997.0) * 4099) % ((1 << 17) - H)
                br = self.brbp.glide(_NOISE[:, o3:o3 + H], min(5000.0, f1 * 2.0), 1.5, "bp")
                lead = lead + br * gl_ * 0.35 * Mm * (0.6 + 0.4 * (self.lage < 0.3))
                lead = self.leadlp.process(lead, lp_coef(1400.0 + 800.0 * min(1.0, self.lage), HS))
                lead = self.leadlp2.process(lead, lp_coef(2600.0, HS))
            elif Mm > 0.001 and flv == 2:      # cathedral: a pure high voice
                lead = self.leadlp.process(lead, lp_coef(1100.0 + 300.0 * warm, HS))
            else:
                lead = self.leadlp.process(lead, lp_coef(700.0 + 1000.0 * warm + 600.0 * self.sy + 900.0 * self.Mm, HS))
        elif self.la <= 1e-3:
            self.la = 0.0

        # ---- stabs and bass ----
        sfc = 300.0 * (1.0 + 1.6 * E) * 2.0 ** (1.5 * self.sy) * (0.8 + 0.5 * warm)
        stab = self.stablp.glide(stab, min(7000.0, max(200.0, sfc)), 1.0 + 3.0 * abs(self.sx), "lp") * duck
        bass = bass * duck

        # ---- the techno bass: two detuned saws beating against each other + a sine, saturated ----
        f0 = self.dbf
        f1 = f0 + (self.dbf_t - f0) * (1.0 - math.exp(-k / 0.25))
        self.dbf = f1
        fl = f0 + (f1 - f0) * self.ramph
        gdb = self._rg("dbass", G["dbass"])
        if G["dbass"] > 1e-4 or np.any(gdb):
            beat = 0.7 + 0.5 * math.sin(TWO_PI * t / 23.0)        # the beating speed wanders (Hz)
            rat = np.array([1.0 - beat / (2.0 * f1), 1.0 + beat / (2.0 * f1), 1.0])
            phs = self.dbph[:, None] + rat[:, None] * np.cumsum(fl) / HS
            self.dbph = phs[:, -1] % 1.0
            idx = ((phs[:2] % 1.0) * TS).astype(np.int64)
            saw = TAB_SAW[idx[0]] + TAB_SAW[idx[1]]
            y = 0.55 * saw + 1.3 * np.sin(TWO_PI * phs[2])
            dfc = 140.0 + 260.0 * E + 120.0 * math.sin(TWO_PI * t / 11.0) ** 2 + 200.0 * max(0.0, self.sy)
            y = self.dblp.glide(y[None], dfc, 1.6, "lp")[0]
            y = np.tanh(y * (2.2 + 7.0 * self.storm))   # harmonics on small speakers; in a storm it tears
            pump = 1.0 - 0.75 * G["kick"] * kenv * (1.0 - 0.8 * self.Mm)        # it breathes around the kick
            if self.Ms > 0.001:
                pump = pump - 0.2 * self.Ms * G["kick"] * kenv
            dbass = y * gdb * pump
        else:
            dbass = 0.0

        # ---- horns: low brass that swells, growls at the top, and falls ----
        ch = 1.0 - math.exp(-k / 2.2)
        cf = 1.0 - math.exp(-k / 3.5)
        h0 = self.ha
        self.ha = h0 + (self.ha_t - h0) * np.where(self.ha_t > h0, ch, cf)
        self.ha[(self.ha < 1e-3) & (self.ha_t == 0.0)] = 0.0
        self.hf += (self.hf_t - self.hf) * (1.0 - math.exp(-k / 0.6))
        self.horn_env = float(self.ha.max())
        horn = None
        if self.horn_env > 1e-3:
            hf = self.hf * m1
            fr = np.stack([hf * 0.996, hf * 1.004])
            phs = self.hph[:, :, None] + fr[:, :, None] * (np.arange(1, H + 1) / HS)
            self.hph = phs[:, :, -1] % 1.0
            idx = ((phs % 1.0) * TS).astype(np.int64)
            w = TAB_SAW[idx]                                         # (2, 3, H)
            gains = h0[:, None] + (self.ha - h0)[:, None] * self.ramph
            w *= gains
            horn = np.stack([w[0].sum(axis=0) * 0.6 + w[1].sum(axis=0) * 0.4,
                             w[1].sum(axis=0) * 0.6 + w[0].sum(axis=0) * 0.4])
            hfc = 160.0 + 1400.0 * self.horn_env ** 2 * (0.5 + 0.5 * E) * (0.8 + 0.4 * warm)
            horn = self.hlp.glide(horn, hfc, 1.3, "lp")
            horn = np.tanh(horn * 1.8) * self._rg("horn", G["horn"] * 0.32) * (0.85 + 0.15 * duck)

        # ---- sub on the chord root ----
        sf0 = self.sf
        sf1 = sf0 + (self.sf_t - sf0) * (1.0 - math.exp(-k / 0.6))
        self.sf = sf1
        sp = self.sph + (sf0 * self.n1h + (sf1 - sf0) * self.q1h) * (1.0 / SR)
        self.sph = float(sp[-1] % 1.0)
        sub = np.sin(TWO_PI * sp) * self._rg("sub", G["sub"]) * duck

        # ---- rumble: the kick's own echo, low and saturated, pumping between kicks ----
        rin = np.stack([rsend, rsend]) * 0.9 + 0.15 * np.stack([bass, bass])
        rw = self.rum.process(rin, 2.4 + 1.5 * self.m_dark, 0.7)
        rm = 0.5 * (rw[0] + rw[1])
        rm = self.rumlp.process(rm[None], lp_coef(140.0, HS))
        rm = self.rumlp2.process(rm, lp_coef(140.0, HS))[0]
        rm = np.tanh(rm * 6.0) * self._rg("rum", G["rumble"] * 0.42) * (1.0 - 0.85 * kenv)

        # ---- noise: a moving band of static, a low roar and crackle ----
        o = r.randrange((1 << 17) - H)
        nz = _NOISE[:, o:o + H]
        nfc = 180.0 * 2.0 ** (2.5 + 2.0 * math.sin(TWO_PI * t / 47.0) + 1.2 * math.sin(TWO_PI * t / 13.3 + 2.0) + 1.5 * E)
        band = self.nbp.glide(nz, min(6000.0, nfc), 2.5, "bp")
        roar = self.nlp.process(nz, lp_coef(240.0 + 300.0 * E, HS)) * 2.2
        Sg = self.storm
        gn = self._rg("noise", G["noise"] * (1.0 + 1.5 * Sg))
        noise = (band * (0.9 + 0.6 * math.sin(TWO_PI * t / 29.0)) * (1.0 - 0.55 * Sg) + roar * (1.0 + (0.0 if self.flavor == 3 else -0.6) * Sg)) * gn
        crk = 3.0 + 40.0 * self.m_glitch * E + 30.0 * self.shake + 150.0 * Sg
        hit = self.rng.random((2, H)) < (crk / HS)
        if hit.any():
            noise = noise + hit * self.rng.uniform(-1.0, 1.0, (2, H)) ** 3 * (0.5 * gn + 0.02 * (1.0 - 0.9 * self.Mm))
        grn = G.get("rain", 0.0)
        if grn > 0.001:                       # rain: soft hiss with drops on the window
            o4 = (o + 70000) % ((1 << 17) - H)
            rz = _NOISE[:, o4:o4 + H]
            rz = rz - self.rainlp.process(rz, lp_coef(1800.0, HS))
            drops = (self.trng.random((2, H)) < 25.0 / HS) * self.trng.uniform(-1.0, 1.0, (2, H)) * 0.6
            noise = noise + (rz * 0.007 + drops * 0.05) * grn
        # thunder: low rolling noise under the storm, swelling on each gust
        self.th += (self.th_t - self.th) * (1.0 - math.exp(-k / 0.25)) if self.th_t > self.th else 0.0
        self.th_t *= math.exp(-k / self.th_tau)
        if self.th_t < self.th:
            self.th = self.th_t
        if self.th > 1e-3 or Sg > 0.01:
            o2 = (o + 40000) % ((1 << 17) - H)
            tz = self.thlp.process(_NOISE[:, o2:o2 + H], lp_coef(110.0, HS))
            tz = self.thlp2.process(tz, lp_coef(90.0, HS))
            self.thmod += (self.trng.random() - self.thmod) * 0.08
            tamp = (0.15 * Sg + self.th) * (0.5 + self.thmod) * 14.0 * (0.6 if self.flavor != 3 else 1.0)
            low_th = np.tanh(tz * tamp * 3.0) * 0.5 * min(1.0, 3.0 * Sg + self.th) * (0.12, 0.12, 0.45)[self.flavor - 1]
            low_th = low_th * duck
        else:
            low_th = None
        noise *= 0.7 + 0.3 * duck

        # ---- space ----
        mix = pad + stab + noise
        if horn is not None:
            mix = mix + horn
        vin = pad * (0.5 + 0.4 * D) + stab * (0.35 + 0.3 * D) + noise * 0.6
        if horn is not None:
            vin = vin + horn * 0.45
        vin[0] += send * 0.35
        vin[1] += send * 0.35
        dly = dsend + (stab[0] + stab[1]) * (0.35 + 0.3 * D)
        if lead is not None:
            mix[0] += lead[0] * 0.8 + lead[1] * 0.2
            mix[1] += lead[1] * 0.8 + lead[0] * 0.2
            vin += lead * 0.7
            dly = dly + (lead[0] + lead[1]) * 0.45
        t60 = 3.0 + 6.0 * D + 2.0 * warm
        if self.Mm > 0.001:
            t60 += (5.0, 6.0, 2.0)[self.flavor - 1] * self.Mm
        mix += self.hall.process(vin, t60, 0.35) * self._rg("wet", 0.38 + 0.3 * D)
        beat_s = 60.0 / self.bpm
        mix += self.delay.process(dly * 0.5, int(self.delay_beats * beat_s * HS), 0.42 + 0.2 * D, 4200.0) * 0.5
        low = bass + sub + rm + dbass
        if low_th is not None:
            low = low + 0.5 * (low_th[0] + low_th[1])
        mix += np.stack([low, low])
        mix = self.mono.process(mix)
        mix = np.tanh(mix * 1.3) / 1.3
        mix -= self.dc.process(mix, lp_coef(8.0, HS))
        mix = self.up.process(mix)

        # ---- drums: through the wall when the room is empty ----
        drums[0] += kick
        drums[1] += kick
        wall = G["wall"]
        dfc = 260.0 * (60.0 ** wall) * 2.0 ** (0.8 * self.sy)
        if dfc < 15000.0:
            drums = self.drumlp.glide(drums, max(120.0, dfc), 0.75, "lp")
        drums = np.tanh(drums * 1.2) / 1.2
        mix += drums * 0.9

        # ---- stutter (buffer repeat) ----
        want = self.gl_now or self.st_left > 0.0
        if self.st_left > 0.0:
            self.st_left -= k
        if want and not self.st_on:
            L = int(r.choice((0.5, 0.25, 0.125)) * 60.0 / self.bpm * SR) if not self.gl_now \
                else int(r.choice((0.021, 0.042, 0.083)) * SR)
            L = max(64, min(L, self.SN - B))
            loop = self.sring[:, (self.swp - L + np.arange(L)) % self.SN]
            if self.gl_now or getattr(self, "st_strong", False):
                kk = r.randint(3, 8)
                loop = np.round(np.repeat(loop[:, ::kk], kk, axis=1)[:, :L] * 24.0) / 24.0
            e = np.minimum(1.0, np.minimum(np.arange(L), L - 1 - np.arange(L)) / 48.0)
            self.st_loop = loop * e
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
            if not want:
                self.st_on = False

        # ---- storm: the whole sound crushed (sample-and-hold + coarse steps), dark, not shrill ----
        if self.storm > 0.2:
            kk = 1 + int(1 + 7.0 * self.storm)
            q = 0.004 + 0.05 * self.storm
            n = B - B % kk
            cr = np.repeat(mix[:, :n:kk], kk, axis=1)
            if n < B:
                cr = np.concatenate([cr, mix[:, n:]], axis=1)
            cr = np.round(cr / q) * q
            w = min(1.0, (self.storm - 0.2) * 1.6) * (0.25, 0.25, 0.35)[self.flavor - 1]
            mix = mix * (1.0 - w) + self.crlp.process(cr, lp_coef(1500.0 + 2500.0 * (1.0 - self.storm))) * w

        # ---- master ----
        mix = self.glue.process(mix)
        v0 = self._vol_s
        self._vol_s = v0 + (self.volume - v0) * 0.3
        mg0 = self._mg_prev
        self._mg_prev = self.mg
        # quiet when the room is empty, fuller when someone is here and the tide is up
        level = 2.0 * 10.0 ** (-0.5 * (1.0 - E) ** 1.3) * (0.7 + 0.3 * _smooth(A, 0.0, 0.5)) * self.lg * OUT_TRIM
        # the usual sound runs dim (40 %) so a storm, rising to full, really hits; the speaker stays at 100
        level *= BASE_LEVEL + (STORM_LEVEL - BASE_LEVEL) * self.storm
        mix *= self._rg("lvl", level * self.wg, self.ramp) * (v0 + (self._vol_s - v0) * self.ramp) \
            * (mg0 + (self.mg - mg0) * self.ramp)
        mix = self.lim.process(mix)
        mix -= self.dc2.process(mix, lp_coef(2.5))
        np.clip(mix, -0.999, 0.999, out=mix)
        if not np.isfinite(mix).all():
            return None
        return (mix.T * 32767.0).astype(np.int16)


# ---------------------------------------------------------------------- demo
def visit_state(t, enter=60.0, leave=None, waves=((0, 0.3),), mood=None, listen=(), bursts=()):
    """A plausible duet state at time t: alone until `enter`, someone in the room until `leave`.
    Attention follows duet.py (rise tau 25 s, fall tau 150 s); the arc is a sequence of waves."""
    if t < enter:
        a = 0.0
    elif leave is None or t < leave:
        a = 1.0 - math.exp(-(t - enter) / 25.0)
    else:
        a0 = 1.0 - math.exp(-(leave - enter) / 25.0)
        a = a0 * math.exp(-(t - leave) / 150.0)
    # waves: list of (start, length, height)
    y = 0.08
    for w in waves:
        if len(w) == 3 and w[0] <= t < w[0] + w[1]:
            x = (t - w[0]) / w[1]
            y = (0.08 + 0.92 * (x / 0.62) ** 1.6 if x < 0.62 else 1.0 if x < 0.78 else
                 1.0 - 0.92 * ((x - 0.78) / 0.12) ** 0.7 if x < 0.9 else 0.08) * w[2]
    arc = y * (0.4 + 0.6 * a)
    lst = 1 if any(s <= t < s + d for s, d in listen) else 0
    b = max([math.exp(-(t - s) / 3.0) for s in bursts if t >= s] or [0.0])
    return {"phase": "idle", "intensity": (0.15 + 0.25 * arc) * (1 - a) + (0.2 + 0.75 * arc) * a,
            "duet": {"tv": "flow", "wake": 0.25 + 0.75 * a, "arc": arc, "attention": a, "flow": 1,
                     "listening": lst, "burst": b, "progress": 0.0},
            "steer": {"x": 0.3 * math.sin(t * 0.05), "y": 0.2 * math.sin(t * 0.031)},
            "mood": mood or {"name": "demo", "dark": 0.6, "pace": 0.5, "warm": 0.45, "glitch": 0.35,
                             "seed": 20261130}}


def render(path, seconds, state_fn, seed=1, volume=0.9, sections=None):
    """Render `seconds` with state_fn(t); sections = [(t, "dream"|"machine", hold_s)] forced at t."""
    synth = DeepSynth(seed=seed, volume=volume)
    n = int(seconds * SR / synth.B)
    out = np.empty((n * synth.B, 2), np.int16)
    sec = sorted(sections or [])
    worst = 0.0
    t0 = time.perf_counter()
    for i in range(n):
        t = i * synth.B / SR
        while sec and sec[0][0] <= t:
            _, kind, hold = sec.pop(0)
            synth.force_section(kind, hold_s=hold)
        synth.set_state(state_fn(t))
        b0 = time.perf_counter()
        out[i * synth.B:(i + 1) * synth.B] = synth.render_block()
        worst = max(worst, time.perf_counter() - b0)
    dt = time.perf_counter() - t0
    if path:
        import wave
        with wave.open(path, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(out.astype("<i2").tobytes())
    return out, dt / n * 1e3, worst * 1e3


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="INFINITE JEST deep techno engine demo render")
    ap.add_argument("--demo", metavar="OUT.wav", required=True)
    ap.add_argument("--seconds", type=float, default=300.0)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args(argv)
    S = a.seconds
    waves = ((0, 50, 0.6), (50, 0.62 * S, 1.0), (0.62 * S + 50, 0.4 * S, 0.85))
    out, ms, worst = render(a.demo, S, lambda t: visit_state(t, enter=40.0, waves=waves), seed=a.seed)
    print("wrote %s: %.0f s, %.2f ms per block (worst %.1f ms)" % (a.demo, len(out) / SR, ms, worst))


if __name__ == "__main__":
    main()
