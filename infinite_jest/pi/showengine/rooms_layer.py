"""The rooms the machine dreams, and how what a visitor shares steers them.

Three small things the duet uses (Baby, 2026-11-30: no figurative pictures, far fewer
collage pieces, big rooms, the colour morphing, glitches, a face that is not too literal,
and the visitor's sharing shaping the imagery; and grow slowly, never bang it out):

  RoomLibrary   the dreamt rooms in visuals/bank/room (made by visuals/rooms/make_rooms.py,
                ahead of time and by the Pi's painter); picks one that answers the wish.
  Wish          what this and the last visits shared, as TAGS only (rooms + palettes, from
                the person's own image words and the mood bend). The words are dropped at
                once. The wish is kept in memory and in /dev/shm for the painter, so rooms
                painted after a visit come from it ("digesting"). Gone at every restart.
  afterglow     the face, less literal: no detail, a few soft bands of luminous colour,
                hollow dark eyes, a halo. Cheap numpy on the small face frame.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import random
import time

import numpy as np

log = logging.getLogger("showengine.rooms")

HERE = os.path.dirname(os.path.abspath(__file__))
IJ = os.path.normpath(os.path.join(HERE, "..", ".."))
WISH_FILE = "/dev/shm/ij-room-wish.json"


def _rooms_module():
    """visuals/rooms/rooms.py (prompts and the word -> tag tables), or None."""
    p = os.path.join(IJ, "visuals", "rooms", "rooms.py")
    try:
        spec = importlib.util.spec_from_file_location("ij_rooms", p)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m
    except Exception:
        log.info("rooms: no visuals/rooms/rooms.py; rooms are picked without the visitor's words")
        return None


ROOMS = _rooms_module()


class Wish:
    """Tags of what was shared. New words weigh most; older ones fade a little with every
    new answer and slowly with time (half-life ~2 h), so the room lives on with them."""

    def __init__(self, path: str = WISH_FILE, half_life_s: float = 7200.0):
        self.path = path
        self.half = half_life_s
        self.tags = {"rooms": {}, "palettes": {}}
        self._t = time.monotonic()

    def _age(self) -> None:
        now = time.monotonic()
        k = 0.5 ** ((now - self._t) / self.half)
        self._t = now
        for key in self.tags:
            self.tags[key] = {t: v * k for t, v in self.tags[key].items() if v * k > 0.05}

    def hear(self, words, mood: str | None = None) -> None:
        """Their own image words (or any text they shared): read, turned into tags, dropped."""
        if ROOMS is None:
            return
        text = " ".join(words) if isinstance(words, (list, tuple)) else str(words or "")
        got = ROOMS.read_words(text, mood)
        if got["rooms"] or got["palettes"]:
            self._age()
            self.tags = ROOMS.merge_wishes(self.tags, got)
            self.save()

    def tone(self, tone: float) -> None:
        """The mood bend from the conversation: warm answers lean warm colours, dark ones dark."""
        if abs(tone) < 0.1:
            return
        names = ("rose", "sodium") if tone > 0 else ("abyss", "abyss_green")
        for n in names:
            self.tags["palettes"][n] = self.tags["palettes"].get(n, 0) + abs(tone)
        self.save()

    def save(self) -> None:
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.tags, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def empty(self) -> bool:
        return not (self.tags["rooms"] or self.tags["palettes"])


class RoomLibrary:
    """The rooms on disk with their tags; re-read every minute (the painter adds, the
    library forgets)."""

    def __init__(self, room_dir: str, rng: random.Random | None = None):
        self.dir = os.path.expanduser(room_dir)
        self.rng = rng or random.Random()
        self.items: list[tuple[str, dict, float]] = []
        self._t = -1e9
        self.recent: list[str] = []
        self.made_here_only = True

    def _scan(self) -> None:
        if time.monotonic() - self._t < 60:
            return
        self._t = time.monotonic()
        out = []
        try:
            names = os.listdir(self.dir)
        except OSError:
            names = []
        for n in names:
            if not n.endswith(".png") or n.startswith("."):
                continue
            p = os.path.join(self.dir, n)
            tags = {}
            try:
                with open(p[:-4] + ".json") as f:
                    side = json.load(f)
                tags = side.get("tags") or {}
                if self.made_here_only and not made_here(side):
                    continue                      # Baby, 2026-12-01: everything shown is made on the Pi
                out.append((p, tags, os.path.getmtime(p)))
            except (OSError, ValueError):
                continue
        self.items = out

    def __len__(self) -> int:
        self._scan()
        return len(self.items)

    def fresh(self, since: float) -> str | None:
        self._scan()
        allowed = {p for p, _, _ in self.items}
        """A room painted after `since` (wall-clock seconds) and not shown yet: cooked live just now."""
        try:
            names = [n for n in os.listdir(self.dir) if n.endswith(".png") and not n.startswith(".")]
        except OSError:
            return None
        best, best_t = None, since
        for n in names:
            p = os.path.join(self.dir, n)
            try:
                t = os.path.getmtime(p)
            except OSError:
                continue
            if t > best_t and p not in self.recent and (p in allowed or not self.made_here_only):
                best, best_t = p, t
        if best:
            self._t = -1e9                          # re-read the tags next time
            self.recent = (self.recent + [best])[-max(3, len(self.items) // 3):]
        return best

    def pick(self, wish: Wish | None = None) -> str | None:
        self._scan()
        if not self.items:
            return None
        rw = wish.tags["rooms"] if wish else {}
        pw = wish.tags["palettes"] if wish else {}
        newest = max(t for _, _, t in self.items)
        weights = []
        for p, tags, t in self.items:
            w = 1.0
            w *= {"vast": 3.0, "big": 1.5, "small": 0.5}.get(tags.get("scale", "big"), 1.0)
            w += 4.0 * rw.get(tags.get("room"), 0.0) + 2.0 * pw.get(tags.get("palette"), 0.0)
            w *= 1.0 + 0.5 * (1.0 - min(1.0, (newest - t) / 86400.0))      # newer a little more
            if tags.get("faded"):
                w *= 0.6
            if p in self.recent:
                w *= 0.05
            weights.append(w)
        p = self.rng.choices([i[0] for i in self.items], weights=weights)[0]
        self.recent = (self.recent + [p])[-max(3, len(self.items) // 3):]
        return p


def afterglow(f: np.ndarray, progress: float, colours=None) -> np.ndarray:
    """The face, not too literal. f: float (H, W, 3) 0..255 (the grown face, any size).
    Detail goes, light becomes 3 soft bands of glowing colour, dark parts become hollows,
    a pale halo rims the head. progress 0..1 lets a little more of the face through."""
    h, w = f.shape[:2]
    lum = f.mean(axis=2)
    # throw detail away: box blur by down- and up-sampling
    k = max(2, int(min(h, w) / (10 + 14 * progress)))
    hh, ww = max(1, h // k), max(1, w // k)
    small = lum[: hh * k, : ww * k].reshape(hh, k, ww, k).mean(axis=(1, 3))
    soft = np.repeat(np.repeat(small, k, 0), k, 1)
    soft = np.pad(soft, ((0, h - soft.shape[0]), (0, w - soft.shape[1])), mode="edge")
    l = soft / 255.0
    cols = np.array(colours if colours is not None else
                    [(8, 4, 14), (40, 120, 110), (230, 90, 150), (250, 235, 200)], np.float32)
    # bands: hollow, cold glow, hot glow, pale light (soft edges between them)
    x = np.clip(l * 1.35 - 0.1, 0, 1) * (len(cols) - 1)
    i = np.clip(np.floor(x).astype(int), 0, len(cols) - 2)
    t = np.clip((x - i) * 1.6 - 0.3, 0, 1)[..., None]
    out = cols[i] * (1 - t) + cols[i + 1] * t
    # halo: where the light falls off fast (the rim of the head), a pale glow
    gy, gx = np.gradient(l)
    edge = np.clip(np.hypot(gx, gy) * 6.0, 0, 1)[..., None]
    out = out + edge * np.array([200, 190, 230], np.float32) * 0.5
    # let a trace of the real face in as it grows, never much
    out = out * (0.85 - 0.25 * progress) + f * (0.15 + 0.25 * progress) * l[..., None]
    return np.clip(out, 0, 255)


# mid-tones of the palettes the rooms use (visuals/palettes.py), as a colour pull for the wall
_PAL_MID = {"sodium": (163, 82, 0), "bruise": (75, 44, 94), "teal": (31, 124, 116), "oxblood": (138, 26, 40),
            "abyss": (29, 42, 120), "abyss_green": (15, 74, 64), "lilac": (143, 123, 189),
            "rose": (207, 79, 120), "ash": (61, 61, 61)}


def wish_tint(wish: "Wish | None"):
    """A multiplier (r, g, b) around 1.0 that leans the colour morphing toward the colours of
    what was shared, or None when nothing was. Strongest palette wins, softly."""
    if wish is None or not wish.tags["palettes"]:
        return None
    pw = wish.tags["palettes"]
    tot = sum(pw.values())
    r = g = b = 0.0
    for n, v in pw.items():
        c = _PAL_MID.get(n, (90, 90, 90))
        r, g, b = r + c[0] * v / tot, g + c[1] * v / tot, b + c[2] * v / tot
    mean = (r + g + b) / 3 or 1.0
    return tuple(min(1.35, max(0.65, x / mean)) for x in (r, g, b))


def hue_for(wish: "Wish | None", mood: str | None = None):
    """The screens' one colour (r, g, b 0..255): the strongest palette of what was shared, else
    the mood of the day's palette."""
    name = None
    if wish is not None and wish.tags["palettes"]:
        name = max(wish.tags["palettes"].items(), key=lambda kv: kv[1])[0]
    if name is None and ROOMS is not None and mood:
        name = (ROOMS.MOOD_PALETTES.get(mood) or [None])[0]
    return _PAL_MID.get(name or "bruise", _PAL_MID["bruise"])


def drift_hue(rgb, t: float):
    """Turn a colour a little around the colour wheel over time (t in slow units), never far."""
    import colorsys
    h, l, s = colorsys.rgb_to_hls(*(c / 255.0 for c in rgb))
    h = (h + 0.06 * np.sin(t * 2 * np.pi)) % 1.0
    return tuple(int(255 * c) for c in colorsys.hls_to_rgb(h, max(0.3, l), min(1.0, s * 1.2 + 0.1)))


_LUTS: dict = {}


def duotone(a: np.ndarray, rgb, amount: float = 0.75) -> np.ndarray:
    """One colour and its light and dark: black -> the colour -> pale; `amount` of it over the
    original colours (0 = untouched, 1 = fully monochrome). uint8 (H, W, 3) out."""
    key = tuple(int(c) // 4 for c in rgb)
    lut = _LUTS.get(key)
    if lut is None:
        c = np.array(rgb, np.float32)
        x = np.linspace(0, 1, 256)[:, None]
        pale = c * 0.35 + 255 * 0.65
        lut = np.where(x < 0.6, c * (x / 0.6) ** 1.2, c + (pale - c) * ((x - 0.6) / 0.4))
        if len(_LUTS) > 64:
            _LUTS.clear()
        lut = _LUTS[key] = np.clip(lut, 0, 255).astype(np.float32)
    a = np.asarray(a)
    lum = (a[..., 0] * 0.3 + a[..., 1] * 0.59 + a[..., 2] * 0.11).astype(np.uint8)
    out = lut[lum] * amount + a[..., :3].astype(np.float32) * (1.0 - amount)
    return np.clip(out, 0, 255).astype(np.uint8)


def made_here(side: dict) -> bool:
    """Was this picture made on this machine? make_rooms.py writes made_on (the hostname); the
    first Pi rooms of 2026-11-25 predate that and are known by the Pi's own size (384 px)."""
    import socket
    on = side.get("made_on")
    if on:
        return on == socket.gethostname()
    return int(side.get("size") or 0) == 384


def mistake_plan(h: int, w: int, rng: random.Random) -> list:
    """One to three small mistakes for one showing, placed once (a clip keeps its mistakes for
    as long as it plays, the next showing gets new ones)."""
    plan = []
    for _ in range(rng.randint(1, 3)):
        kind = rng.choice(("row", "row", "blur", "slip", "dead"))
        if kind == "row":                                  # a row (or a few) broken to one channel, mostly green
            plan.append(("row", rng.randrange(h), rng.choice((1, 1, 2, 3)), rng.choice((1, 1, 0, 2))))
        elif kind == "blur":                               # an area gone soft
            bw, bh = rng.randint(max(2, w // 10), max(3, w // 3)), rng.randint(max(2, h // 10), max(3, h // 3))
            plan.append(("blur", rng.randrange(0, max(1, w - bw)), rng.randrange(0, max(1, h - bh)), bw, bh))
        elif kind == "slip":                               # a band slipped sideways
            plan.append(("slip", rng.randrange(h), rng.randint(2, max(3, h // 40)), rng.randint(-w // 12, w // 12)))
        else:                                              # a small dead block
            bw, bh = rng.randint(4, max(5, w // 30)), rng.randint(4, max(5, h // 30))
            plan.append(("dead", rng.randrange(0, max(1, w - bw)), rng.randrange(0, max(1, h - bh)), bw, bh))
    return plan


def apply_plan(a: np.ndarray, plan: list) -> np.ndarray:
    a = np.array(a, copy=True)
    for op in plan:
        if op[0] == "row":
            _, y, n, ch = op
            band = a[y:y + n]
            keep = band[..., ch].copy()
            band[...] = 0
            band[..., ch] = np.maximum(keep, 60)
        elif op[0] == "blur":
            _, x, y, bw, bh = op
            k = max(2, min(bw, bh) // 6)
            hh, ww = (min(bh, a.shape[0] - y)) // k, (min(bw, a.shape[1] - x)) // k
            if hh and ww:
                cut = a[y:y + hh * k, x:x + ww * k].astype(np.float32)
                small = cut.reshape(hh, k, ww, k, 3).mean(axis=(1, 3))
                a[y:y + hh * k, x:x + ww * k] = np.repeat(np.repeat(small, k, 0), k, 1).astype(np.uint8)
        elif op[0] == "slip":
            _, y, n, dx = op
            a[y:y + n] = np.roll(a[y:y + n], dx, axis=1)
        else:
            _, x, y, bw, bh = op
            a[y:y + bh, x:x + bw] = a[y:y + bh, x:x + bw] // 6
    return a


def mistake(a: np.ndarray, rng: random.Random) -> np.ndarray:
    """Baby, 2026-12-01: the same image is never shown twice. Each showing gets one to three small
    mistakes: a row of pixels broken to one colour channel, a patch gone soft, a band slipped
    sideways, a dead block. Returns a new array. Rooms and the family clips alike."""
    return apply_plan(a, mistake_plan(a.shape[0], a.shape[1], rng))


class Storm:
    """Glitch weather (Baby, 2026-12-01: "bursts, like solar storms, then phases without").
    Long calm phases (about 5 to 30 minutes, never on a schedule), then a storm of 25 to 100 s
    that gusts: level() rises fast, flickers, falls away. 0 = calm, 1 = the height of a storm.
    A loud moment in a calm phase can bring the next storm a little closer."""

    def __init__(self, rng: random.Random | None = None, calm=(300.0, 1800.0), storm=(25.0, 100.0)):
        self.rng = rng or random.Random()
        self.calm, self.storm = calm, storm
        self.t0 = 0.0
        self.start = None
        self.end = None
        self.gusts: list = []
        self.n = 0

    def _plan(self, now: float) -> None:
        lo, hi = self.calm
        wait = min(hi, lo + self.rng.expovariate(1.0 / ((hi - lo) / 3.0)))
        self.start = now + wait
        self.end = self.start + self.rng.uniform(*self.storm)
        t, self.gusts = self.start, []
        while t < self.end:                                  # gusts inside the storm
            d = self.rng.uniform(1.5, 9.0)
            self.gusts.append((t, min(self.end, t + d), self.rng.uniform(0.4, 1.0)))
            t += d + self.rng.uniform(0.3, 6.0)

    def nudge(self, now: float, seconds: float = 20.0) -> None:
        if self.start is not None and now < self.start - seconds:
            shift = seconds
            self.start -= shift
            self.end -= shift
            self.gusts = [(a - shift, b - shift, g) for a, b, g in self.gusts]

    def bring(self, now: float, within: float = 5.0) -> None:
        """Something happened that breaks a storm: the next one starts in a few seconds."""
        if self.start is None or now > self.end:
            self._plan(now)
        if now < self.start - within:
            shift = self.start - (now + within)
            self.start -= shift
            self.end -= shift
            self.gusts = [(x - shift, y - shift, g) for x, y, g in self.gusts]

    def level(self, now: float) -> float:
        if self.start is None or now > self.end:
            if self.start is not None:
                self.n += 1
            self._plan(now)
        if now < self.start:
            return 0.0
        span = self.end - self.start
        env = min(1.0, (now - self.start) / 4.0, (self.end - now) / 8.0) * (0.6 + 0.4 * np.sin(np.pi * (now - self.start) / span))
        g = 0.15
        for a, b, k in self.gusts:
            if a <= now <= b:
                g = k * min(1.0, (now - a) / 0.4, (b - now) / 0.8)
                break
        return float(max(0.0, min(1.0, env * g)))


class DarkFace:
    """The dark face (Baby, 2026-12-01: "often, and it can stay long, long"; not too literal).
    Nobody's face: a shadow that gathers in the picture into the shape of a head, two hollow
    eyes, perhaps a mouth, a little lopsided, never sharp. It comes often (every 1 to 5 minutes),
    rises over half a minute, stays for minutes (2 to 7), breathes, and sinks back. Each time it
    is another face in another place, on the wall or the TV."""

    def __init__(self, rng: random.Random | None = None, gap=(60.0, 300.0), stay=(120.0, 420.0)):
        self.rng = rng or random.Random()
        self.gap, self.stay = gap, stay
        self.start = self.end = None
        self.screen = "wall"
        self.D = None
        self.n = 0

    def _plan(self, now: float) -> None:
        self.start = now + self.rng.uniform(*self.gap)
        self.end = self.start + self.rng.uniform(*self.stay)
        self.screen = "wall" if self.rng.random() < 0.6 else "tv"
        self.D = self._shape(90, 160)

    def _shape(self, h: int, w: int) -> np.ndarray:
        r = self.rng
        y, x = np.mgrid[0:h, 0:w].astype(np.float32)
        cx, cy = w * r.uniform(0.3, 0.7), h * r.uniform(0.42, 0.58)
        s = h * r.uniform(0.32, 0.5)                                   # head height
        tilt = r.uniform(-0.25, 0.25)

        def blob(px, py, rx, ry, soft):
            dx, dy = x - px, y - py
            u = (dx * np.cos(tilt) + dy * np.sin(tilt)) / rx
            v = (-dx * np.sin(tilt) + dy * np.cos(tilt)) / ry
            return np.clip(1.25 - np.sqrt(u * u + v * v), 0, 1) ** soft

        head = blob(cx, cy, s * 0.62, s * 0.85, 1.5) * 0.55
        eyes = sum(blob(cx + sx * s * 0.27 + r.uniform(-0.06, 0.06) * s, cy - s * 0.12 + r.uniform(-0.07, 0.07) * s,
                        s * r.uniform(0.15, 0.22), s * r.uniform(0.12, 0.2), 1.8) for sx in (-1, 1))
        mouth = blob(cx + r.uniform(-0.08, 0.08) * s, cy + s * 0.4, s * r.uniform(0.15, 0.3), s * 0.1, 2.0) \
            * (0.4 if r.random() < 0.35 else 0.0)
        d = head + eyes * 0.75 + mouth
        # smear it: low, uneven noise so it never has a clean edge (a shadow, not a drawing)
        g = np.random.default_rng(r.randrange(1 << 30)).uniform(0.55, 1.0, (h // 15 + 2, w // 15 + 2)).astype(np.float32)
        g = np.repeat(np.repeat(g, 15, 0), 15, 1)[:h, :w]
        k = 9
        g = np.cumsum(np.cumsum(np.pad(g, ((k, k), (k, k)), mode="edge"), 0), 1)
        g = (g[2 * k:, 2 * k:] - g[:-2 * k, 2 * k:] - g[2 * k:, :-2 * k] + g[:-2 * k, :-2 * k])[:h, :w] / (4 * k * k)
        return np.clip(d * g, 0, 0.9)

    def level(self, now: float) -> float:
        if self.start is None or now > self.end:
            if self.start is not None:
                self.n += 1
            self._plan(now)
        if now < self.start:
            return 0.0
        e = min(1.0, (now - self.start) / 30.0, (self.end - now) / 30.0)
        e = e * e * (3 - 2 * e)
        return float(e * (0.85 + 0.15 * np.sin((now - self.start) * 0.4)))   # it breathes

    def shade(self, now: float) -> np.ndarray | None:
        """A multiplier picture (90x160, 0..255 uint8, grey) to darken the screen with, or None."""
        lv = self.level(now)
        if lv <= 0.005 or self.D is None:
            return None
        m = 255.0 * (1.0 - self.D * lv)
        return np.repeat(np.clip(m, 0, 255).astype(np.uint8)[..., None], 3, axis=2)
