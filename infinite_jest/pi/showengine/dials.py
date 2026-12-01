"""The rehearsal dials (Baby, 2026-12-01: "an advanced timing model on the terminal where we can
have the different phases and give input, longer, shorter, more, less ... so we don't need to
always change the whole software on the pi but can rehearse timing").

Each dial is one number with a range. The engine page shows them grouped by phase and changes
them with the control command "dial" ("key=value", "key=more", "key=less", "key=default",
"reset"). A change works at once and is kept in dials.json next to counts.json, so it is still
there after a restart. The dials steer tendencies (about when, about how much): what happens in
a visit is still decided new each time, never a fixed sequence.

Nothing about a visitor is ever in here: numbers only."""
from __future__ import annotations

import json
import os

# key, label, phase, default, min, max, step, unit, (word for lower, word for higher)
# Baby, 2026-12-01: "more less is not a clear input ... shorter longer is great": every dial names its two ends.
DIALS = (
    ("hello_after", "hello after", "hello", 30.0, 5.0, 120.0, 5.0, "s", ("sooner", "later")),
    ("hello_size", "hello on the screen", "hello", 5.0, 2.0, 14.0, 1.0, "% of screen", ("smaller", "bigger")),
    ("level1_at", "level 1 by", "level1", 60.0, 20.0, 300.0, 15.0, "s", ("sooner", "later")),
    ("level2_at", "level 2 by", "level2", 180.0, 60.0, 480.0, 20.0, "s", ("sooner", "later")),
    ("level3_at", "level 3 by", "level3", 360.0, 120.0, 900.0, 30.0, "s", ("sooner", "later")),
    ("level3_stay", "talk at level 3 before the storm", "level3", 100.0, 20.0, 400.0, 20.0, "s", ("shorter", "longer")),
    ("depth", "how deep it goes", "level3", 3.0, 1.0, 4.0, 1.0, "level", ("lighter", "deeper")),
    ("storm_len", "storm", "storm", 60.0, 15.0, 180.0, 10.0, "s", ("shorter", "longer")),
    ("storm_force", "storm", "storm", 1.0, 0.3, 1.5, 0.1, "x", ("gentle", "violent")),
    ("storm_images", "images in the storm", "storm", 12.0, 2.0, 40.0, 2.0, "per min", ("few", "many")),
    ("storm_hourly", "storms on their own", "storm", 1.0, 0.0, 6.0, 0.5, "per h", ("rare", "often")),
    ("poem_pause", "quiet before the poem", "poem", 12.0, 3.0, 60.0, 3.0, "s", ("shorter", "longer")),
    ("poem_lines", "poem", "poem", 5.0, 2.0, 8.0, 1.0, "lines", ("short", "long")),
    ("melancholy", "melancholy", "poem", 1.0, 0.0, 1.5, 0.1, "x", ("light", "heavy")),
    ("thanks_pause", "pause before the thank you", "thanks", 8.0, 2.0, 60.0, 2.0, "s", ("shorter", "longer")),
    ("thanks_words", "thank you", "thanks", 38.0, 15.0, 60.0, 5.0, "words", ("short", "long")),
    ("turn_pause", "wait after they stop speaking", "any", 1.3, 0.6, 3.0, 0.1, "s", ("quicker", "more patient")),
    ("answer_words", "its answers", "any", 25.0, 8.0, 45.0, 3.0, "words", ("short", "long")),
    ("stay", "stays with what they said", "any", 1.0, 0.0, 3.0, 1.0, "follow-ups", ("moves on", "stays")),
    ("stages", "the three stages in voice, picture and sound", "any", 1.0, 0.0, 2.0, 0.25, "x", ("faint", "clear")),
    ("small_talk", "small talk", "any", 1.0, 0.0, 2.0, 0.25, "x", ("quiet", "talkative")),
    ("compliments", "compliments", "any", 2.0, 0.0, 4.0, 1.0, "", ("none", "many")),
    ("deep_from", "larger model joins at level", "any", 3.0, 0.0, 5.0, 1.0, "level", ("early", "late")),
    ("mood_force", "mood in picture and sound", "any", 1.0, 0.0, 2.0, 0.25, "x", ("faint", "strong")),
    ("mood_chaos", "mood", "any", 1.0, 0.0, 2.0, 0.25, "x", ("steady", "wild")),
    ("glitches", "glitches", "any", 0.12, 0.0, 1.0, 0.04, "", ("calm", "torn")),
    ("family", "family pictures", "any", 0.18, 0.0, 0.6, 0.04, "share", ("rare", "often")),
    ("family_open", "family pictures", "any", 0.35, 0.0, 1.0, 0.1, "share", ("barred", "readable")),
)


class Dials:
    def __init__(self, path: str | None = None, start: dict | None = None):
        self.path = path
        self.spec = {d[0]: d for d in DIALS}
        self.v = {d[0]: float(d[3]) for d in DIALS}
        self.default = dict(self.v)
        self.changed = 0                      # bumps with every change (the engine applies them then)
        for k, x in (start or {}).items():    # engine.toml [dials] gives other starting values
            if k in self.v:
                self.default[k] = self.v[k] = self._clamp(k, x)
        self._load()

    def _clamp(self, key: str, x) -> float:
        _k, _l, _p, d, lo, hi, _s, _u, _e = self.spec[key]
        try:
            x = float(x)
        except (TypeError, ValueError):
            return self.v.get(key, d)
        if x != x:
            return self.v.get(key, d)
        return round(min(hi, max(lo, x)), 4)

    def _load(self) -> None:
        if not self.path:
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                kept = json.load(f)
            for k, x in (kept or {}).items():
                if k in self.v:
                    self.v[k] = self._clamp(k, x)
        except (OSError, ValueError, AttributeError):
            pass

    def keep(self) -> None:
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({k: v for k, v in self.v.items() if v != self.default[k]}, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def __getitem__(self, key: str) -> float:
        return self.v[key]

    def set(self, arg) -> bool:
        """"key=value" | "key=more" | "key=less" | "key=default" | "reset". True when something changed."""
        a = str(arg or "").strip()
        if a.lower() == "reset":
            if self.v == self.default:
                return False
            self.v = dict(self.default)
            self.changed += 1
            self.keep()
            return True
        key, _, val = a.partition("=")
        key, val = key.strip(), val.strip().lower()
        if key not in self.v or not val:
            return False
        step = self.spec[key][6]
        lo_word, hi_word = self.spec[key][8]
        if val in (hi_word, "longer", "up", "+"):
            val = "more"
        elif val in (lo_word, "shorter", "down", "-"):
            val = "less"
        if val == "default":
            new = self.default[key]
        elif val == "more":
            new = self._clamp(key, self.v[key] + step)
        elif val == "less":
            new = self._clamp(key, self.v[key] - step)
        else:
            try:
                float(val)
            except ValueError:
                return False
            new = self._clamp(key, val)
        if new == self.v[key]:
            return False
        self.v[key] = new
        self.changed += 1
        self.keep()
        return True

    def listing(self) -> list:
        return [{"key": k, "label": lab, "phase": ph, "value": self.v[k], "min": lo, "max": hi, "step": st,
                 "unit": u, "default": self.default[k], "ends": list(e)} for k, lab, ph, _d, lo, hi, st, u, e in DIALS]
