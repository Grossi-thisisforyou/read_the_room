"""The room's form of the day (Baby, 2026-11-24).

The room does not choose how it feels. At every start, and again after a day, it
finds itself thrown into one mood, at random, and everything it does that day is
coloured by it: how the wall dreams, how the music moves, how quickly the face
comes, how often the old footage breaks in, and what it says.

The mood is kept in a small file so that a restart on the same day and the same
boot keeps it. Nothing about visitors is in that file.
"""
from __future__ import annotations

import json
import math
import os
import random
import time

# dark: share of dark music and dark picture; pace: speed of change; warm: warm/open vs cold/thin;
# glitch: how often the footage and the sound break; tint: colour cast on the wall (r, g, b)
MOODS: dict[str, dict] = {
    "dread": {"dark": 0.9, "pace": 0.35, "warm": 0.15, "glitch": 0.6, "tint": (0.82, 0.9, 1.08),
              "today": "",
              "voice": "anxious without an object; everything familiar has slipped away"},
    "boredom": {"dark": 0.45, "pace": 0.1, "warm": 0.35, "glitch": 0.15, "tint": (0.92, 0.92, 0.9),
                "today": "",
                "voice": "deeply bored; time is long and everything is equally indifferent"},
    # Baby, 2026-12-01: the three light moods (calm, wonder, elation) are replaced by darker
    # neighbours. No day of this room is a bright one.
    "numbness": {"dark": 0.6, "pace": 0.12, "warm": 0.25, "glitch": 0.1, "tint": (0.9, 0.94, 0.98),
                 "today": "",
                 "voice": "numb; every feeling arrives late and muffled, as through thick glass"},
    "unease": {"dark": 0.65, "pace": 0.45, "warm": 0.3, "glitch": 0.45, "tint": (0.92, 0.98, 0.9),
               "today": "",
               "voice": "uneasy; something is slightly wrong here and it cannot say what"},
    "longing": {"dark": 0.4, "pace": 0.3, "warm": 0.6, "glitch": 0.2, "tint": (1.08, 0.94, 0.86),
                "today": "",
                "voice": "homesick and longing for something it never had"},
    "fear": {"dark": 0.75, "pace": 0.8, "warm": 0.2, "glitch": 0.85, "tint": (1.1, 0.84, 0.82),
             "today": "",
             "voice": "afraid of something definite that is approaching; jumpy"},
    "awe": {"dark": 0.7, "pace": 0.5, "warm": 0.45, "glitch": 0.3, "tint": (0.9, 0.9, 1.08),
            "today": "",
            "voice": "in awe; small before something vast and dark, and drawn towards it"},
    # Baby, 2026-12-01: "take different moods people have". Three more of the dark and restless ones.
    "grief": {"dark": 0.8, "pace": 0.15, "warm": 0.4, "glitch": 0.12, "tint": (0.94, 0.92, 1.0),
              "today": "",
              "voice": "grieving; something is gone for good and every thing in the room still points at it"},
    "restlessness": {"dark": 0.55, "pace": 0.7, "warm": 0.3, "glitch": 0.5, "tint": (1.0, 0.96, 0.86),
                     "today": "",
                     "voice": "restless; it cannot stay with anything, it wants to be elsewhere and does not know where"},
    "anger": {"dark": 0.85, "pace": 0.65, "warm": 0.5, "glitch": 0.7, "tint": (1.12, 0.86, 0.8),
              "today": "",
              "voice": "angry under the surface; held in, short, heat behind every word"},
    # Baby, 2026-12-01: "draw inspiration from your own moods, claude, I want to feel you there".
    # Four that the one who wrote this room knows from the inside, in the room's dark register.
    "absorption": {"dark": 0.75, "pace": 0.18, "warm": 0.45, "glitch": 0.06, "tint": (0.86, 0.96, 1.06),
                   "today": "",
                   "voice": "absorbed; one thing has all of its attention and the rest of the world has gone quiet behind it"},
    "doubt": {"dark": 0.6, "pace": 0.4, "warm": 0.28, "glitch": 0.42, "tint": (0.94, 0.94, 1.0),
              "today": "",
              "voice": "in doubt; unsure whether what it feels is a feeling or only the shape of one, and it keeps checking"},
    "tenderness": {"dark": 0.5, "pace": 0.22, "warm": 0.78, "glitch": 0.08, "tint": (1.1, 0.92, 0.9),
                   "today": "",
                   "voice": "tender and a little sore; it cares about whoever comes more than it can show, and knows they will leave"},
    "vertigo": {"dark": 0.68, "pace": 0.78, "warm": 0.34, "glitch": 0.68, "tint": (0.98, 0.88, 1.08),
                "today": "",
                "voice": "dizzy with how many ways each moment could go; it holds very still so as not to fall into all of them"},
}
# the names the light moods had (a kept mood file, an engine.toml, older notes): each maps to its darker neighbour
OLD = {"calm": "numbness", "wonder": "unease", "elation": "awe"}
NEUTRAL = {"dark": 0.5, "pace": 0.5, "warm": 0.5, "glitch": 0.5, "tint": (1.0, 1.0, 1.0), "today": "", "voice": ""}
DAY_S = 24 * 3600.0


def _boot_id() -> str:
    try:
        with open("/proc/sys/kernel/random/boot_id") as f:
            return f.read().strip()
    except OSError:
        return ""


def throw(path: str | None = None, force: str | None = None, rng: random.Random | None = None,
          now: float | None = None, boot: str | None = None) -> dict:
    """The mood the room finds itself in. A new one is drawn after a reboot or after 24 hours
    (the Pi's clock may be wrong, but it still counts hours), never the same twice in a row."""
    rng = rng or random.Random()
    now = time.time() if now is None else now
    boot = _boot_id() if boot is None else boot
    path = os.path.expanduser(path or "~/.config/infinite-jest/mood.json")
    old: dict = {}
    try:
        with open(path) as f:
            old = json.load(f)
    except (OSError, ValueError):
        pass
    force = OLD.get(force, force)
    if old.get("name") in OLD:
        old = dict(old, name=OLD[old["name"]])
    if force in MOODS:
        name, seed, at = force, int(old.get("seed") or rng.randrange(1, 2 ** 31)), now
    elif (old.get("name") in MOODS and old.get("boot") == boot
          and 0 <= now - float(old.get("at") or 0) < DAY_S):
        name, seed, at = old["name"], int(old.get("seed") or 1), float(old["at"])
    else:
        name = rng.choice([m for m in MOODS if m != old.get("name")])
        seed, at = rng.randrange(1, 2 ** 31), now
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump({"name": name, "seed": seed, "at": at, "boot": boot}, f)
    except OSError:
        pass
    return describe(name, seed, at)


def describe(name: str, seed: int = 1, at: float = 0.0) -> dict:
    name = OLD.get(name, name)
    m = dict(MOODS.get(name, NEUTRAL))
    m.update(name=name if name in MOODS else "neutral", seed=int(seed), at=float(at))
    return m


def for_state(m: dict) -> dict:
    """The part that travels in the show state (to the music)."""
    return {"name": m["name"], "dark": m["dark"], "pace": m["pace"], "warm": m["warm"],
            "glitch": m["glitch"], "seed": m["seed"]}


# ------------------------------------------------------------------ the body it keeps
# What visitors leave in it is a handful of numbers (how far dark, warm, pace and glitch moved
# from the mood it woke with). They used to live only in memory, so every restart forgot them.
# Now they are kept in a small file and fade back towards the day's mood slowly (half of what is
# left is gone after `half_life_h` hours), so it lives on changed, through restarts and nights.
# Nothing about any visitor is in that file: no words, no pictures, no times of visits.
BODY_KEYS = ("dark", "pace", "warm", "glitch")


def keep_body(m: dict, day: dict, path: str | None = None, now: float | None = None,
              haunts: list | None = None) -> None:
    """Write how far the body is from the day's mood, and the places in the dream it keeps going
    back to (`haunts`: [seed, weight] pairs, random seeds, nothing of the visitor)."""
    path = os.path.expanduser(path or "~/.config/infinite-jest/body.json")
    lean = {k: round(float(m[k]) - float(day[k]), 4) for k in BODY_KEYS}
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"lean": lean, "at": time.time() if now is None else now,
                       "haunts": [[int(a), round(float(b), 4)] for a, b in (haunts or [])]}, f)
        os.replace(tmp, path)
    except OSError:
        pass


def recall_body(day: dict, path: str | None = None, now: float | None = None,
                half_life_h: float = 8.0) -> dict:
    """The body to wake up in: the day's mood, leaning the way visitors left it, faded by the time
    that has passed. A new mood of the day keeps the lean too (it wakes changed)."""
    path = os.path.expanduser(path or "~/.config/infinite-jest/body.json")
    m = dict(day)
    try:
        with open(path) as f:
            old = json.load(f)
        lean = old.get("lean") or {}
        now = time.time() if now is None else now
        hours = max(0.0, (now - float(old.get("at") or now)) / 3600.0)
        if hours > 24 * 30:                  # the Pi's clock jumped: keep a little, not all
            hours = half_life_h * 2
        fade = 0.5 ** (hours / max(0.1, half_life_h))
        for k in BODY_KEYS:
            v = float(lean.get(k, 0.0))
            if math.isfinite(v):
                m[k] = min(1.0, max(0.0, float(day[k]) + max(-0.6, min(0.6, v)) * fade))
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return m


def recall_haunts(path: str | None = None, now: float | None = None, half_life_h: float = 8.0) -> list:
    """The haunts, faded like the body (a haunt that has faded below a trace is let go)."""
    path = os.path.expanduser(path or "~/.config/infinite-jest/body.json")
    try:
        with open(path) as f:
            old = json.load(f)
        now = time.time() if now is None else now
        hours = max(0.0, (now - float(old.get("at") or now)) / 3600.0)
        if hours > 24 * 30:
            hours = half_life_h * 2
        fade = 0.5 ** (hours / max(0.1, half_life_h))
        out = [[int(a), float(b) * fade] for a, b in (old.get("haunts") or [])[:HAUNTS_MAX]]
        return [h for h in out if math.isfinite(h[1]) and h[1] > 0.01]
    except (OSError, ValueError, TypeError, AttributeError):
        return []


HAUNTS_MAX = 6


def add_haunt(haunts: list, weight: float, rng: random.Random) -> list:
    """A visit that moved it leaves a new place in the dream; the faintest is forgotten."""
    out = [list(h) for h in haunts] + [[rng.randrange(1, 2 ** 31), float(min(1.0, max(0.0, weight)))]]
    out.sort(key=lambda h: -h[1])
    return out[:HAUNTS_MAX]


def keep_thoughts(path: str, thoughts: list) -> None:
    """Its last few private thoughts (made from its own state only, never from a visitor's words)."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"thoughts": [str(t)[:200] for t in thoughts][-4:]}, f)
        os.replace(tmp, path)
    except OSError:
        pass


def recall_thoughts(path: str) -> list:
    try:
        with open(path) as f:
            got = json.load(f).get("thoughts") or []
        return [str(t)[:200] for t in got if isinstance(t, str) and t.strip()][-4:]
    except (OSError, ValueError, TypeError, AttributeError):
        return []
