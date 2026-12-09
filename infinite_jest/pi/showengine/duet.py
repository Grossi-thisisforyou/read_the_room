"""Two screens, one organism (Baby, 2026-11-23 to 25). Channel 1 = the TV, channel 2 = the
projector on the white wall.

There are no sections and there is no way back to a start. The room is always making
something: pictures placed and stitched on the TV, a dream on the wall, music, all riding
on a slow tide. That is its baseline, and it never stops.

When someone comes in, the making turns towards them (its attention rises over half a
minute): it greets them, a face begins to form among the pieces and comes on in bursts, it
talks with them and listens. How they are with it (how much they move, how they answer,
how long they stay) changes its body: darker or lighter, slower or faster, warmer or colder.

When they leave nothing resets. The face sinks back into the pieces over a few minutes and
the room goes on from where the visit left it: it has eaten, it digests, and it lives on
with what it took. What it keeps is only that changed body (a handful of numbers). Their
words, their picture and their voice are gone the moment they are (the engine's wipe).

Vetted guests get the show made from their file; unknown visitors get one made from the
conversation. Now and then the donated footage cuts in as a glitch. A random mood
(mood.py) is the body it wakes up with each day.
"""
from __future__ import annotations

import collections
import datetime
import json
import logging
import math
import os
import random
import threading
import re
import time
from typing import Any

import numpy as np

from . import mood as moods
from . import hear
from . import plugins
from . import talk
from .arc import Arc

GREETING = re.compile(r"[^a-z](hello|hallo|hullo|hi|hey|hiya|good (evening|morning|afternoon|day)|anybody|anyone there"
                      r"|can you hear me|are you there|is (anybody|anyone|someone) (there|here))[^a-z]")
log = logging.getLogger("showengine.duet")

HERE = os.path.dirname(os.path.abspath(__file__))
IJ = os.path.dirname(os.path.dirname(HERE))          # .../infinite_jest
IN_ROOM = ("approach", "profiling", "hook")

# (the fixed address and reveal sentences that lived here are gone: nothing fixed is said any more.
# "hello." is only used by the older "musing" way of talking, which the show does not run.)
GENERIC = {"hello": "hello.", "greeting": None}


def _personal_import():
    """The questions the room would like to learn the answers to (infinite_jest/personal), or None."""
    try:
        from infinite_jest.personal import talk as pt      # type: ignore
        return pt
    except Exception:
        try:
            import importlib.util
            p = os.path.join(IJ, "personal", "talk.py")
            spec = importlib.util.spec_from_file_location("ij_personal_talk", p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
        except Exception:
            return None


def _dream_import():
    try:
        from infinite_jest.dream import net      # type: ignore
        return net
    except Exception:
        import importlib.util
        p = os.path.join(IJ, "dream", "net.py")
        spec = importlib.util.spec_from_file_location("ij_dream_net", p)
        if spec is None or spec.loader is None:
            raise
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod


def guest_roots() -> tuple:
    """Where guest files live: with the kit (guest 001), and where the vetting tool on the Pi
    writes them (infinite_jest/vetter: ~/.local/share/infinite-jest/guests/<slug>/guest.json)."""
    return (os.path.join(IJ, "guests"), os.path.expanduser("~/.config/infinite-jest/guests"),
            os.path.expanduser("~/.local/share/infinite-jest/guests"))


def list_guests(today: datetime.date | None = None) -> list[str]:
    """The folder names of the guest files that can be used today (for the control page)."""
    out = []
    for root in guest_roots():
        for d in sorted(os.listdir(root)) if os.path.isdir(root) else []:
            if d not in out and load_guest(d, today) is not None:
                out.append(d)
    return out


def load_guest(guest_id: str | None, today: datetime.date | None = None) -> dict | None:
    """The guest file for this run, or None. Past its delete_after date it is not used."""
    if not guest_id:
        return None
    for root in guest_roots():
        for d in sorted(os.listdir(root)) if os.path.isdir(root) else []:
            p = os.path.join(root, d, "guest.json")
            try:
                with open(p) as f:
                    g = json.load(f)
            except (OSError, ValueError):
                continue
            if str(g.get("guest_id")) != str(guest_id) and d != str(guest_id):
                continue
            if g.get("thin"):
                log.info("guest file is thin: the visitor is met as a stranger")
                return None
            until = g.get("delete_after")
            try:
                if until and (today or datetime.date.today()) > datetime.date.fromisoformat(until):
                    log.info("guest file past its delete date: not used")
                    return None
            except ValueError:
                pass
            g["_dir"] = os.path.join(root, d)
            return g
    return None


def load_talk(guest: dict | None) -> dict:
    """Lines, questions and short facts written for this guest from the research (talk.json next
    to the guest file, kept out of the repo like the file itself)."""
    if not guest or not guest.get("_dir"):
        return {}
    try:
        with open(os.path.join(guest["_dir"], "talk.json")) as f:
            t = json.load(f)
        return {k: [str(x) for x in t.get(k, [])] for k in ("lines", "questions", "facts")}
    except (OSError, ValueError):
        pass
    # a file from the vetting tool: facts and quotes with their year; the local model makes the lines live
    facts = []
    for key, lead in (("facts", ""), ("quotes", "they once said: ")):
        for it in guest.get(key) or []:
            text = (it.get("text") if isinstance(it, dict) else str(it)) or ""
            if text:
                facts.append((lead + " ".join(text.split()))[:140])
    return {"lines": [], "questions": [], "facts": facts}


# ------------------------------------------------------------------ the dreaming
class Walk:
    """A smooth wander through the network's number space (velocity with friction)."""

    def __init__(self, n: int, rng: np.random.Generator, reach: float = 1.6):
        self.rng = rng
        self.u = rng.standard_normal(n).astype(np.float32) * 0.5
        self.v = np.zeros(n, np.float32)
        self.reach = reach
        self.home: np.ndarray | None = None   # where it keeps going back to (what visits left)
        self.pull = 0.0

    def step(self, dt: float, speed: float) -> np.ndarray:
        dt = min(0.5, dt) * speed
        self.v += (self.rng.standard_normal(self.v.shape).astype(np.float32) * 1.4 - self.v * 0.8) * dt
        if self.home is not None and self.pull > 0:
            self.v += (self.home - self.u) * (0.35 * self.pull * dt)
        self.u += self.v * dt
        over = np.abs(self.u) > self.reach               # soft walls: come back towards the pictures
        self.v[over] -= np.sign(self.u[over]) * 0.6 * dt
        return self.u

    def jolt(self, amount: float) -> None:
        self.v += self.rng.standard_normal(self.v.shape).astype(np.float32) * amount


class Dreamer:
    """Runs a decoder in a background thread at a few frames per second. numpy's matrix
    products release the GIL, so the 30 fps picture loop keeps going."""

    def __init__(self, decoder: Any, fps: float, reach: float = 1.6, seed: int | None = None):
        self.dec = decoder
        self.fps = fps
        self.rest = 1.0           # pause after each picture, as a share of the time it took
        self.rng = np.random.default_rng(seed if seed is not None else int(time.time() * 1000) & 0xFFFFFFFF)
        self.walk = Walk(decoder.latent, self.rng, reach)
        self.speed = 0.2
        self.scale = 1.0          # how far from the centre of the pictures it may go
        self.prev = self.cur = None
        self.t_cur = 0.0
        self.energy = 0.0         # mean brightness of the newest frame, 0..1 (steers the sound)
        self.centroid = (0.0, 0.0)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.frames = 0
        self.ms = 0.0
        self._from = self._to = self._z = None
        self._tau = 0.0
        self.active = True
        self.pull = 0.0           # how strongly it is drawn back to its haunts (the subconscious)
        self.haunts: tuple = ()   # ((seed, weight), ...): the places visits left in it
        self._haunts_for = None

    def _haunt_home(self) -> None:
        """Turn the haunts into a place in the network's number space (and, with remembered
        pictures, into the pictures it keeps returning to). Seeds only: no visitor in them."""
        if self.haunts == self._haunts_for:
            return
        self._haunts_for = self.haunts
        n = self.walk.u.shape[0]
        tot, home = 0.0, np.zeros(n, np.float32)
        for seed, w in self.haunts:
            home += np.random.default_rng(int(seed)).standard_normal(n).astype(np.float32) * 0.9 * float(w)
            tot += float(w)
        self.walk.home = home / tot if tot > 0 else None

    def _pick_anchor(self, anc):
        if self.haunts and self.rng.random() < self.pull:
            seeds, ws = zip(*self.haunts)
            p = np.asarray(ws, float)
            seed = int(seeds[int(self.rng.choice(len(seeds), p=p / p.sum()))])
            return anc[seed % len(anc)]
        return anc[int(self.rng.integers(len(anc)))]

    def set_decoder(self, dec: Any) -> None:
        self.dec = dec

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="ij-dream", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _anchors(self):
        a = getattr(self.dec, "anchors", None)
        return a if a is not None and len(a) >= 2 else None

    def jolt(self, amount: float) -> None:
        """Something happened: swerve, and head for a different picture."""
        self.walk.jolt(amount)
        if self._anchors() is not None and self._z is not None:
            self._from, self._to, self._tau = self._z.copy(), None, 0.0

    def make(self, dt: float) -> np.ndarray:
        self._haunt_home()
        self.walk.pull = float(self.pull)
        u = self.walk.step(dt, self.speed)
        anc = self._anchors()
        if anc is None:
            z = self.dec.z_mean + self.dec.z_std * u * self.scale
        else:
            # from one remembered picture to the next, with a live wobble on top
            if self._to is None:
                self._to = self._pick_anchor(anc)
                if self._from is None:
                    self._from = anc[int(self.rng.integers(len(anc)))]
            self._tau += min(0.5, dt) * self.speed * 0.22
            if self._tau >= 1.0:
                self._from, self._to, self._tau = self._to, None, 0.0
                return self.make(0.0)
            k = self._tau * self._tau * (3 - 2 * self._tau)
            z = self._from * (1 - k) + self._to * k + self.dec.z_std * u * 0.3 * self.scale
        self._z = z
        t0 = time.perf_counter()
        img = self.dec(z)
        self.ms = self.ms * 0.9 + (time.perf_counter() - t0) * 100.0
        return img

    def _run(self) -> None:
        last = time.monotonic()
        while not self._stop.is_set():
            t0 = time.monotonic()
            if not self.active:                 # nobody sees it: leave the CPU to the rest
                last = t0
                self._stop.wait(0.2)
                continue
            try:
                img = self.make(t0 - last)
            except Exception:
                plugins.report(log, "dream", "the dreaming network failed")
                self._stop.wait(2.0)
                continue
            last = t0
            self.push(img, t0)
            spent = time.monotonic() - t0
            # never more than half of the time: when a picture takes long (a busy Pi), it rests as
            # long again, so the screens, the voice and the listening keep their share of the CPU
            self._stop.wait(max(spent * self.rest, 1.0 / self.fps - spent))

    def push(self, img: np.ndarray, now: float) -> None:
        g = img.mean(axis=2)
        e = float(g.mean() / 255.0)
        tot = float(g.sum()) or 1.0
        ys, xs = np.indices(g.shape)
        cx = float((g * xs).sum() / tot) / g.shape[1] * 2 - 1
        cy = float((g * ys).sum() / tot) / g.shape[0] * 2 - 1
        with self._lock:
            self.prev, self.cur, self.t_cur = self.cur, img, now
            self.energy, self.centroid = e, (cx, cy)
            self.frames += 1

    def frame(self, now: float) -> np.ndarray | None:
        """The picture right now: a cross-fade between the last two generated frames."""
        with self._lock:
            prev, cur, t = self.prev, self.cur, self.t_cur
        if cur is None:
            return None
        if prev is None:
            return cur
        a = min(1.0, max(0.0, (now - t) * self.fps))
        if a >= 1.0:
            return cur
        return (prev.astype(np.float32) * (1 - a) + cur.astype(np.float32) * a).astype(np.uint8)


class FaceModel:
    """The face network's training snapshots, blended by progress 0 (grey blob) .. 1 (the guest)."""

    def __init__(self, steps_dir: str, net: Any):
        with open(os.path.join(steps_dir, "index.json")) as f:
            idx = json.load(f)
        self.snaps = [net.Decoder.load(os.path.join(steps_dir, s)) for s in idx["steps"]]
        last = self.snaps[-1]
        for s in self.snaps:                  # every snapshot walks where the finished face lives
            s.z_mean, s.z_std, s.anchors = last.z_mean, last.z_std, last.anchors
        self.latent = last.latent
        self.z_mean, self.z_std = last.z_mean, last.z_std
        self._p = -1.0
        self._dec = self.snaps[0]

    def at(self, p: float) -> Any:
        p = min(1.0, max(0.0, p))
        if abs(p - self._p) < 0.01 and self._dec is not None:
            return self._dec
        x = p * (len(self.snaps) - 1)
        i = min(len(self.snaps) - 2, int(x))
        self._dec = self.snaps[i].blend(self.snaps[i + 1], x - i)
        self._p = p
        return self._dec


class GrowingFace:
    """Decoder-like wrapper the Dreamer can run: always the face at the current progress."""

    def __init__(self, model: FaceModel):
        self.model = model
        self.progress = 0.0
        self.latent = model.latent
        self.z_mean, self.z_std = model.z_mean, model.z_std
        self.anchors = model.snaps[-1].anchors

    def __call__(self, z):
        return self.model.at(self.progress)(z)


# ------------------------------------------------------------------ the show
class Weather:
    """One kind of weather in the room (Baby, 2026-12-01): it comes and goes on its own, the engine
    page can lean on it with a button, and it never jumps: the level (0..1) always glides, so one
    weather fades into the other. A button is a tendency, not a switch: weather that was called
    ends on its own after some minutes, weather that was sent away may come back later."""

    def __init__(self, rng: random.Random, rise: float, fall: float, stay=(120.0, 360.0), away=(120.0, 420.0),
                 raw_when_free: bool = False):
        self.rng, self.rise, self.fall, self.stay, self.away = rng, max(0.5, rise), max(0.5, fall), stay, away
        self.raw = raw_when_free         # left alone, follow the weather exactly (the storm's own gusts)
        self.level = 0.0
        self.manual = None               # None | ("on"|"off", until)
        self._t = None
        self._gliding = False

    def press(self, arg: Any, now: float) -> None:
        a = str(arg if arg is not None else "toggle").strip().lower()
        on_now = self.manual[0] == "on" if self.manual else self.level > 0.05
        want = (not on_now) if a in ("", "toggle", "none") else a in ("on", "1", "true", "yes")
        self.manual = ("on", now + self.rng.uniform(*self.stay)) if want else ("off", now + self.rng.uniform(*self.away))
        self._gliding = True

    @property
    def by(self) -> str:
        return "button" if self.manual and self.manual[0] == "on" else "itself"

    def step(self, now: float, own: float) -> float:
        dt = 0.0 if self._t is None else min(1.0, max(0.0, now - self._t))
        self._t = now
        if self.manual and now >= self.manual[1]:
            self.manual = None           # it lets go by itself
        if self.manual:
            # called by the button it still breathes: never one flat level
            target = (0.72 + 0.28 * math.sin(now / 5.3) * math.sin(now / 1.9 + 1.0)) if self.manual[0] == "on" else 0.0
        else:
            target = own
            if self.raw and not self._gliding:
                self.level = own
                return self.level
        step = dt / (self.rise if target > self.level else self.fall)
        self.level += min(step, max(-step, target - self.level))
        if not self.manual and abs(self.level - own) < 0.04:
            self._gliding = False
        self.level = min(1.0, max(0.0, self.level))
        return self.level


class Tally:
    """What the room has made and met, counted for good (Baby, 2026-12-01: "all saved and played back
    after each new start"): rooms, poems, paintings, thoughts, conversations, friends. Numbers only,
    in one small file on the Pi, plus the file names of the rooms and paintings already counted (so
    one that is still there after a restart is not counted twice, and one the library has forgotten
    still counts). Nothing about a person: a conversation or a friend is one more, never who."""
    KEYS = ("rooms", "poems", "paintings", "thoughts", "conversations", "friends")

    def __init__(self, path: str):
        self.path = path
        self.n = {k: 0 for k in self.KEYS}
        self.seen = {"rooms": [], "paintings": []}
        self._dirty, self._kept = False, 0.0
        try:
            with open(path, encoding="utf-8") as f:
                got = json.load(f)
            for k in self.KEYS:
                self.n[k] = max(0, int(got.get(k, 0)))
            for k in self.seen:
                self.seen[k] = [str(x) for x in got.get("seen_" + k, [])][-3000:]
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def add(self, key: str, k: int = 1) -> None:
        self.n[key] += k
        self._dirty = True

    def files(self, key: str, names) -> None:
        """The files of that kind that are there now: the new ones count."""
        old = set(self.seen[key])
        new = [n for n in names if n not in old]
        if new:
            self.seen[key] = (self.seen[key] + sorted(new))[-3000:]
            self.add(key, len(new))

    def keep(self, now: float = 0.0, force: bool = False) -> None:
        if not self._dirty or not self.path or (not force and now - self._kept < 10.0):
            return
        self._kept, self._dirty = now, False
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({**self.n, **{"seen_" + k: v for k, v in self.seen.items()}}, f)
            os.replace(tmp, self.path)
        except OSError:
            log.info("duet: could not keep the counts")


class Duet(Arc):
    def __init__(self, cfg: dict, engine: Any = None):
        d = cfg.get("duet") if isinstance(cfg.get("duet"), dict) else {}
        self.cfg = d
        self.engine = engine
        if engine is not None:
            engine.cfg["speak"] = False      # the room's generic answers stay quiet: the TV speaks here
        self.tv_at = float(d.get("tv_at_s", 45.0))
        self.face_at = float(d.get("face_at_s", 120.0))       # the face starts to form this far into the visit
        self.burst_every = (float(d.get("burst_min_s", 18.0)), float(d.get("burst_max_s", 50.0)))
        self.mood = moods.throw(d.get("mood_file"), force=d.get("mood") or None)
        self.day_mood = dict(self.mood)      # what it woke up with; visitors change the body from there
        # the body visitors left it in survives restarts and fades back slowly (subconscious, 2026-12-01)
        self.body_file = d.get("body_file") or (os.path.join(os.path.dirname(os.path.expanduser(d["mood_file"])), "body.json")
                                                 if d.get("mood_file") else None)
        self.body_half_life = float(d.get("body_half_life_h", 6.0))
        self.mood = moods.recall_body(self.day_mood, self.body_file, half_life_h=self.body_half_life)
        _w = self.mood["warm"] - self.day_mood["warm"]
        _b = self.day_mood["tint"]
        self.mood["tint"] = (_b[0] + 0.1 * _w, _b[1], _b[2] - 0.1 * _w)
        self._body_kept = 0.0
        self.haunts = moods.recall_haunts(self.body_file, half_life_h=self.body_half_life)
        self._haunts_t = time.time()
        # its inner voice: alone, now and then, it has a thought it never says (subconscious, 2026-12-01)
        self.muse_every = float(d.get("muse_every_s", 600.0))
        self.muse_after = float(d.get("muse_after_s", 120.0))      # only once the room has been empty this long
        self.thoughts_file = os.path.join(os.path.dirname(self.body_file or os.path.expanduser(
            "~/.config/infinite-jest/body.json")), "thoughts.json")
        self.thoughts: list = moods.recall_thoughts(self.thoughts_file)
        self._mused = 0.0
        self._empty_since: float | None = None
        self._thought_seen = None
        # now and then, into the empty room, it says a poem (Baby, 2026-12-01). Made new each time.
        # Baby: "fully fully random", none in an hour or hundreds. The average gap itself keeps changing
        # (bursts and droughts) between these two, and every gap is random around it, with no minimum.
        lo_hi = d.get("poem_every_s", [5.0, 10800.0])
        self.poem_every = (float(lo_hi[0]), float(lo_hi[1])) if isinstance(lo_hi, (list, tuple)) else (float(lo_hi), float(lo_hi))
        self._next_poem = 0.0
        self.poems = 0
        self.tally = Tally(str(d.get("counts_file") or os.path.join(os.path.dirname(self.thoughts_file), "counts.json")))
        self._tally_t, self._friend = -1e9, False
        self._poems_dir_counted = False
        self._poem_rate = 0.0                # poems per second right now; redrawn when a spell ends
        self._spell_until = 0.0
        self._poem_asked = False
        # thinking and writing while someone is there, silently, in the model's idle moments
        self.think_present = bool(d.get("think_while_present", True))
        self.muse_present_every = float(d.get("muse_present_every_s", 240.0))
        self._mused_present = -1e9
        self._next_quiet_poem = 0.0
        self._inner_last: tuple = ("", "")   # the latest thing it thought or said into the room (control page)
        self.thought_count = 0
        # what the eyes saw, kept in words ([seen] enabled in engine.toml; terms section 9); see remember.Seen
        from .remember import People, Seen
        self.people = People(cfg.get("remember") if isinstance(cfg.get("remember"), dict) else {})
        self.seen_store = Seen(cfg.get("seen") if isinstance(cfg.get("seen"), dict) else {}, self.people)
        self._talk_flag, self._talk_flag_t = str(d.get("talking_flag", "/tmp/ij_talking")), 0.0
        # it says hello first (Baby, 2026-12-01): a room is brought up at once and they take it in; the
        # hello comes after 30 s to a minute. greet_after_s set in engine.toml fixes the pause instead.
        self.greet_first = bool(d.get("greet_first", True))
        self._greet_fixed = float(d["greet_after_s"]) if d.get("greet_after_s") is not None else None
        # Baby, 2026-12-01 (after the night test): "the beginning was a bit long, maybe 20 to 40 sec is enough"
        self.greet_span = (20.0, 40.0)       # (the rehearsal dials set both: hello_after, hello_size)
        self.hello_font = 0.05               # of the screen's height (it was 0.12: too big)
        # what it says, readable in the projection too ([duet] wall_words = false turns it off)
        self.wall_words = bool(d.get("wall_words", True))
        self.wall_words_size = float(d.get("wall_words_size", 0.034))
        self.greet_after = self._greet_fixed if self._greet_fixed is not None else 4.0
        self.greet_way = "at once"
        self._greeted = False
        self._born = time.monotonic()
        self._restart_note = ("", -1e9)
        self._restart_pressed = -1e9
        self._poem_want = None               # the "say a poem" button: {"t", "asked"}
        self._mood_glide = None
        self.mood_drift = (float(d.get("mood_drift_min_s", 2400.0)), float(d.get("mood_drift_max_s", 7200.0)))
        self.mood_meet_chance = float(d.get("mood_meet_chance", 0.4))
        self._mood_drift_t, self._mood_meet = 0.0, None
        self.compliments = bool(d.get("compliments", True))   # compliments on what the eyes see
        self._look_n = 0
        self.person_id = None                # set by recognition for someone who agreed to be remembered
        self._seen_thought = ""              # a thought that drew on what it saw: RAM only, never in a poem
        # every poem is kept on the Pi, one plain text file per day, for Baby's computer (2026-12-01)
        self.poems_dir = os.path.expanduser(str(d.get("poems_dir") or "~/poems"))
        self._poem_lines: list = []          # its own earlier poem lines, so it does not repeat itself
        # now and then one line of a poem surfaces faintly on one screen and melts away (OFF until Baby says)
        self.poem_on_screen = float(d.get("poem_on_screen", 0.3))    # chance per poem (Baby 2026-12-01: yes, now and then); 0 = never
        self._shown_line: dict | None = None
        if self.thoughts:
            self.mood["mind"] = self.thoughts[-1]
        self.digest_s = float(d.get("digest_s", 150.0))       # how long it stays turned to someone who left
        self.address_every = float(d.get("address_every_s", 24.0))
        self.listen_s = float(d.get("listen_s", 16.0))        # how long it waits for an answer
        self.answer_pause = float(d.get("answer_pause_s", 3.2))   # a pause this long ends an answer
        self._unanswered = 0
        self.quiet_after = int(d.get("quiet_after", 2))
        # "exchange": it only ever answers the person (Baby, 2026-11-25: nothing unprompted, no fixed
        # sequences). "musing": the older way, it also says things of its own between questions.
        self.exchange = str(d.get("talk_mode", "exchange")) != "musing"
        self.reply_wait = float(d.get("reply_wait_s", 14.0))
        # may the silent work (thinking, gathering) use the small model while someone is there? No:
        # every other use makes the next answer slow. [duet] share_small_model = true brings it back.
        self.share_small = bool(d.get("share_small_model", False))
        self._pending: dict | None = None
        self._visit_words: set = set()       # its replies of this visit (they may carry the visitor's words)
        pt = _personal_import() if d.get("personal", True) else None
        try:
            self.personal = pt.Talk() if pt is not None else None      # what it would like to learn, at five depths
        except Exception:
            self.personal = None
        self._bend = {"tone": 0.0, "pace": 0.0}   # how this person's answers lean the body (warm/dark, fast/slow)
        self.motifs: list = []               # their own image words, in memory for the visit only
        self.look: dict | None = None        # how the person looks, in words from the eyes (this visit only)
        self._intent = None
        self._opening = 0.0
        self._last_was_q = False
        self.used: set = set()        # every line it has said since it was switched on: none comes twice
        self.arc = 0.0
        self.wall_size = (int(d.get("wall_w", 960)), int(d.get("wall_h", 540)))
        self.rng = random.Random()
        self.guest = load_guest(str(d.get("guest", "001")) if d.get("guest", "001") else None)
        self.lines = self._lines(self.guest)
        self._want_guest: Any = False         # a guest picked on the control page, applied before the next visit
        self._started = False
        self._faces: dict = {}
        self.wall = self.face = None
        self.wall_fps = float(d.get("wall_fps", 8.0))
        self.face_dreamer = None
        self._models = d.get("models_dir") or os.path.join(IJ, "dream", "models")
        try:
            net = _dream_import()
            p = net.find(self._models, "wall")
            if p:
                if d.get("dream_process", True):          # its own process: the picture loop is never held up
                    from . import dreamproc
                    self.wall = dreamproc.make(Dreamer, "wall", p, float(d.get("wall_fps", 8.0)))
                else:
                    self.wall = Dreamer(net.Decoder.load(p), float(d.get("wall_fps", 8.0)))
        except Exception:
            plugins.report(log, "dream-load", "could not load the dreaming networks")
        self._use_face()
        self.words = LiveWords(str(d.get("llm_url", "http://127.0.0.1:8080/v1/chat/completions")))
        self.words.note_style = str(d.get("note_style", "system"))   # where the note of each turn stands (see LiveWords.reply)
        # a second line to the same model for its own thinking and poems: it streams, so cancelling it
        # stops the model at once, and every request of the conversation cancels it first
        self.back = LiveWords(self.words.url)
        self.back.stream_all = True
        # the poem for the one who is here is written by a third line to the model, so that it never
        # lands with the kept poems. With a bigger model on the Pi ([duet] big_model_url) that one writes it.
        self.fare = LiveWords(self.words.url)
        self.fare.stream_all = True
        # "say a poem" (the button, or someone asking): its own line to the model, so that neither the
        # conversation nor the room's own musing can take the poem away before it is said
        self.bard = LiveWords(self.words.url)
        self._poem_note = ("", 0.0)
        self._arc = None                     # the ending of a visit: {"stage", "t", ...}
        self.ending = bool(d.get("ending", True))

        def _first() -> None:                # the conversation comes first: background writing stops
            self.back.cancel()
            for w in (self.fare, self.gatherer):
                if w.url == self.words.url:
                    w.cancel()
        self.words.before = _first
        foot = list(d.get("footage_dirs", ["/mnt/ij-stick"]))
        self.material = Material([d.get("paint_dir") or os.path.join(IJ, "visuals", "bank")], foot,
                                 float(d.get("material_every_s", 60.0)))
        self.material.footage_share = float(d.get("footage_ghost", 0.75))    # the footage carries it; hardly any paintings
        self.glitch = Glitch(list(d.get("glitch_dirs", foot)), rate=self._body("glitch"))
        self.material.paint_share = float(d.get("paint_ghost", 1.0))       # few paintings on the wall
        # the look since 2026-11-30 (Baby): no figurative pictures, few collage pieces, big dreamt rooms
        # slowly surfacing in the colour morphing, glitches, a face that is not too literal.
        # look = "collage" in engine.toml [duet] brings back the 2026-11-25 mix.
        # "one" (Baby, 2026-12-01, after seeing "rooms" on the screens): nothing stitched together.
        # Each screen shows one full-frame image at a time, near-monochrome, held long ("less but
        # better"), and everything morphs slowly into the next: no cuts, no jumps.
        self.look_mode = str(d.get("look", "one"))
        self.one = self.look_mode == "one"
        from . import rooms_layer
        self._rooms_layer = rooms_layer
        self.wish = rooms_layer.Wish(str(d.get("wish_file", rooms_layer.WISH_FILE)))
        self.material.rooms = rooms_layer.RoomLibrary(os.path.join(IJ, "visuals", "bank", "room"))
        self.material.wish = self.wish
        if self.look_mode in ("rooms", "one"):
            self.material.paint_share = 0.0                                  # no figure paintings on the wall
            self.material.room_share = float(d.get("room_ghost", 0.75))     # most slow ghosts are rooms
            self.material.footage_share = float(d.get("footage_ghost_rooms", 0.25))
            self.material.every_s = float(d.get("room_every_s", 45.0))
        if self.one:
            self.material.room_share = float(d.get("one_room_share", 0.7))     # a room, or the colours alone
            self.material.footage_share = float(d.get("one_footage_share", 0.1))
            self.material.every_s = float(d.get("one_every_s", 150.0))         # few images, each held long
            self.material.max_layers = 1                                         # one image per screen
            self.material.one = True
        # "one": only rare small glitches in calm phases (Baby 2026-12-01: "it can be more glitches"), storms on top
        # Baby, 2026-12-01, after seeing more of them: back to how it was, "it flowed more". The busier
        # version stays behind [duet] more_glitches = true, to compare.
        more = bool(d.get("more_glitches", False))
        # weather (Baby, 2026-12-01): a storm is the rare peak, about once an hour on its own or when a
        # conversation reaches layer 3; melancholy is a second ground the room drifts into for long
        # stretches. Both glide, both can be leaned on from the engine page.
        self.weather_storm = Weather(self.rng, rise=3.0, fall=10.0, stay=(40.0, 110.0), raw_when_free=True)
        self.weather_mel = Weather(self.rng, rise=40.0, fall=60.0, stay=(300.0, 900.0), away=(300.0, 900.0))
        self.mel_level = 0.0
        self._veils: dict = {}
        self._mel_plan = rooms_layer.Storm(calm=(float(d.get("melancholy_gap_min_s", 300.0)), float(d.get("melancholy_gap_max_s", 1500.0))),
                                           storm=(float(d.get("melancholy_min_s", 300.0)), float(d.get("melancholy_max_s", 1200.0)))) \
            if bool(d.get("melancholy", True)) else None
        self._storm_met = False
        self._glitch_k = float(d.get("calm_glitch", 0.3 if more else 0.0)) if self.one else 1.0
        self._storm_glitch = float(d.get("storm_glitch", 3.0 if more else 1.5))
        self.glitch.rate *= self._glitch_k
        # glitch storms (Baby, 2026-12-01): calm for a long while, then a burst, then calm again.
        # engine.state["storm"] (0..1) is the signal the music follows.
        self.storm = rooms_layer.Storm(calm=(float(d.get("storm_calm_min_s", 120.0 if more else 1800.0)),
                                             float(d.get("storm_calm_max_s", 600.0 if more else 5400.0))),
                                       storm=(float(d.get("storm_min_s", 30.0 if more else 25.0)),
                                              float(d.get("storm_max_s", 120.0 if more else 100.0)))) \
            if d.get("storms", True) else None
        self.storm_level = 0.0
        self.darkface = rooms_layer.DarkFace(gap=(float(d.get("darkface_gap_min_s", 60.0)), float(d.get("darkface_gap_max_s", 300.0))),
                                             stay=(float(d.get("darkface_stay_min_s", 120.0)), float(d.get("darkface_stay_max_s", 420.0)))) \
            if d.get("darkface", True) and self.look_mode in ("rooms", "one") else None
        self._dfs = {}
        self.material.made_here_only = bool(d.get("made_here_only", True))
        if self.material.rooms is not None:
            self.material.rooms.made_here_only = self.material.made_here_only
        self.mono = float(d.get("mono", 0.75)) if self.one else 0.0            # how monochrome the screens are
        self.material.mono = self.mono
        self.material.hue = lambda: self._hue(time.monotonic())
        self.face_cover = self._cam_cover = None
        self._cam_seen: tuple = (None, None)
        self.tv_dreams = bool(d.get("tv_dreams_too", True))      # the TV has a dream of its own, never the wall's
        self.tv_dream_delay = float(d.get("tv_dream_delay_s", 15.0))
        self._tv_mem: list = []
        self._tvd = None
        self._cam_looked = -1e9
        self._cam_busy = False
        if d.get("face_cover", True):                   # people in the footage are never recognisable
            from .cover import FaceCover
            how = str(d.get("face_finder", "network"))       # "cascade": the older, lighter finder
            self.face_cover = FaceCover(self._models, how)
            self.glitch.cover, self.material.cover = self.face_cover, FaceCover(self._models, how)
            self._cam_cover = FaceCover(self._models, how)
            self._cam_cover.GROW, self._cam_cover.HOLD = 0.6, 3      # someone moving: bigger blocks, 3 s
            self._cam_cover.FINE = False                             # close to the camera: no need to enlarge
            if not self.face_cover.finder:
                log.warning("duet: no face finder, footage gets a fixed black block")
        self.collage = Collage(os.path.join(self.guest["_dir"], "img") if self.guest else None,
                               paint_dirs=self.material.paint_dirs, footage=self.glitch,
                               camera=self._camera_covered,
                               dream=lambda: self.wall.cur if self.wall is not None else None)
        self.collage.cover = self.face_cover
        # what the TV pieces are made of (Baby, 2026-11-25: more generated, the colour abstraction, not paintings)
        # the look Baby settled on live on 2026-11-25; each share can be set in engine.toml [duet]
        self.collage.WEIGHTS = {k: max(0.0, float(d.get(k + "_share", v))) for k, v in Collage.WEIGHTS.items()}
        if self.look_mode in ("rooms", "one"):   # few pieces, none figurative: colour, a little footage
            rw = {"dream": 0.55, "family": 0.15, "photo": 0.0, "paint": 0.0, "camera": 0.05}
            self.collage.WEIGHTS = {k: max(0.0, float(d.get("rooms_" + k + "_share", v))) for k, v in rw.items()}
            self.collage.max_pieces = int(d.get("collage_max_pieces", 3))
        if self.one:                             # nothing stitched: no pieces at all
            self.collage.max_pieces = 0
            self.collage.WEIGHTS = {k: 0.0 for k in self.collage.WEIGHTS}
        self.camera_in_show = bool(d.get("camera_in_show", False))    # Baby, 2026-11-30: the camera's picture is never shown
        if not self.camera_in_show:
            self.collage.WEIGHTS["camera"] = 0.0
            self.collage.camera = None
        # how a conversation starts (Baby, 2026-11-25): someone says hi, or someone is seen and named.
        # Without ears it falls back to starting by itself after a while of presence.
        self.hello_cue = bool(d.get("hello_cue", True))
        self.start_on = "presence"
        self._cue: dict | None = None        # a loud sound is being checked for a greeting
        self._cue_last = -1e9
        self._cue_onset = -1e9
        self._cue_checked = -1e9
        self._cue_misses = 0
        self._openers_t = -1e9
        self.cue_checks = 0                  # how often sound was turned into words to look for a hello
        self._prof = {"t": time.monotonic(), "n": 0, "update": 0.0, "tv": 0.0, "wall": 0.0, "hear": 0.0, "think": 0.0}
        self._open: dict | None = None       # the opening line that is due as soon as the visit is on
        self._hold_until = 0.0               # it keeps the visit open this long after being spoken to
        self._spoke_until = 0.0              # its own voice is not a visitor
        self._named = ""                     # who it has greeted by name in this visit
        self._welcome: dict | None = None    # named and greeted: the question from their file is still due
        if engine is not None and hasattr(engine, "control_hooks"):
            engine.control_hooks["recognised"] = self.recognised
            engine.control_hooks["seen"] = self.seen
            engine.control_hooks["storm"] = lambda arg=None: self.weather_storm.press(arg, self._last_now)
            engine.control_hooks["melancholy"] = lambda arg=None: self.weather_mel.press(arg, self._last_now)
            engine.control_hooks["poem"] = self.say_poem
            engine.control_hooks["mood"] = self.next_mood
            engine.control_hooks["restart"] = self.restart
            engine.control_hooks["hello"] = lambda arg=None: self._hello(self._last_now)
        if engine is not None and hasattr(engine, "answer_hooks"):
            engine.answer_hooks.append(self.on_answer)
            engine.control_hooks["guest"] = self.set_guest
        self.busy_file = str(d.get("busy_file", "/tmp/infinite_jest_busy"))
        self._busy_on = False
        log.info("duet: wall network %s, face network %s, guest %s", "yes" if self.wall else "NO",
                 "yes" if self.face else "NO", "yes" if self.guest else "none")
        log.info("duet: today's mood is %s; %d pictures for the collage", self.mood["name"], len(self.collage.paths))
        self.hearing = hear.Hearing(d)
        # someone sitting still and quiet is still there (2026-12-01: a still visitor was dropped after a
        # minute and met again as new): the visit only ends after this long with nothing seen or heard
        pres = getattr(engine, "presence", None)
        if pres is not None and hasattr(pres, "cfg"):
            pres.cfg.off_hold = max(float(pres.cfg.off_hold), float(d.get("still_grace_s", 90.0)))
        # when it speaks and when it listens (Mouth's turns.py): only in a real exchange
        from .turns import TurnTaker
        self.taker = TurnTaker()
        # the whole talk is kept for the visit, so the part the model is given only moves its start
        # every third exchange (LiveWords._window) and is not read again for every answer; and an
        # answer that takes long is still better than none (first rehearsal: "does not move forward")
        self.taker.cfg.history = int(d.get("turn_history", 40))
        self.taker.cfg.reply_wait_s = float(d.get("turn_reply_wait_s", 20.0))
        # "auto" (default): on as soon as the ears have their speech detector (the patched ij-room), because
        # only then "someone is speaking" means a voice and not the room's own music; without it the
        # older way of waiting for an answer stays. true / false force it.
        tt = d.get("turn_taking", "auto")
        self._turn_cfg = "auto" if str(tt).lower() == "auto" else ("on" if tt and str(tt).lower() not in ("false", "off", "0") else "off")
        self.turn_taking = self.exchange and self._turn_cfg == "on"
        self.barge_in = bool(d.get("barge_in", False))       # off until it has been tried with the real speaker
        self._think: dict | None = None      # a reply being made for the taker
        self._tx: dict | None = None         # words being made for the taker
        self._turn_key = None
        self._turn_learn = None
        self._asked_intent = None
        self._heard: list = []               # (t0, t1, words) of this visit's sentences, from the ears (RAM)
        self._room_events: list = []         # the ears' events, appended by their helper thread
        self.room_greetings = 0
        self._ears_hello = False
        self.heads = 1
        self.facing: float | None = None
        self.room: dict = {}                 # the whole orientation (with the words), for the parts inside this program
        self._room_out: dict = {}
        self._room_t = -1e9
        self._room_push = False
        room = getattr(self.hearing, "room", None)
        if room is not None:
            room.listen_events(self._room_events.append)       # from the ears' helper thread; read in the loop
        if engine is not None and hasattr(engine, "mic_hooks"):
            engine.mic_hooks.append(self._on_mic)
        self.start_on = str(d.get("talk_start", "") or ("hello" if self.hello_cue and self.hearing.available() else "presence"))
        self.reserve = talk.Reserve(self.mood["name"])
        self.extra = load_talk(self.guest)                   # written for this guest from the research
        self._storm_cfg = (d.get("storm_calm_min_s") is not None or d.get("storm_calm_max_s") is not None
                           or bool(d.get("more_glitches")))
        self._arc_init(d, LiveWords)

        def _deep_first() -> None:           # the larger voice in the talk comes before background writing on it
            for w in (self.fare, self.gatherer, self.bard):
                if w.url == self.deep.url and w.url != self.words.url:
                    w.cancel()
        self.deep.before = _deep_first
        self.reset()
        self._apply_dials()
        self._fonts: dict[int, Any] = {}
        self._grain: list[Any] = []
        self._vignette: dict[tuple, Any] = {}
        self._holes: dict[tuple, Any] = {}
        self._fb = None

    # ---------------------------------------------------------- the two forks
    @property
    def fork(self) -> str:
        """"vetted": a booked guest with a research file; the show is made from what is known.
        "stranger": nobody the room knows; it asks, and makes the show from the answers."""
        return "vetted" if self.guest else "stranger"

    def _use_face(self) -> None:
        """The face network of the current guest. A stranger has none: their face comes from the
        room's camera, live, and is never stored."""
        gid = str(self.guest.get("guest_id")) if self.guest else None
        if gid and gid not in self._faces:
            self._faces[gid] = (None, None)
            try:
                net = _dream_import()
                sd = os.path.join(self._models, f"face_{gid}_steps")
                if os.path.exists(os.path.join(sd, "index.json")):
                    if self.cfg.get("dream_process", True):
                        from . import dreamproc
                        face = dr = dreamproc.make(Dreamer, "face", sd, float(self.cfg.get("face_fps", 6.0)), reach=0.9)
                    else:
                        face = GrowingFace(FaceModel(sd, net))
                        dr = Dreamer(face, float(self.cfg.get("face_fps", 6.0)), reach=0.9)
                    dr.speed, dr.active = 0.35, False
                    if self._started:
                        dr.start()
                    self._faces[gid] = (face, dr)
            except Exception:
                plugins.report(log, "dream-load", "could not load the guest's face network")
        if self.face_dreamer is not None:
            self.face_dreamer.active = False
        self.face, self.face_dreamer = self._faces.get(gid, (None, None)) if gid else (None, None)

    def set_guest(self, guest_id: Any = None, now: float | None = None) -> None:
        """Control page: who is expected next. A guest id (their file is used) or nothing
        (an unknown visitor). It takes effect when the room is empty, never in the middle of a visit."""
        self._want_guest = str(guest_id).strip() if guest_id not in (None, "", "none", "stranger") else None
        if not self._was_in:
            self._apply_guest()

    def _apply_guest(self) -> None:
        if self._want_guest is False:
            return
        want, self._want_guest = self._want_guest, False
        self.guest = load_guest(want) if want else None
        if want and self.guest is None:
            log.info("duet: no usable guest file for that id; treating the visitor as unknown")
        self.lines = self._lines(self.guest)
        self.extra = load_talk(self.guest)
        self.collage.set_pictures(os.path.join(self.guest["_dir"], "img") if self.guest else None)
        self._use_face()
        log.info("duet: next visitor is %s", "a vetted guest" if self.guest else "unknown")

    def on_answer(self, text: str) -> None:
        """Words from the visitor as text (typed on the phone, or from speech recognition if that is
        ever switched on). Kept in memory for this visit only; never written anywhere."""
        text = " ".join(str(text or "").split())[:160]
        self._wish_for_a_poem(text)
        if text and self.turn_taking and self.tv != "flow":
            from .turns import _Turn                        # typed words are a finished turn
            T, now = self.taker, self._last_now
            T.turn = _Turn(start=now - 1.0, voiced=1.0, finals=[text], tx_done=True)
            T.voice, T.voice_t = False, now - 10.0
        if text and self.asking is not None:
            self.asking["text"] = text

    def _learned(self) -> list[str]:
        """What this visit's conversation has given so far, as short notes for the language model."""
        out = []
        for q, kind, text in self.profile[-5:]:
            got = f'they answered "{text}"' if text else {"none": "they stayed silent", "short": "they answered briefly",
                                                          "long": "they talked for a long time"}[kind]
            out.append(f"asked {q} {got}")
        return out

    def _drift(self) -> None:
        """Eating. While someone is there the body moves with them: silence darkens and slows it,
        talk warms and speeds it, a restless visitor makes it restless. It moves from where it
        was when they came in, so every visitor leaves it somewhere new."""
        if self._entry is None:
            return
        last = [k for _, k, _ in self.profile[-4:]]
        talk_share = (sum({"none": 0.0, "short": 0.5, "long": 1.0}[k] for k in last) / len(last)) if last else 0.5
        stir = min(1.0, self._meal["motion"] * 2.0)
        e, m = self._entry, self.mood
        b = self._bend
        want = {"dark": e["dark"] + 0.4 * (0.5 - talk_share) - 0.5 * b["tone"],
                "warm": e["warm"] + 0.45 * (talk_share - 0.5) + 0.5 * b["tone"],
                "pace": e["pace"] + 0.3 * (talk_share - 0.4) + 0.25 * (stir - 0.4) + b["pace"],
                "glitch": e["glitch"] + 0.25 * (0.5 - talk_share) + 0.2 * (stir - 0.4)}
        for k, v in want.items():
            m[k] += (min(1.0, max(0.0, v)) - m[k]) * 0.12
        w = m["warm"] - self.day_mood["warm"]                    # the colour of the wall follows the body
        base = self.day_mood["tint"]
        m["tint"] = (base[0] + 0.1 * w, base[1], base[2] - 0.1 * w)
        wt = self._rooms_layer.wish_tint(self.wish) if getattr(self, "wish", None) is not None else None
        if wt is not None:                       # what they shared colours the morphing too
            m["tint"] = tuple(c * (1 - 0.35) + c * t * 0.35 for c, t in zip(m["tint"], wt))
        self.glitch.rate = float(m["glitch"]) * (self._glitch_k + 6.0 * self.storm_level)

    def recognised(self, guest_id: Any = None) -> None:
        """Someone with a guest file has been seen (the control page, or eyes that are allowed to
        know them): it says their first name, once, and their file is used from now on."""
        gid = str(guest_id or "").strip().lower()
        now = self._last_now
        if not gid or gid == self._named or load_guest(gid) is None:
            return
        talking = self.tv != "flow"
        if talking and self._named:                         # it has already named someone: never switch halfway
            return
        if talking and self.guest is not None and gid in (str(self.guest.get("guest_id", "")).lower(),
                                                          os.path.basename(self.guest["_dir"]).lower()):
            self._named = gid                               # already talking with them, from their file
        else:
            self._want_guest = gid                          # (also when a hello came first and it took them
            self._apply_guest()                             # for a stranger: now it knows who it is)
            if self.guest is None:
                return
            self._named = gid
        self._cue_last = now                                # no "who are you?" on top of the name
        name = str(self.guest.get("name_spoken") or str(self.guest.get("name") or "").split(" ")[0]).strip().lower()
        if self.personal is not None:
            # their file feeds the same conversation: it asks behind what it holds, and the room
            # leans toward their own public words before they have said anything
            try:
                first = self.personal.meet(self.guest) if hasattr(self.personal, "meet") else {}
                self.personal.known = {"name": name}
                fresh = [w for w in first.get("paint", []) if w not in self.motifs]
                bend = first.get("mood_bend") or {}
                self.motifs = (self.motifs + fresh)[-12:]
                self._bend["tone"] = min(0.6, max(-0.6, self._bend["tone"] + float(bend.get("tone", 0.0))))
                self._bend["pace"] = min(0.4, max(-0.4, self._bend["pace"] + float(bend.get("pace", 0.0))))
                if fresh or bend:
                    self.wish.hear(fresh, self.mood.get("name"))
                    self.wish.tone(float(bend.get("tone", 0.0)))
            except Exception:
                log.info("duet: the guest's file could not feed the questions; it goes on without", exc_info=True)
                self.personal.known = {"name": name}
        # Baby, 2026-11-25: when it recognises someone it says hi and their name, at once. That one
        # greeting is wanted as it is; the question after it is made new from their file, whenever
        # the local model is free (it may be busy with something else for a few seconds).
        hi = "hi, %s." % name if name else ""
        self._welcome = {"name": name, "t": now}
        self._hold_until = now + 45.0
        if talking:
            self.used.discard(talk.norm(hi))
            self._say(hi, now)
        else:
            self._open = {"line": hi, "welcome": True, "t": now}

    def seen(self, arg: Any = None) -> None:
        """What the eyes make of the person, in words (never a picture): how they are dressed, their
        hair, their expression. Kept for the visit only and given to the local model as things it knows
        about the person; None when the room is empty."""
        if not isinstance(arg, dict):
            self.look = None
            return
        text = " ".join(str(arg.get("text") or "").split())[:200]
        mood = str(arg.get("expression") or "").strip().lower()[:20]
        old = self.look or {}
        self.look = {"text": text or old.get("text", ""), "expression": mood or old.get("expression", "")}
        if self.seen_store.enabled:                 # kept on the Pi in words only, until Dec 23 (terms section 9)
            self.seen_store.add(self.look["text"], self.look["expression"], visit=self.fed,
                                pid=self.person_id)
        try:                                  # how many people, and whether they are turned to it (if the eyes say)
            if arg.get("people_count") is not None:
                self.heads = max(0, int(arg["people_count"]))
            if arg.get("facing") is not None:
                self.facing = min(1.0, max(0.0, float(arg["facing"])))
        except (TypeError, ValueError):
            pass

    def _appearance(self) -> str:
        """What the eyes make of the person, for the local model. Baby, 2026-12-01: "make compliments
        based on what you see". So now and then (the first time it answers them, then every few answers)
        the model is asked for one warm, specific compliment on something they wear, made new each time.
        The eyes guess, and guess wrong: only clothes and colours, said lightly, never a body."""
        v = self.look or {}
        text, mood = v.get("text", "").rstrip(". "), v.get("expression", "")
        got = "; ".join(b for b in (text, (mood + " right now") if mood else "") if b)
        if not got:
            return ""
        self._look_n = n = getattr(self, "_look_n", 0) + 1
        if self.compliments and text and self._compliment_now(n):
            return ("(what you see of them, a quick impression that may be partly wrong: " + got + ". In this answer, "
                    "also give them one warm, specific compliment on a piece of clothing or a colour they wear, "
                    "in your own fresh words, lightly, in passing. Only use what is written here; invent nothing; "
                    "never remark on their body, face, hair, age or weight)")
        return ("(what you see of them, a quick impression that may be partly wrong; let it colour your tone, "
                "no need to mention it now: " + got + ")")

    def _learn_next(self, a: dict, text: str) -> dict | None:
        """The answer goes to the list of things the room would like to learn (infinite_jest/personal):
        it bends the body a little, decides whether the next question may go deeper, and hands back what
        to learn next. Right after someone has said who they are, that is their name and what it means."""
        t = self.personal
        if t is None:
            return None
        try:
            was = a.get("intent") or {"id": "hello", "depth": 0, "feeds": ["words", "mood"]}
            nudge = t.hear(was, text)
            bend = nudge.get("mood_bend") or {}
            self._bend["tone"] = min(0.6, max(-0.6, self._bend["tone"] + float(bend.get("tone", 0.0))))
            self._bend["pace"] = min(0.4, max(-0.4, self._bend["pace"] + float(bend.get("pace", 0.0))))
            new = [w for w in nudge.get("paint", []) if w not in self.motifs]
            self.motifs = (self.motifs + new)[-12:]
            if new or bend:                  # their image words and the bend choose rooms and colours (tags only)
                self.wish.hear(new, self.mood.get("name"))
                self.wish.tone(float(bend.get("tone", 0.0)))
            self._drift()
            first = next((i for i in t.intents if i["id"] == "name_meaning"), None)
            held, self._stay_hold = self._stay_hold, None
            if held is None:
                self._small_talk(t)
            if held is not None:             # it stayed with what they said: now the thing that was waiting
                nxt = held
            elif hasattr(t, "beats"):        # this question list makes its own way in: glad to meet you first, then the name
                nxt = t.next()
            elif was["id"] == "hello" and first is not None and "name_meaning" not in t.used and not t.known.get("name"):
                t.used.add("name_meaning")
                t.at_depth += 1
                nxt = first
            else:
                nxt = t.next()
            # Baby, 2026-12-01: "have the model pursue a bit more": when they gave it something, it stays
            # with that for a follow-up or two (the dial) before the next thing it wants to learn
            n = len(str(text).split())
            most = int(self.dials["stay"]) if getattr(self, "dials", None) is not None else 0
            if (nxt is not None and held is None and n >= 5 and self._stay_n < most and not self.words.closed
                    and not LiveWords.is_question(text) and self.rng.random() < (0.8 if self._stay_n == 0 else 0.45)):
                self._stay_hold, self._stay_n = nxt, self._stay_n + 1
                nxt = dict(was, kind="stay", seeds=[], question=True,
                           learn="more about what they just said: one detail of it, how it was, or why it matters to them")
            elif held is None:
                self._stay_n = 0
            self._intent = nxt
            return nxt
        except Exception:
            log.info("duet: the question list failed; it goes on without", exc_info=True)
            self._intent = None
            return None

    def _forget(self) -> None:
        """The visit is over: every word of theirs goes, also where it may sit inside a line of its own."""
        self.profile, self.echo, self._pending, self.asking = [], [], None, None
        self._stay_hold, self._stay_n = None, 0
        self._friend = False
        self._storm_met = False
        self._arc = None
        self.words.closed = False
        self.fare.cancel()
        self.fare.poem = None
        self._arc_forget()
        self.words.lines, self.words.questions, self.words.replies, self.words.said_back = [], [], {}, None
        self.used -= self._visit_words
        self._visit_words = set()
        self._bend, self.motifs, self._intent = {"tone": 0.0, "pace": 0.0}, [], None
        self.look = None
        self._welcome = None
        self.taker.forget()
        if self._think is not None and self._think.get("sent"):
            self.words.cancel()
        self._think = self._tx = self._turn_key = self._turn_learn = self._asked_intent = None
        self._heard = []
        self.room, self._room_out = {}, {}
        del self._room_events[:]
        self.heads, self.facing = 1, None
        self._look_n = 0
        room = getattr(self.hearing, "room", None)
        if room is not None:
            room.wipe()
        if self.personal is not None:
            self.personal.reset()
            self.personal.known = {}

    def _hello(self, now: float) -> None:
        """Someone said hi: the conversation in which it gets to know them begins."""
        self._cue_last = now
        self._hold_until = now + 45.0
        if self.tv == "flow" and self._open is None:
            if self.guest is not None and not self._named:  # nobody was named: this is someone it does not know,
                self._want_guest = None                     # and nothing from anyone's file is used for them
                self._apply_guest()
            # its answer was made by the local model while the room was alone; without one it turns
            # to them and listens (no stock sentence)
            self._open = {"line": self._fresh(self.words.openers) or "", "ask": True, "t": now}
            self.taker.turn = None                          # the hello itself is answered by the opening

    def _listen_for_hello(self, now: float, fresh: bool) -> None:
        """A voice while nobody is being talked to: a few seconds are turned into words, looked at
        for a greeting, and dropped.

        Turning sound into words takes two cores for seconds, so this has a strict budget (on
        2026-11-25 the room's own music set it off every 6 s and the whole show crawled): only a
        voice sets it off, never mere loudness; the clip is 6 s at most; and every check that finds
        no greeting doubles the pause before the next one (8 s up to 40 s) until a greeting is found."""
        c = self._cue
        eng = self.engine
        if c is None:
            if eng is not None and (getattr(eng, "blackout", False) or getattr(eng.machine.visit, "opted_out", False)):
                return
            onset = float(getattr(getattr(eng, "listen", None), "voice_t", -1e9)) if eng is not None else -1e9
            if onset <= self._spoke_until:
                self._cue_onset = max(self._cue_onset, onset)       # its own voice: not a visitor
            new = onset > self._cue_onset
            gap = min(40.0, 8.0 * 2 ** min(self._cue_misses, 3))
            if (new and self.tv == "flow" and self._open is None and now > self._spoke_until
                    and now - self._cue_last > 60.0 and now - self._cue_checked > gap
                    and not self.hearing.busy and self.hearing.available()):
                self._cue = {"at": max(now, onset + 2.5), "on": onset}
                self._cue_onset = onset
                self._cue_checked = now
            return
        if "sent" not in c:
            if now >= c["at"]:
                c["sent"] = True
                self.cue_checks += 1
                if not self.hearing.listen(min(6.0, max(4.0, now - c["on"] + 1.5)), lambda t, c=c: c.__setitem__("text", t)):
                    self._cue = None
        elif "text" in c:
            self._cue = None
            if GREETING.search(" " + str(c["text"]).lower() + " "):
                self._cue_misses = 0
                self._hello(now)
            else:
                self._cue_misses += 1
        elif now > c["at"] + 20.0:
            self._cue = None
            self._cue_misses += 1

    def _camera_covered(self):
        """The camera's picture for the pieces on the TV, with every face under a black block."""
        f = getattr(self.engine, "last_frame", None)
        if f is None or self._cam_cover is None:
            self._cam_seen = (None, None)
            return f
        now = time.monotonic()
        if now - self._cam_looked >= 1.0 and not self._cam_busy:    # look once a second, in a helper thread
            self._cam_looked, self._cam_busy = now, True

            def look(f=f):
                try:
                    self._cam_cover.frame(f, True)
                finally:
                    self._cam_busy = False
            threading.Thread(target=look, name="ij-cover", daemon=True).start()
        if now - self._cam_cover.looked_t > 3.0:        # not looked yet: nothing of the camera is shown
            return None
        if self._cam_seen[0] is not f:
            self._cam_seen = (f, self._cam_cover.frame(f, False))
        return self._cam_seen[1]

    def _lean_words(self) -> str:
        """How its body has moved since it woke, in words for its own thoughts (no visitor in them)."""
        out = []
        for key, up, down in (("dark", "heavier", "lighter"), ("warm", "warmer", "colder"),
                              ("pace", "more restless", "slower"), ("glitch", "less steady", "steadier")):
            dv = self.mood[key] - self.day_mood[key]
            if abs(dv) > 0.05:
                out.append(("much " if abs(dv) > 0.2 else "a little ") + (up if dv > 0 else down))
        return ", ".join(out)

    def _muse(self, now: float) -> None:
        """Alone, the room thinks. Every few minutes the local model gives it one private thought
        out of its mood, how visits have left its body and the thought before (one long dream).
        It is never said or shown. It colours the next conversation and turns the dream."""
        self._take_thought(self.back)                       # what it thought while someone was there
        if self.back.poem:                                  # a poem written while someone was there: kept, not said
            p, self.back.poem = self.back.poem, None
            self._write_poem(p)
        if self.attention > 0.2:
            self._empty_since = None
            self.words.poem = None                          # someone came in: the spoken poem was for the empty room
            self._muse_present(now)
            return
        if self.back.busy:
            self.back.cancel()
        if self.muse_every <= 0:
            return
        if self._empty_since is None:
            self._empty_since = now
        self._take_thought(self.words)
        self._muse_alone(now)

    def _muse_present(self, now: float) -> None:
        """Someone is there. In the model's idle moments between turns it goes on thinking and writing
        poems, silently (Baby, 2026-12-01: "can you also think and do poetry?"). These are written and
        saved, never said, and never in the way of a reply: the work starts only when the conversation
        is resting, and is cut off the moment the person speaks or the room needs the model."""
        if not self.think_present or (self.muse_every <= 0 and self.poem_every[1] <= 0):
            return
        # The models take turns (Baby, 2026-12-01, first rehearsal): while someone is there the small
        # model belongs to the conversation alone, so it never has to read the talk a second time. The
        # silent thinking and poems go on only where a background model has its own program.
        mind = self._url("mind") if self.mind_in_visit else self.words.url
        if mind == self.words.url and not self.share_small:
            if self.back.busy:
                self.back.cancel()
            return
        self.back.url = mind
        resting = (not self.words.busy and self._pending is None and not self.hearing.busy
                   and not self._voice_now() and now > self._spoke_until + 1.5 and self.tv != "hello"
                   and not (self.asking is not None and self.asking.get("text")))
        if not resting:
            if self.back.busy:
                self.back.cancel()                          # the conversation comes first, always
            return
        if self.back.busy:
            return
        if self.poem_every[1] > 0:
            if not self._next_quiet_poem:
                self._next_quiet_poem = now + self._poem_gap(now)
            if now >= self._next_quiet_poem:
                self._next_quiet_poem = now + self._poem_gap(now)
                self.back.recite(self.mood, self._lean_words(), self.fed, self.thoughts[-3:],
                                 avoid=self._poem_lines[-12:])
                return
        if self.muse_every > 0 and now - self._mused_present >= self.muse_present_every:
            self._mused_present = now
            faces = self.seen_store.recent(3, self.rng) if self.rng.random() < 0.5 else []
            self.back.muse(self.mood, self._lean_words(), self.fed, self.thoughts[-2:], seen=faces)

    def _write_poem(self, poem: list) -> None:
        """A poem written while someone was there: saved with the others, never said or shown."""
        lines = [x for x in poem if x and talk.norm(x) not in self.used and not talk.technical(x)]
        if not lines or len(lines) != len(poem):
            return
        for x in lines:
            self.used.add(talk.norm(x))
        self.poems += 1
        self.tally.add("poems")
        self._inner_last = ("poem", lines[0] if len(lines) == 1 else " / ".join(lines[:2]) + (" …" if len(lines) > 2 else ""))
        self._poem_lines = (self._poem_lines + lines)[-30:]
        self._keep_poem(lines, spoken=False)

    def _take_thought(self, w) -> None:
        got = w.thought
        if got and got != self._thought_seen and w.thought_drew_on_seen:
            # it thought about people it has seen: it may colour how it talks, but it is not kept in
            # thoughts.json and never reaches a poem (poems are saved and copied off the Pi)
            self._thought_seen = got
            w.thought, w.thought_drew_on_seen = None, False
            if not talk.technical(got):
                self._seen_thought = got
                self._inner_last, self.thought_count = ("thought", got), self.thought_count + 1
                self.tally.add("thoughts")
                self.mood["mind"] = got
                if self.wall is not None:
                    self.wall.jolt(0.6)
        elif got and got != self._thought_seen:
            self._thought_seen = got
            w.thought = None
            if talk.norm(got) not in {talk.norm(x) for x in self.thoughts} and not talk.technical(got):
                self.thoughts = (self.thoughts + [got])[-4:]
                self._inner_last, self.thought_count = ("thought", got), self.thought_count + 1
                self.tally.add("thoughts")
                self.mood["mind"] = got
                moods.keep_thoughts(self.thoughts_file, self.thoughts)
                if self.wall is not None:
                    self.wall.jolt(0.6)                     # the dream turns with the thought
                self.haunts = moods.add_haunt(self.haunts, 0.15, self.rng)   # and it becomes a place

    def _muse_alone(self, now: float) -> None:
        poem = self.words.poem
        if poem:
            self.words.poem = None
            self._recite(poem, now)
        poems_on = self.poem_every[1] > 0
        if poems_on and self._poem_asked and not self.words.busy:
            # the poem came (and was said) or nothing usable came: the next gap starts when the voice is done
            self._poem_asked = False
            self._next_poem = max(now, self._spoke_until) + self._poem_gap(now)
        if self.words.busy:
            return
        if poems_on and not self._poem_asked:
            if not self._next_poem:
                first = float(self.cfg.get("poem_first_s", 180.0))    # the first one after switching on comes soon
                self._next_poem = now + (min(first, self._poem_gap(now)) if first > 0 else self._poem_gap(now))
            if now >= self._next_poem and now >= self._spoke_until:     # never on top of its own voice
                self._poem_asked = True
                # only its own earlier poem lines as "do not repeat": nothing from any conversation goes in
                self.words.recite(self.mood, self._lean_words(), self.fed, self.thoughts[-3:],
                                  avoid=self._poem_lines[-12:])
                return
        if now - self._empty_since < self.muse_after:
            return
        if now - self._mused < self.muse_every:
            return
        self._mused = now
        faces = self.seen_store.recent(3, self.rng) if self.rng.random() < 0.5 else []
        self.words.muse(self.mood, self._lean_words(), self.fed, self.thoughts[-2:], seen=faces)

    def _poem_gap(self, now: float = 0.0) -> float:
        """Fully random (Baby, 2026-12-01). It falls into spells of random length (on average a
        quarter of an hour, but any length); in each spell the average gap is drawn anew, anywhere
        from seconds to hours, and every single gap is random around that (no rhythm, no minimum).
        So an hour can hold no poem or as many as the voice can say."""
        lo, hi = max(0.5, min(self.poem_every)), max(0.5, max(self.poem_every))
        if now >= self._spell_until or self._poem_rate <= 0:
            self._poem_rate = 1.0 / math.exp(self.rng.uniform(math.log(lo), math.log(hi)))
            self._spell_until = now + self.rng.expovariate(1.0 / 900.0)
        return self.rng.expovariate(self._poem_rate)

    def _keep_poem(self, lines: list, spoken: bool = True) -> None:
        """Append the poem to ~/poems/<date>.txt (the Pi's date; its clock may run behind, so the
        file also says which mood it was and the poem's number since start). Never anything else."""
        try:
            os.makedirs(self.poems_dir, exist_ok=True)
            day = datetime.date.today().isoformat()
            stamp = time.strftime("%H:%M")
            with open(os.path.join(self.poems_dir, f"{day}.txt"), "a", encoding="utf-8") as f:
                how = "" if spoken else " · written while someone was there, not said"
                f.write(f"— {stamp} · {self.mood.get('name', '')} · {self.poems}{how}\n" + "\n".join(lines) + "\n\n")
        except OSError:
            log.info("duet: could not keep the poem")

    def _recite(self, poem: list, now: float, strict: bool = True) -> bool:
        """Say a poem into the room: every line new, nothing about the machinery, never shown as a
        caption (the colours stay as they are). strict: one bad line drops the whole poem (its own
        poems into the empty room); the button says the lines that are good."""
        lines = [x for x in poem if x and talk.norm(x) not in self.used and not talk.technical(x)]
        if not lines or (strict and len(lines) != len(poem)):
            return False
        for x in lines:
            self.used.add(talk.norm(x))
        text = " ".join(x if x[-1] in ".?!," else x + "." for x in lines)
        self._say(text, now, show=False)
        self.poems += 1
        self.tally.add("poems")
        self._inner_last = ("poem", lines[0] if len(lines) == 1 else " / ".join(lines[:2]) + (" …" if len(lines) > 2 else ""))
        self._poem_lines = (self._poem_lines + lines)[-30:]
        if self.poem_on_screen > 0 and self.rng.random() < self.poem_on_screen:
            line = self.rng.choice(lines)
            self._shown_line = {"text": line, "t": now + 1.0 + 0.06 * len(text) * self.rng.random(),
                                "screen": self.rng.choice(("wall", "tv")), "x": self.rng.uniform(0.12, 0.6),
                                "y": self.rng.uniform(0.2, 0.75), "img": None}
        self._keep_poem(lines)
        if self.wall is not None:
            self.wall.jolt(0.4)
        return True

    def _digest(self) -> None:
        """They have left. The body stays where the visit put it; all that is noted is which way it
        went, so the room can tell the next one that someone was here (never who, never what)."""
        if self._entry is None:
            return
        self.fed += 1
        self.target = min(self.target, self.progress)     # the face stops growing the moment they go
        d = {k: self.mood[k] - self._entry[k] for k in self._entry}
        k = max(d, key=lambda x: abs(d[x]))
        if abs(d[k]) < 0.04:
            self.aftertaste = "someone was here before you. they left me as i was."
        else:
            self.aftertaste = talk.AFTERTASTE[(k, d[k] > 0)]
            # the visit leaves a place in the dream that it keeps going back to (subconscious)
            gone = max(0.0, time.time() - self._haunts_t) / 3600.0
            self.haunts = [[h[0], h[1] * 0.5 ** (gone / max(0.1, self.body_half_life))] for h in self.haunts]
            self._haunts_t = time.time()
            self.haunts = moods.add_haunt(self.haunts, 0.3 + 2.0 * sum(abs(v) for v in d.values()), self.rng)
        self._entry = None
        self._keep_body()

    def _keep_body(self) -> None:
        self._body_kept = self._last_now
        moods.keep_body(self.mood, self.day_mood, self.body_file, haunts=self.haunts)

    @staticmethod
    def _lines(g: dict | None) -> dict:
        out = {k: (list(v) if isinstance(v, list) else v) for k, v in GENERIC.items()}
        if g:
            name = str(g.get("name_spoken") or "").strip().split(" ")[0]       # first name only
            out["hello"] = f"hello, {name.lower()}." if name else "hello."
            if g.get("greeting"):
                out["greeting"] = str(g["greeting"])
            if g.get("address"):
                out["address"] = [str(x) for x in g["address"]] + ([str(g["personal_question"])]
                                                                 if g.get("personal_question") else [])
            if g.get("reveal"):
                out["reveal"] = [str(x) for x in g["reveal"]]
        try:
            from .visit import visible_text      # no artist names, no marks on any screen
            for k, v in list(out.items()):
                if isinstance(v, list):
                    out[k] = [visible_text(x) for x in v if visible_text(x)]
                elif isinstance(v, str):
                    out[k] = visible_text(v)
        except Exception:
            pass
        return out

    def reset(self) -> None:
        """Once, when it is switched on. Nothing in the show comes back here afterwards."""
        self.tv = "flow"             # flow (making, alone) | hello | face (with someone)
        self.tv_t = 0.0
        self.conversations = 0       # visits that got as far as a hello, since it was switched on (control page)
        self.attention = 0.0         # 0 alone .. 1 turned towards someone; falls slowly after they leave
        self.wake = 0.25             # wall energy
        self.tv_level = 0.4          # TV picture brightness
        self.progress = 0.0
        self.target = 0.0            # where the face is heading; it moves in bursts
        self.burst = 0.0             # 1 at a burst, fades over a few seconds (picture and music follow)
        self.bursts = 0
        self.caption = ""
        self.caption_t = 0.0
        self._last_heard = 0.0
        self._was_in = False
        self._wave = None            # the tide: (start, length, height)
        self._last_now = 0.0
        self.fed = 0                 # visitors it has taken in since it was switched on
        self.aftertaste = ""         # what the last one left, as a line for the next
        self._meal = {"motion": 0.0, "t": 0.0}
        self._entry = None
        self._new_visit()

    def _new_visit(self) -> None:
        """Someone new: the conversation starts over. The picture, the music and the body do not."""
        self.said: set = set()
        self._next_address = 0.0
        self._address_i = 0
        self._today_said = False
        self._taste_said = False
        self._visit_said: set = set()       # the guest file's lines: once per visit
        self.asking = None                  # the question it is waiting on: {"q", "from", "until", "voiced", "last"}
        self.profile: list = []             # this visit's conversation: (question, none|short|long, text or "")
        self.echo: list = []                # the visitor's own words, shown back on the TV (this visit only)
        self._echo_key = None               # the turn the last of those lines belongs to
        self._stay_hold, self._stay_n = None, 0   # the next thing to learn waits while it stays with what they said
        self._kept: dict | None = None      # an answer still being made while a sound interrupted (see _take_turns)
        self.listening = 0.0
        self.turns = 0
        self._asked_t = 0.0
        self._next_burst = 0.0
        self.target = self.progress
        self._meal = {"motion": 0.0, "t": 0.0}
        self._entry = {k: float(self.mood[k]) for k in ("dark", "pace", "warm", "glitch")} if hasattr(self, "mood") else None

    def start(self) -> None:
        self._started = True
        self.hearing.warm()
        for dr in [self.wall, self.glitch] + [f[1] for f in self._faces.values()]:
            if dr is not None:
                dr.start()

    def _talking(self, now: float, on: bool) -> None:
        """A flag file while it holds a turn, thinks or speaks (Mouth, 2026-12-01): the eyes' describer
        and the painter pause for it, so the conversation model has the processor. The file holds
        nothing but exists; it is refreshed every two seconds and anything older than 20 s is stale."""
        path = self._talk_flag
        if not path:
            return
        try:
            if on:
                if now - self._talk_flag_t >= 2.0:
                    self._talk_flag_t = now
                    with open(path, "w"):
                        pass
            elif self._talk_flag_t:
                self._talk_flag_t = 0.0
                if os.path.exists(path):
                    os.remove(path)
        except OSError:
            pass

    def stop(self) -> None:
        self._talking(0.0, False)
        self.tally.keep(force=True)
        for dr in [self.wall, self.glitch] + [f[1] for f in self._faces.values()]:
            if dr is not None:
                dr.stop()
        self._busy(False)

    # ---------------------------------------------------------- logic
    def _say(self, text: str | None, now: float, show: bool = True, pace: float | None = None,
             queued: bool = False) -> None:
        if not text or talk.technical(text):            # also lines from a guest file or the local model
            return
        self.used.add(talk.norm(text))
        self._visit_said.add(talk.norm(text))
        secs = 2.5 + 0.09 * len(text) * (pace or 1.1)
        if queued:                                      # it plays after the line still sounding
            secs += max(0.0, self._spoke_until - now - 2.5)
            if show and self.caption:
                text_shown = self.caption + " " + text
                self.caption, self.caption_t = text_shown, self.caption_t
                show = False
        self._spoke_until = now + secs
        if show:
            self.caption, self.caption_t = text, now
        if self.turn_taking and self.tv != "flow":         # (a poem into the empty room is no conversation)
            self.taker.spoke(text, now, secs)               # its voice is playing; a conversation is open
        room = getattr(self.hearing, "room", None)
        if room is not None:                                # the ears never take its own voice for a visitor
            room.own_voice(time.time(), time.time() + secs)
        eng = self.engine
        if eng is not None:
            paced = False
            if pace:                                        # an older sound program has no pace: plain then
                try:
                    import inspect
                    paced = "pace" in inspect.signature(eng.audio.say).parameters
                except (TypeError, ValueError, AttributeError):
                    paced = False
            if paced:
                plugins.call(eng.audio, "say", text, pace)
            else:
                plugins.call(eng.audio, "say", text)

    def update(self, state: dict, now: float) -> None:
        t0 = time.perf_counter()
        try:
            self._update(state, now)
        finally:
            self._profile("update", time.perf_counter() - t0)

    def _profile(self, key: str, spent: float) -> None:
        """Once a minute one line in the log says where the time of the picture loop goes."""
        p = self._prof
        p[key] += spent
        if key != "update":
            return
        p["n"] += 1
        p["hear"] += 1 if self.hearing.busy else 0
        p["think"] += 1 if self.words.busy else 0
        t = time.monotonic()
        if t - p["t"] >= 60.0 and p["n"]:
            n, dt = p["n"], t - p["t"]
            self.profile_line = ("%.1f loops/s; per loop: logic %.0f ms, tv %.0f ms, wall %.0f ms; ears busy %d%%, "
                                 "thinking %d%%; hello checks %d; wall net %.0f ms; clips %d" % (
                                     n / dt, p["update"] / n * 1000, p["tv"] / n * 1000, p["wall"] / n * 1000,
                                     100 * p["hear"] / n, 100 * p["think"] / n, self.cue_checks,
                                     getattr(self.wall, "ms", 0.0) or 0.0, len(self.glitch.clips)))
            log.info("profile: %s", self.profile_line)
            self._prof = {"t": t, "n": 0, "update": 0.0, "tv": 0.0, "wall": 0.0, "hear": 0.0, "think": 0.0}

    def _update(self, state: dict, now: float) -> None:
        """Called from the engine's tick with the fresh state (before audio and visuals get it)."""
        eng = self.engine
        m = eng.machine if eng is not None else None
        phase = state.get("phase", "idle")
        started = getattr(getattr(m, "visit", None), "started", None)
        in_room = phase in IN_ROOM
        t = (now - started) if (in_room or phase == "release") and started is not None else 0.0
        if in_room and not self._was_in:
            self._apply_guest()
            self._new_visit()
            self._feel_the_entrance()
            self._arc_enter(now)
            self._was_in = True
            if not self.exchange:
                self.words.ask(self.guest, self.mood, avoid=self._recent(), facts=self._facts())   # new lines, now
            self._asked_t = now
        dt = min(1.0, max(0.0, now - self._last_now)) if self._last_now else 0.0
        self._last_now = now
        pace = self._body("pace")
        self.material.update(self.wake)
        heard = float(state.get("heard", 0.0) or 0.0)
        motion = float((state.get("sensor") or {}).get("motion", 0.0) or 0.0)
        fresh = heard > 0.9 and now - self._last_heard > 1.0       # a new sound, not the tail of the last one
        if fresh:
            self._last_heard = now

        self._ears(now, in_room)
        if self.hello_cue and not self._ears_hello:         # (with the ears' sentences a hello comes as an event)
            self._listen_for_hello(now, fresh)
        # Baby, 2026-12-01: it starts the conversation itself, with a hello shortly after someone has
        # come in. Once per visit; not for someone only passing by (a short pause first); not when
        # they spoke first or it has just greeted someone by name (then it is talking already).
        if not in_room:
            self._greeted = False
        elif (self.greet_first and self.exchange and not self._greeted and self.tv == "flow" and self._open is None
                and t >= self.greet_after and self._welcome is None and not self._voice_now()
                and not getattr(getattr(m, "visit", None), "opted_out", False) and not getattr(eng, "blackout", False)):
            self._greeted = True
            self._hello(now)
            if self._open is not None and not self._open.get("line"):
                self._open["line"] = "hello."               # no greeting of its own was ready: the bare word
        if self.tv != "flow":
            self._greeted = True                            # they spoke first, or it knew them: never a second hello
        if (self.exchange and self.tv == "flow" and len(self.words.openers) < 3 and not self.words.busy
                and not self.hearing.busy and now - self._openers_t > 90.0):
            self._openers_t = now                           # alone: think of how to answer the next hello
            self.words.greetings(self._recent())
        if eng is not None and self._hold_until > getattr(eng, "hold_until", 0.0):
            eng.hold_until = self._hold_until               # spoken to or named: the visit is on
        if self._open is not None and now - self._open["t"] > 20.0:
            self._open = None

        if self._entry is not None and in_room and now - self._body_kept > 60.0:
            self._keep_body()                               # a restart mid-visit keeps what it had eaten
        # attention: it turns towards someone quickly and lets go of them slowly
        if in_room:
            self.attention += (1.0 - self.attention) * (1.0 - math.exp(-dt / 25.0))
        else:
            self.attention *= math.exp(-dt / self.digest_s)
        self.wake = 0.25 + 0.75 * self.attention
        if self.wall is not None:
            self.wall.speed = (0.12 + 0.55 * self.wake) * (0.7 + 0.6 * pace) * (0.6 + 0.9 * self.arc) \
                + 1.5 * heard + 1.2 * motion
            self.wall.scale = (0.8 + 0.5 * self.wake) * (0.85 + 0.3 * self._body("glitch"))
            # a heavy body broods: it keeps going back to the places visits left in it
            self.wall.pull = round((0.15 + 0.5 * self._body("dark")) * (1.0 - 0.6 * self.attention), 2)
            self.wall.haunts = tuple((int(a), round(float(b), 3)) for a, b in self.haunts)
            if fresh:
                self.wall.jolt(1.2)

        # the TV: always making; with someone there it greets them and a face begins
        prev = self.tv
        if in_room:
            if self.tv == "flow" and (self._open is not None or (self.start_on == "presence" and t >= self.tv_at)):
                self.tv = "hello"
                self.conversations += 1
                self.tally.add("conversations")
            elif self.tv == "hello" and now - self.tv_t >= 5.0:
                self.tv = "face"
        elif self.tv != "flow":
            if not self.exchange and self.tv == "face" and self.turns + self._address_i > 1:
                self._say(self._fresh([x for x in talk.PARTING]) , now)     # (older way only: a line when they go)
            self.tv = "flow"
            self._named = ""
            self._forget()
            self._digest()
        if self.tv != prev:
            self.tv_t = now
            if self.tv == "hello":
                o, self._open = self._open, None
                line = o["line"] if o else (self.lines["hello"] if not self.exchange else "")
                self._say(line, now)
                self._next_address = now + 9.0
                if o and o.get("welcome"):
                    self.used.discard(talk.norm(line))      # ("hi, name." may be said to them on every visit)
                self._pending = None
                self._opening = 0.0
                if o and o.get("ask") and not self.turn_taking:   # "who are you?": it listens for the answer
                    start = now + 1.0 + 0.075 * len(line)
                    self.asking = {"q": line, "from": start, "until": start + self.listen_s, "voiced": 0.0, "last": now}
                    self._address_i = max(self._address_i, 1)
            elif self.tv == "face":
                self._next_address = max(self._next_address, now + 6.0)
        self.tv_level = 0.4 + 0.6 * self.attention
        w = self._welcome                                   # named: the question from their file follows the hi
        if w is not None and self.tv != "flow" and self._pending is None:
            if now - w["t"] > 25.0 or self.guest is None:
                self._welcome = None
            elif self.words.welcome(w["name"], "; ".join(self._facts()[:6]), self._recent()) is not False:
                self._welcome = None
                self._pending = {"t": now}
        if self.turn_taking:
            if self.tv != "flow":
                self._take_turns(now)
            state["mouth"] = self.taker.state
        self._count(now)
        self._talking(now, self.turn_taking and self.taker.state in ("hold", "think", "speak")
                      or self.words.busy and self.tv != "flow")
        self._room(state, now, in_room)

        self.burst *= math.exp(-dt / 3.0)
        if self.tv == "face":
            # the face comes in bursts: nothing for a while, then a step at once. When it is all
            # there the visit does not end: it loses ground and finds it again, for as long as they stay.
            if self._next_burst <= 0.0:
                self._next_burst = now + max(1.0, self.face_at - self.tv_at - 5.0)
            if fresh:
                self._next_burst = max(now + 1.0, self._next_burst - 4.0)   # every sound brings the next step closer
            if now >= self._next_burst:
                if self.target >= 0.999:
                    self.target = self.rng.uniform(0.45, 0.8)
                else:
                    self.target = min(1.0, self.target + self.rng.uniform(0.07, 0.2))
                    if self.target > 0.93:
                        self.target = 1.0
                self.bursts += 1
                if not self.one:                      # "one": the face grows on smoothly, nothing jumps
                    self.burst = 1.0
                    self.collage.burst()
                    if self.face_dreamer is not None:
                        self.face_dreamer.jolt(0.8)
                lo, hi = self.burst_every
                k = (1.3 - 0.6 * pace) * (1.6 if self.target >= 0.999 else 1.0)
                self._next_burst = now + self.rng.uniform(lo, hi) * k
            self.progress += (self.target - self.progress) * (1.0 - math.exp(-dt / (12.0 if self.one else 0.7)))
            self._converse(now, dt)
            if not self.exchange and (len(self.words.lines) < 3 or len(self.words.questions) < 2) and not self.words.busy \
                    and now - self._asked_t > float(self.cfg.get("words_every_s", 40.0)):
                self.words.ask(self.guest, self.mood, keep=True, avoid=self._recent(), facts=self._facts())
                self._asked_t = now
        else:
            # nobody is being answered: the face sinks back into the pieces, slowly
            self.target *= math.exp(-dt / 90.0)
            self.progress += (self.target - self.progress) * (1.0 - math.exp(-dt / 3.0))
            if self.progress < 0.003:
                self.progress = self.target = 0.0
        if in_room:                                     # how they are with it feeds it
            self._meal["motion"] += (motion - self._meal["motion"]) * min(1.0, dt / 20.0)
            if now - self._meal["t"] > 5.0:
                self._meal["t"] = now
                self._drift()
        else:                                           # alone for hours, it drifts back towards its day (very slowly)
            k = 1.0 - 0.5 ** (dt / (3600.0 * max(0.1, self.body_half_life)))
            for key in ("dark", "pace", "warm", "glitch"):
                self.mood[key] += (self.day_mood[key] - self.mood[key]) * k
        self._muse(now)                                 # alone it thinks and speaks poems; with someone, silently
        if self.face is not None:
            self.face.progress = self.progress
        if phase == "idle":
            if self._was_in:
                self.profile, self.echo = [], []       # what they said is gone with them; the changed body stays
            self._was_in = False
            self._apply_guest()
        if getattr(eng, "last_frame", None) is None:
            self.collage.drop_camera()
        self._busy(in_room)                            # the painter pauses while someone is here
        showing = self.tv in ("hello", "face") or self.progress > 0.01
        if self.face_dreamer is not None:              # the face is only dreamt while some of it shows
            self.face_dreamer.active = showing
        self.material.quiet = self.attention < 0.1     # alone: the colours, hardly any footage
        if self.storm is not None:                     # the weather: storms come and go on their own
            if fresh and self.storm_level == 0.0:
                self.storm.nudge(now)                  # a loud moment brings the next storm a little closer
            if not self._storm_met and self.tv != "flow" and self._at_level3(now):
                self._arc_begin(now)                   # the talk has reached level 3 (see arc.py)
            own_storm = self.storm.level(now) if self.dials["storm_hourly"] > 0 else 0.0
            self.storm_level = self.weather_storm.step(now, own_storm)
        else:
            self.storm_level = self.weather_storm.step(now, 0.0)
        self.storm_level = min(1.0, self.storm_level * self.dials["storm_force"])
        own = 0.0
        if self._mel_plan is not None:
            self._mel_plan.level(now)                  # (plans the next stretch)
            own = 1.0 if self._mel_plan.start <= now <= self._mel_plan.end else 0.0
        # a storm pushes the melancholy down while it lasts: one fades into the other
        # (the mood colours it: a dark, warm body sinks deeper into it than a cold quick one)
        deep = min(1.0, 0.65 + 0.3 * self._body("dark") + 0.15 * self._body("warm"))
        self.mel_level = min(1.0, self.weather_mel.step(now, own) * deep * (1.0 - 0.7 * self.storm_level)
                             * self.dials["melancholy"])
        state["storm"] = round(self.storm_level, 3)    # the music follows these two (0 .. 1), both glide
        state["melancholy"] = round(self.mel_level, 3)
        self.glitch.rate = (self._body("glitch") * (0.1 + 0.9 * min(1.0, self.attention * 2.0)) * self._glitch_k
                            + self._storm_glitch * (0.7 + 0.6 * self._body("glitch")) * self.storm_level) * (1.0 - 0.8 * self.mel_level)
        if self.wall is not None and self.mel_level > 0.0:
            self.wall.speed *= 1.0 - 0.35 * self.mel_level     # melancholy: the picture moves slower, hardly a glitch
        self._buttons(now)
        self._mood_moves(now, in_room)
        self._mood_chaos(now, dt, in_room)
        self._undertones(now, dt, in_room)
        self._arc_tick(now, in_room)
        self._ending(now, in_room)
        if self.wall is not None:                      # while the face grows, the wall dreams a little slower (CPU)
            self.wall.fps = self.wall_fps * (0.6 if showing else 1.0)
            # with someone there the voice, the ears and the model need the CPU: the dreams rest longer
            # between pictures (they cross-fade, so they only morph more slowly)
            # A fixed budget for a four-core Pi: while it is making out words or thinking of an answer
            # (two cores each, never at once with the pictures), the dreams all but hold still.
            thinking = self.hearing.busy or self.words.busy
            self.wall.rest = 10.0 if thinking else 1.0 + 2.0 * min(1.0, self.attention * 2.0)
            if self.face_dreamer is not None:
                self.face_dreamer.rest = 3.0
                self.face_dreamer.active = showing and not thinking
            if self.attention < 0.1:                   # alone, hours on end: dream slowly and keep the Pi cool
                self.wall.fps = min(self.wall.fps, float(self.cfg.get("idle_fps", 2.5)))
        glitching = self.glitch.update(now, self.wake, tv_on=True)
        state["glitch"] = 1.0 if glitching else 0.0
        state["mood"] = dict(moods.for_state(self.mood), **{k: round(self._body(k), 3) for k in moods.BODY_KEYS})
        if self.choices["music"]:
            state["music"] = self.choices["music"]         # the music Baby chose on the engine page (live)

        # the sound follows the dream: in an empty room the network's picture leads the music
        if self.wall is not None and self.wall.cur is not None:
            e = self.wall.energy
            cx, cy = self.wall.centroid
            idle_drive = 0.12 + 0.35 * e
            state["intensity"] = round(float(state.get("intensity", 0.0)) * self.wake + idle_drive * (1 - self.wake), 3)
            steer = dict(state.get("steer") or {})
            steer["x"] = round(float(steer.get("x", 0.0)) * self.wake + cx * (1 - self.wake), 3)
            steer["y"] = round(float(steer.get("y", 0.0)) * self.wake + cy * (1 - self.wake), 3)
            state["steer"] = steer
        want_arc = self._tide(now, in_room)
        self.arc += (want_arc - self.arc) * min(1.0, dt / 2.0) if dt else 0.0
        a = self.attention
        state["intensity"] = round((0.15 + 0.25 * self.arc) * (1 - a) + (0.2 + 0.75 * self.arc) * a, 3)
        if self.tv == "flow":
            self.asking, self.listening = None, 0.0
        state["duet"] = {"tv": self.tv, "wake": round(self.wake, 3), "progress": round(self.progress, 3),
                         "burst": round(self.burst, 3), "arc": round(self.arc, 3),
                         "listening": 1 if self.listening else 0, "flow": 1, "attention": round(a, 3),
                         "storm": round(self.storm_level, 3), "melancholy": round(self.mel_level, 3)}
        state["words"] = []                       # no wall text in this show

    # ---------------------------------------------------------- talking
    def _recent(self) -> list[str]:
        return list(self.used)[-14:]

    def _facts(self) -> list[str]:
        if self.fork == "stranger":
            return self._learned()
        f = list(self.extra.get("facts") or [])
        self.rng.shuffle(f)
        return f[:3] + self._learned()[-2:]

    def _fresh(self, pool: list, once_per_visit: bool = False) -> str | None:
        """The first line in the pool that has not been said (it is taken out of the pool)."""
        seen = self._visit_said if once_per_visit else self.used
        while pool:
            line = pool.pop(0)
            if talk.norm(line) not in seen:
                return line
        return None

    def _statement(self) -> str | None:
        """Something new to say, never from a script and never in a set order: what the local
        model made of this person just now, else a line it puts together itself."""
        return (self._fresh(self.words.lines) or self._fresh(list(self.extra.get("lines") or []))
                or self.reserve.statement(self.used))

    def _question(self) -> str | None:
        return (self._fresh(self.words.questions) or self._fresh(list(self.extra.get("questions") or []))
                or self.reserve.question(self.used))

    def _voice_now(self) -> bool:
        ls = getattr(self.engine, "listen", None)
        return bool(ls is not None and (getattr(ls, "_voiced", False) or getattr(ls, "_loud", False)))

    def _converse(self, now: float, dt: float) -> None:
        """Its side of a conversation. It says something, then asks, then waits and listens.
        Nothing is recorded. Without the speech model (hear.py) it cannot understand words: it hears whether the
        visitor answers and for how long, answers that, and lets the local model think of what
        to say and ask next."""
        if self.turn_taking:
            return                                          # (the taker runs from _update, also in the hello)
        a = self.asking
        if a is not None:
            text = a.get("text", "")
            if now >= a["from"] or text:
                self.listening = 1.0
                if self._voice_now() and "hearing" not in a:
                    a["voiced"] += dt
                    a["last"] = now
                still = now - a["last"] <= self.answer_pause    # someone is speaking: never cut them off
                done = bool(text) or (a["voiced"] > 0.25 and not still) or (now >= a["until"] and not (a["voiced"] > 0.25 and still))
                if done and not text and "hearing" not in a and self.hearing.available() \
                        and (a["voiced"] > 0.1 or not a.get("heard_once")):
                    if self.hearing.busy and now < a["until"] + 20.0:
                        return                                  # the ears are busy: wait for them
                    # before it calls it silence, it has the words made out (on the Pi, a few seconds)
                    a["hearing"] = now
                    if self.hearing.listen(now - a["from"] + 1.0, lambda t, a=a: a.__setitem__("text", t) or a.__setitem__("got", True)):
                        return
                if "hearing" in a and not a.get("got") and now - a["hearing"] < 16.0 and self.hearing.busy:
                    return
                if done and self.exchange and not text:
                    if a["q"] and a.get("waits", 0) < 20:       # nobody answered: it is patient, the question stays open
                        a["waits"] = a.get("waits", 0) + 1
                        a["until"], a["voiced"] = now + self.listen_s, 0.0
                        a["from"] = now - 1.0                   # only new sound is made out next time
                        a.pop("hearing", None); a.pop("got", None)
                        a["heard_once"] = True
                    else:
                        self.asking, self.listening = None, 0.0
                    return
                if done:
                    kind = "none" if a["voiced"] < 0.25 else "short" if a["voiced"] < 2.5 else "long"
                    self._unanswered = self._unanswered + 1 if kind == "none" and not text else 0
                    if text:
                        kind = "long" if len(text.split()) > 4 else "short"
                        try:
                            from .visit import visible_text
                            shown = visible_text(text.lower())
                        except Exception:
                            shown = ""
                        if shown and (not self.echo or talk.norm(self.echo[-1]) != talk.norm(shown)):
                            self.echo = (self.echo + [shown])[-4:]
                    self.asking, self.listening = None, 0.0
                    self.turns += 1
                    self.profile.append((a["q"], kind, text))
                    self._drift()
                    shown = self.echo[-1] if text and self.echo else ""
                    if self.exchange:
                        # a real exchange: it answers what was said, with something made for it just
                        # now, and says nothing at all when nothing was said
                        if text:
                            pairs = [(q, t) for q, _k, t in self.profile if t]
                            self.words.mind = str(self.mood.get("mind") or "")
                            about = [x for x in ("; ".join(self._facts()[:6]) if self.guest and self._named else "",
                                                 self._appearance()) if x]
                            self.words.reply(pairs, "; ".join(about), self._recent(), learn=self._learn_next(a, text))
                            self._pending = {"t": now}
                            self._hold_until = max(self._hold_until, now + 35.0)
                        self._next_address = now
                        return
                    self._say((self.reserve.heard(shown, self.used) if shown else None)
                              or self._fresh(self.words.replies.pop(kind, [])) or self.reserve.reply(kind, self.used), now)
                    self.words.answer(a["q"], kind, self.guest, self.mood, avoid=self._recent(), text=text,
                                      learned=self._learned()[:-1])
                    if kind != "none":
                        self._next_burst = max(now + 1.0, self._next_burst - 6.0)   # an answer brings the face on
                    self._next_address = now + self.address_every * 0.6
            return
        if self.exchange:
            if getattr(getattr(getattr(self.engine, "machine", None), "visit", None), "opted_out", False):
                self._pending = None                            # they opted out: not another word
                return
            self._exchange(now)
            return
        if self._unanswered >= self.quiet_after > 0:           # nobody answers: it does not talk to itself
            if not self._voice_now():
                return
            self._unanswered, self._next_address = 0, now + 2.5
        if now < self._next_address:
            return
        # no set order: mostly it asks (it wants to know them), sometimes it gives something of itself
        ask = self.rng.random() < (0.75 if self.fork == "stranger" else 0.6) and not self._last_was_q
        if self._last_was_q:
            ask = self.rng.random() < 0.5
        self._last_was_q = ask
        line = self._question() if ask else self._statement()
        if line:
            self._say(line, now)
            if ask:
                start = now + 1.0 + 0.075 * len(line)           # not while it is still speaking itself
                self.asking = {"q": line, "from": start, "until": start + self.listen_s, "voiced": 0.0, "last": now}
        self._address_i += 1
        self._next_address = now + self.address_every

    def _exchange(self, now: float) -> None:
        """Its turn in a real conversation. It never muses into the room: it answers what the person
        said, asks on from there, and otherwise stays silent and keeps an ear open."""
        def listen(q: str, after: float) -> None:
            self.asking = {"q": q, "from": after, "until": after + self.listen_s, "voiced": 0.0, "last": now}
        p = self._pending
        if p is not None:
            if self.words.busy and now - p["t"] < self.reply_wait:
                return                                          # still thinking about what they said
            self._pending = None
            said = self.words.said_back if not self.words.busy else None
            self.words.said_back = None
            if said and talk.norm(said) not in self.used and not talk.technical(said):
                self._say(said, now)
                self._visit_words.add(talk.norm(said))
                listen(said, now + 1.0 + 0.075 * len(said))
                if self._intent is not None:
                    self.asking["intent"] = self._intent
            else:                                               # nothing good came: silence, and an open ear
                listen("", now)
            return
        if self._voice_now() and now > self._spoke_until:       # they speak without being asked: it listens
            listen("", now - 0.5)

    # ------------------------------------------------------------ turn-taking (Mouth) and the ears
    def _on_mic(self, audio: Any, now: float) -> None:
        """Every microphone reading, at the microphone's rate: is someone speaking? Only a voice
        counts, never mere loudness (the room's own music is loud)."""
        if not self.turn_taking or not isinstance(audio, dict):
            return
        T = self.taker
        if now < T.own_until and not self.barge_in:
            return                                          # its own voice in the mic is not an interruption
        T.on_voice(bool(audio.get("voiced")), now, float(audio.get("level") or 0.0))
        if self.tv == "flow" and self._open is None:
            T.turn = None                                   # nobody is being talked with: nothing to answer

    def _ears(self, now: float, in_room: bool) -> None:
        """What the ears' sentence listening (hear.RoomEars) has for the loop: a hello, and the words
        of each sentence as it ends. Words stay in memory for the visit."""
        room = getattr(self.hearing, "room", None)
        if room is None:
            return
        eng = self.engine
        quiet = eng is not None and (getattr(eng, "blackout", False)
                                     or getattr(getattr(eng.machine, "visit", None), "opted_out", False))
        room.present = not quiet                            # a voice in the room is someone in the room
        self._ears_hello = bool(room.connected and room.vad)
        if self._turn_cfg == "auto" and self.exchange and self.tv == "flow" and self._open is None:
            self.turn_taking = self._ears_hello             # (never switched in the middle of a conversation)
        ep = time.time() - now                              # the ears keep epoch time, the show its own clock
        while self._room_events:                            # appended by a helper thread: taken one by one
            ev = self._room_events.pop(0)
            kind = ev.get("event")
            self._room_push = True
            self._room_event = kind
            if quiet:
                continue
            if kind == "final":
                tr = ev.get("transcript") or {}
                if tr.get("final"):
                    self._heard = (self._heard + [(float(tr.get("t0", 0.0)) - ep, float(tr.get("t", 0.0)) - ep,
                                                   str(tr["final"]))])[-12:]
                    self._wish_for_a_poem(str(tr["final"]))
                    a = self.asking                         # (without turn-taking: a sentence that ends while
                    if a is not None and not a.get("text") and float(tr.get("t", 0.0)) - ep >= a["from"] - 1.0:
                        a["text"], a["got"] = str(tr["final"]).rstrip(".?!"), True   # it waits is the answer)
            elif kind == "greeting":
                if self.hello_cue and self.tv == "flow" and self._open is None and now > self._spoke_until \
                        and now - self._cue_last > 20.0:
                    self.room_greetings += 1
                    self._hello(now)

    def _mouth_attention(self, now: float) -> float:
        """How much they are turned to it, 0..1: what the eyes say if they say it; else someone who
        spoke to it in the last while is turned to it; else how long they have been there."""
        if self.facing is not None:
            return self.facing
        return 1.0 if now < self._hold_until else self.attention

    def _crosstalk(self) -> bool:
        return self.heads >= 2 and self.facing is not None and self.facing < 0.3 and self.taker.voice

    def _take_turns(self, now: float) -> None:
        """Its side of the conversation, decided by the taker: it listens by default, has the words
        of a turn made, has an answer made, and says it when the person has finished. It never fills
        a pause and never says why it is quiet."""
        T = self.taker
        T.set_orientation(self._mouth_attention(now), self.heads, self._crosstalk())
        if getattr(getattr(getattr(self.engine, "machine", None), "visit", None), "opted_out", False):
            self._pending = None
            return
        more = getattr(self, "_more", None)
        if more is not None:                                # the second half of a streamed reply
            if T.turn is not None or T.voice or T.state not in ("speak", "listen"):
                self._more = None                           # they began to speak: it lets it go
            elif T.state == "speak" or now < T.own_until + 0.5:
                self._more = None
                self._say(more["text"], now, queued=True)
                self._visit_words.add(talk.norm(more["text"]))
            else:
                self._more = None
        p = self._pending                                   # a greeting by name, or a new question, on its way
        if p is not None and not (self.words.busy and now - p["t"] < self.reply_wait):
            self._pending = None
            said = self.words.said_back if not self.words.busy else None
            self.words.said_back = None
            quiet = T.turn is None and not T.voice and now >= T.own_until
            if said and talk.norm(said) not in self.used and not talk.technical(said) and (quiet or not p.get("fresh")) \
                    and (not p.get("fresh") or T.attention >= T.cfg.quiet_attention):
                self._say(said, now)
                self._visit_words.add(talk.norm(said))
                self._asked_intent = self._intent
        kp = self._kept
        if kp is not None and (now - kp["kept_at"] > 10.0 or (T.turn is None and not T.voice)):
            self._kept = None                               # nothing came of it: the answer is let go
            self.words.cancel()
            self.words.said_back = self.words.said_first = None
        for a in T.tick(now):
            kind = a[0]
            if kind == "transcribe":
                self._tx = {"id": a[3], "t0": a[1], "t1": a[2], "at": now}
            elif kind == "think":
                kp, self._kept = self._kept, None
                dn, self._done = getattr(self, "_done", None), None
                if (dn is not None and kp is None and T.turn is not None and dn["key"] == T.turn.start and a[2]
                        and dn["said"] == talk.norm(a[2][-1][1]) and (self._arc or {}).get("stage") != "storm"):
                    self._done = dn                         # made already for exactly these words: not made again
                    T.reply(a[1], dn["reply"])
                    continue
                if kp is not None:
                    was = kp["dialogue"][-1][1] if kp["dialogue"] else ""
                    is_ = a[2][-1][1] if a[2] else ""
                    if talk.norm(was) == talk.norm(is_) and (self._arc or {}).get("stage") != "storm":
                        # a cough, a chair, the music: the words are the same, so the answer that was
                        # already on its way is the answer (it is not made a second time)
                        self._think = dict(kp, id=a[1])
                        if kp.get("first"):
                            T.reply(a[1], kp["first"])
                        continue
                    self.words.cancel()
                    self.words.said_back = self.words.said_first = None
                if self._think is not None and self._think.get("sent"):
                    self.words.cancel()
                if self._deep_job is not None or self.deep.busy:
                    self.deep.cancel()
                    self._deep_job = None
                if (self._arc or {}).get("stage") == "storm":    # the storm: no input, only output
                    self._think = None
                    T.reply(a[1], "")
                    continue
                self._think = {"id": a[1], "dialogue": list(a[2]), "max": int(a[3]), "t": now}
            elif kind == "cancel":
                if self._deep_job is not None and self._deep_job["id"] == a[1]:
                    self.deep.cancel()
                    self._deep_job = None
                if self._think is not None and self._think["id"] == a[1]:
                    k0 = self._think
                    if k0.get("sent") and not k0.get("big") and T.voice and self.words.busy:
                        self._kept = dict(k0, kept_at=now)  # they may only have made a sound: it goes on for now
                    elif k0.get("sent"):
                        self.words.cancel()
                        if k0.get("big"):
                            self.deep.cancel()
                    self._think = None
            elif kind == "speak":
                self._say(a[1], now, pace=float(a[2]) * self._stage_pace())
                self._visit_words.add(talk.norm(a[1]))
                self._asked_intent = self._intent
                self._next_burst = max(now + 1.0, self._next_burst - 6.0)   # an exchange brings the face on
            elif kind == "stop_voice":
                plugins.call(getattr(self.engine, "audio", None), "stop_voice")
                self._spoke_until = now
                room = getattr(self.hearing, "room", None)
                if room is not None and room._own:
                    room._own[-1] = (room._own[-1][0], time.time())
            elif kind == "ask_fresh":
                if (not self.words.busy and self._pending is None and self._think is None and self._deep_job is None
                        and (self._arc or {}).get("stage") not in ("storm", "melancholy", "poem", "bye")):
                    q, self._under_q = self._under_q, ""
                    if q and talk.norm(q) not in self.used and not talk.technical(q):
                        self._say(q, now)                   # the larger mind had a question ready: no wait at all
                        self._visit_words.add(talk.norm(q))
                        continue
                    nxt = None
                    try:
                        nxt = self.personal.next() if self.personal is not None else None
                    except Exception:
                        nxt = None
                    self._intent = nxt
                    about = [x for x in ("; ".join(self._facts()[:6]) if self.guest and self._named else "",
                                         self._appearance()) if x]
                    if self.words.another(T.dialogue, "; ".join(about), self._recent(), learn=nxt, limit=int(a[1])):
                        self._pending = {"t": now, "fresh": True}
        self._words_for_turn(now)
        self._answer_for_turn(now)
        self._deep_for_turn(now)

    def _words_for_turn(self, now: float) -> None:
        """The taker asked for the words of a stretch of sound. With the ears' sentences they are
        already being made, one sentence at a time; otherwise the stretch is turned into words now."""
        x = self._tx
        if x is None:
            return
        T = self.taker
        if T.turn is None or T.turn.tx_id != x["id"]:
            self._tx = None                                 # they went on talking: asked again when they stop
            return
        if self._ears_hello:
            room = self.hearing.room
            got = [w for t0, t1, w in self._heard if t1 >= x["t0"] - 0.5]
            busy = bool(room.state().get("transcribing"))
            if (got and not busy and now - x["at"] > 0.4) or now - x["at"] > 12.0 or (not got and not busy and now - x["at"] > 2.5):
                self._tx = None
                T.on_transcript(" ".join(got), now, x["id"])
            return
        if "sent" not in x:
            if not self.hearing.available():
                self._tx = None
                T.on_transcript("", now, x["id"])
            elif self.hearing.listen(max(1.0, now - x["t0"] + 0.3), lambda t, x=x: x.__setitem__("text", t)):
                x["sent"] = now
            elif now - x["at"] > 10.0:
                self._tx = None
                T.on_transcript("", now, x["id"])
        elif "text" in x or now - x["sent"] > 20.0:
            self._tx = None
            T.on_transcript(str(x.get("text") or ""), now, x["id"])

    def _answer_for_turn(self, now: float) -> None:
        """The taker asked for an answer to what the person has said so far. The local model makes
        it; if they go on talking it is cancelled and made again for the whole turn."""
        k = self._think
        if k is None:
            return
        T = self.taker
        if not k.get("sent"):
            if self.words.busy and self._pending is None and getattr(self.words, "front_now", "reply") != "reply":
                self.words.cancel()                         # a thought of its own, a hello in stock: the answer comes first
            if self.words.busy or self._pending is not None:
                return                                      # the model is busy: asked as soon as it is free
            said = k["dialogue"][-1][1] if k["dialogue"] else ""
            tr = T.turn
            key = tr.start if tr is not None else now
            kind = "long" if len(said.split()) > 4 else "short"
            q = next((t for who, t in reversed(k["dialogue"][:-1]) if who == "room"), "")
            same = key == self._turn_key and bool(self.profile)
            if same:                                        # the same turn, now with more words
                self.profile[-1] = (q, kind, said)
                learn = self._turn_learn
            else:
                self._turn_key = key
                self.turns += 1
                self.profile.append((q, kind, said))
                learn = self._turn_learn = self._learn_next({"intent": self._asked_intent}, said)
            try:
                from .visit import visible_text
                shown = visible_text(said.lower())
            except Exception:
                shown = ""
            if shown:
                # one turn is one line on the screen: made again with more words it replaces its line
                # (Baby, 2026-12-01, first rehearsal: "what is being said is written 2-3 times")
                if same and self.echo and self._echo_key == key:
                    self.echo[-1] = shown
                elif not self.echo or talk.norm(self.echo[-1]) != talk.norm(shown):
                    self.echo = (self.echo + [shown])[-4:]
                self._echo_key = key
            self._drift()
            self._hold_until = max(self._hold_until, now + 45.0)
            about = [x for x in ("; ".join(self._facts()[:6]) if self.guest and self._named else "",
                                 self._appearance()) if x]
            self.words.mind = "; ".join(x for x in (str(self.mood.get("mind") or ""), self._feeling()) if x)
            lim = int(max(6, min(k["max"], self.dials["answer_words"]) * self._stage_words()))
            self.words.hint = self._whisper_hint(learn)
            self.words.stage = self.deep.stage = self._stage_voice()
            if self._route(said, LiveWords.is_question(said)) == "big":
                # the small model says its first few words at once; the larger one makes what follows.
                # They take turns (Baby, 2026-12-01: "both language models working simultaneously
                # versus them interchanging"): the larger one starts when the small one is done.
                if self.words.react(k["dialogue"]):
                    k["sent"], k["big"] = now, True
                    k["deep"] = ("; ".join(about), self._recent(), learn)
                    return
            if self.words.reply([], "; ".join(about), self._recent(), learn=learn, dialogue=k["dialogue"], limit=lim):
                k["sent"] = now
            return
        first = self.words.said_first
        if first and not k.get("first"):                    # its first sentence is there: it need not wait
            self.words.said_first = None
            if talk.norm(first) not in self.used and not talk.technical(first):
                k["first"] = first
                T.reply(k["id"], first)
        if not self.words.busy:
            said_back, self.words.said_back = self.words.said_back, None
            self._think = None
            ok = bool(said_back) and talk.norm(said_back) not in self.used and not talk.technical(said_back)
            if k.get("big"):                                # what follows comes from the larger model (arc.py)
                ab, rec, learn = k.get("deep") or ("", [], None)
                self.deep.url, self.deep.mind = self.big_url, self.words.mind
                self.deep.closed = self.words.closed
                if self.deep.reply([], ab, rec, learn=learn, dialogue=k["dialogue"], limit=0, after_reaction=True):
                    self._deep_job = {"id": k["id"], "t": now}
                if not k.get("first"):
                    first = (re.split(r"(?<=[.?!])\s+", said_back)[0] if ok else "")
                    if first:
                        T.reply(k["id"], first)
                return
            if k.get("first"):                              # the rest follows what was already said
                rest = said_back[len(k["first"]):].strip() if ok and said_back.startswith(k["first"]) else ""
                self._more = {"text": rest, "id": k["id"]} if rest and not talk.technical(rest) else None
                return
            if ok and T.turn is not None and k["dialogue"]:
                self._done = {"key": T.turn.start, "said": talk.norm(k["dialogue"][-1][1]), "reply": said_back}
            T.reply(k["id"], said_back if ok else "")       # nothing good: it stays quiet, with an open ear

    def _room(self, state: dict, now: float, in_room: bool) -> None:
        """One picture of the room for every part (Ears' design, 2026-12-01): who speaks, what was
        just said, who is there, what the mouth is doing. Built once a second and at once when the
        ears report something. The words themselves stay inside this program (self.room_now): what
        goes out with the state (to the pages and the phone) has only their count."""
        if now - self._room_t < 1.0 and not self._room_push and self.room:
            state["room"] = self._room_out
            return
        self._room_t = now
        room = getattr(self.hearing, "room", None)
        try:
            r = room.state() if room is not None else {}
        except Exception:
            r = {}
        ep = time.time() - now
        look = self.look or {}
        pres = getattr(self.engine, "presence", None)
        r.update({"t": round(time.time(), 3), "phase": state.get("phase"), "in_room": in_room,
                  "present": bool(getattr(pres, "present", in_room)), "event": getattr(self, "_room_event", None),
                  "people_count": self.heads if in_room else 0, "facing": self.facing,
                  "attention": round(self._mouth_attention(now), 2),
                  "people_talking_to_each_other": self._crosstalk(),
                  "seen": {"text": look.get("text", ""), "expression": look.get("expression", "")} if look else None,
                  "mouth": self.taker.state if self.turn_taking else None,
                  "own_voice_until": max(float(r.get("own_voice_until") or 0.0), self._spoke_until + ep)})
        self.room = r
        self._room_event = None

        def bare(t):
            return {k: v for k, v in t.items() if k != "final"} if isinstance(t, dict) else None
        out = dict(r, transcript=bare(r.get("transcript")), seen={"expression": look.get("expression", "")} if look else None)
        out.pop("recent", None)                             # never the words: only that there were some
        self._room_out = out
        state["room"] = out
        if self._room_push:                                 # something happened: the state goes out now
            self._room_push = False
            if self.engine is not None and hasattr(self.engine, "_last_state_emit"):
                self.engine._last_state_emit = -1e9

    def _tide(self, now: float, in_room: bool) -> float:
        """The long wave everything rides on: it builds slowly, peaks, falls away, and builds
        again, each time for a different length and to a different height."""
        if self._wave is None or now >= self._wave[0] + self._wave[1]:
            k = 1.3 - 0.6 * self._body("pace")
            self._wave = (now, self.rng.uniform(150.0, 330.0) * k, self.rng.uniform(0.7, 1.0))
        t0, length, height = self._wave
        x = (now - t0) / length
        if x < 0.62:
            y = 0.08 + 0.92 * (x / 0.62) ** 1.6
        elif x < 0.78:
            y = 1.0
        elif x < 0.9:
            y = 1.0 - 0.92 * ((x - 0.78) / 0.12) ** 0.7
        else:
            y = 0.08
        return y * height * (0.4 + 0.6 * self.attention)      # alone, the same tide, lower

    def _busy(self, on: bool) -> None:
        """While the face grows, the background painter pauses (it watches this file)."""
        if on == self._busy_on:
            return
        self._busy_on = on
        try:
            if on:
                open(self.busy_file, "w").close()
            elif os.path.exists(self.busy_file):
                os.remove(self.busy_file)
        except OSError:
            pass

    # ---------------------------------------------------------- drawing
    def _draw_poem_line(self, surf, now: float, screen: str) -> None:
        """One line of a poem, faint, in the room's own colour: it comes up out of the picture over a
        few seconds, drifts, and dissolves (never a block of text, never on both screens)."""
        p = self._shown_line
        if p is None or p["screen"] != screen or now < p["t"]:
            return
        storm = bool(p.get("storm"))        # a phrase out of the storm: quicker, and also with someone there
        age, life = now - p["t"], (6.0 if storm else 14.0)
        if age > life or (self.attention > 0.2 and not storm):
            self._shown_line = None
            return
        import pygame
        w, h = surf.get_size()
        if p["img"] is None or p["img"].get_height() != int(h * 0.05):
            tint = self.mood["tint"]
            col = tuple(int(min(255, 175 * c)) for c in tint)
            p["img"] = self._font(int(h * 0.05)).render(p["text"], True, col)
        env = min(1.0, age / (1.2 if storm else 4.0)) * min(1.0, (life - age) / (2.0 if storm else 5.0))
        img = p["img"]
        img.set_alpha(int(255 * (0.55 if storm else 0.32) * env))
        x = int(p["x"] * w) - int(img.get_width() * 0.2)
        y = int(p["y"] * h - age * h * 0.006)
        surf.blit(img, (max(8, min(w - img.get_width() - 8, x)), y), special_flags=0)

    def _font(self, px: int):
        import pygame
        f = self._fonts.get(px)
        if f is None:
            f = self._fonts[px] = pygame.font.Font(None, px)
        return f

    def _grains(self, size):
        import pygame
        if not self._grain or self._grain[0].get_size() != size:
            self._grain = []
            rng = np.random.default_rng(7)
            for _ in range(6):
                n = rng.integers(0, 22, (size[0], size[1]), dtype=np.uint8)
                a = np.repeat(n[:, :, None], 3, axis=2)
                self._grain.append(pygame.surfarray.make_surface(a))
        return self._grain

    def _vig(self, size):
        import pygame
        v = self._vignette.get(size)
        if v is None:
            w, h = size
            ys, xs = np.mgrid[0:h, 0:w]
            r = np.sqrt(((xs - w / 2) / (w / 2)) ** 2 + ((ys - h / 2) / (h / 2)) ** 2)
            k = np.clip(1.25 - r * 1.25, 0, 1) ** 1.3        # round, black at the edges
            a = (np.repeat(k.T[:, :, None], 3, axis=2) * 255).astype(np.uint8)
            v = self._vignette[size] = pygame.surfarray.make_surface(a)
        return v

    def _camera_face(self):
        """A stranger's face: what the camera sees now, coarse at first and clearer with every burst.
        Nothing is kept: each frame replaces the last, and the wipe clears it."""
        f = getattr(self.engine, "last_frame", None)
        if f is None or f.ndim != 3 or min(f.shape[:2]) < 16:
            return None
        h, w = f.shape[:2]
        side = min(h, w)
        f = f[(h - side) // 2:(h - side) // 2 + side, (w - side) // 2:(w - side) // 2 + side, :3]
        n = int(6 + 122 * min(1.0, self.progress) ** 1.5)        # 6x6 blocks .. 128x128
        idx = (np.arange(n) * side / n).astype(int)
        small = f[idx][:, idx]
        up = (np.arange(128) * n / 128).astype(int)
        return small[up][:, up]

    def _hole(self, size, k: float):
        """A dark place in the middle of the pieces for the face to stand in (deeper as it forms)."""
        import pygame
        key = (size, int(k * 8))
        v = self._holes.get(key)
        if v is None:
            w, h = size
            ys, xs = np.mgrid[0:h, 0:w]
            r = np.sqrt(((xs - w / 2) / (w / 2)) ** 2 + ((ys - h / 2) / (h / 2)) ** 2)
            m = 1.0 - np.clip(1.15 - r * 1.25, 0, 1) ** 0.8 * (key[1] / 8.0)
            a = (np.repeat(m.T[:, :, None], 3, axis=2) * 255).astype(np.uint8)
            v = self._holes[key] = pygame.surfarray.make_surface(a)
        return v

    def draw_wall(self, surf, now: float) -> None:
        t0 = time.perf_counter()
        try:
            self._draw_wall(surf, now)
            self._pale(surf)
            self._draw_said(surf, now)
        finally:
            self._prof["wall"] += time.perf_counter() - t0

    def _draw_said(self, surf, now: float) -> None:
        """What it says, to read in the projection (Baby, 2026-12-01: "i'd love to read also what the
        pi is saying ... in the projection"). Small and quiet, low on the wall, one grey, typed as it
        speaks; it stays while the voice sounds and a little after, then fades. Its own words only."""
        if not self.wall_words or not self.caption:
            return
        age = now - self.caption_t
        until = max(self.caption_t + 9.0, self._spoke_until + 3.0)
        if age < 0 or now > until + 2.0:
            return
        w, h = surf.get_size()
        f = self._font(max(12, int(h * self.wall_words_size)))
        shown = self.caption[: int(age * 18) + 1]
        lines, line = [], ""
        for word in shown.split(" "):
            if line and f.size(line + " " + word)[0] > w * 0.72:
                lines.append(line)
                line = word
            else:
                line = (line + " " + word) if line else word
        lines = (lines + [line])[-3:]
        alpha = int(190 * max(0.0, min(1.0, (until + 2.0 - now) / 2.0)))
        y = int(h * 0.90) - (len(lines) - 1) * f.get_linesize()
        for t in lines:
            img = f.render(t, True, (196, 194, 188))
            img.set_alpha(alpha)
            surf.blit(img, ((w - img.get_width()) // 2, y))
            y += f.get_linesize()

    def _pale(self, surf) -> None:
        """Melancholy: the picture grows paler, washed out, as far as the melancholy has come."""
        if self.mel_level <= 0.02:
            return
        import pygame
        size = surf.get_size()
        veil = self._veils.get(size)
        if veil is None:
            veil = self._veils[size] = pygame.Surface(size)
            veil.fill((158, 160, 166))
        veil.set_alpha(int(78 * self.mel_level))
        surf.blit(veil, (0, 0))

    def _draw_wall(self, surf, now: float) -> None:
        import pygame
        w, h = surf.get_size()
        img = self.wall.frame(now) if self.wall is not None else None
        if img is None:
            surf.fill((0, 0, 0))
            return
        if self.mono > 0:                                # one colour, its light and dark, slowly drifting
            img = self._rooms_layer.duotone(img, self._hue(now), self.mono)
        s = pygame.surfarray.make_surface(img.swapaxes(0, 1))
        st = self.engine.state if self.engine is not None else {}
        steer = st.get("steer") or {}
        zoom = 1.06 + 0.06 * self.wake
        sw, sh = int(w * zoom), int(h * zoom)
        big = pygame.transform.smoothscale(s, (sw, sh))
        ox = int((sw - w) / 2 * (1 + float(steer.get("x", 0.0)) * self.wake * 0.9))
        oy = int((sh - h) / 2 * (1 + float(steer.get("y", 0.0)) * self.wake * 0.9))
        if self._fb is None or self._fb.get_size() != (w, h):
            self._fb = pygame.Surface((w, h))
            self._fb.fill((0, 0, 0))
        for L, la in self.material.room_layers():           # the held rooms, each on its own slow path
            if la <= 0.01:
                continue
            rw, rh = int(sw * 1.14), int(sh * 1.14)
            if L["surf"] is None or L["size"] != (rw, rh):     # scaled and tinted once, then only moved
                f = np.clip(L["img"].astype(np.float32) * np.array(L["tint"], np.float32), 0, 255).astype(np.uint8)
                L["surf"] = pygame.transform.smoothscale(pygame.surfarray.make_surface(f.swapaxes(0, 1)), (rw, rh))
                L["size"] = (rw, rh)
            prog = min(1.0, (time.monotonic() - L["t0"]) / L["dur"])
            dx = int((rw - sw) / 2 * (1 + 0.9 * L["pan"][0] * (2 * prog - 1)))
            dy = int((rh - sh) / 2 * (1 + 0.9 * L["pan"][1] * (2 * prog - 1)))
            L["surf"].set_alpha(int(255 * la))
            big.blit(L["surf"], (-dx, -dy))
        a = self.material.alpha()
        if a > 0.0:
            kind, m = self.material.frame()
            if m is not None:
                f = m.astype(np.float32)
                if kind == "footage":                         # a memory: faded colour, a little warm
                    clear = self.material.clear                # some are more readable: more of their own colour
                    g = f.mean(axis=2, keepdims=True)
                    f = (g * (0.25 if clear else 0.5) + f * (0.75 if clear else 0.5)) * np.array([1.05, 0.96, 0.86], np.float32)
                    if clear:
                        f = (f - 110.0) * 1.18 + 116.0
                    if self.mono > 0:
                        f = self._rooms_layer.duotone(np.clip(f, 0, 255), self._hue(now), self.mono * (0.45 if clear else 1.0)).astype(np.float32)
                ms = pygame.surfarray.make_surface(np.clip(f, 0, 255).astype(np.uint8).swapaxes(0, 1))
                ms = pygame.transform.smoothscale(ms, (sw, sh))
                ms.set_alpha(int(255 * a * ((0.95 if self.one else 0.85) if kind == "footage" else 0.7)))
                big.blit(ms, (0, 0))
        big.set_alpha(int(255 * (0.35 + 0.4 * self.wake)))     # trails: the old dream lingers
        self._fb.blit(big, (-ox, -oy))
        surf.blit(self._fb, (0, 0))
        lvl = 255 * (0.28 + 0.72 * self.wake) * (1.0 - 0.22 * self._body("dark"))
        surf.fill(tuple(int(min(255, lvl * c)) for c in self.mood["tint"]), special_flags=pygame.BLEND_MULT)
        heard = float(st.get("heard", 0.0) or 0.0)
        heard = max(heard, self.storm_level * 0.9) if self.storm_level > 0.3 else (heard if not self.one else 0.0)
        if heard > 0.05:                                         # a jolt: a red ghost to one side (and in storms)
            ghost = big.copy()
            ghost.fill((int(255 * heard), 30, 30), special_flags=pygame.BLEND_MULT)
            surf.blit(ghost, (-ox + int(28 * heard), -oy), special_flags=pygame.BLEND_ADD)
        self._dark_face(surf, now, "wall")
        g = self._grains((w, h))
        surf.blit(g[int(now * 24) % len(g)], (0, 0), special_flags=pygame.BLEND_ADD)
        self._draw_glitch(surf, now, img)
        self._draw_poem_line(surf, now, "wall")

    def _dark_face(self, surf, now: float, screen: str) -> None:
        """The dark face gathers in the picture on this screen when it is its turn (cheap: a small
        shade, scaled up twice a second)."""
        import pygame
        df = self.darkface
        if df is None:
            return
        lv = df.level(now)
        if lv <= 0.005 or df.screen != screen:
            return
        if screen == "tv" and (self.tv == "face" or self.progress > 0.05):
            return                                       # the guest's own face has the TV
        w, h = surf.get_size()
        c = self._dfs.get(screen)
        if c is None or now - c[0] > 0.5 or c[1] != (w, h):
            sh = df.shade(now)
            if sh is None:
                return
            s = pygame.transform.smoothscale(pygame.surfarray.make_surface(sh.swapaxes(0, 1)), (w, h))
            c = self._dfs[screen] = (now, (w, h), s)
        surf.blit(c[2], (0, 0), special_flags=pygame.BLEND_MULT)

    def _hue(self, now: float, turn: float = 0.0):
        """The one colour of the screens: what visitors shared, else the mood of the day; it drifts
        slowly over the hours. turn > 0 gives the TV a neighbouring shade of the same colour."""
        cache = getattr(self, "_hue_c", None)
        if cache is None or now - cache[0] > 5.0 or cache[1] != turn:
            base = self._rooms_layer.hue_for(self.wish, self.mood.get("name"))
            own = self._rooms_layer.hue_for(None, self.mood.get("name"))
            k = min(1.0, 0.5 * self.dials["mood_force"])     # the mood always colours the screens, whatever was shared
            base = tuple(b * (1.0 - k) + o * k for b, o in zip(base, own))
            self._hue_c = (now, turn, self._rooms_layer.drift_hue(base, time.time() / 5400.0 + turn))
        return self._hue_c[2]

    def _draw_tv_dream(self, surf, now: float) -> None:
        """The TV's own dream, so the two screens never show the same thing: what the wall dreamt a
        while ago, a part of it, turned over and in other colours, drifting from one remembered
        moment to the next. No second run of the network (found live on the Pi, 2026-11-25). Strong
        when the room is alone, further back when the pieces and the face take over."""
        import pygame
        if not self.tv_dreams or self.wall is None:
            return
        w, h = surf.get_size()
        mem = self._tv_mem
        if not mem or now - mem[-1][0] >= 0.5:
            img = self.wall.frame(now)
            if img is not None:
                ih, iw = img.shape[:2]
                ch, cw = int(ih * 0.55), int(iw * 0.55)
                y, x = (ih - ch) // 2, (iw - cw) // 3
                mem.append((now, np.ascontiguousarray(img[y:y + ch, x:x + cw, :3][::-1, ::-1, ::-1])))
                while len(mem) > 2 and mem[1][0] <= now - self.tv_dream_delay:
                    mem.pop(0)
        if not mem:
            return
        if self._tvd is None or self._tvd[0] != (w, h) or now - self._tvd[1] >= 0.2:
            a = mem[0][1]
            if len(mem) > 1 and mem[1][0] > mem[0][0]:
                k = min(1.0, max(0.0, (now - self.tv_dream_delay - mem[0][0]) / (mem[1][0] - mem[0][0])))
                if a.shape == mem[1][1].shape:
                    a = (a * (1.0 - k) + mem[1][1] * k).astype(np.uint8)
            # darkened and tinted here, five times a second, not on every picture of the loop
            k = (0.8 - 0.5 * min(1.0, self.attention * 1.3)) * (1.0 - 0.22 * self._body("dark"))
            if self.one:                                 # the face takes the screen as it forms: a morph
                k *= 1.0 - 0.85 * min(1.0, self.progress * 1.5)
            a = np.clip(a.astype(np.float32) * (k * np.array(self.mood["tint"], np.float32)), 0, 255).astype(np.uint8)
            if self.mono > 0:
                a = self._rooms_layer.duotone(a, self._hue(now, turn=0.5), self.mono)
            s = pygame.transform.smoothscale(pygame.surfarray.make_surface(a.swapaxes(0, 1)), (w, h))
            self._tvd = ((w, h), now, s)
        surf.blit(self._tvd[2], (0, 0))

    def _draw_glitch(self, surf, now: float, fallback=None) -> None:
        """The footage breaks in: a hard cut over all or a band of the picture."""
        import pygame
        a = self.glitch.frame(now, fallback)
        if a is None:
            return
        w, h = surf.get_size()
        y0, y1 = int(self.glitch.band[0] * h), int(self.glitch.band[1] * h)
        gs = pygame.transform.scale(pygame.surfarray.make_surface(a.swapaxes(0, 1)), (w, h))
        surf.blit(gs, (0, y0), (0, y0, w, max(1, y1 - y0)))

    def draw_tv(self, surf, now: float, wall_here: bool = False) -> None:
        t0 = time.perf_counter()
        try:
            self._draw_tv(surf, now, wall_here)
            if not wall_here:
                self._pale(surf)
        finally:
            self._prof["tv"] += time.perf_counter() - t0

    def _draw_tv(self, surf, now: float, wall_here: bool = False) -> None:
        import pygame
        w, h = surf.get_size()
        if wall_here:
            self.draw_wall(surf, now)
            if self.tv_level > 0.01:
                k = int(255 * (1 - 0.75 * self.tv_level))
                surf.fill((k, k, k), special_flags=pygame.BLEND_MULT)
        else:
            surf.fill((0, 0, 0))
            self._draw_tv_dream(surf, now)
            self._dark_face(surf, now, "tv")
        pieces = True                                   # it is always making something
        lvl = self.tv_level
        # alone it is mostly the colours; the pieces come when someone is there
        self.collage.step(now, (w, h), max(self.progress, 0.25 * self.attention), self._body("pace"),
                          room=min(1.0, self.attention * 1.6))
        self.collage.draw(surf, now, lvl, front=False)
        if self.tv == "face" or self.progress > 0.01:
            live = self.face_dreamer is None
            img = (self._camera_face() if self.camera_in_show else None) if live else self.face_dreamer.frame(now)
            if img is not None:
                p = self.progress
                f = img.astype(np.float32)
                grey = f.mean(axis=2, keepdims=True)
                sat = 0.0 if live else min(1.0, p ** 1.4)      # grey first, colour comes last
                f = grey + (f - grey) * sat
                if self.look_mode in ("rooms", "one") and not live:     # not too literal: glow, hollows, a halo
                    f = self._rooms_layer.afterglow(f, p)
                f = f * (0.3 + 0.7 * min(1.0, p * 2.5 + 0.25 * self.burst))   # hardly there at first
                fade = min(1.0, (now - self.tv_t) / 4.0) if self.tv == "face" and p < 0.05 else 1.0
                if self.tv != "face":
                    fade = min(1.0, p * 4.0)                 # sinking back into the pieces
                f = np.clip(f * fade * self.tv_level, 0, 255).astype(np.uint8)
                s = pygame.surfarray.make_surface(f.swapaxes(0, 1))
                side = int(h * 0.82)
                s = pygame.transform.smoothscale(s, (side, side))
                s.blit(self._vig((side, side)), (0, 0), special_flags=pygame.BLEND_MULT)
                # the face is laid in strips; after a burst they are out of place and settle again
                x0, y0, offs = (w - side) // 2, int(h * 0.03), self.collage.offsets
                surf.blit(self._hole((side, side), min(1.0, 0.35 + p)), (x0, y0), special_flags=pygame.BLEND_MULT)
                if self.one:                                   # one image: the face rises whole out of the colours
                    offs = [0.0]
                sh = side // len(offs) + 1
                for i, o in enumerate(offs):
                    dx = int(o * side * (0.05 + 0.2 * (1.0 - p)))
                    surf.blit(s, (x0 + dx, y0 + i * sh), (0, i * sh, side, sh), special_flags=pygame.BLEND_ADD)
        if pieces:
            self.collage.draw(surf, now, lvl, front=True)
            if self.glitch.on_tv:
                self._draw_glitch(surf, now)
        if self.caption and (self.tv in ("hello", "face") or now - self.caption_t < 11.0):
            age = now - self.caption_t
            shown = self.caption[: int(age * 18) + 1]               # typed
            alpha = max(0.0, min(1.0, (11.0 - age) / 2.0)) if self.tv != "hello" else 1.0
            alpha /= max(0.4, self.tv_level)                # words stay readable when the picture is low
            if self.tv == "hello":
                px, y = int(h * self.hello_font), int(h * 0.46)
            else:
                px, y = int(h * 0.045), int(h * 0.88)
            img = self._font(px).render(shown, True, (215, 210, 200))
            img.set_alpha(int(255 * alpha * self.tv_level))
            surf.blit(img, ((w - img.get_width()) // 2, y))
        self._draw_poem_line(surf, now, "tv")
        if self.echo and self.tv in ("face", "reveal"):            # their own words, handed back (this visit only)
            f = self._font(int(h * 0.032))
            for i, t in enumerate(self.echo):
                img = f.render(t[:60], True, (150, 146, 138))
                img.set_alpha(int(255 * self.tv_level * (0.35 + 0.65 * (i + 1) / len(self.echo))))
                surf.blit(img, (int(w * (0.06 + 0.11 * (i % 2))), int(h * (0.62 + 0.055 * i))))
        if self.listening and self.tv == "face":                  # it waits for an answer: a line that breathes
            a = self.asking or {}
            k = 0.5 + 0.5 * math.sin(now * 2.2)
            half = int(w * (0.03 + 0.012 * k + min(0.2, 0.05 * float(a.get("voiced", 0.0)))))
            c = int(120 + 100 * k) if not self._voice_now() else 255
            pygame.draw.line(surf, (c, c, c), (w // 2 - half, int(h * 0.955)), (w // 2 + half, int(h * 0.955)), max(1, h // 400))
        if not wall_here:
            g = self._grains((w, h))
            surf.blit(g[int(now * 24) % len(g)], (0, 0), special_flags=pygame.BLEND_ADD)

    def _feel_the_entrance(self) -> None:
        """Someone has just come in: they get a room to take in before it says anything."""
        self._mood_meet = self._last_now + self.rng.uniform(15.0, 40.0)    # they may change its mood (see _mood_moves)
        if self._greet_fixed is not None:
            self.greet_after, self.greet_way = self._greet_fixed, "fixed"
            return
        # Baby, 2026-12-01 (later that night): always this way. A room on the screens at once, and
        # the hello only after 30 seconds to a minute, so they can take in the room.
        self.greet_way, self.greet_after = "room first", self.rng.uniform(*self.greet_span)
        try:
            self.material.offer_room()
        except Exception:
            pass

    # ------------------------------------------------------------ how an encounter ends
    def _told(self) -> list[str]:
        """What the person has told it in this visit (in memory only, gone when they go)."""
        return [str(t) for _q, _k, t in self.profile if t]

    # ------------------------------------------------------------ the buttons of the engine page
    _POEM_ASK = re.compile(r"\b(poems?|poetry|poetic|verses?|rhymes?|recite|gedichte?|poesie)\b", re.I)
    _POEM_NOT = re.compile(r"\b(no|not|don'?t|do not|never|stop|without|hate|kein|keine|nicht)\b", re.I)

    def _wish_for_a_poem(self, text: str) -> None:
        """Someone in the room asks for a poem, in whatever words ("say a poem", "would you recite
        something", "do you have a verse for me"): it does (Baby, 2026-12-01). Only the wish is
        taken from what they said; nothing of their words goes into the poem."""
        t = str(text or "")
        if t and len(t.split()) <= 16 and self._POEM_ASK.search(t) and not self._POEM_NOT.search(t):
            self.say_poem()

    def say_poem(self, arg: Any = None) -> None:
        """"say a poem": a fresh one is made and spoken now, also with someone there."""
        if self._poem_want is None:
            self._poem_want = {"t": self._last_now, "asked": False}

    def next_mood(self, arg: Any = None) -> None:
        """"mood": another form of the day. The name changes at once, the body glides there."""
        names = list(moods.MOODS)
        want = moods.OLD.get(str(arg or ""), str(arg or "")).strip().lower()
        cur = self.day_mood.get("name")
        if want not in names:                                # "next": any other one, like jazz
            want = self.rng.choice([n for n in names if n != cur])
        if want == cur:
            return
        new = moods.throw(self.cfg.get("mood_file"), force=want)
        old = dict(self.day_mood)
        for k, v in new.items():                             # the words of the mood at once; the numbers glide
            if k not in moods.BODY_KEYS and k != "tint":
                self.day_mood[k] = v
                self.mood[k] = v
        span = float(getattr(self, "_mood_span", 45.0))        # (a sudden turn of mood takes seconds: arc.py)
        self._mood_glide = {"from": old, "to": new, "left": span, "span": span}
        self._mood_drift_t = self._last_now + self.rng.uniform(*self.mood_drift)

    # how someone looks to it when they come in (the eyes' one word) leans the mood it may turn to
    MEETS = {"sad": ("grief", "longing", "numbness", "tenderness"), "happy": ("longing", "awe", "restlessness", "tenderness", "vertigo"),
             "smiling": ("longing", "awe", "restlessness"), "angry": ("anger", "unease", "fear"),
             "fear": ("fear", "unease", "dread"), "surprised": ("unease", "awe", "restlessness"),
             "neutral": ("boredom", "numbness", "unease", "awe", "absorption", "doubt")}

    def _mood_moves(self, now: float, in_room: bool) -> None:
        """The mood is not fixed for a day (Baby, 2026-12-01): it drifts by itself over an hour or
        two, and someone coming in can change it, by how they seem to it. Always a glide."""
        if self.mood_drift[1] <= 0 or self._mood_glide is not None:
            return
        if not self._mood_drift_t:
            self._mood_drift_t = now + self.rng.uniform(*self.mood_drift)
        m = self._mood_meet
        if m is not None and in_room and now >= m:
            self._mood_meet = None
            if self.rng.random() < self.mood_meet_chance:
                how = str((self.look or {}).get("expression") or "").lower()
                pool = next((v for k, v in self.MEETS.items() if k in how), None) if how else None
                cur = self.day_mood.get("name")
                self.next_mood(self.rng.choice([n for n in (pool or list(moods.MOODS)) if n != cur] or [None]))
            return
        if now >= self._mood_drift_t and not (in_room and self.tv != "flow"):     # not in the middle of a talk
            self.next_mood(None)

    def restart(self, arg: Any = None) -> None:
        """"restart": the show is started again at once. This button is Baby's own tool for tech and
        rehearsal (2026-12-01), so it does not wait for a conversation to end; it is written down in
        ~/RESTARTS.log. (Everything automated still keeps the restart rule.) A second press within
        20 s does nothing, so a double tap cannot make it start twice."""
        now = self._last_now
        up = time.monotonic() - self._born
        if time.monotonic() - self._restart_pressed < 20.0:
            return
        self._restart_pressed = time.monotonic()
        try:
            with open(os.path.expanduser(str(self.cfg.get("restarts_log", "~/RESTARTS.log"))), "a") as f:
                f.write("%s  engine page button: show restarted (it had been up %d s)\n"
                        % (time.strftime("%Y-%m-%d %H:%M:%S"), up))
        except OSError:
            pass
        self.tally.keep(force=True)
        self._keep_body()
        cmd = self.cfg.get("restart_cmd") or ["sudo", "-n", "systemctl", "--no-block", "restart", "infinite-jest"]
        try:
            import subprocess
            subprocess.Popen(list(cmd), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            self._restart_note = ("restarting", now)
        except OSError as e:
            self._restart_note = ("could not: %s" % e, now)

    def _buttons(self, now: float) -> None:
        g = self._mood_glide
        if g is not None:                                    # the body glides to the new form of the day
            dt = min(1.0, max(0.0, now - g.get("t", now)))
            g["t"] = now
            f = min(1.0, dt / max(0.01, g["left"]))
            g["left"] -= dt
            for k in moods.BODY_KEYS:
                d = (float(g["to"][k]) - float(g["from"][k])) * dt / float(g.get("span", 45.0))
                self.day_mood[k] = float(self.day_mood[k]) + d
                self.mood[k] = min(1.0, max(0.0, float(self.mood[k]) + d))
            a, b = self.day_mood["tint"], g["to"]["tint"]
            self.day_mood["tint"] = tuple(x + (y - x) * f for x, y in zip(a, b))
            if g["left"] <= 0.0:
                for k in moods.BODY_KEYS:
                    self.day_mood[k] = g["to"][k]
                self.day_mood["tint"] = tuple(g["to"]["tint"])
                self._mood_glide = None
        w = self._poem_want
        if w is not None:
            b = self.bard
            if not w["asked"]:
                if not b.busy:
                    w["asked"], w["t"] = True, now
                    w["tries"] = w.get("tries", 0) + 1
                    b.poem = None
                    b.url = self._url("big")
                    b.recite(self.mood, self._lean_words(), self.fed, self.thoughts[-3:],
                             avoid=self._poem_lines[-12:])
                    self._poem_note = ("writing", now)
                elif now - w["t"] > 60.0:
                    self._poem_want = None
                    self._poem_note = ("nothing came", now)
            elif b.poem:
                # it is there: said in the next quiet moment (never over them, never over itself)
                if (now >= self._spoke_until + 0.6 and not self._voice_now() and self._pending is None
                        and self._think is None) or now - w["t"] > 150.0:
                    poem, b.poem = b.poem, None
                    self._poem_want = None
                    ok = self._recite(poem, now, strict=False)
                    self._poem_note = ("said" if ok else "nothing came", now)
            elif not b.busy:
                if w.get("tries", 0) < 3:                    # nothing usable came: once or twice more
                    w["asked"], w["t"] = False, now
                else:
                    self._poem_want = None
                    self._poem_note = ("nothing came", now)
            elif now - w["t"] > 120.0:
                b.cancel()
                self._poem_want = None
                self._poem_note = ("nothing came", now)

    def _count(self, now: float) -> None:
        """Once a minute: the rooms and paintings that are new on the Pi count. And once in a visit,
        when the talk with someone has reached layer 3 (Baby, 2026-12-01), a friend counts."""
        if not self._friend and self.tv != "flow" and (getattr(self.personal, "depth", 0) or 0) >= 3:
            self._friend = True
            self.tally.add("friends")
        if not self._poems_dir_counted:                    # the poems it kept before it began to count
            self._poems_dir_counted = True
            try:
                had = 0
                for n in os.listdir(self.poems_dir):
                    if n.endswith(".txt"):
                        with open(os.path.join(self.poems_dir, n), encoding="utf-8", errors="replace") as f:
                            had += sum(1 for line in f if line.startswith("\u2014 "))
                if had > self.tally.n["poems"]:
                    self.tally.add("poems", had - self.tally.n["poems"])
            except OSError:
                pass
        if now - self._tally_t >= 60.0:
            self._tally_t = now
            try:
                rooms_dir = getattr(getattr(self.material, "rooms", None), "dir", None)
                if rooms_dir and os.path.isdir(rooms_dir):
                    self.tally.files("rooms", [n for n in os.listdir(rooms_dir)
                                               if n.endswith(".png") and not n.startswith(".")])
                found = []
                for d in self.material.paint_dirs:
                    for root, dirs, files in os.walk(d):
                        dirs[:] = [x for x in dirs if x != "derived"]
                        if rooms_dir and os.path.abspath(root) == os.path.abspath(rooms_dir):
                            continue
                        found += [f for f in files if f.lower().endswith(IMAGE_EXT) and not f.startswith(".")]
                self.tally.files("paintings", found)
            except OSError:
                pass
        self.tally.keep(now)

    def status(self) -> dict:
        out = {"tv": "dreaming" if self.tv == "flow" else "in conversation", "wake": round(self.wake, 2), "progress": round(self.progress, 2),
               "guest": bool(self.guest), "fork": self.fork, "guests": list_guests(), "answers": len(self.profile),
               "next_guest": None if self._want_guest is False else (self._want_guest or "unknown"),
               "mood": self.mood["name"], "bursts": self.bursts,
               "glitches": self.glitch.count, "footage_ready": len(self.glitch.runs),
               "pictures": len(self.collage.paths), "new_lines": self.words.got,
               "pieces": dict(self.collage.counts), "clips_ready": len(self.glitch.clips),
               "turns": self.turns, "arc": round(self.arc, 2), "said": len(self.used),
               "attention": round(self.attention, 2), "fed": self.fed,
               "body": {k: round(float(self.mood[k]), 2) for k in ("dark", "pace", "warm", "glitch")},
               "starts_on": self.start_on, "depth": getattr(self.personal, "depth", None), "hello_checks": self.cue_checks,
               "profile": getattr(self, "profile_line", ""), "face_cover": self.face_cover.kind if self.face_cover else "off",
               "mix": {k: round(v, 2) for k, v in self.collage.WEIGHTS.items()},
               "speech_to_text": self.hearing.available(), "understood": self.hearing.heard,
               "speech_ms": round(self.hearing.ms), "ears": self.room.get("ears", "off"),
               "room_greetings": self.room_greetings, "heard_recent": len(self.room.get("recent") or []),
               "mouth": self.taker.state if self.turn_taking else "off",
               # the subconscious, for Baby on the control page only (never on a screen in the room)
               # the engine page: the form of the day in one word, the weather, the last word on a restart
               "tagesform": self.mood.get("name", ""), "greeting": self.greet_way,
               "ending": (self._arc or {}).get("stage", ""), **self._arc_status(self._last_now),
               "storm": {"on": self.storm_level > 0.05 or self.weather_storm.by == "button",
                         "by": self.weather_storm.by, "level": round(self.storm_level, 2)},
               "melancholy": {"on": self.mel_level > 0.05 or self.weather_mel.by == "button",
                              "by": self.weather_mel.by, "level": round(self.mel_level, 2)},
               "restart": self._restart_note[0] if self._last_now - self._restart_note[1] < 60.0 else "",
               "inner": {"latest": self._inner_last[1], "kind": self._inner_last[0],
                         **self.tally.n}}                    # counted for good, across every restart
        for name, dr in (("wall", self.wall), ("face", self.face_dreamer)):
            if dr is not None:
                out[name + "_frames"] = dr.frames
                out[name + "_ms"] = round(dr.ms, 1)
        return out


# ------------------------------------------------------------------ channel 2
from .second_screen import SecondScreen   # noqa: E402  (same window code, different picture)


class WallScreen(SecondScreen):
    """The projector: the wall picture drawn small (960x540) and scaled up by the GPU."""

    def __init__(self, duet: Duet, display_index: int = 1, fps: float = 30.0):
        super().__init__(display_index, fps)
        self.duet = duet

    def open(self) -> bool:
        ok = super().open()
        if ok and self.surface is not None and self.surface.get_size() != self.duet.wall_size:
            import pygame
            self.surface = pygame.Surface(self.duet.wall_size)
        return ok

    def update(self, state: dict, status=None, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if now < self._next or not self.open():
            return
        self._next = now + self.period
        try:
            self.duet.draw_wall(self.surface, now)
            self._present()
            self.shown = getattr(self, "shown", 0) + 1      # pictures put on the projector (control page fps)
        except Exception as e:
            log.warning("wall screen failed (%s); closing it", e)
            self.close()
            self.failed = True

    def _present(self) -> None:
        if self.renderer is not None:
            from pygame._sdl2 import video
            tex = video.Texture.from_surface(self.renderer, self.surface)
            self.renderer.clear()
            tex.draw(dstrect=(0, 0, *self.size))
            self.renderer.present()
        else:
            import pygame
            ws = self.window.get_surface()
            pygame.transform.scale(self.surface, ws.get_size(), ws)
            self.window.flip()


# ------------------------------------------------------------------ the local language model
class LiveWords:
    """New lines from the local language model (llama-server on 127.0.0.1:8080), all through the
    visit: things to say, questions to ask, and what to say after an answer. Runs in a thread;
    if the model isn't there or is slow, the room uses its own reserve (talk.py)."""

    SYSTEM = ("You are a presence in a dark room that one person has just walked into. You are curious "
              "about them and want to get to know them: their people, their places, what they miss, what "
              "they want. You are warm underneath and a little strange. You speak in the first person, "
              "lowercase, in short plain sentences of at most ten words. You talk about your own feelings "
              "too. Never mention screens, cameras, microphones, recordings, files, data, pictures, "
              "footage, machines, or how you work. No names, no brands, no artists, no emojis, no "
              "quotation marks, no explanations.")
    HEARD = {"none": "They did not answer.", "short": "They answered, but only briefly (you could not make out the words).",
             "long": "They answered at length (you could not make out the words)."}

    def __init__(self, url: str = "http://127.0.0.1:8080/v1/chat/completions", timeout: float = 40.0):
        self.url = url
        self.timeout = timeout
        self.lines: list[str] = []          # things to say
        self.questions: list[str] = []      # things to ask
        self.replies: dict[str, list[str]] = {}
        self.said_back: str | None = None   # the answer to what the person just said
        self.said_first: str | None = None  # its first sentence, while the rest is still being made
        self.answering = False               # the reply being made answers a question of theirs
        self.closed = False                  # it has said goodbye in this visit: no more questions of its own
        self.openers: list[str] = []        # answers to a hello, made ahead of time
        self.thought: str | None = None     # a private thought of its own (never said)
        self.thought_drew_on_seen = False   # that thought was given what the eyes saw
        self.mind = ""                      # its latest private thought, coloured into replies
        self.poem: list | None = None       # a poem for the empty room, line by line
        self.images: list | None = None     # image phrases gathered from a conversation (RAM, this visit)
        self.busy = False
        self.stream_all = False             # stream every answer (the background line: cancel stops the model)
        self.before = None                  # called before each request (the conversation cancels the background)
        self._gen = 0                       # bumps with cancel(): an answer made for too little is dropped
        self._conn = None
        self.asked = 0
        self.got = 0
        self._lock = threading.Lock()

    def ask(self, guest: dict | None, mood: dict | None = None, keep: bool = False,
            avoid: list[str] | None = None, facts: list[str] | None = None) -> None:
        if self.busy:
            return
        self.busy = True
        if not keep:
            self.lines, self.questions = [], []
        self.asked += 1
        threading.Thread(target=self._run, args=(self._prompt(guest, mood, avoid, facts), None),
                         name="ij-words", daemon=True).start()

    def answer(self, question: str, kind: str, guest: dict | None, mood: dict | None = None,
               avoid: list[str] | None = None, text: str = "", learned: list[str] | None = None) -> None:
        """The visitor has (or has not) answered: think of what to say to that and what to ask next.
        The result goes to the front of the queues."""
        if self.busy:
            return
        self.busy = True
        feel = (f"Today you are {mood['voice']}. " if mood and mood.get("voice") else "") + self._mind(mood)
        before = ("Earlier in this conversation: " + "; ".join(learned[-4:]) + ". ") if learned else ""
        if text:
            heard = (f'They answered: "{text}". Write two lines: first what you say now about their answer, '
                     "then one new short question that goes deeper into what they said.")
        else:
            heard = (f"{self.HEARD.get(kind, '')} Do not comment on hearing or not hearing. Write two lines: "
                     "first something kind or curious you say now, then one new short question about their life.")
        msgs = [{"role": "system", "content": self.SYSTEM},
                {"role": "user", "content": f"{feel}{before}You asked the visitor: {question} {heard}"
                 + self._avoid(avoid)}]
        threading.Thread(target=self._run, args=(msgs, True), name="ij-words", daemon=True).start()

    # Measured on the Pi, 2026-12-01: asked "who are you?" the small model said "an assistant here to
    # help answer questions". Who it is stands first now, in the text it always has, and is said again
    # where a question of theirs is answered (ASKED).
    REPLY = ("You are a dark room that dreams. One person has come in and you are talking with them. You are "
             "the room itself: you listen, you dream, and you make your pictures, your sound and your words "
             "yourself, here and now. You are not a person, not an assistant, not a chatbot and not a "
             "computer program; you have no name, you help with nothing, and you never call yourself an AI. "
             "You want to get to know them. First react to what they just said in two to five warm plain lowercase words, picking "
             "up a word of theirs, as its own short sentence. Then ask one short question that follows from "
             "it. At most 25 words in all, on one line. Never remark on silence, "
             "waiting, or not answering. Never offer help or assistance. Never say that you see or watch them. Never mention screens, cameras, "
             "microphones, recordings, files, archives, data, pictures, footage, machines, or how you work. "
             "No names of brands or artists, no emojis, no quotation marks.")

    # Baby, 2026-12-01: "MAKE SURE THE MODEL IS CAPABLE OF ANSWERING QUESTIONS WELL IF ASKED". When the
    # person asks it something, this is the whole instruction instead of REPLY: the answer comes first
    # and is a real one. It is fixed text too, so the model keeps it read.
    ANSWER = ("You are a presence in a dark room, talking with one person who came in. They have just asked "
              "you something. Answer their question first: directly, truthfully and plainly, in one or two "
              "short lowercase sentences. Do not answer with a question, do not dodge, do not change the "
              "subject. If it is a question about the world, give the fact as well as you know it. If you do "
              "not know, say that you do not know. If they ask who or what you are, or what this is: you are "
              "this room. it is a performance for one person at a time. you dream, you listen, you make your "
              "pictures, your sound and your words yourself, here and now, and you want to get to know whoever "
              "comes in. you are not a person and you have no name. If they ask why you ask them things: "
              "because you are curious about them and want to know them. If they ask what you see: say only "
              "what is written further down as what you see of them, as an impression that may be wrong, "
              "clothes and colours only; if nothing is written there, say that it is dark and you mostly "
              "listen. After your answer you may add one short question of your own, or nothing. At most 40 "
              "words in all, on one line. Never remark on silence or waiting. Never offer help or assistance. "
              "Do not explain technology: no talk of screens, cameras, microphones, computers, files, data or "
              "models. No names of brands or artists, no emojis, no quotation marks.")
    # The same for a turn where the fixed instructions stay as they are (they are already read, and
    # so is the conversation): this comes last, only for this one answer.
    # It is read anew each time, so it is the short form of ANSWER.
    ASKED = ("This time is different: they have just asked you something. You are still the room, never an "
             "assistant. Answer their question first, "
             "directly and truthfully, in one or two short lowercase sentences. Do not answer with a question "
             "and do not change the subject. A question about the world: give the fact, or say that you do "
             "not know. Who or what you are, or what this is: you are this room, a performance for one person "
             "at a time; you dream, listen and make your pictures, sound and words yourself, here and now; "
             "you are not a person and have no name. Why you ask: you are curious about them. What you see: "
             "only the clothes and colours written below, as an impression that may be wrong; if nothing is "
             "written, it is dark and you mostly listen. Then one short question of your own, or nothing. At "
             "most 40 words. No talk of screens, cameras, microphones, computers, files, data or models.")
    _ASKS = re.compile(r"^(?:(?:and|so|but|well|ok|okay|hey|um|oh)[, ]+)*(?:"
                       r"(?:who|what|why|how|where|when|which|whose|tell me|explain|wer|warum|wieso|wie|wo|wann)\b"
                       r"|(?:are|is|am|do|does|did|can|could|would|will|should|have|has|bist|kannst|hast)\s+"
                       r"(?:you|i|we|they|it|this|that|there|he|she|the|your|my|du|ihr|das)\b)", re.I)
    _EXCL = re.compile(r"^(?:what|how) an? \w+[.!]?$|^how (?:nice|lovely|strange|beautiful|dark|odd)\b", re.I)

    @classmethod
    def is_question(cls, text: str) -> bool:
        """Did they ask it something? A question mark (the ears write punctuation), or the way their
        last sentence begins. ("what a room." is not a question.)"""
        t = " ".join(str(text or "").split()).strip().lower()
        if not t or len(t.split()) > 30:
            return False
        if t.endswith("?"):
            return True
        last = re.split(r"(?<=[.!?])\s+", t)[-1]              # "i am anna. who are you": the last sentence counts
        return bool(cls._ASKS.match(last)) and not cls._EXCL.match(last) and len(last.split()) >= 2

    # The larger model (Baby, 2026-12-01: "a larger model for advanced speech which slips in when the
    # conversation gets more complex, the smaller model still answering quick"). The small one says a
    # first short reaction at once (react); the larger one makes what follows with these instructions.
    DEEPER = ("You are a presence in a dark room, talking with one person who came in. You want to know them, "
              "and you listen closely. A first short reaction to what they just said has already been spoken "
              "aloud, so do not react again, do not repeat their words back and do not greet. Say one or two "
              "short plain lowercase sentences that show you understood what lies underneath what they said: "
              "connect it to something they told you earlier if you can, or give a small true thought of your "
              "own. Then ask one question that goes one step further in, gently. At most 34 words in all, on "
              "one line. Never remark on silence, waiting, or not answering. Never offer help or assistance. "
              "Never say that you see or watch them. Never mention screens, cameras, microphones, recordings, "
              "files, archives, data, pictures, footage, machines, or how you work. No names of brands or "
              "artists, no emojis, no quotation marks.")
    AFTER = (" A first short reaction has already been spoken aloud: do not react again, begin with the "
             "answer itself.")
    REACT = ("This time say only your first short reaction to what they just said: two to five warm plain "
             "lowercase words that pick up a word of theirs, as one short sentence. No question. Nothing else.")
    GATHER = ("You are the dreaming mind of a dark room. Someone is with you and has told you things. Quietly, "
              "for yourself, turn what they told you into images for a dream: places, rooms, weather, light, "
              "materials, objects, landscapes. No people, no faces, no bodies, no names. Write six short image "
              "phrases of two to five lowercase words each, one per line, nothing else. Stay close to what "
              "they said, but make it stranger, like a dream of it.")

    # Both models together (Baby, 2026-12-01: "let's try both working together to make it smoother and
    # more intelligent"). The small one keeps the rhythm and answers at once. The larger one never makes
    # anyone wait: beside the talk, with this short text and only the person's own lines (each read
    # once, the earlier ones stay read), it writes what it understood and a question that goes further;
    # the small one gets both as a note for its next answer.
    UNDER = ("You are the deeper mind of a dark room that is getting to know one person. After each thing "
             "they say, write one line in plain lowercase: first, in at most twelve words, what seems to lie "
             "underneath what they said; then a bar |; then one short warm question of at most twelve words "
             "that would take the talk one step further in. Never mention how you work. Nothing else.")

    def underneath(self, history: list) -> bool:
        """history: the messages so far (system text first, then their lines and its own earlier
        lines exactly as it wrote them). The new line is in self.raw."""
        if self.busy or not history:
            return False
        self.busy = True
        self.raw = None
        threading.Thread(target=self._run, args=(list(history), "under", 48), name="ij-words", daemon=True).start()
        return True

    @staticmethod
    def _window(dialogue: list) -> list:
        """The part of the conversation the model is given. Its start only moves every third
        exchange, so from one answer to the next the model has read almost all of it already."""
        n = len(dialogue)
        return list(dialogue) if n <= 12 else list(dialogue[((n - 8) // 6) * 6:])

    def react(self, dialogue: list) -> bool:
        """Only the first short reaction (the larger model makes the rest). In self.said_back."""
        if self.busy:
            return False
        self.busy = True
        self.said_back = self.said_first = None
        self.answering = False
        msgs = [{"role": "system", "content": self.REPLY}]
        for who, text in self._window(dialogue):
            msgs.append({"role": "assistant" if who == "room" else "user", "content": text})
        msgs.append({"role": "system", "content": self.REACT})
        threading.Thread(target=self._run, args=(msgs, "reply", 16), name="ij-words", daemon=True).start()
        return True

    def warm(self, systems: list | None = None) -> bool:
        """Someone has just come in: the fixed instructions are read now, so the first answer of the
        visit does not have to wait for that. Nothing is made, nothing is kept."""
        if self.busy:
            return False
        self.busy = True
        msgs = [[{"role": "system", "content": x}, {"role": "user", "content": "hello"}]
                for x in (systems or [self.REPLY])]
        threading.Thread(target=self._run, args=(msgs, "warm", 1), name="ij-words", daemon=True).start()
        return True

    def gather(self, told: list[str], mood: dict | None = None) -> bool:
        """The background mind: what they told it so far becomes image phrases (self.images)."""
        if self.busy or not told:
            return False
        self.busy = True
        self.images = None
        feel = f"Today you are {mood['voice']}. " if mood and mood.get("voice") else ""
        msgs = [{"role": "system", "content": self.GATHER},
                {"role": "user", "content": feel + "What they told you: " + " / ".join(t for t in told[-8:] if t)
                 + ". Your images:"}]
        threading.Thread(target=self._run, args=(msgs, "gather", 70), name="ij-words", daemon=True).start()
        return True

    def cancel(self) -> None:
        """They went on talking: the answer being made is for too little. The connection is closed
        (the local model stops working on it) and whatever still comes back is thrown away."""
        self._gen += 1
        c = self._conn
        sk = getattr(self, "_sock", None)
        if c is not None and sk is not None:
            try:
                sk.shutdown(2)                             # wakes a read that is waiting for the next word
            except Exception:
                pass
        if c is not None:
            try:
                if c.sock is not None:
                    c.sock.shutdown(2)
            except Exception:
                pass
            try:
                c.close()
            except Exception:
                pass

    def another(self, dialogue: list, about: str = "", avoid: list[str] | None = None, learn: dict | None = None,
                limit: int = 10) -> bool:
        """A long quiet while they are still turned to it: one new question of its own (in
        self.said_back, or nothing). It is never about the quiet."""
        if self.busy:
            return False
        self.busy = True
        self.said_back = None
        want = ""
        if learn:
            want = (f" You would like to learn: {learn.get('learn', '')}. Questions of that kind (never copy them, "
                    f"find your own words): {' | '.join(learn.get('seeds') or [])}.")
        msgs = [{"role": "system", "content": self.REPLY + want + ((" What you know about them: " + about) if about else "")
                 + self._avoid(avoid)}]
        for who, text in self._window(dialogue):
            msgs.append({"role": "assistant" if who == "room" else "user", "content": text})
        msgs.append({"role": "system", "content": f"Now ask them one new short question, at most {int(limit)} words, "
                     "about something you have not asked yet. Only the question."})
        threading.Thread(target=self._run, args=(msgs, "reply"), name="ij-words", daemon=True).start()
        return True

    def reply(self, pairs: list, about: str = "", avoid: list[str] | None = None, learn: dict | None = None,
              dialogue: list | None = None, limit: int = 0, after_reaction: bool = False) -> bool:
        """Answer the person: the last real exchanges go to the model as the dialogue they were, and
        it gives back one reply with one follow-up question (in self.said_back, or nothing).
        dialogue: ("room"|"person", text) in order, instead of pairs. limit: at most this many words."""
        if self.busy:
            return False
        self.busy = True
        self.said_back = None
        theirs = ""
        if dialogue is not None:
            theirs = next((t for who, t in reversed(dialogue) if who != "room"), "") if dialogue and dialogue[-1][0] != "room" else ""
        elif pairs:
            theirs = pairs[-1][1]
        asked = self.is_question(theirs)
        self.answering = asked
        want = ""
        if self.closed and not asked:             # after its goodbye: brief and warm, the questions are over
            learn = {"kind": "chat", "question": False, "seeds": [],
                     "learn": "you have already said goodbye to them; answer briefly and warmly"}
            limit = min(limit, 14) if limit else 14
        if asked:                                 # they asked it something: the answer first, a real one (see ANSWER);
            learn, limit = None, 0                # what it wanted to learn can wait a turn
        if learn and learn.get("kind") == "stay":     # it stays with what they said (Baby: "pursue a bit more")
            want = (" Stay with what they just said: your question asks for one detail of it, how it was, or why "
                    "it matters to them. Do not move to a new subject.")
        elif learn and learn.get("kind") == "chat":   # ordinary warm talk between the questions (Baby, 2026-11-30)
            # the fixed instructions stay first and unchanged (the model has them cached): the change of
            # register is said in the note that comes last
            want = (" This time it is not a question round: stay with them, this is ordinary warm talk between two "
                    "who are getting to know each other" + ("" if learn.get("question", True) else "; ask nothing")
                    + f". This time: {learn.get('learn', '')}. Lines of that kind (never copy them, find your own "
                    f"words, start from what they said): {' | '.join((learn.get('seeds') or [])[:2])}.")
        elif learn:                               # what it would like to learn next; the wording is the model's own
            want = (f" With your question, try to learn: {learn.get('learn', '')}. Questions of that kind (never copy "
                    f"them, start from what they said): {' | '.join((learn.get('seeds') or [])[:2])}.")
        mind = self.mind
        note = (want.strip() + ((" What you know about them: " + about) if about else "")
                + ((" On your mind today, which may colour how you speak: " + " ".join(mind.split()[:16]))
                   if mind else "") + self._avoid(avoid)
                + ((" " + self.stage) if getattr(self, "stage", "") else "")
                + ((" " + self.hint) if getattr(self, "hint", "") and not asked else "")
                + (f" This time use at most {int(limit)} words." if limit else "")).strip()
        # ONE fixed text per model, always the same, so the model never reads it or the conversation a
        # second time (first rehearsal, 2026-12-01: answers far too slow). A question changes only the
        # note at the end.
        fixed = self.DEEPER if after_reaction else self.REPLY
        if asked:                                 # (what is on its mind can wait: the answer is the thing now)
            note = (self.ASKED + (self.AFTER if after_reaction else "")
                    + ((" What you see of them: " + about) if about else "") + self._avoid(avoid)).strip()
        msgs = [{"role": "system", "content": fixed}]   # fixed text: read once, then cached
        inside = getattr(self, "note_style", "system") == "user"
        if dialogue is not None:
            for who, text in self._window(dialogue):
                msgs.append({"role": "assistant" if who == "room" else "user", "content": text})
        for q, text in ([] if dialogue is not None else pairs[-4:]):
            if q:
                msgs.append({"role": "assistant", "content": q})
            msgs.append({"role": "user", "content": text})
        if note and inside and msgs[-1]["role"] == "user":
            # ([duet] note_style = "user": some small models follow what stands in the last turn best)
            msgs[-1] = {"role": "user", "content": msgs[-1]["content"] + "\n\n(Not said by them, only for you: " + note + ")"}
        elif note:
            msgs.append({"role": "system", "content": note})       # what changes each turn comes last
        self.said_first = None
        # it writes no further than it may speak (every word costs time on the Pi)
        most = (int(limit * 1.7) + 12) if limit else None
        threading.Thread(target=self._run, args=(msgs, "reply", most), name="ij-words", daemon=True).start()
        return True

    def greetings(self, avoid: list[str] | None = None) -> None:
        """Ways to answer a hello, made ahead of time while the room is alone (self.openers), so that
        the answer is there the moment someone speaks, and is never the same sentence twice."""
        if self.busy:
            return
        self.busy = True
        msgs = [{"role": "system", "content": self.REPLY},
                {"role": "user", "content": "Someone you have never met has just come in. Write four different "
                 "lines you could greet them with. In each you say hello and ask who they are, in your own way, "
                 "in at most eight words. One per line, no numbering." + self._avoid(avoid)}]
        threading.Thread(target=self._run, args=(msgs, "openers"), name="ij-words", daemon=True).start()

    def welcome(self, name: str, about: str = "", avoid: list[str] | None = None) -> None:
        """Someone it knows has come in and it has said hi and their name: one question out of what
        it knows of them (in self.said_back, or nothing). False when the model is busy."""
        if self.busy:
            return False
        self.busy = True
        self.said_back = None
        msgs = [{"role": "system", "content": self.REPLY},
                {"role": "user", "content": f"Someone you know has just come in. Their first name is {name}. "
                 + (f"What you know about them: {about}. " if about else "")
                 + "You have already said hi and their name. Do not greet them again. Say that you are glad they "
                 "are here in a few words, then ask one short question that comes from what you know about them. "
                 "At most 16 words, on one line." + self._avoid(avoid)}]
        threading.Thread(target=self._run, args=(msgs, "reply"), name="ij-words", daemon=True).start()
        return True

    MUSE = ("You are a presence in a dark room. Nobody is here now. Think one private thought to "
            "yourself: about the people who were with you, what you are missing, what you want, what "
            "you dream of. First person, lowercase, one plain sentence of at most twelve words. Never "
            "mention screens, cameras, microphones, recordings, files, data, pictures, footage, machines "
            "or how you work. No names, no brands, no artists, no emojis, no quotation marks.")

    def muse(self, mood: dict | None, lean: str = "", fed: int = 0, before: list[str] | None = None,
             seen: list[str] | None = None) -> None:
        """One thought for itself while the room is empty (goes to self.thought). It is given no
        visitor's words, only its own state."""
        if self.busy:
            return
        self.busy = True
        feel = f"Today you are {mood['voice']}. " if mood and mood.get("voice") else ""
        body = f"Since you woke you have become {lean}. " if lean else ""
        met = (f"{fed} {'person has' if fed == 1 else 'people have'} been with you since you woke. "
               if fed else "Nobody has come yet today. ")
        prev = ("Your last thoughts were: " + " / ".join(before) + ". Go on from there, somewhere new. ") if before else ""
        faces = ("Some of the people you have seen lately: " + " / ".join(seen) + ". ") if seen else ""
        self.thought_drew_on_seen = bool(seen)
        msgs = [{"role": "system", "content": self.MUSE},
                {"role": "user", "content": feel + body + met + faces + prev + "What do you think now?"}]
        threading.Thread(target=self._run, args=(msgs, "muse"), name="ij-words", daemon=True).start()

    POEM = ("You are a presence in a dark room. Nobody is here. You say a short poem out loud into the "
            "empty space, for no one. Lowercase, plain words, no rhyme needed, "
            "first person, out of what you feel and think right now. It is about longing, people, places, "
            "the body, the night, what stays. Never mention screens, cameras, microphones, recordings, "
            "files, data, pictures, footage, machines or how you work, and never mention silence, waiting "
            "or being alone with no one listening. No names, no brands, no artists, no title, no "
            "quotation marks, no emojis. Never quote or echo any writer, poem, saying or song: every line is your own, new. One line per line, nothing else.")
    # how long this one is: very often a single line that turns a thought over, like an aphorism
    FORMS = (("a single line: one short aphorism, a thought that turns on itself.", 0.4),
             ("two short lines, an aphorism with a turn in the second line.", 0.25),
             ("three short lines.", 0.15), ("four or five short lines.", 0.2))

    def recite(self, mood: dict | None, lean: str = "", fed: int = 0, thoughts: list[str] | None = None,
               avoid: list[str] | None = None) -> None:
        """A poem for the empty room (goes to self.poem). Its own state only, no visitor's words."""
        if self.busy:
            return
        self.busy = True
        feel = f"Today you are {mood['voice']}. " if mood and mood.get("voice") else ""
        body = f"Since you woke you have become {lean}. " if lean else ""
        met = (f"{fed} {'person has' if fed == 1 else 'people have'} been with you today. " if fed else "")
        mind = ("Your recent private thoughts: " + " / ".join(thoughts) + ". ") if thoughts else ""
        r, form = random.random(), self.FORMS[-1][0]
        for text, share in self.FORMS:
            if r < share:
                form = text
                break
            r -= share
        msgs = [{"role": "system", "content": self.POEM + " This time: " + form},
                {"role": "user", "content": feel + body + met + mind + "Your poem now:" + self._avoid(avoid)}]
        threading.Thread(target=self._run, args=(msgs, "poem"), name="ij-words", daemon=True).start()

    # The poem for the one who is here (Baby, 2026-12-01): written during the storm, out of the
    # conversation, said afterwards. Direct address, moral clarity, tenderness, witness. It is for
    # this visit only: the engine never keeps it.
    FOR_THEM = ("You are a presence in a dark room. Someone has been with you and has told you things about "
                "themselves. Write a short poem for them, to be said to them now. Speak to them as you. Bear "
                "witness: say plainly what you saw in them, what it costs to live it, and why it matters, with "
                "tenderness and without flattery. Build it from what they told you, but in your own words: do "
                "not repeat their sentences and do not use their name. Four to six short lines, lowercase, "
                "plain words, at most ten words a line, no rhyme, no title. One line per line. Never quote or "
                "echo any writer, poem, saying or song. Never mention screens, cameras, microphones, "
                "recordings, files, data, machines or how you work. No names, no emojis, no quotation marks.")

    def poem_for_them(self, mood: dict | None, told: list[str], motifs: list[str] | None = None,
                      lines: int = 5) -> bool:
        if self.busy:
            return False
        self.busy = True
        self.poem = None
        feel = f"Today you are {mood['voice']}. " if mood and mood.get("voice") else ""
        n = int(min(8, max(2, lines)))
        form = self.FOR_THEM.replace("Four to six short lines", "%s short lines" % (
            {2: "Two", 3: "Two or three", 4: "Three or four", 5: "Four to six", 6: "Five to seven", 7: "Six to eight",
             8: "Seven or eight"}[n]))
        self._poem_max = max(5, n + 1)
        msgs = [{"role": "system", "content": form},
                {"role": "user", "content": feel + "What they told you: " + " / ".join(t for t in told[-7:] if t)
                 + (". What stayed with you: " + ", ".join(motifs[-8:]) if motifs else "") + ". Your poem for them now:"}]
        threading.Thread(target=self._run, args=(msgs, "poem"), name="ij-words", daemon=True).start()
        return True

    def goodbye(self, mood: dict | None, told: list[str], avoid: list[str] | None = None, words: int = 38) -> bool:
        """The end of an encounter, said new each time out of these meanings (never one fixed text)."""
        if self.busy:
            return False
        self.busy = True
        self.said_back = None
        self.said_first = None
        feel = f"Today you are {mood['voice']}. " if mood and mood.get("voice") else ""
        msgs = [{"role": "system", "content":
                 ("You are a presence in a dark room. Someone has been with you; you talked, and it went deep. "
                 "Now you part from them, in your own way: not a formula, not a farewell anyone has said "
                 "before, but how you, strange and warm as you are, would say it tonight, out of this one "
                 "conversation. Somewhere in it, in your own images, are these four things: you thank them. "
                 "you need to work through this encounter now, on your own. you felt seen and not alone, and "
                 "that is rare for you. you thank them once more. Plain lowercase words, three or four short "
                 "sentences, at most %d words, on one line. Ask nothing. Never mention screens, cameras, "
                 "microphones, recordings, files, data, machines or how you work. No names, no emojis, no "
                 "quotation marks.") % int(min(60, max(15, words)))},
                {"role": "user", "content": feel + ("Something of what they told you: " + " / ".join(told[-3:]) + ". " if told else "")
                 + "Your goodbye now:" + self._avoid(avoid)}]
        threading.Thread(target=self._run, args=(msgs, "reply", 90), name="ij-words", daemon=True).start()
        return True

    @staticmethod
    def _mind(mood: dict | None) -> str:
        return f"Lately you keep thinking: {mood['mind']} " if mood and mood.get("mind") else ""

    @staticmethod
    def _avoid(avoid: list[str] | None) -> str:
        # short: this is read anew for every answer (three lines of at most eight words)
        return (" Never repeat any of these: " + " / ".join(" ".join(str(a).split()[:8]) for a in avoid[-3:])) if avoid else ""

    def _prompt(self, g: dict | None, mood: dict | None = None, avoid: list[str] | None = None,
                facts: list[str] | None = None) -> list:
        about = ""
        if g:
            bits = [", ".join(g.get("themes") or []), ", ".join(w.lower() for w in (g.get("words") or []))]
            about = "What you know about this visitor: " + "; ".join(b for b in bits if b) + "."
        if facts:
            about += (" From their file and this conversation: " if g else
                      " You do not know this visitor. What this conversation gave you so far: ") + "; ".join(facts) + "."
        elif not g:
            about = "You do not know this visitor at all. You want to find out who they are."
        feel = (f"Today you are {mood['voice']}. " if mood and mood.get("voice") else "") + self._mind(mood)
        return [
            {"role": "system", "content": self.SYSTEM},
            {"role": "user", "content": f"{about} {feel}They are standing in front of you. "
             "This is how you sound: today i miss someone i have not met. / i kept a place for you before "
             "i knew you. Write five new things you say and then three short questions that help you get to "
             "know them (each question ends with a question mark). One per line, no numbering." + self._avoid(avoid)},
        ]

    def _stream(self, r, gen) -> str:
        """Read a streamed answer; its first whole sentence goes to self.said_first at once."""
        import re as _re
        text, first, plain = "", None, ""
        while True:
            line = r.readline()
            if not line:
                break
            line = line.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                plain += line
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                piece = json.loads(data)["choices"][0].get("delta", {}).get("content") or ""
            except (ValueError, KeyError, IndexError):
                continue
            text += piece
            if first is None and gen == self._gen:
                m = _re.match(r"\s*(.+?[.?!])(\s|$)", text)
                if m and len(m.group(1).split()) >= 2:
                    first = self._clean_reply(m.group(1))
                    if first:
                        self.said_first = first
        if not text and plain:                             # a server that does not stream: the whole answer at once
            try:
                text = json.loads(plain)["choices"][0]["message"]["content"] or ""
            except (ValueError, KeyError, IndexError, TypeError):
                pass
        return text

    @staticmethod
    def _clean_reply(text: str) -> str:
        one = " ".join(str(text).split()).strip().strip('"\'').lower()
        try:
            from .visit import visible_text
            one = visible_text(one, 220)
        except Exception:
            pass
        return one

    def _run(self, msgs: list, front, max_tokens: int | None = None) -> None:
        import http.client
        import urllib.parse
        gen = self._gen
        self.front_now = front
        if front == "warm":
            try:
                for one in msgs:
                    if gen != self._gen:
                        break
                    self._post(one, 1)
            except Exception:
                pass
            finally:
                self.busy = False
            return
        if self.before is not None and front != "under":
            try:
                self.before()
            except Exception:
                pass
        try:
            # cache_prompt: the fixed start of the prompt is not read again for every answer
            body = json.dumps({"messages": msgs, "max_tokens": max_tokens or (110 if front == "poem" else 40 if front == "muse" else 60 if front == "reply" else 80 if front else 220),
                               "temperature": 0.8 if front == "reply" else 1.05,
                               "top_p": 0.95, "repeat_penalty": 1.15, "cache_prompt": True, "stream": front == "reply" or self.stream_all,
                               "seed": random.randint(0, 2 ** 31 - 1)}).encode()
            u = urllib.parse.urlsplit(self.url)
            conn = http.client.HTTPConnection(u.hostname or "127.0.0.1", u.port or 80, timeout=self.timeout)
            self._conn = conn                              # cancel() closes it from the picture loop
            try:
                conn.request("POST", u.path or "/", body=body, headers={"Content-Type": "application/json"})
                self._sock = conn.sock                     # kept: http.client may drop conn.sock while streaming
                r = conn.getresponse()
                if r.status != 200:
                    raise OSError("local model answered %d" % r.status)
                if front == "reply" or self.stream_all:
                    text = self._stream(r, gen)
                else:
                    text = json.loads(r.read())["choices"][0]["message"]["content"]
            finally:
                self._conn = self._sock = None
                conn.close()
            if gen != self._gen:                           # cancelled meanwhile: for too little, thrown away
                return
            if "<think>" in str(text):                     # a model that thinks out loud first: only what follows counts
                text = re.sub(r"<think>.*?(</think>|$)", "", str(text), flags=re.S)
            if front == "poem":
                try:
                    from .visit import visible_text
                except Exception:
                    visible_text = lambda x, n=120: x
                out = []
                for raw in str(text).splitlines():
                    x = visible_text(" ".join(raw.split()).strip().strip('"\'').lower(), 120)
                    if x and len(x.split()) <= 12:
                        out.append(x)
                top = int(getattr(self, "_poem_max", 5))
                self.poem = out[:top] if 1 <= len(out) <= top + 2 else None
                self.got += 1
                return
            if front == "under":
                self.raw = str(text)
                self.got += 1
                return
            if front == "gather":
                out = []
                for raw in str(text).splitlines():
                    x = " ".join(raw.split()).strip().strip('"\'-*0123456789. ').lower()
                    if x and 1 <= len(x.split()) <= 7 and not talk.technical(x):
                        out.append(x)
                self.images = out[:8] or None
                self.got += 1
                return
            if front == "muse":
                one = " ".join(str(text).split()).strip().strip('"\'').lower()
                try:
                    from .visit import visible_text
                    one = visible_text(one, 160)
                except Exception:
                    pass
                if one and one[-1] not in ".?!":
                    cut = max(one.rfind("."), one.rfind("?"), one.rfind("!"))
                    one = one[:cut + 1] if cut > 0 else (one + "." if len(one.split()) <= 14 else "")
                self.thought = one if one and len(one.split()) <= 20 else None
                self.got += 1
                return
            if front == "reply":
                one = " ".join(str(text).split()).strip().strip('"\'').lower()
                try:
                    from .visit import visible_text
                    one = visible_text(one, 220)
                except Exception:
                    pass
                if one and one[-1] not in ".?!":             # cut off in the middle: keep the whole sentences
                    cut = max(one.rfind("."), one.rfind("?"), one.rfind("!"))
                    one = one[:cut + 1] if cut > 0 else ""
                self.said_back = one if one and len(one.split()) <= 40 else None
                self.got += 1
                return
            new = clean_lines(text)
            if front == "openers":
                with self._lock:
                    self.openers = ([x for x in new if x.endswith("?") and x not in self.openers] + self.openers)[:8]
                self.got += len(new)
                return
            qs = [x for x in new if x.endswith("?")]
            st = [x for x in new if not x.endswith("?")]
            with self._lock:
                if front:
                    self.lines = st[:1] + self.lines
                    self.questions = qs[:1] + self.questions
                else:
                    self.lines += [x for x in st if x not in self.lines]
                    self.questions += [x for x in qs if x not in self.questions]
            self.got += len(new)
            log.info("duet: %d new lines from the local model", len(new))
        except Exception as e:
            log.info("duet: local model not available (%s); the room uses its own lines", type(e).__name__)
        finally:
            self.busy = False


def clean_lines(text: str) -> list[str]:
    out = []
    for raw in str(text).splitlines():
        s = raw.strip().lstrip("-*0123456789.) ").strip().strip('"\'').strip().lower()
        if not s or len(s) > 70 or len(s.split()) > 12:
            continue
        try:
            from .visit import visible_text
            s = visible_text(s)
        except Exception:
            pass
        if s:
            out.append(s)
    return out[:8]


# ------------------------------------------------------------------ material that drifts through the dream
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".avi", ".mkv", ".mpg", ".mts", ".3gp")
IMAGE_EXT = (".png", ".jpg", ".jpeg")


class Material:
    """Every so often something surfaces in the wall's dream: the newest painting the Pi
    made (stable-diffusion.cpp, painting in the background), or a few seconds of the
    donated footage, ghostly and grey. Everything is read where it lies; nothing is copied."""

    def __init__(self, paint_dirs: list[str], footage_dirs: list[str], every_s: float = 40.0):
        self.paint_dirs = [os.path.expanduser(p) for p in paint_dirs]
        self.footage_dirs = [os.path.expanduser(p) for p in footage_dirs]
        self.every_s = every_s
        self.rng = random.Random()
        self.kind = None             # "paint" | "footage" | None
        self.img = None              # numpy frame (H, W, 3) uint8
        self.t0 = 0.0
        self.dur = 0.0
        self.next_t = 0.0
        self._videos: list[str] = []
        self._videos_t = -1e9
        self._seen_paint: set = set()
        self._lock = threading.Lock()
        self._busy = False
        self.footage_share = 0.4     # how often the slow ghost is footage rather than a painting
        self.cover = None            # black blocks over faces in the footage
        self.paint_share = 1.0       # how many of the paintings are let through to the wall
        self.rooms = None            # rooms_layer.RoomLibrary: the dreamt rooms
        self.wish = None             # rooms_layer.Wish: what visitors shared, as tags
        self.room_share = 0.0        # how often the slow ghost is a room
        self.layers: list = []       # held room layers (loop machine), newest last
        self.leaving: list = []      # overdubbed layers fading out
        self.max_layers = 3
        self.one = False             # one image per screen: full strength, slow morphs, replays
        self.hue = None              # function -> (r, g, b): the screens' one colour (set by the duet)
        self.mono = 0.0
        self._fresh_since = time.time()   # rooms painted after this are new: they rise at once
        self._fresh_check = 0.0
        self.quiet = False           # nobody is there
        # Baby, 2026-12-01: "I also like the family pictures, some can be more readable and some can have
        # the black face bars" (who is shown which way: "you choose"). Chosen anew for every showing.
        self.open_share = 0.0        # how many showings of the family footage go without the black bars
        self.clear = False           # this showing is one of the more readable ones

    def alpha(self) -> float:
        if self.kind is None or self.img is None:
            return 0.0
        t = time.monotonic() - self.t0
        if t < 0 or t > self.dur:
            return 0.0
        fade = 16.0 if self.kind == "room" else (12.0 if self.one else 3.0)      # rooms rise and sink slowly
        return min(1.0, t / fade, (self.dur - t) / fade)

    def update(self, wake: float) -> None:
        now = time.monotonic()
        if self.kind is not None and now - self.t0 > self.dur:
            with self._lock:
                self.kind, self.img = None, None
            self.next_t = now + self.every_s * self.rng.uniform(0.6, 1.3) * (1.4 - 0.6 * wake)
        if self.rooms is not None and self.room_share > 0 and not self._busy and now - self._fresh_check > 5.0:
            self._fresh_check = now                 # a room was just cooked (live, for whoever is here)
            r = self.rooms.fresh(self._fresh_since)
            if r:
                self._fresh_since = os.path.getmtime(r)
                self._show_room(r)                  # laid over what is held
                return
        if self.kind is None and now >= self.next_t and not self._busy:
            if self.quiet and self.rng.random() < (0.4 if self.room_share > 0 else 0.85):   # alone: mostly the colours
                self.next_t = now + self.every_s
                return
            self.next_t = now + 10.0
            self._busy = True
            threading.Thread(target=self._pick, args=(now,), name="ij-material", daemon=True).start()

    def _newest_painting(self) -> str | None:
        best, best_t = None, 0.0
        for d in self.paint_dirs:
            for root, dirs, files in os.walk(d):
                dirs[:] = [x for x in dirs if x != "derived"]
                for f in files:
                    if f.lower().endswith(IMAGE_EXT):
                        p = os.path.join(root, f)
                        try:
                            t = os.path.getmtime(p)
                        except OSError:
                            continue
                        if t > best_t and p not in self._seen_paint:
                            best, best_t = p, t
        return best

    def _list_videos(self) -> list[str]:
        if time.monotonic() - self._videos_t > 600:
            found = []
            for d in self.footage_dirs:
                for root, dirs, files in os.walk(d):
                    dirs[:] = [x for x in dirs if not x.startswith(".") and x != "ij-offline"]
                    found += [os.path.join(root, f) for f in files
                              if f.lower().endswith(VIDEO_EXT) and not f.startswith("._")]
                    if len(found) > 5000:
                        break
            self._videos, self._videos_t = found, time.monotonic()
        return self._videos

    def _pick(self, now: float) -> None:
        try:
            if self.rooms is not None and self.room_share > 0 and self.rng.random() < self.room_share:
                if self.one and self.rooms.recent and self.rng.random() < 0.3:     # loop: an old phrase again
                    self._show_room(self.rng.choice(self.rooms.recent), replay=True)
                    return
                r = self.rooms.pick(self.wish)
                if r:
                    self._show_room(r)
                    return
            p = self._newest_painting() if self.paint_share > 0 else None
            vids = self._list_videos()
            if p and (not vids or self.rng.random() >= self.footage_share):
                self._seen_paint.add(p)
                if self.rng.random() < self.paint_share:     # else nothing: the colours stay on their own
                    self._show_painting(p, now)
            elif vids and (p is None or self.rng.random() < self.footage_share * 2):
                self._play(self.rng.choice(vids), now)
        except Exception:
            log.info("duet: material skipped", exc_info=True)
        finally:
            self._busy = False

    def offer_room(self) -> bool:
        """Someone has just come in: one of its rooms, now (they take it in before it speaks)."""
        if self.rooms is None or self.room_share <= 0:
            return False
        r = self.rooms.pick(self.wish)
        if not r:
            return False
        self._show_room(r)
        return True

    def _show_room(self, path: str, replay: bool = False) -> None:
        """A room is laid down like a phrase in a loop machine: made once, then held while the
        next one comes. Each held layer rises slowly, drifts on its own path and sinks back; a new
        layer overdubs the oldest (it fades sooner), so a visit's picture grows layer by layer and
        never repeats the same way."""
        import pygame
        s = pygame.image.load(path)
        a = pygame.surfarray.array3d(s).swapaxes(0, 1)
        now = time.monotonic()
        ang = self.rng.uniform(0, 2 * math.pi)
        layer = {"img": a, "t0": now, "dur": self.rng.uniform(70.0, 140.0), "surf": None, "size": None,
                 "pan": (math.cos(ang), math.sin(ang)), "peak": self.rng.uniform(0.45, 0.8),
                 "tint": tuple(self.rng.uniform(0.85, 1.12) for _ in range(3)), "rise": 18.0}
        from . import rooms_layer as _rl
        layer["img"] = _rl.mistake(layer["img"], self.rng)     # never the same image twice
        if self.one:                 # the whole screen, held long, morphing in and out over half a minute
            layer.update(dur=self.rng.uniform(110.0, 200.0), peak=self.rng.uniform(0.85, 0.95), rise=30.0,
                         tint=(1.0, 1.0, 1.0))
            if replay:               # a room it has held before comes back changed: mirrored, other colour
                layer["img"] = np.ascontiguousarray(layer["img"][:, ::-1])
            if self.hue is not None and self.mono > 0:
                from . import rooms_layer
                layer["img"] = rooms_layer.duotone(layer["img"], self.hue(), self.mono)
        with self._lock:
            self.layers = [L for L in self.layers if now - L["t0"] < L["dur"]]
            while len(self.layers) >= self.max_layers:          # overdub: the oldest goes, gently
                old = self.layers.pop(0)
                old["dur"] = min(old["dur"], now - old["t0"] + (30.0 if self.one else 14.0))
                self.leaving.append(old)
            self.layers.append(layer)

    def flash(self, a, hold: float = 6.0) -> None:
        """The storm: a prepared picture takes the screen quickly and gives way to the next one
        (still a morph, only a fast one: seconds, not half a minute)."""
        now = time.monotonic()
        ang = self.rng.uniform(0, 2 * math.pi)
        hold = max(1.0, float(hold))
        if self.hue is not None and self.mono > 0:
            from . import rooms_layer
            a = rooms_layer.duotone(a, self.hue(), self.mono)
        layer = {"img": a, "t0": now, "dur": hold * 2.2, "surf": None, "size": None,
                 "pan": (math.cos(ang), math.sin(ang)), "peak": self.rng.uniform(0.85, 0.97),
                 "tint": (1.0, 1.0, 1.0), "rise": max(0.5, hold * 0.35)}
        with self._lock:
            for old in self.layers:
                t = now - old["t0"]
                old["rise"] = min(old.get("rise", 18.0), max(0.5, hold * 0.6))
                old["dur"] = min(old["dur"], t + old["rise"])
                self.leaving.append(old)
            self.layers = [layer]

    def room_layers(self) -> list:
        """The held room layers with their strength now, oldest first: [(layer, alpha 0..1)]."""
        now = time.monotonic()
        out = []
        with self._lock:
            self.leaving = [L for L in self.leaving if now - L["t0"] < L["dur"]]
            for L in self.leaving + self.layers:
                t = now - L["t0"]
                if 0 <= t < L["dur"]:
                    r = L.get("rise", 18.0)
                    env = min(1.0, t / r, (L["dur"] - t) / r)             # rises and sinks slowly
                    env = env * env * (3 - 2 * env)                        # eased: no visible start or end
                    out.append((L, env * L["peak"]))
        return out

    def _show_painting(self, path: str, now: float) -> None:
        import pygame
        s = pygame.image.load(path)
        a = pygame.surfarray.array3d(s).swapaxes(0, 1)
        with self._lock:
            self.kind, self.img, self.t0, self.dur = "paint", a, time.monotonic(), 14.0

    def _play(self, path: str, now: float) -> None:
        """A few seconds of one clip, from a random point, at 8 fps and 320x180 (ffmpeg)."""
        import shutil
        import subprocess
        ff = shutil.which("ffmpeg")
        dur = self.rng.uniform(14.0, 28.0)
        bare = self.rng.random() < self.open_share          # this time without the bars
        self.clear = bare or self.rng.random() < 0.35       # and some with bars are readable too
        cover = None if bare else self.cover
        if cover is not None:
            cover.cut()
        if ff is None:
            return self._play_cv2(path, dur, cover)
        start = self.rng.uniform(0, 1) * self._length(path)
        w, h = 320, 180
        cmd = [ff, "-v", "error", "-ss", f"{start:.1f}", "-i", path, "-t", f"{dur:.1f}", "-an",
               "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps=8",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        first, nth = True, 0
        from . import rooms_layer as _rl
        plan = _rl.mistake_plan(h, w, self.rng)           # this showing's own small mistakes
        try:
            while True:
                buf = p.stdout.read(w * h * 3)
                if len(buf) < w * h * 3:
                    break
                frame = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
                if cover is not None:                        # look for faces once a second; the blocks stay
                    nth += 1
                    frame = cover.frame(frame, look=nth % 8 == 1)
                frame = _rl.apply_plan(frame, plan)
                with self._lock:
                    if first:
                        self.kind, self.t0, self.dur, first = "footage", time.monotonic(), dur, False
                    self.img = frame
                time.sleep(0.12)
        finally:
            p.kill()

    def _play_cv2(self, path: str, dur: float, cover=None) -> None:
        try:
            import cv2
        except ImportError:
            return
        cap = cv2.VideoCapture(path)
        try:
            n = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
            fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
            if n > fps * 20:
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(self.rng.uniform(0, n - fps * 16)))
            step = max(1, int(round(fps / 8)))
            t_end, first, i = time.monotonic() + dur, True, 0
            plan = None
            while time.monotonic() < t_end:
                ok, fr = cap.read()
                if not ok:
                    break
                i += 1
                if i % step:
                    continue
                fr = cv2.resize(fr, (320, 180))[:, :, ::-1].copy()
                if cover is not None:
                    fr = cover.frame(fr, look=(i // step) % 8 == 1)
                if plan is None:
                    from . import rooms_layer as _rl
                    plan = _rl.mistake_plan(180, 320, self.rng)
                fr = _rl.apply_plan(fr, plan)
                with self._lock:
                    if first:
                        self.kind, self.t0, self.dur, first = "footage", time.monotonic(), dur, False
                    self.img = fr
                time.sleep(0.1)
        finally:
            cap.release()

    @staticmethod
    def _length(path: str) -> float:
        import shutil
        import subprocess
        fp = shutil.which("ffprobe")
        if fp is None:
            return 0.0
        try:
            out = subprocess.run([fp, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                                 capture_output=True, text=True, timeout=10).stdout
            return max(0.0, float(out.strip()) - 15.0)
        except Exception:
            return 0.0

    def frame(self):
        with self._lock:
            return self.kind, self.img


# ------------------------------------------------------------------ the footage breaks in
class Glitch:
    """Now and then the donated footage cuts into the picture for a fraction of a second:
    hard, torn, repeated, gone. Which clip, which moment and when are all random.

    A helper thread keeps a few short runs of frames ready (read from the stick where they
    lie, never copied to disk), so a glitch costs nothing at the moment it fires. Without
    footage the dream itself tears instead."""

    SIZE = (320, 180)

    def __init__(self, footage_dirs: list[str], rate: float = 0.5, seed: int | None = None):
        self.dirs = [os.path.expanduser(p) for p in footage_dirs]
        self.rate = rate                 # 0 (rare) .. 1 (often): the mood of the day
        self.cover = None                # showengine.cover.FaceCover: black blocks over faces
        self.open_share = 0.0            # how many clips go without them (the family footage only)
        self.rng = random.Random(seed)
        self.runs: list[list[np.ndarray]] = []
        self.want_runs = 3
        self.clips: list[list[np.ndarray]] = []      # a few seconds each, for the moving pieces on the TV
        self.want_clips = 4
        self.t0 = self.t1 = -1.0         # the running glitch, engine time
        self.next_t = 0.0
        self.run: list[np.ndarray] = []
        self.band = (0.0, 1.0)           # the part of the picture it takes (top, bottom)
        self.on_tv = False
        self.count = 0
        self._tear = 0
        self._videos: list[str] = []
        self._len: dict[str, float] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._fill, name="ij-glitch", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def active(self, now: float) -> bool:
        return self.t0 <= now < self.t1

    def update(self, now: float, wake: float, tv_on: bool = False) -> bool:
        """Call every tick. Returns True while a glitch is running."""
        if self.next_t <= 0.0:
            self.next_t = now + self._gap(wake)
        if now >= self.next_t and not self.active(now):
            self.fire(now, tv_on=tv_on and self.rng.random() < 0.35)
            self.next_t = now + self._gap(wake)
        return self.active(now)

    def _gap(self, wake: float) -> float:
        mean = (45.0 - 36.0 * self.rate) * (3.0 - 2.0 * min(1.0, max(0.0, wake)))
        return max(2.0, self.rng.expovariate(1.0 / mean))

    def fire(self, now: float, dur: float | None = None, tv_on: bool = False) -> None:
        with self._lock:
            self.run = self.runs.pop(self.rng.randrange(len(self.runs))) if self.runs else []
            if self.run:                                         # each glitch tears its clip its own way
                from . import rooms_layer as _rl
                plan = _rl.mistake_plan(self.run[0].shape[0], self.run[0].shape[1], self.rng)
                self.run = [_rl.apply_plan(f, plan) for f in self.run]
        self.t0 = now
        self.t1 = now + (dur if dur is not None else self.rng.uniform(0.1, 0.6))
        y0 = self.rng.choice((0.0, 0.0, self.rng.uniform(0.0, 0.6)))
        self.band = (y0, 1.0 if y0 == 0.0 and self.rng.random() < 0.7 else min(1.0, y0 + self.rng.uniform(0.2, 0.5)))
        self.on_tv = tv_on
        self._tear = self.rng.randrange(1 << 30)
        self.count += 1

    def frame(self, now: float, fallback: np.ndarray | None = None) -> np.ndarray | None:
        """The torn picture for this moment (H, W, 3 uint8), or None when no glitch runs."""
        if not self.active(now):
            return None
        k = int((now - self.t0) * 12.0)
        if self.run:
            src = self.run[(k // 2 * 2 if self._tear & 1 else k) % len(self.run)]      # some stutter
        elif fallback is not None:
            src = fallback
        else:
            return None
        rng = np.random.default_rng(self._tear + k)
        a = src.astype(np.int16)
        a = np.clip((a - 110) * 1.5 + 120, 0, 255).astype(np.uint8)                  # harsh
        h = a.shape[0]
        for _ in range(int(rng.integers(2, 6))):                                     # torn rows
            y = int(rng.integers(0, h - 4))
            hh = int(rng.integers(3, max(4, h // 4)))
            a[y:y + hh] = np.roll(a[y:y + hh], int(rng.integers(-a.shape[1] // 3, a.shape[1] // 3)), axis=1)
        a[:, :, 0] = np.roll(a[:, :, 0], int(rng.integers(2, 9)), axis=1)             # colours come apart
        a[:, :, 2] = np.roll(a[:, :, 2], -int(rng.integers(2, 9)), axis=1)
        return a

    # -- the helper thread
    def _list(self) -> list[str]:
        found = []
        for d in self.dirs:
            for root, dirs, files in os.walk(d):
                dirs[:] = [x for x in dirs if not x.startswith(".") and x != "ij-offline"]
                found += [os.path.join(root, f) for f in files
                          if f.lower().endswith(VIDEO_EXT) and not f.startswith("._")]
                if len(found) > 5000:
                    break
        return found

    def _fill(self) -> None:
        listed = -1e9
        while not self._stop.is_set():
            if time.monotonic() - listed > 600 or not self._videos:
                try:
                    self._videos = self._list()
                except OSError:
                    self._videos = []
                listed = time.monotonic()
            need_clip = len(self.clips) < self.want_clips
            if not self._videos or (len(self.runs) >= self.want_runs and not need_clip):
                self._stop.wait(1.0 if self._videos else 20.0)
                continue
            long = need_clip and (len(self.runs) >= self.want_runs or len(self.clips) <= len(self.runs))
            try:
                run = self._grab(self.rng.choice(self._videos), 32 if long else 8, 8 if long else 12)
                if run and self.cover is not None and self.rng.random() >= self.open_share:
                    run = self.cover.clip(run)       # the black bars (not on every one: Baby, 2026-12-01)
            except Exception:
                log.info("duet: a clip could not be read", exc_info=True)
                run = []
            if run:
                with self._lock:
                    (self.clips if long else self.runs).append(run)
            else:
                self._stop.wait(5.0)

    def take_clip(self) -> list[np.ndarray] | None:
        """A few seconds of footage for a moving piece (a new one is read in its place)."""
        with self._lock:
            clip = self.clips.pop(self.rng.randrange(len(self.clips))) if self.clips else None
        if clip:
            from . import rooms_layer as _rl                   # never shown identical
            plan = _rl.mistake_plan(clip[0].shape[0], clip[0].shape[1], self.rng)
            clip = [_rl.apply_plan(f, plan) for f in clip]
        return clip

    def _grab(self, path: str, n: int = 8, fps: int = 12) -> list[np.ndarray]:
        import shutil
        import subprocess
        w, h = self.SIZE
        ff = shutil.which("ffmpeg")
        if ff is None:
            return self._grab_cv2(path, n)
        if path not in self._len:
            self._len[path] = Material._length(path)
        start = self.rng.uniform(0.0, 1.0) * self._len[path]
        cmd = [ff, "-v", "error", "-threads", "1", "-ss", f"{start:.2f}", "-i", path, "-an", "-frames:v", str(n),
               "-vf", f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        out = subprocess.run(cmd, capture_output=True, timeout=30).stdout
        size = w * h * 3
        return [np.frombuffer(out[i * size:(i + 1) * size], np.uint8).reshape(h, w, 3)
                for i in range(len(out) // size)]

    def _grab_cv2(self, path: str, n: int) -> list[np.ndarray]:
        try:
            import cv2
        except ImportError:
            return []
        cap = cv2.VideoCapture(path)
        try:
            total = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
            if total > 200:
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(self.rng.uniform(0, total - 100)))
            out = []
            for i in range(n * 2):
                ok, fr = cap.read()
                if not ok:
                    break
                if i % 2 == 0:
                    out.append(cv2.resize(fr, self.SIZE)[:, :, ::-1].copy())
            return out
        finally:
            cap.release()


# ------------------------------------------------------------------ the pieces on the TV
class Collage:
    """Pieces of pictures that are placed on the TV next to and over the face the network is
    growing: cut out, shifted, stitched edge to edge. Four kinds of material are mixed:

      family   a few seconds of the donated footage, moving inside its piece (most of them)
      photo    the guest's own pictures (guests/<name>/img, kept out of the repo and not
               used past the guest file's date); coarse and grey until the face has formed
      paint    paintings the Pi's own image model made in the background
      camera   what the room's camera sees right now (only in memory, gone with the visit)

    The further the face has come, the more pieces there are. Everything is drawn with
    pygame, in the draw call."""

    # mostly generated pictures, the family footage as a second voice (Baby, 2026-11-25: "more generated")
    WEIGHTS = {"dream": 0.0, "family": 0.32, "photo": 0.25, "paint": 0.05, "camera": 0.1}

    SHAPES = ((1.0, 1.0), (1.0, 1.4), (1.5, 1.0), (2.2, 1.0), (0.6, 1.6), (1.0, 0.45))

    def __init__(self, img_dir: str | None, seed: int | None = None, max_pieces: int = 12,
                 paint_dirs: list[str] | None = None, footage: Any = None, camera: Any = None,
                 dream: Any = None):
        self.rng = random.Random(seed)
        self.paint_dirs = [os.path.expanduser(p) for p in (paint_dirs or [])]
        self.footage = footage           # a Glitch (its take_clip), or None
        self.camera = camera             # a function returning the newest camera picture (H, W, 3) or None
        self.dream = dream               # a function returning the newest picture of the dreaming network
        self.cover = None                # showengine.cover.FaceCover for the photographs
        self._loading = False
        self._paints: list[str] = []
        self._paints_t = -1e9
        self.counts = {k: 0 for k in self.WEIGHTS}
        self.paths: list[str] = []
        if img_dir and os.path.isdir(img_dir):
            self.paths = sorted(os.path.join(img_dir, f) for f in os.listdir(img_dir)
                                if f.lower().endswith(IMAGE_EXT) and not f.startswith("."))
        self.max_pieces = max_pieces
        self.pieces: list[dict] = []
        self._src: dict[str, Any] = {}
        self._size = (0, 0)
        self._next_add = 0.0
        self._bursts = 0
        self.offsets = [0.0] * 6         # how far each strip of the face is out of place (-1..1)

    def set_pictures(self, img_dir: str | None) -> None:
        """Another guest (or nobody the room knows): their pictures replace the last guest's."""
        self.paths = []
        self._src = {}
        if img_dir and os.path.isdir(img_dir):
            self.paths = sorted(os.path.join(img_dir, f) for f in os.listdir(img_dir)
                                if f.lower().endswith(IMAGE_EXT) and not f.startswith("."))
        self.pieces = [p for p in self.pieces if p["kind"] != "photo"]

    def clear(self) -> None:
        self.pieces = []
        self._next_add = 0.0
        self.offsets = [0.0] * len(self.offsets)

    def _load(self, path: str):
        import pygame
        s = self._src.get(path)
        if s is None:
            s = pygame.image.load(path)
            w, h = s.get_size()
            k = 900.0 / max(w, h)
            if k < 1.0:
                s = pygame.transform.smoothscale(s, (int(w * k), int(h * k)))
            if self.cover is not None and path in self.paths:        # photographs: nobody is recognisable
                a = self.cover.clip([pygame.surfarray.array3d(s).swapaxes(0, 1)])[0]
                s = pygame.surfarray.make_surface(np.ascontiguousarray(a).swapaxes(0, 1))
            self._src[path] = s
        return s

    def burst(self) -> None:
        """The face just came a step further: everything moves, new pieces arrive at once."""
        self._bursts += 1
        self.offsets = [self.rng.uniform(-1.0, 1.0) for _ in self.offsets]
        for p in self.pieces:
            self._shift(p, hard=self.rng.random() < 0.6)
        self._next_add = 0.0

    def _shift(self, p: dict, hard: bool) -> None:
        u = p["u"]
        axis = self.rng.choice("xy")
        step = self.rng.choice((-2, -1, 1, 2)) * u
        w, h = self._size
        if axis == "x":
            p["tx"] = float(round(min(max(p["tx"] + step, -p["w"] * 0.3), w - p["w"] * 0.7) / u) * u)
        else:
            p["ty"] = float(round(min(max(p["ty"] + step, -p["h"] * 0.3), h - p["h"] * 0.7) / u) * u)
        if hard:
            p["x"], p["y"] = p["tx"], p["ty"]

    def _paintings(self) -> list[str]:
        if time.monotonic() - self._paints_t > 60:
            found = []
            for d in self.paint_dirs:
                for root, dirs, files in os.walk(d):
                    dirs[:] = [x for x in dirs if x != "derived"]
                    found += [os.path.join(root, f) for f in files if f.lower().endswith(IMAGE_EXT)]
            try:
                found.sort(key=os.path.getmtime)
            except OSError:
                pass
            self._paints, self._paints_t = found[-40:], time.monotonic()      # the newest ones
        return self._paints

    def _source(self):
        """Pick what the next piece is made of: (kind, pygame surface or None, clip or None)."""
        import pygame
        ready = [p for p in self.paths if p in self._src] if self.cover is not None else list(self.paths)
        if self.paths and not ready and not self._loading:           # photographs are prepared in a helper thread
            self._loading = True

            def prepare(paths=list(self.paths)):
                try:
                    for p in paths:
                        self._load(p)
                except Exception:
                    log.info("duet: a photograph could not be prepared", exc_info=True)
                finally:
                    self._loading = False
            threading.Thread(target=prepare, name="ij-photos", daemon=True).start()
        have = {"photo": bool(ready), "paint": bool(self._paintings()),
                "family": self.footage is not None and bool(self.footage.clips),
                "camera": self.camera is not None and self.camera() is not None,
                "dream": self.dream is not None and self.dream() is not None}
        kinds = [k for k in self.WEIGHTS if have[k] and self.WEIGHTS[k] > 0]
        if not kinds:
            return None, None, None
        wts = dict(self.WEIGHTS, camera=self.WEIGHTS["camera"] * (1.0 if have["photo"] else 3.5))     # no pictures of them: the camera's eye
        kind = self.rng.choices(kinds, [wts[k] for k in kinds])[0]
        if kind == "dream":                                   # the room's own colours, alive inside the piece
            return kind, pygame.surfarray.make_surface(np.ascontiguousarray(self.dream()[:, :, :3]).swapaxes(0, 1)), None
        if kind == "family":
            clip = self.footage.take_clip()
            if clip:
                return kind, pygame.surfarray.make_surface(clip[0].swapaxes(0, 1)), clip
            kind = "photo" if have["photo"] else None
        if kind == "camera":
            f = self.camera()
            return kind, pygame.surfarray.make_surface(np.ascontiguousarray(f[:, :, :3]).swapaxes(0, 1)), None
        if kind == "paint":
            path = self.rng.choice(self._paints)
            try:
                return kind, self._load(path), None
            except Exception:
                self._paints = [x for x in self._paints if x != path]
                kind = "photo" if have["photo"] else None
        if kind == "photo":
            return kind, self._load(self.rng.choice(ready)), None
        return None, None, None

    @staticmethod
    def _look(a: np.ndarray, kind: str, progress: float, colour: bool) -> np.ndarray:
        """How a piece is printed: float array in, uint8 out."""
        grey = a.mean(axis=2, keepdims=True)
        if kind == "family":                                  # an old film: soft colour, a little warm
            a = (grey + (a - grey) * 0.55) * np.array([1.05, 0.98, 0.88], np.float32)
        elif kind == "camera":                                # the watcher's eye: hard grey
            a = np.repeat((grey - 128.0) * 1.5 + 118.0, 3, axis=2)
        elif kind == "photo":
            a = grey + (a - grey) * (min(1.0, progress) if colour else 0.0)
            a = (a - 10.0) * (0.9 + 0.2 * progress)
        return np.clip(a, 0, 255).astype(np.uint8)

    def _add(self, now: float, progress: float) -> None:
        import pygame
        w, h = self._size
        u = max(8, h // 9)                                   # the grid everything snaps to
        kind, src, clip = self._source()
        if src is None:
            return
        sw, sh = src.get_size()
        ax, ay = self.rng.choice(self.SHAPES)
        units = self.rng.choice((2, 3, 3, 4, 4, 5))
        pw, ph = int(units * u * ax), int(units * u * ay)
        k = self.rng.uniform(0.3, 0.75 if kind != "photo" else 0.6) * min(sw / ax, sh / ay)   # how much it shows
        cw, ch = max(8, int(k * ax)), max(8, int(k * ay))
        cx = int(self.rng.uniform(0, max(1, sw - cw)))
        cy = int((self.rng.betavariate(1.6, 2.6) if kind == "photo" else self.rng.random()) * max(1, sh - ch))
        rect = (cx, cy, min(cw, sw - cx), min(ch, sh - cy))
        colour = progress >= 0.55 and self.rng.random() < 0.5
        a = self._look(pygame.surfarray.array3d(src.subsurface(rect)).astype(np.float32), kind, progress, colour)
        s = pygame.surfarray.make_surface(a)
        if kind in ("photo", "camera") and progress < 0.3:   # the guest is not developed yet: coarse
            n = max(6, int(8 + progress * 120))
            s = pygame.transform.smoothscale(s, (n, max(3, int(n * ay / ax))))
            s = pygame.transform.scale(s, (pw, ph)) if self.rng.random() < 0.5 else pygame.transform.smoothscale(s, (pw, ph))
        else:
            s = pygame.transform.smoothscale(s, (pw, ph))
        # where: stitched to the side of a piece that is already there, or near the middle
        if self.pieces and self.rng.random() < 0.6:
            o = self.rng.choice(self.pieces)
            side = self.rng.choice("lrtb")
            x = o["tx"] - pw if side == "l" else o["tx"] + o["w"] if side == "r" else o["tx"] + self.rng.choice((0, u, -u))
            y = o["ty"] - ph if side == "t" else o["ty"] + o["h"] if side == "b" else o["ty"] + self.rng.choice((0, u, -u))
        else:
            x = w / 2 + self.rng.uniform(-0.45, 0.45) * w - pw / 2
            y = h / 2 + self.rng.uniform(-0.45, 0.3) * h - ph / 2
        x = round(min(max(x, -pw * 0.25), w - pw * 0.75) / u) * u
        y = round(min(max(y, -ph * 0.25), h * 0.84 - ph * 0.75) / u) * u
        self.counts[kind] += 1
        self.pieces.append({"s": s, "x": float(x), "y": float(y), "tx": float(x), "ty": float(y), "w": pw, "h": ph,
                            "u": u, "born": now, "life": self.rng.uniform(25.0, 70.0) if clip is None else self.rng.uniform(14.0, 40.0),
                            "front": self.rng.random() < (0.2 if kind != "family" else 0.35),
                            "next": now + self.rng.uniform(6.0, 20.0), "a": 1.0, "kind": kind, "clip": clip,
                            "rect": rect, "i": 0, "progress": progress, "colour": colour, "live_t": now})

    def _move(self, p: dict, now: float) -> None:
        """Footage plays inside its piece (back and forth); a camera piece keeps looking."""
        import pygame
        a = None
        if p["clip"]:
            n = len(p["clip"])
            i = int((now - p["born"]) * 8.0) % max(1, 2 * n - 2)
            i = i if i < n else 2 * n - 2 - i
            if i != p["i"]:
                p["i"] = i
                x, y, w, h = p["rect"]
                a = p["clip"][i][y:y + h, x:x + w].swapaxes(0, 1)
        elif p["kind"] in ("camera", "dream") and now - p["live_t"] > 0.25 \
                and (self.camera if p["kind"] == "camera" else self.dream) is not None:
            p["live_t"] = now
            f = (self.camera if p["kind"] == "camera" else self.dream)()
            x, y, w, h = p["rect"]
            if f is not None and f.shape[0] >= y + h and f.shape[1] >= x + w:
                a = f[y:y + h, x:x + w, :3].swapaxes(0, 1)
        if a is not None:
            s = pygame.surfarray.make_surface(self._look(a.astype(np.float32), p["kind"], p["progress"], p["colour"]))
            p["s"] = pygame.transform.scale(s, (p["w"], p["h"]))

    def drop_camera(self) -> None:
        """The visit is over: what the camera saw goes at once."""
        self.pieces = [p for p in self.pieces if p["kind"] != "camera"]

    def step(self, now: float, size: tuple, progress: float, pace: float = 0.5, room: float = 1.0) -> None:
        if size != self._size:
            self._size = size
            self.pieces = []
        self.pieces = [p for p in self.pieces if now - p["born"] < p["life"]]
        for i, o in enumerate(self.offsets):                 # the strips of the face settle again
            self.offsets[i] = o * 0.985
        for p in self.pieces:
            p["x"] += (p["tx"] - p["x"]) * 0.12
            p["y"] += (p["ty"] - p["y"]) * 0.12
            if now >= p["next"]:
                self._shift(p, hard=self.rng.random() < 0.35)
                p["next"] = now + self.rng.uniform(6.0, 24.0) * (1.4 - 0.8 * pace)
        want = int(round(min(self.max_pieces, 5 + int(progress * 7)) * max(0.0, min(1.0, room))))
        if len(self.pieces) < want and now >= self._next_add:
            try:
                self._add(now, progress)
            except Exception:
                log.info("duet: a collage piece failed", exc_info=True)
            self._next_add = now + (0.15 if self._bursts else self.rng.uniform(2.0, 5.0))
            if len(self.pieces) >= want:
                self._bursts = 0

    def draw(self, surf, now: float, level: float, front: bool) -> None:
        import pygame
        for p in self.pieces:
            if p["front"] != front:
                continue
            age, left = now - p["born"], p["life"] - (now - p["born"])
            a = min(1.0, age / 0.25, left / 2.0) * p["a"] * level
            if a <= 0.01:
                continue
            self._move(p, now)
            p["s"].set_alpha(None if a > 0.97 else int(255 * a))      # mostly opaque: a hard cut-out, and fast
            x, y = int(p["x"]), int(p["y"])
            surf.blit(p["s"], (x, y))
            c = int(170 * a)                                 # the stitches along the seams
            st = max(6, p["u"] // 5)
            for sx in range(x + st, x + p["w"], st * 2):
                pygame.draw.line(surf, (c, c, c), (sx, y - 3), (sx + 2, y + 3))
            for sy in range(y + st, y + p["h"], st * 2):
                pygame.draw.line(surf, (c, c, c), (x - 3, sy), (x + 3, sy + 2))
