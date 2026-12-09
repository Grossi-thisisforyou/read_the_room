"""DeepSynth (free jazz): INFINITE JEST's live free jazz engine (Baby, 2026-12-01).

A drop-in for deep.py's DeepSynth (same constructor, `B`, `set_state`,
`set_sensor`, `wipe`, `volume`, `mg`, `mg_target`, `close`, `render_block()`
-> int16 (B, 2) at 48 kHz). Load it as the music module "music_jazz".

Nothing is prepared. A small band plays in the room and improvises the whole
time, reading the show's three themes in its own way:

  EVERYDAY    a dark phrygian piece around a pedal; the bass leads and moves the
              centre when it likes, two low horns (a breathy bass reed and a
              trombone) talk to each other, the drums colour, a pulse comes and goes;
  MELANCHOLY  (state["melancholy"]) a slow rubato ballad: the centre walks a sad
              minor path, the horns hold long singing notes, brushes;
  STORM       (state["storm"]) energy music: screams and runs from both horns,
              clusters, the drums roll and a beat breaks through, the bass hammers
              an ostinato, the whole sound is crushed.

Each theme has a head (a short tune) drawn from the day's mood seed: the chords
may be known, the solo never is. Every phrase takes the head apart in a new way
(quote, fragment, invert, stretch, shatter) or leaves it and plays free.

The mood decides more than anything else, and it does not sit still. The band
follows the four mood numbers it is given every block. If they hold still (an
older engine), the band wanders them itself, drifting and sometimes lurching, more
so the higher `glitch` is (the chaos); when the show's own mood is moving, the
band adds only a trace of its own on top.
  dark   -> lower, darker notes, flat seconds and tritones, darker tone
  pace   -> tempo, density, shorter phrases
  warm   -> inside or outside the key, vibrato, the length of the room
  glitch -> fragments, sudden stops, leaps, stutters, the size of the chaos

The person decides how many play: alone, the room hears the bass and a drone and
now and then a horn; when someone comes in, the band gathers. While the room
listens to a visitor the horns lay out, and when the visitor has spoken one of
them answers.

Cost: every note is one short sample made when it is played (additive, a few
harmonics, at 24 kHz) and mixed per block; the live parts are a drone, a hall
and a limiter. About the same as deep.py.

    python3 -m infinite_jest.audio.music_jazz --demo OUT.wav --seconds 180
"""
import math
import os
import random
import sys
import time

import numpy as np

from .dsp import SR, TWO_PI, Limiter, OnePole, lp_coef
from .ambient import Hall, Up2, _num

NAME = "jazz"
HS = SR // 2
PHASES = ("idle", "approach", "profiling", "hook", "release", "wipe")
BASE_LEVEL = 0.4          # like deep.py: the everyday music at 40 %, a storm up to full
STORM_LEVEL = 1.1
OUT_TRIM = 1.0
WIPE_S = 6.0

DAY_SET = (0, 1, 3, 5, 7, 8, 10)          # phrygian
DARK_SET = (0, 1, 3, 5, 6, 8, 10)         # locrian: the dark days
MEL_SET = (0, 2, 3, 5, 7, 8, 10)          # aeolian
STORM_SET = (0, 1, 3, 4, 6, 7, 9, 10)     # half-whole diminished
MEL_PATH = (0, 8, 5, 3, 0, 10, 8, 7)      # the ballad's walk of centres (i, VI, iv, iii, i, VII, VI, V)


def fft_filter(x, lp=None, hp=None, order=2, sr=SR):
    """Zero-phase band filter of a one-shot along its last axis (made once, never per block)."""
    n = x.shape[-1]
    nfft = 1 << int(np.ceil(np.log2(max(2, n)))) + 1
    X = np.fft.rfft(x, nfft, axis=-1)
    f = np.fft.rfftfreq(nfft, 1.0 / sr)
    f[0] = 1e-3
    if lp:
        X = X / np.sqrt(1.0 + (f / lp) ** (2 * order))
    if hp:
        X = X / np.sqrt(1.0 + (hp / f) ** (2 * order))
    return np.fft.irfft(X, nfft, axis=-1)[..., :n]


_NZ = np.random.default_rng(91).standard_normal(1 << 16)
_BREATH = fft_filter(_NZ[None, :], lp=2600.0, hp=350.0, sr=HS)[0]
_BREATH /= np.sqrt(np.mean(_BREATH ** 2))
_RUMBLE = fft_filter(np.random.default_rng(92).standard_normal((2, 1 << 17)), lp=90.0, hp=18.0, sr=HS)
_RUMBLE /= np.sqrt(np.mean(_RUMBLE ** 2))


def _hz(m):
    return 440.0 * 2.0 ** ((m - 69.0) / 12.0)


def _env(n, att, rel, sr=HS):
    e = np.ones(n)
    a = max(1, min(n, int(att * sr)))
    e[:a] = np.linspace(0.0, 1.0, a) ** 1.5
    r = max(1, min(n - a, int(rel * sr)))
    e[n - r:] *= np.linspace(1.0, 0.0, r) ** 2
    return e


class Tone:
    """A sounding note: additive (up to 10 harmonics, brightness following loudness), breath noise
    for the reed, a scoop into the note, vibrato; growl in a storm. render(pos, m) gives samples
    pos..pos+m, so a long note costs the same per block as a short one."""

    def __init__(self, kind, f, n, att, rel, dur, gain, warm, dark, storm, r):
        self.kind, self.f, self.n = kind, f, n
        self.a = max(1, min(n, int(att * HS)))
        self.rl = max(1, min(n - self.a, int(rel * HS)))
        self.dur = max(0.1, dur)
        self.gain = gain
        self.swell = 0.15 * (r.random() - 0.3)
        self.vib = 0.002 + 0.006 * warm
        self.vr = r.uniform(4.6, 5.8)
        self.vp = r.random() * 6.0
        self.scoop = r.uniform(-0.03, 0.0) * (0.3 + warm) if kind != "arco" else 0.0
        self.growl = 0.01 * storm if (storm > 0.3 and kind != "arco" and r.random() < storm) else 0.0
        self.gr = r.uniform(28.0, 55.0)
        if kind == "reed":
            p = 1.3 + 1.0 * dark
            self.amps = [0.0] + [(1.0 if h % 2 else 0.35) * h ** -p for h in range(1, 11)]
        elif kind == "brass":
            p = 1.1 + 0.9 * dark
            self.amps = [h ** -p if h else 0.0 for h in range(11)]
        else:
            p = 1.6 + 0.8 * dark
            self.amps = [h ** -p if h else 0.0 for h in range(11)]
        self.hmax = int(min(10 if kind != "arco" else 7, 4200.0 / f))
        self.brk = max(0.2, 1.5 + 1.5 * dark - 1.2 * storm) / 4.0
        self.nb = (0.06 + 0.12 * (1.0 - dark) + 0.25 * storm) if (kind == "reed" or storm > 0.5) else 0.0
        self.bo = r.randrange(len(_BREATH))
        self.trem = r.uniform(3.0, 6.0) if kind == "arco" else 0.0
        self.ph = 0.0

    def __len__(self):
        return self.n

    def render(self, pos, m):
        i = pos + np.arange(m, dtype=np.float64)
        tt = i / HS
        e = np.ones(m)
        if pos < self.a:
            e = np.where(i < self.a, (i / self.a) ** 1.5, e)
        if pos + m > self.n - self.rl:
            e = e * np.clip((self.n - i) / self.rl, 0.0, 1.0) ** 2
        e *= 1.0 + self.swell * np.minimum(1.0, tt / self.dur)
        v = self.vib * np.clip((tt - 0.25) / 0.4, 0.0, 1.0)
        fm = 1.0 + v * np.sin(TWO_PI * self.vr * tt + self.vp)
        if self.scoop and pos < 0.4 * HS:
            fm += self.scoop * np.exp(-tt / 0.05)
        if self.growl:
            fm *= 1.0 + self.growl * np.sin(TWO_PI * self.gr * tt)
        ph = self.ph + (TWO_PI * self.f / HS) * np.cumsum(fm)
        self.ph = float(ph[-1]) % TWO_PI
        y = np.sin(ph)
        eb = np.power(np.maximum(e, 0.0), self.brk)
        eh = np.ones(m)
        amps = self.amps
        for h in range(2, self.hmax + 1):
            eh = eh * eb
            y += amps[h] * eh * np.sin(h * ph)
        y *= e
        if self.nb:
            br = _BREATH[(self.bo + pos + np.arange(m)) % len(_BREATH)]
            y += self.nb * br * e * (0.3 + 0.7 * np.exp(-tt / 0.08))
        if self.trem:
            y *= 1.0 + 0.25 * np.sin(TWO_PI * self.trem * tt)
        return y * self.gain


class DeepSynth:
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
        self.n1 = np.arange(1, B + 1, dtype=np.float64)
        self.ramp = self.n1 / B
        self.arh = np.arange(H, dtype=np.float64)
        # ---- show state ----
        self.phase = self.in_phase = "idle"
        self.flow = False
        self.last_state = None
        self.t_att = 0.0
        self.arc = None
        self.listening = False
        self.t_storm = self.t_mel = 0.0
        self.t_mood = dict(dark=0.5, pace=0.5, warm=0.5, glitch=0.5)
        self.mood_seed = None
        self.heads_seed = None
        self.mood_moved = -1e9     # when the show's own mood last moved (the newer engine wanders it itself)
        self._heard_armed = True
        self._ev_heard = False
        # ---- smoothed ----
        self.A = 0.0
        self.E = 0.15
        self.S = 0.0          # storm
        self.M = 0.0          # melancholy
        self.L = 0.0          # listening
        self.mood = dict(self.t_mood)       # the live, wandering mood
        self.mdev = dict(dark=0.0, pace=0.0, warm=0.0, glitch=0.0)
        self.mjump = dict(dark=0.0, pace=0.0, warm=0.0, glitch=0.0)
        self.next_lurch = self.r.uniform(20.0, 90.0)
        self.wave_u = self.r.uniform(0.0, 1.0)
        self.wave_len = self.r.uniform(150.0, 330.0)
        self.time = 0.0
        self.wiping = False
        self.wipe_t = 0.0
        self.wg = 1.0
        # ---- the band ----
        self.home = self.r.randrange(12)
        self.center = 0            # offset of the current centre from home (pc)
        self.mel_i = 0
        self.pulse = 0.0           # how strongly a beat is felt (0 free .. 1 on the grid)
        self.beat0 = 0.0
        self.bpm = 90.0
        self.hits = []             # [buf (n,), pos, gl, gr, send]
        self.hn = [dict(name="reed", lo=46, hi=74, cur=58, next=self.r.uniform(4.0, 12.0), q=[], last=None,
                        rest_bias=1.0, pan=0.32),
                   dict(name="brass", lo=36, hi=62, cur=48, next=self.r.uniform(10.0, 25.0), q=[], last=None,
                        rest_bias=1.6, pan=0.68)]
        self.bass = dict(next=0.5, q=[], cur=36)
        self.drum_next = self.r.uniform(1.0, 4.0)
        self.roll = 0
        self.drone_ph = self.rng.random(3)
        self.drone_f = _hz(self.home + 24)
        self.drone_g = 0.0
        self.rum_p = 0
        self.hall = Hall(H, seed=17, sr=HS)
        self.up = Up2(2)
        self.lp = OnePole(2)
        self.crlp = OnePole(2)
        self.dc = OnePole(2)
        self.lim = Limiter()
        self._vol_s = self.volume
        self._mg_prev = self.mg
        self._g = {}
        self._make_heads()
        self._make_kit()

    # ------------------------------------------------------------------ setup
    def _make_heads(self):
        """The three themes of the day: short tunes in scale steps and beats, drawn from the mood seed."""
        hs = self.mood_seed if self.mood_seed is not None else self.seed
        if hs == self.heads_seed:
            return
        self.heads_seed = hs
        hr = random.Random(hs * 31 + 7)
        self.home = hr.randrange(12)

        def head(n, durs, leap):
            st, out = 0, []
            for _ in range(n):
                out.append((st, hr.choice(durs)))
                st += hr.choice((-1, 1, -1, 1, -2, 2)) if hr.random() > leap else hr.choice((-4, 3, 4, -5, 5))
                st = max(-6, min(9, st))
            return out
        self.heads = {"day": head(hr.randint(5, 8), (0.5, 1.0, 1.0, 1.5, 2.0), 0.25),
                      "mel": head(hr.randint(4, 6), (1.5, 2.0, 3.0, 4.0), 0.15),
                      "storm": head(hr.randint(6, 10), (0.25, 0.25, 0.5, 0.5, 1.0), 0.45)}

    def _make_kit(self):
        """The drums: a few variants of each, made once (all at 24 kHz)."""
        g = self.rng
        t = lambda d: np.arange(int(d * HS)) / HS
        kit = {}
        kit["kick"] = []
        for f0 in (52.0, 46.0, 40.0):
            tt = t(0.9)
            f = f0 + 70.0 * np.exp(-tt / 0.03)
            kit["kick"].append(np.sin(TWO_PI * np.cumsum(f) / HS) * np.exp(-tt / 0.32) * 1.2)
        kit["tom"] = []
        for f0 in (70.0, 92.0, 118.0, 150.0):
            tt = t(0.8)
            f = f0 * (1.0 + 0.25 * np.exp(-tt / 0.05))
            body = np.sin(TWO_PI * np.cumsum(f) / HS) * np.exp(-tt / 0.22)
            sk = fft_filter(g.standard_normal(len(tt))[None], lp=1800.0, hp=150.0, sr=HS)[0] * np.exp(-tt / 0.04)
            kit["tom"].append(0.8 * body + 0.25 * sk)
        kit["brush"] = []
        for _ in range(4):
            tt = t(0.45)
            nz = fft_filter(g.standard_normal(len(tt))[None], lp=5000.0, hp=900.0, sr=HS)[0]
            e = np.minimum(1.0, tt / g.uniform(0.01, 0.06)) * np.exp(-tt / g.uniform(0.08, 0.18))
            kit["brush"].append(0.35 * nz * e)
        kit["snare"] = []
        for _ in range(3):
            tt = t(0.35)
            nz = fft_filter(g.standard_normal(len(tt))[None], lp=4500.0, hp=500.0, sr=HS)[0]
            kit["snare"].append(0.5 * nz * np.exp(-tt / 0.07) + 0.3 * np.sin(TWO_PI * 180.0 * tt) * np.exp(-tt / 0.05))
        kit["ride"] = []
        for _ in range(4):
            tt = t(2.2)
            fs = g.uniform(300.0, 1400.0, 9)
            m = sum(np.sin(TWO_PI * f * tt + g.uniform(0, 6.28)) for f in fs) / 3.0
            nz = fft_filter(g.standard_normal(len(tt))[None], lp=8000.0, hp=2500.0, sr=HS)[0]
            ping = np.exp(-tt / 0.9)
            kit["ride"].append(0.16 * (m * 0.5 + nz) * ping * (0.4 + 0.6 * np.exp(-tt / 0.05)))
        kit["wash"] = []
        for _ in range(2):
            tt = t(4.0)
            nz = fft_filter(g.standard_normal(len(tt))[None], lp=7000.0, hp=1200.0, sr=HS)[0]
            fs = g.uniform(250.0, 900.0, 12)
            m = sum(np.sin(TWO_PI * f * tt + g.uniform(0, 6.28)) for f in fs) / 4.0
            sw = np.minimum(1.0, tt / 1.2) ** 2 * np.exp(-np.maximum(0.0, tt - 1.2) / 0.9)
            kit["wash"].append(0.22 * (nz + 0.4 * m) * sw)
        kit["hat"] = []
        for _ in range(3):
            tt = t(0.12)
            nz = fft_filter(g.standard_normal(len(tt))[None], lp=10000.0, hp=5000.0, sr=HS)[0]
            kit["hat"].append(0.22 * nz * np.exp(-tt / 0.025))
        for v in kit.values():               # every sample ends at zero (no clicks)
            for y in v:
                f = min(len(y), int(0.03 * HS))
                y[-f:] *= np.linspace(1.0, 0.0, f)
                y[:8] *= np.linspace(0.0, 1.0, 8)
        self.kit = kit

    # ------------------------------------------------------------------ input
    def close(self):
        self.helper = None

    def silence(self):
        return np.zeros((self.B, 2), np.int16)

    def set_state(self, state):
        try:
            self._set_state(state)
        except Exception:
            self.errors += 1

    def _set_state(self, state):
        if not isinstance(state, dict):
            return
        self.last_state = state
        m = state.get("mood")
        if isinstance(m, dict):
            for key in ("dark", "pace", "warm", "glitch"):
                if key in m:
                    v = _num(m.get(key), 0.5)
                    if abs(v - self.t_mood[key]) > 1e-4:
                        self.mood_moved = self.time
                    self.t_mood[key] = v
            if "seed" in m:
                try:
                    self.mood_seed = int(m.get("seed")) & 0x7FFFFFFF
                except Exception:
                    pass
                self._make_heads()
        ph = state.get("phase")
        d = state.get("duet")
        self.flow = isinstance(d, dict) and bool(d.get("flow"))
        if isinstance(ph, str) and ph in PHASES:
            if ph == "wipe" and self.in_phase != "wipe":
                self.wipe()
            self.in_phase = ph
            if ph != "wipe" and not self.wiping:
                self.phase = ph
        st = state.get("storm")
        if st is None and isinstance(d, dict):
            st = d.get("storm")
        self.t_storm = _num(st, 0.0)
        ml = state.get("melancholy")
        if ml is None and isinstance(d, dict):
            ml = d.get("melancholy")
        self.t_mel = _num(ml, 0.0)
        h = _num(state.get("heard"), 0.0)
        if h > 0.5 and self._heard_armed:
            self._heard_armed = False
            self._ev_heard = True
        elif h < 0.25:
            self._heard_armed = True
        if isinstance(d, dict):
            arc = _num(d.get("arc"), -1.0, -1.0, 1.0)
            self.arc = arc if arc >= 0.0 else None
            self.t_att = _num(d.get("attention"), self.t_att) if "attention" in d else _num(d.get("wake"), 0.0)
            self.listening = _num(d.get("listening"), 0.0) > 0.5
        else:
            self.arc = None
            self.listening = False
            self.t_att = {"idle": 0.0, "approach": 0.4, "profiling": 0.7, "hook": 1.0,
                          "release": 0.5}.get(self.phase, 0.0)

    def set_sensor(self, data):
        pass

    def wipe(self):
        if self.flow or self.wiping:
            return
        self.wiping = True
        self.wipe_t = 0.0

    def force_section(self, kind, fade_s=3.0, hold_s=None):
        pass

    # ------------------------------------------------------------------ control
    def _control(self):
        k, r = self.k, self.r
        self.time += k
        self.mg = (max(self.mg - k / 2.0, self.mg_target) if self.mg_target < self.mg
                   else min(self.mg + k / 3.0, self.mg_target))
        c = lambda tau: 1.0 - math.exp(-k / tau)
        self.A += (self.t_att - self.A) * c(6.0)
        if self.arc is not None:
            te = self.arc
        else:
            self.wave_u = (self.wave_u + k / self.wave_len) % 1.0
            te = 0.15 + 0.6 * self.A * (0.5 - 0.5 * math.cos(TWO_PI * self.wave_u))
        self.E += (te - self.E) * c(5.0)
        self.S += (self.t_storm - self.S) * c(0.8 if self.t_storm > self.S else 5.0)
        self.M += (self.t_mel - self.M) * c(4.0)
        self.L += ((1.0 if self.listening else 0.0) - self.L) * c(0.6)
        # the mood wanders: a slow drift (Ornstein-Uhlenbeck) and now and then a lurch that fades back
        chaos = 0.35 + 1.1 * self.t_mood["glitch"]
        if self.time - self.mood_moved < 90.0:
            chaos *= 0.15          # the show already wanders the mood: only a little of our own on top
        self.next_lurch -= k
        lurch = self.next_lurch <= 0.0
        if lurch:
            self.next_lurch = r.uniform(15.0, 110.0) / (0.5 + chaos)
        for key in self.mood:
            dv = self.mdev[key]
            dv += -dv * k / 25.0 + 0.09 * chaos * math.sqrt(k) * r.gauss(0.0, 1.0)
            self.mdev[key] = max(-0.4, min(0.4, dv))
            if lurch and r.random() < 0.6:
                self.mjump[key] = r.uniform(-0.45, 0.45) * chaos
            self.mjump[key] *= math.exp(-k / 18.0)
            self.mood[key] = min(1.0, max(0.0, self.t_mood[key] + self.mdev[key] + self.mjump[key]))
        # wipe: sink, hold, come back
        if self.wiping:
            self.wipe_t += k
            self.wg = max(0.0, 1.0 - self.wipe_t / 2.5)
            if self.wipe_t > WIPE_S:
                self.wiping = False
        elif self.wg < 1.0:
            self.wg = min(1.0, self.wg + k / 3.0)
        # tempo and the felt beat
        md = self.mood
        bpm = 58.0 + 92.0 * md["pace"] + 18.0 * self.E
        bpm = bpm * (1.0 - 0.45 * self.M)
        bpm = bpm + (132.0 + 24.0 * md["pace"] - bpm) * self.S
        self.bpm += (bpm - self.bpm) * c(4.0)
        pt = (0.15 + 0.45 * self.E * self.A) * (1.0 - md["glitch"] * 0.6) * (1.0 - 0.7 * self.M)
        pt = pt + (1.0 - pt) * min(1.0, self.S * 1.4)
        self.pulse += (pt - self.pulse) * c(3.0)

    # ------------------------------------------------------------------ music
    def _theme(self):
        w = (max(0.0, 1.0 - self.S - self.M), self.M * (1.0 - self.S), self.S)
        x = self.r.random() * (sum(w) or 1.0)
        return "day" if x < w[0] else "mel" if x < w[0] + w[1] else "storm"

    def _set(self, theme):
        if theme == "storm":
            return STORM_SET
        if theme == "mel":
            return MEL_SET
        return DARK_SET if self.mood["dark"] > 0.72 and self.r.random() < 0.6 else DAY_SET

    def _beat(self):
        return 60.0 / max(30.0, self.bpm)

    def _snap(self, t, sub=0.5):
        """Pull a time towards the grid as much as the beat is felt (rubato when it is not)."""
        p = self.pulse
        if p < 0.05:
            return t
        g = self._beat() * sub
        q = self.beat0 + round((t - self.beat0) / g) * g
        return t + (q - t) * p

    def _density(self):
        md = self.mood
        d = (0.12 + 0.88 * self.A) * (0.35 + 0.65 * self.E) * (0.5 + 0.8 * md["pace"])
        d *= 1.0 - 0.5 * self.M
        return min(1.6, d + self.S * 1.2) * (1.0 - 0.9 * self.L)

    def _phrase(self, p):
        """One phrase for a horn: a reading of a theme's head, or free. [(midi, dur_s, vel, ioi_s)]."""
        r, md = self.r, self.mood
        theme = self._theme()
        sc = self._set(theme)
        head = self.heads[theme]
        beat = self._beat()
        g, w, dk, pc = md["glitch"], md["warm"], md["dark"], md["pace"]
        # how to read it: weights shaped by the mood and the theme
        ways = {"quote": 0.4 + 1.2 * w, "fragment": 0.6 + 0.8 * pc, "invert": 0.5 + 0.6 * dk,
                "stretch": 0.2 + 2.5 * self.M + 0.6 * (1 - pc), "shatter": 0.15 + 2.0 * g + 1.5 * self.S,
                "free": 0.6 + 1.2 * g + 2.5 * self.S}
        if p["last"] and r.random() < 0.35 + 0.3 * w:
            ways["answer"] = 1.5          # take the other horn's last phrase and turn it
        tot = sum(ways.values())
        x = r.random() * tot
        for way, wt in ways.items():
            x -= wt
            if x <= 0:
                break
        if way == "answer":
            src = [(st, du) for st, du in p["last"]]
            tr = r.choice((-2, -1, 1, 2, 3, -3, 4))
            seq = [(st + tr, du) for st, du in (src[::-1] if r.random() < 0.4 else src)]
        elif way == "quote":
            seq = [(st, du * r.choice((1.0, 1.0, 0.75, 1.5))) for st, du in head]
        elif way == "fragment":
            i = r.randrange(max(1, len(head) - 2))
            frag = head[i:i + r.randint(2, 4)]
            seq = []
            for rep in range(r.randint(2, 4)):
                tr = rep * r.choice((1, -1, 2, -2))
                seq += [(st + tr, du * (0.5 if pc > 0.5 else 1.0)) for st, du in frag]
        elif way == "invert":
            s0 = head[0][0]
            seq = [(2 * s0 - st, du) for st, du in head]
        elif way == "stretch":
            seq = [(st, du * r.uniform(1.5, 3.0)) for st, du in head[:r.randint(3, len(head))]]
        elif way == "shatter":
            seq = list(head)
            r.shuffle(seq)
            seq = [(st + 7 * r.choice((-1, 0, 0, 1)), du * r.choice((0.25, 0.5, 0.5, 1.0))) for st, du in seq]
        else:
            n = int(3 + 10 * min(1.0, self._density()) * r.random() + 8 * self.S)
            st, seq = 0, []
            per = r.choice((1, 2, 2, 3, 4) if self.S < 0.5 else (3, 4, 6, 6, 8))
            for _ in range(n):
                seq.append((st, 1.0 / per * r.choice((1, 1, 1, 2, 3))))
                st += r.choice((-1, 1, -1, 1, -2, 2, 3, -3)) if r.random() > 0.15 + 0.4 * g else r.choice((-6, 5, 7, -8, 9))
        # into pitches around this horn's register, which the mood and the storm move
        reg = (p["lo"] + p["hi"]) / 2.0 - 7.0 * (dk - 0.5) + 5.0 * self.E + 9.0 * self.S - 3.0 * self.M
        root = self.home + self.center
        base = int(round((reg - root) / 12.0)) * 12 + root
        out = []
        p_out = 0.08 + 0.35 * (1.0 - w) + 0.35 * self.S + 0.12 * g
        n = len(sc)
        hi = p["hi"] + (8 if self.S > 0.5 else 0)
        for st, du in seq:
            m = base + sc[st % n] + 12 * (st // n)
            if r.random() < p_out:
                m += r.choice((-1, 1, 6 if dk > 0.6 else 1))
            if r.random() < g * 0.18:
                m += r.choice((-12, 12))
            while m > hi:
                m -= 12
            while m < p["lo"]:
                m += 12
            dur = max(0.06, du * beat)
            ioi = dur
            if r.random() < 0.08 + 0.3 * g:          # broken off, a gap
                dur *= r.uniform(0.2, 0.6)
                ioi *= r.uniform(1.0, 2.0)
            vel = r.uniform(0.55, 0.9) * (0.75 + 0.35 * self.E + 0.3 * self.S)
            out.append((m, dur * (1.04 if w > 0.4 else 0.92), vel, ioi))
        if out:                                    # the last note of a phrase is held
            m, dur, vel, ioi = out[-1]
            hold = beat * r.uniform(1.0, 3.0) * (1.0 + 1.5 * self.M) * (1.0 - 0.6 * self.S)
            out[-1] = (m, max(dur, hold), vel, max(ioi, hold))
        p["mine"] = seq
        return out

    def _tone(self, kind, m, dur, vel):
        """One note of a horn or the bowed bass, rendered a block at a time as it sounds."""
        r, md = self.r, self.mood
        rel = 0.12 if kind != "arco" else 0.6
        dur = min(dur, 9.0)
        n = int((dur + rel) * HS)
        if n < 64:
            return None
        att = {"reed": 0.05, "brass": 0.07, "arco": 0.35}[kind] * r.uniform(0.6, 1.5) * (1.0 + self.M)
        return Tone(kind, _hz(m), n, att, rel, dur, vel * 0.25, md["warm"], md["dark"], self.S, r)

    def _pizz(self, m, dur, vel):
        f = _hz(m)
        n = int((dur + 0.15) * HS)
        tt = np.arange(n) / HS
        y = np.zeros(n)
        for h in range(1, 6):
            y += h ** -1.2 * np.exp(-tt * (2.0 + 2.5 * h)) * np.sin(TWO_PI * f * h * tt + 0.3 * h)
        y += 0.5 * np.exp(-tt / 0.012) * np.sin(TWO_PI * 2.0 * f * tt)
        y *= _env(n, 0.004, 0.12)
        return y * vel * 0.45

    def _hit(self, buf, off, gain, pan, send=0.3):
        if buf is None:
            return
        pan = min(1.0, max(0.0, pan))
        self.hits.append([buf, -int(off), gain * math.cos(pan * 1.5708), gain * math.sin(pan * 1.5708), send])

    # ---- the players: each is asked for its next sound when its time comes
    def _horn(self, p, now, off):
        r = self.r
        if not p["q"]:
            dens = self._density()
            other = self.hn[1] if p is self.hn[0] else self.hn[0]
            answer = self._ev_heard and p is self.hn[0] and self.L < 0.3
            if answer:
                self._ev_heard = False
            if self.L > 0.5 or (not answer and r.random() > min(0.95, dens * 0.9 / p["rest_bias"])):
                return now + r.uniform(1.0, 6.0) * (1.6 - min(1.0, dens)) * p["rest_bias"]
            p["last"] = other.get("mine")
            p["q"] = self._phrase(p)
            if answer:
                p["q"] = p["q"][:r.randint(2, 5)]
            if not p["q"]:
                return now + 1.0
        m, dur, vel, ioi = p["q"].pop(0)
        y = self._tone(p["name"], m, dur, vel)
        self._hit(y, off, 1.0, p["pan"] + r.uniform(-0.06, 0.06), send=0.35 + 0.35 * self.mood["warm"])
        if r.random() < self.S * 0.35:             # a cluster: the other horn jams a note against it
            y2 = self._tone("brass", m - r.choice((1, 6, 11, 13)), dur * 0.7, vel * 0.7)
            self._hit(y2, off, 0.8, 1.0 - p["pan"], send=0.4)
        nxt = now + ioi
        if not p["q"]:
            nxt += self._beat() * r.uniform(0.5, 4.0) * (1.0 - 0.7 * min(1.0, self.S + self._density() * 0.3))
        return self._snap(nxt, 0.5 if self.S < 0.5 else 0.25) + r.gauss(0.0, 0.012 * (1.0 - self.pulse))

    def _bass_go(self, now, off):
        r, md = self.r, self.mood
        b = self.bass
        beat = self._beat()
        if not b["q"]:
            theme = self._theme()
            # the bass leads: it moves the centre
            if theme == "mel":
                if r.random() < 0.7:
                    self.mel_i = (self.mel_i + 1) % len(MEL_PATH)
                self.center = MEL_PATH[self.mel_i]
            elif theme == "storm":
                if r.random() < 0.5:
                    self.center = (self.center + r.choice((1, 6, -1, 3))) % 12
            elif r.random() < 0.2 + 0.3 * md["pace"]:
                self.center = r.choice((0, 0, 0, 1, 5, 8, 10, 6 if md["dark"] > 0.6 else 0))
            root = self.home + self.center
            base = 28 + (root - 28) % 12
            sc = self._set(theme)
            if theme == "storm" and self.S > 0.4:
                for i in range(16):
                    b["q"].append(("pizz", base + (1 if r.random() < 0.15 else 0) + (12 if r.random() < 0.1 else 0),
                                   beat * 0.45, 0.8 + 0.2 * r.random(), beat * 0.5))
            elif theme == "mel" or r.random() < 0.35 * (1.0 - self.A) + 0.25 * (1.0 - md["pace"]):
                d = beat * r.choice((4, 6, 8)) * (1.0 + self.M)
                b["q"].append(("arco", base, d, 0.6 + 0.3 * self.E, d * r.uniform(0.95, 1.3)))
                if r.random() < 0.3:
                    b["q"].append(("arco", base + r.choice((7, 5, 1, 12)), d * 0.7, 0.5, d * 0.8))
            else:
                n = r.randint(4, 12)
                st = 0
                walk = 0.3 + 0.7 * self.A * self.E
                for i in range(n):
                    m = base + sc[st % len(sc)] + 12 * (st // len(sc))
                    if r.random() < 0.15 + 0.2 * (1 - md["warm"]):
                        m += r.choice((-1, 1))
                    if r.random() < walk:
                        du = beat * r.choice((1, 1, 1, 0.5, 2))
                    else:
                        du = beat * r.choice((2, 3, 4))
                    b["q"].append(("pizz", m, du * 0.9, r.uniform(0.6, 0.95), du))
                    st += r.choice((1, -1, 2, -2, 1, 3, -4)) if r.random() > 0.2 else -st
            b["q"].append(("rest", 0, 0, 0, beat * r.uniform(0.5, 3.0) * (1.0 - 0.8 * self.S)))
        kind, m, dur, vel, ioi = b["q"].pop(0)
        if kind == "pizz":
            self._hit(self._pizz(m, dur, vel), off, 1.0, 0.5, send=0.12)
        elif kind == "arco":
            self._hit(self._tone("arco", m, dur, vel), off, 0.75, 0.48, send=0.3)
        b["cur"] = m or b["cur"]
        self.drone_f = _hz(28 + (self.home + self.center - 28) % 12)
        return self._snap(now + ioi, 0.5) if kind == "pizz" else now + ioi

    def _drums(self, now, off):
        r, md, kit = self.r, self.mood, self.kit
        beat = self._beat()
        dens = self._density()
        quiet = 0.35 + 0.65 * self.A
        if self.S > 0.45:                          # the beat breaks through the storm
            sub = 0.25
            i = int(round((now - self.beat0) / (beat * sub)))
            pos = i % 4
            if pos == 0:
                self._hit(r.choice(kit["kick"][:2]), off, 1.3 * self.S, 0.5, send=0.05)
            if pos == 2 and r.random() < 0.9:
                self._hit(r.choice(kit["hat"]), off, 0.9, r.uniform(0.6, 0.8), 0.1)
            if r.random() < 0.25 * self.S:
                self._hit(r.choice(kit["tom"]), off, 0.8, r.uniform(0.2, 0.8), 0.3)
            if r.random() < 0.06:
                self._hit(r.choice(kit["wash"]), off, 0.9, r.uniform(0.3, 0.7), 0.4)
            if r.random() < 0.18 * md["glitch"] + 0.1:
                self._hit(r.choice(kit["snare"]), off, 0.7, 0.45, 0.25)
            return self.beat0 + (i + 1) * beat * sub
        if self.roll > 0:                          # a tom roll, rising or falling
            self.roll -= 1
            self._hit(kit["tom"][self.roll % 4], off, (0.4 + 0.3 * self.E) * quiet, 0.3 + 0.1 * (self.roll % 5), 0.3)
            return now + r.uniform(0.05, 0.11) * (1.3 - md["pace"] * 0.5)
        if r.random() > 0.15 + 0.85 * dens and r.random() > 0.2:
            return now + r.uniform(0.3, 2.5) * beat
        x = r.random()
        mel = self.M > 0.4
        if x < (0.45 if mel else 0.3):
            self._hit(r.choice(kit["brush"]), off, 0.8 * quiet, r.uniform(0.35, 0.65), 0.3)
        elif x < 0.6:
            self._hit(r.choice(kit["ride"]), off, 0.75 * quiet, 0.7, 0.35)
        elif x < 0.72:
            self._hit(r.choice(kit["kick"]), off, 0.8 * quiet * (0.6 + 0.4 * self.E), 0.5, 0.1)
        elif x < 0.8:
            self._hit(r.choice(kit["snare"]), off, 0.35 * quiet, 0.45, 0.3)
        elif x < 0.86 and not mel:
            self.roll = r.randint(4, 10 + int(10 * md["glitch"]))
        elif x < 0.9:
            self._hit(r.choice(kit["wash"]), off, 0.8 * quiet, r.uniform(0.3, 0.7), 0.5)
        else:
            self._hit(r.choice(kit["tom"]), off, 0.5 * quiet, r.uniform(0.2, 0.8), 0.3)
        step = beat * r.choice((0.5, 0.5, 1.0, 1.0, 0.333, 0.667, 1.5)) / (0.6 + 0.6 * min(1.0, dens))
        if mel:
            step *= 1.6
        return self._snap(now + step, 0.333 if self.pulse < 0.8 else 0.5)

    # ------------------------------------------------------------------ audio
    def render_block(self):
        try:
            out = self._render()
            if out is not None:
                return out
        except Exception as e:
            if self.errors < 5:
                print("[audio] jazz render error: %r" % (e,), file=sys.stderr)
        self.errors += 1
        self.hits = []
        self.mg = 0.0
        self._mg_prev = 0.0
        return self.silence()

    def _rg(self, name, v):
        a = self._g.get(name, v)
        self._g[name] = v
        return a + (v - a) * self.ramp[1::2] if a != v else v

    def _render(self):
        t0 = self.time
        self._control()
        H = self.H
        bd = H / float(HS)
        t1 = t0 + bd
        if self.pulse < 0.05:
            self.beat0 = t0
        # ---- the players
        for p in self.hn:
            g = 0
            while p["next"] < t1 and g < 12:
                p["next"] = max(p["next"], t0)
                p["next"] = max(self._horn(p, p["next"], (p["next"] - t0) * HS), p["next"] + 0.04)
                g += 1
        g = 0
        while self.bass["next"] < t1 and g < 12:
            self.bass["next"] = max(self.bass["next"], t0)
            self.bass["next"] = max(self._bass_go(self.bass["next"], (self.bass["next"] - t0) * HS),
                                    self.bass["next"] + 0.05)
            g += 1
        g = 0
        while self.drum_next < t1 and g < 12:
            self.drum_next = max(self.drum_next, t0)
            self.drum_next = max(self._drums(self.drum_next, (self.drum_next - t0) * HS), self.drum_next + 0.03)
            g += 1
        # ---- mix the sounding notes
        dry = np.zeros((2, H))
        send = np.zeros((2, H))
        keep = []
        for h in self.hits:
            buf, pos, gl, gr, sn = h
            o = 0
            if pos < 0:
                o = min(H, -pos)
                pos = 0
            m = min(H - o, len(buf) - pos)
            if m > 0:
                seg = buf.render(pos, m) if isinstance(buf, Tone) else buf[pos:pos + m]
                dry[0, o:o + m] += gl * seg
                dry[1, o:o + m] += gr * seg
                if sn > 0.0:
                    send[0, o:o + m] += (gl * sn) * seg
                    send[1, o:o + m] += (gr * sn) * seg
            pos += m
            if pos < len(buf):
                h[1] = pos
                keep.append(h)
        self.hits = keep[-80:]
        # ---- the drone underneath (the show's deep floor) and a low rumble, louder in a storm
        md = self.mood
        dg = (0.10 + 0.08 * md["dark"] + 0.06 * (1.0 - self.A)) * (1.0 - 0.4 * self.L)
        f = self.drone_f
        ph = self.drone_ph[:, None] + (self.arh + 1.0)[None, :] * (np.array([f, f * 1.003, f * 2.0]) / HS)[:, None]
        self.drone_ph = ph[:, -1] % 1.0
        dr = np.sin(TWO_PI * ph[0]) + np.sin(TWO_PI * ph[1]) + 0.25 * np.sin(TWO_PI * ph[2])
        dr = dr * self._rg("drone", dg)
        dry += dr[None, :] * 0.5
        rp = self.rum_p
        idx = (rp + np.arange(H)) % _RUMBLE.shape[1]
        self.rum_p = (rp + H) % _RUMBLE.shape[1]
        dry += _RUMBLE[:, idx] * self._rg("rum", 0.03 + 0.05 * md["dark"] + 0.25 * self.S)
        # ---- the room
        t60 = 2.0 + 4.0 * md["warm"] + 3.0 * self.M - 1.0 * self.S
        wet = self.hall.process(send, t60=t60, damp=0.35 + 0.4 * md["dark"])
        mix = dry + 0.7 * wet
        mix = self.lp.process(mix, lp_coef(2600.0 + 5000.0 * (1.0 - md["dark"]) + 4000.0 * self.S, HS))
        mix = self.up.process(mix)
        # ---- storm: crushed (sample-and-hold + coarse steps)
        if self.S > 0.2:
            kk = 1 + int(1 + 6.0 * self.S)
            B = self.B
            n = B - B % kk
            cr = np.repeat(mix[:, :n:kk], kk, axis=1)
            if n < B:
                cr = np.concatenate([cr, mix[:, n:]], axis=1)
            q = 0.004 + 0.04 * self.S
            cr = np.round(cr / q) * q
            w = min(1.0, (self.S - 0.2) * 1.6) * 0.45
            mix = mix * (1.0 - w) + self.crlp.process(cr, lp_coef(1500.0 + 2500.0 * (1.0 - self.S))) * w
        # ---- master
        v0 = self._vol_s
        self._vol_s = v0 + (self.volume - v0) * 0.3
        mg0 = self._mg_prev
        self._mg_prev = self.mg
        level = 2.2 * (0.6 + 0.4 * self.E) * (0.75 + 0.25 * self.A) * OUT_TRIM
        level *= (BASE_LEVEL + (STORM_LEVEL - BASE_LEVEL) * self.S) * (1.0 - 0.45 * self.S)
        lv = self._g.get("lvl", level * self.wg)
        self._g["lvl"] = level * self.wg
        mix *= (lv + (level * self.wg - lv) * self.ramp) * (v0 + (self._vol_s - v0) * self.ramp) \
            * (mg0 + (self.mg - mg0) * self.ramp)
        mix = self.lim.process(mix)
        mix -= self.dc.process(mix, lp_coef(2.5))
        np.clip(mix, -0.999, 0.999, out=mix)
        if not np.isfinite(mix).all():
            return None
        return (mix.T * 32767.0).astype(np.int16)


JazzSynth = DeepSynth


# ---------------------------------------------------------------------- demo
def render(path, seconds, state_fn, seed=1, volume=0.9):
    synth = DeepSynth(seed=seed, volume=volume)
    n = int(seconds * SR / synth.B)
    out = np.empty((n * synth.B, 2), np.int16)
    worst = 0.0
    t0 = time.perf_counter()
    for i in range(n):
        synth.set_state(state_fn(i * synth.B / SR))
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


def demo_state(t, S, mood):
    """Alone, someone comes in, everyday, a melancholy, a storm, everyday again."""
    a = 0.0 if t < 20 else 1.0 - math.exp(-(t - 20) / 15.0)
    mel = 1.0 if 0.40 * S <= t < 0.62 * S else 0.0
    storm = 1.0 if 0.68 * S <= t < 0.84 * S else 0.0
    arc = 0.3 + 0.5 * a * (0.5 - 0.5 * math.cos(t / S * 6.28))
    lst = 1 if 0.25 * S <= t < 0.29 * S else 0
    return {"phase": "idle", "storm": storm, "melancholy": mel, "heard": 1 if 0.29 * S <= t < 0.30 * S else 0,
            "duet": {"flow": 1, "attention": a, "arc": arc, "listening": lst}, "mood": mood}


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="INFINITE JEST free jazz engine demo render")
    ap.add_argument("--demo", metavar="OUT.wav", required=True)
    ap.add_argument("--seconds", type=float, default=180.0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--mood", default="grief")
    a = ap.parse_args(argv)
    try:
        from ..pi.showengine.mood import MOODS
        m = dict(MOODS[a.mood])
    except Exception:
        m = dict(dark=0.7, pace=0.4, warm=0.4, glitch=0.4)
    mood = {"name": a.mood, "dark": m["dark"], "pace": m["pace"], "warm": m["warm"], "glitch": m["glitch"],
            "seed": 20261201}
    out, ms, worst = render(a.demo, a.seconds, lambda t: demo_state(t, a.seconds, mood), seed=a.seed)
    print("wrote %s: %.0f s, %.2f ms per block (worst %.1f ms)" % (a.demo, len(out) / SR, ms, worst))


if __name__ == "__main__":
    main()
