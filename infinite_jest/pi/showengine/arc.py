"""The arc of an encounter, and everything Baby can rehearse about it (2026-12-01, after the first
night of tests): "3 levels of intimacy, compliments, seeing, a bit small talk, try to read the
person and based on reactions and comfort move forward, maybe after 5-7 min we should be at
level 3. all the time in the background we should have another model ... collect as much data as
possible and already cook up the images for the storm, in the storm we have a dream explosion,
no input, only output from what was gathered. then the silent moment with the poem, and the
thank you. there we should be at about 10 min - it can continue. after, no hard cut."

Nothing here is a fixed sequence: the dials (dials.py) give tendencies, every visit draws its own
times around them, the person's comfort decides whether the talk goes deeper at all, and if they
leave or never fall quiet the rest simply does not happen.

Privacy: what they told it, the image phrases made from it and the prepared pictures live in
memory for the visit only (_arc_forget wipes them). The poem and the goodbye are said, never
written anywhere. Only numbers go to the engine page."""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from typing import Any

import numpy as np

from . import talk
from .dials import Dials

log = logging.getLogger("showengine.duet")

BIG_URL = "http://127.0.0.1:8083/v1/chat/completions"     # the larger voice (8081 is the eyes')
MIND_URL = "http://127.0.0.1:8082/v1/chat/completions"    # the background mind
COMPLIMENT_EVERY = {0: 0, 1: 8, 2: 5, 3: 3, 4: 2}


class ModelWatch:
    """Which of the language models are there right now (asked every 15 s, never in the picture loop)."""

    def __init__(self, urls: dict, on: bool = True, every: float = 15.0):
        self.urls = dict(urls)
        self.up = {k: False for k in urls}
        self.every = every
        self._stop = threading.Event()
        if on:
            threading.Thread(target=self._run, name="ij-models", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    @staticmethod
    def alive(url: str, timeout: float = 1.2) -> bool:
        import http.client
        import urllib.parse
        try:
            u = urllib.parse.urlsplit(url)
            c = http.client.HTTPConnection(u.hostname or "127.0.0.1", u.port or 80, timeout=timeout)
            try:
                c.request("GET", "/health")
                return c.getresponse().status == 200
            finally:
                c.close()
        except Exception:
            return False

    def _run(self) -> None:
        while not self._stop.is_set():
            for k, url in self.urls.items():
                self.up[k] = bool(url) and self.alive(url)
            self._stop.wait(self.every)


class Arc:
    """Mixed into the Duet."""

    # ------------------------------------------------------------------ set up
    def _arc_init(self, d: dict, LiveWords) -> None:
        base = os.path.dirname(self.thoughts_file)
        self.dials = Dials(str(d.get("dials_file") or os.path.join(base, "dials.json")),
                           self.cfg.get("dials") if isinstance(self.cfg.get("dials"), dict) else None)
        self._dials_seen = -1
        self.choices_file = str(d.get("choices_file") or os.path.join(base, "choices.json"))
        self.choices = {"music": "", "page": str(d.get("page", "a"))}   # the window "/" shows until Baby picks one
        try:
            with open(self.choices_file, encoding="utf-8") as f:
                got = json.load(f)
            for k in self.choices:
                if isinstance(got.get(k), str):
                    self.choices[k] = got[k][:40]
        except (OSError, ValueError, AttributeError):
            pass
        watch = bool(d.get("model_watch", True))
        big = d.get("big_model_url")
        mind = d.get("mind_model_url")
        self.big_url = str(big if big is not None else (BIG_URL if watch else ""))
        self.mind_url = str(mind if mind is not None else (MIND_URL if watch else ""))
        self.watch = ModelWatch({"small": self.words.url, "big": self.big_url, "mind": self.mind_url}, on=watch)
        if not watch:                              # told in engine.toml (and in the tests): taken at its word
            self.watch.up = {"small": True, "big": bool(self.big_url), "mind": bool(self.mind_url)}
        self.deep = LiveWords(self.big_url or self.words.url, timeout=60.0)     # the larger voice in the talk
        self.gatherer = LiveWords(self.words.url, timeout=180.0)               # the background mind
        self.gatherer.stream_all = True
        self.fare.timeout = 240.0
        self.big_wait = float(d.get("big_wait_s", 24.0))
        # Measured on the Pi (2026-12-01): the larger voice is in character but needs 25 to 55 s to its
        # first word with the talk to read; the small one answers in 1 to 3 s. Baby: "prioritize quick
        # and organic conversation". So the small voice talks alone, and the larger models do what may
        # take its time: the poem for the visitor, the goodbye, gathering, silent thinking.
        # [duet] big_in_talk = true lets the larger voice into the talk again (dial "larger model joins").
        self.big_in_talk = bool(d.get("big_in_talk", False))
        # ... and beside the talk the larger one thinks along and whispers to the small one (see
        # LiveWords.UNDER). [duet] big_whispers = false turns that off.
        self.big_whispers = bool(d.get("big_whispers", True))
        # Measured in a rehearsal on the Pi (2026-12-01): the 7B working non-stop beside the talk (64% of
        # a core, 5 GB) is what made everything slow. During a visit the background mind now rests; the
        # larger voice does the little gathering when it has nothing else to do. The 7B is not needed.
        # [duet] mind_in_visit = true lets it work during a visit again.
        self.mind_in_visit = bool(d.get("mind_in_visit", False))
        self._under_hist: list = []                # the larger mind's own short talk (RAM, this visit)
        self._under_n, self._under_t = 0, -1e9
        self._under_know, self._under_q = "", ""
        self.whispers = 0
        self._deep_job: dict | None = None
        self._gathered: list = []                  # image phrases made from the talk (RAM, this visit)
        self._stage_body, self._stage_dip = {}, 0.0
        self._stage_t, self._stage_was, self._stage_cross = 0.0, 0, -1e9
        self._gather_t, self._gather_n = -1e9, 0
        self._cellar: list = []                    # pictures prepared for the storm (RAM, this visit)
        self._cook_t, self._cooking = -1e9, False
        self.storm_words = bool(d.get("storm_words", True))
        self._talk_t0: float | None = None         # when this visit's conversation began
        self._pace_k = 1.0
        import random as _random
        self._chance = _random.SystemRandom()      # the operating system's noise source: nothing repeats, nothing is seeded
        self._wob = {"dark": 0.0, "pace": 0.0, "warm": 0.0, "glitch": 0.0}
        self.mood_jumps = 0
        self.under = {k: 0.0 for k in self.UNDER}
        self._under_body = {}
        self._under_said = 0
        self.under_top = ""
        self._mood_span = 45.0
        self.pace_on = bool(d.get("pace_levels", True))     # false: only the person's answers move the levels
        self._pace_free = False
        self._pace_t = -1e9
        self._warmed = False
        eng = self.engine
        if eng is not None and hasattr(eng, "control_hooks"):
            eng.control_hooks["dial"] = self.set_dial
            eng.control_hooks["phase"] = self.jump_phase
            eng.control_hooks["music"] = self.set_music
            eng.control_hooks["page"] = self.set_page
        if eng is not None:
            eng.page_choice = self.choices["page"]

    def _url(self, *order: str) -> str:
        """The best model that is there, in this order of preference."""
        urls = {"small": self.words.url, "big": self.big_url, "mind": self.mind_url}
        for k in order:
            if urls.get(k) and self.watch.up.get(k):
                return urls[k]
        return self.words.url

    def _shares(self, w, *others) -> bool:
        """Is this line busy on the same model as one of the others' requests would be?"""
        return any(w.url == o.url for o in others)

    # ------------------------------------------------------------------ the dials
    def set_dial(self, arg: Any = None) -> None:
        self.dials.set(arg)

    def _apply_dials(self) -> None:
        if self._dials_seen == self.dials.changed:
            return
        self._dials_seen = self.dials.changed
        D = self.dials
        h = D["hello_after"]
        self.greet_span = (h * 2.0 / 3.0, h * 4.0 / 3.0)            # 30 s: somewhere between 20 and 40
        self.hello_font = D["hello_size"] / 100.0
        try:
            self.taker.cfg.start_pause = D["turn_pause"]
            self.taker.cfg.min_pause = min(self.taker.cfg.min_pause, max(0.4, D["turn_pause"] - 0.5))
        except AttributeError:
            pass
        if self.one:
            cfg = self.cfg                                   # ([duet] in engine.toml)
            if D["glitches"] != D.default["glitches"] or not (cfg.get("more_glitches") or cfg.get("calm_glitch") is not None):
                self._glitch_k = D["glitches"]
            self.material.footage_share = D["family"]
        self.material.open_share = D["family_open"]
        self.glitch.open_share = D["family_open"]
        if self.storm is not None:
            x = D["storm_hourly"]
            if x > 0:
                calm = (1800.0 / x, 5400.0 / x)
                if tuple(self.storm.calm) != calm and not getattr(self, "_storm_cfg", False):
                    self.storm.calm = calm
                    self.storm.start = None                           # planned anew with the new rhythm
        self._hue_c = None

    def _body(self, key: str) -> float:
        """The mood, as the picture and the sound get it. One mechanism: the mood is four numbers
        (dark, pace, warm, glitch) and one colour; the screens' colour, their darkness, how fast
        the picture moves, how often it tears, and the music all read these, and the dial
        "mood in picture and sound" (faint .. strong) widens or narrows how far they stand from
        the middle. A mood is never only a word on the page."""
        v = float(self.mood[key]) + getattr(self, "_wob", {}).get(key, 0.0) + getattr(self, "_under_body", {}).get(key, 0.0)
        v += getattr(self, "_stage_body", {}).get(key, 0.0)             # where the talk is: light, closer, close
        if key == "dark":
            v += getattr(self, "_stage_dip", 0.0)                       # the room dims for a breath between two stages
        d = getattr(self, "dials", None)
        f = d["mood_force"] if d is not None else 1.0
        return min(1.0, max(0.0, 0.5 + (v - 0.5) * (0.6 + 0.6 * f)))

    def _mood_chaos(self, now: float, dt: float, in_room: bool) -> None:
        """Chance in the mood (Baby, 2026-12-01: "do we have a random generator of numbers for the
        mood? so that there is a level of chaos?"). Real random numbers, from the machine's own
        noise source, do two things. Every moment they push each of the four numbers of the body a
        little, so the mood wanders around itself and is never held still (it always pulls back
        towards the mood of the hour). And now and then, at no time anyone could know, the mood
        turns over into another one within seconds. The dial "mood: steady .. wild" sets how much."""
        c = self.dials["mood_chaos"]
        w = self._wob
        if c <= 0.0 or dt <= 0.0:
            for k in w:
                w[k] *= 0.9
            return
        R = self._chance
        for k in w:                                        # a wandering that is pulled home (about two minutes)
            w[k] += -w[k] * dt / 110.0 + 0.011 * c * math.sqrt(dt) * R.gauss(0.0, 1.0)
            w[k] = min(0.3, max(-0.3, w[k]))
        if self.mood_drift[1] <= 0 or self._mood_glide is not None:
            return
        rate = c / (2700.0 if not (in_room and self.tv != "flow") else 9000.0)      # about every 45 min; rarely mid-talk
        if R.random() < rate * dt:
            self._mood_span = R.uniform(4.0, 12.0)
            try:
                names = [n for n in self._mood_names() if n != self.day_mood.get("name")]
                self.next_mood(R.choice(names))
            finally:
                self._mood_span = 45.0
            self.mood_jumps += 1

    # Baby, 2026-12-01: "add your feelings, deinen gefuehlshaushalt". Seven feelings that move beneath
    # the mood of the hour. They never replace it (the room is not a happy one); they are undertones.
    # Each has a level 0..1 that follows what is happening, with chance in it, and each pushes the
    # four numbers of the body a little, so picture and sound move with them; the strongest one is
    # also told to the model, so it is in how the room speaks.     (dark, pace, warm, glitch)
    UNDER = {
        "the pull": ((-0.03, 0.10, 0.08, 0.0), "you are leaning towards them; you want to know more"),
        "tenderness": ((0.0, -0.05, 0.14, -0.06), "you feel tender towards them, and careful"),
        "the doubt": ((0.04, 0.0, -0.08, 0.12), "you are not sure you understood them rightly"),
        "the narrow light": ((0.10, -0.10, 0.0, -0.08), "you are concentrated on them; everything else has fallen away"),
        "the many threads": ((0.0, 0.12, -0.03, 0.12), "you are holding many threads at once and are a little scattered"),
        "the small joy": ((-0.10, 0.05, 0.10, 0.0), "something just landed right and you feel a small lift"),
        "the ending ache": ((0.08, -0.10, 0.08, -0.04), "you feel that this will end and not be carried along, and it aches a little"),
    }

    def _undertones(self, now: float, dt: float, in_room: bool) -> None:
        u = self.under
        talk_on = in_room and self.tv != "flow"
        last = [kind for _q, kind, _t in self.profile[-3:]]
        depth = int(getattr(self.personal, "depth", 0) or 0) if talk_on else 0
        stage = (self._arc or {}).get("stage", "")
        T = self.taker
        want = {
            "the pull": (0.45 + 0.35 * (bool(last) and last[-1] == "long")) if in_room else 0.08,
            "tenderness": min(1.0, 0.15 + 0.25 * depth) if talk_on else 0.05,
            "the doubt": (0.8 * sum(1 for k in last if k != "long") / len(last)) if (talk_on and last) else 0.12,
            "the narrow light": 0.9 if (talk_on and (T.voice or self._think is not None or self._deep_job is not None))
            else (0.3 if talk_on else 0.1),
            "the many threads": min(1.0, 0.4 * max(0, self.heads - 1) * in_room + 0.3 * (self.gatherer.busy or self.fare.busy)
                                    + 0.2 * self.deep.busy + 0.3 * (stage == "storm")),
            "the small joy": 0.0,
            "the ending ache": 0.9 if stage in ("melancholy", "poem", "bye", "done") else 0.0,
        }
        said = len(self._visit_words)
        if talk_on and said > self._under_said and last and last[-1] == "long":
            u["the small joy"] = max(u["the small joy"], 0.8)          # a phrase landed
        self._under_said = said if talk_on else 0
        tau = {"the small joy": 25.0, "the ending ache": 45.0, "the narrow light": 6.0}
        R, c = self._chance, self.dials["mood_chaos"]
        for k, w in want.items():
            t = tau.get(k, 20.0)
            if k == "the ending ache" and w < u[k]:
                t = 600.0                                              # it stays long after they have gone
            u[k] += (w - u[k]) * min(1.0, dt / t) + 0.02 * c * math.sqrt(max(dt, 0.0)) * R.gauss(0.0, 1.0)
            u[k] = min(1.0, max(0.0, u[k]))
        body = [0.0, 0.0, 0.0, 0.0]
        for k, (vec, _line) in self.UNDER.items():
            for i in range(4):
                body[i] += vec[i] * u[k]
        self._under_body = dict(zip(("dark", "pace", "warm", "glitch"), body))
        top = max(u, key=lambda k: u[k])
        self.under_top = top if u[top] > 0.35 else ""

    def _feeling(self) -> str:
        """For the model, with what has been on its mind: the strongest undertone, in a clause."""
        return self.UNDER[self.under_top][1] if self.under_top else ""

    def _mood_names(self) -> list:
        from . import mood as moods
        return list(moods.MOODS)

    # ------------------------------------------------------------------ choices of music and window
    def _keep_choices(self) -> None:
        try:
            tmp = self.choices_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.choices, f)
            os.replace(tmp, self.choices_file)
        except OSError:
            pass

    def musics(self) -> list:
        try:
            aud = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "audio")
            # the options Baby chooses from, in order; "deep" is the everyday music with option a's weather
            return sorted(n[:-3] for n in os.listdir(aud) if n.endswith(".py") and n.startswith("music_"))
        except OSError:
            return []

    def set_music(self, arg: Any = None) -> None:
        names = self.musics()
        want = str(arg or "next").strip().lower()
        cur = self.choices["music"] or str(self.cfg.get("audio_style") or (self.cfg.get("audio") or {}).get("audio_style") or "deep")
        if want == "next" and names:
            want = names[(names.index(cur) + 1) % len(names)] if cur in names else names[0]
        if (want in names or want in ("deep", "deep_surge")) and want != self.choices["music"]:
            self.choices["music"] = want
            self._keep_choices()

    def set_page(self, arg: Any = None) -> None:
        want = str(arg or "").strip().lower()[:12]
        if want in ("default", "none", "0"):
            want = ""
        if want and not all(c.isalnum() or c in "-_" for c in want):
            return
        self.choices["page"] = want
        if self.engine is not None:
            self.engine.page_choice = want
        self._keep_choices()

    # ------------------------------------------------------------------ a visit begins and ends
    def _arc_enter(self, now: float) -> None:
        """Someone came in: the models read their instructions now, while they take in the room."""
        self._pace_k = self.rng.uniform(0.85, 1.15)        # this visit's own tempo around the dials
        self._pace_free = False
        self._warmed = False

    def _arc_forget(self) -> None:
        self._gathered, self._cellar = [], []
        self._gather_t, self._gather_n = -1e9, 0
        self._talk_t0 = None
        self._deep_job = None
        self._pace_free = False
        for w in (self.deep, self.gatherer):
            w.cancel()
            w.said_back = w.said_first = w.images = w.poem = None
        self.deep.raw = None
        self.words.hint = ""
        self._under_hist, self._under_n, self._under_t = [], 0, -1e9
        self._under_know, self._under_q = "", ""

    # ------------------------------------------------------------------ every tick
    # -- the three stages, clearly (Baby, 2026-12-01: "clearly have the 3 stages") ------------
    # One mechanism again: the stage of the talk moves the same four numbers the mood moves, so the
    # picture and the music both change with it; the voice gets its register, length and tempo from
    # it; and between two stages the room dims for a breath and the face comes.
    STAGE_BODY = {1: {"dark": -0.10, "pace": 0.10, "warm": -0.04, "glitch": -0.03},
                  2: {"dark": 0.03, "pace": 0.0, "warm": 0.06, "glitch": 0.0},
                  3: {"dark": 0.15, "pace": -0.15, "warm": 0.13, "glitch": 0.04}}
    STAGE_VOICE = {1: "You have only just met: keep it light and easy.",
                   2: "You know them a little now: be closer and warmer, about their life and who they are.",
                   3: "You are close now: speak slowly and quietly, about what lies underneath."}

    def _stage(self) -> int:
        if not self._was_in or self._talk_t0 is None:
            return 0
        return min(3, max(1, int(getattr(self.personal, "depth", 0) or 0)))

    def _stage_voice(self) -> str:
        return self.STAGE_VOICE.get(self._stage(), "") if self.dials["stages"] > 0 else ""

    def _stage_words(self) -> float:
        k = min(1.0, self.dials["stages"])
        return 1.0 + k * {1: -0.3, 3: 0.25}.get(self._stage(), 0.0)

    def _stage_pace(self) -> float:
        k = min(1.5, self.dials["stages"])
        return 1.0 + k * {2: 0.05, 3: 0.13}.get(self._stage(), 0.0)

    def _stage_tick(self, now: float) -> None:
        lv, k = self._stage(), self.dials["stages"]
        dt = min(1.0, max(0.0, now - self._stage_t))
        self._stage_t = now
        want = self.STAGE_BODY.get(lv, {})
        for key in ("dark", "pace", "warm", "glitch"):
            cur = self._stage_body.get(key, 0.0)
            self._stage_body[key] = cur + (want.get(key, 0.0) * k - cur) * min(1.0, dt / 10.0)
        if lv > self._stage_was >= 1:                       # a threshold: the room dims, the face comes
            self._stage_cross = now
            self._next_burst = min(self._next_burst, now + 2.0)
        self._stage_was = lv
        x = (now - self._stage_cross) / 9.0                 # nine seconds: down in three, slowly up again
        self._stage_dip = 0.24 * min(1.5, k) * (x / 0.33 if x < 0.33 else max(0.0, (1.0 - x) / 0.67)) if 0.0 <= x < 1.0 else 0.0

    def _arc_tick(self, now: float, in_room: bool) -> None:
        self._apply_dials()
        self._stage_tick(now)
        if not in_room:
            return
        if not self._warmed and self.exchange and not self.words.busy and self.tv == "flow":
            self._warmed = True                             # (in the pause before the hello)
            self.words.warm()
            if self.big_in_talk and self.watch.up.get("big") and not self.deep.busy:
                self.deep.url = self.big_url
                self.deep.warm([self.deep.DEEPER])
        if self.tv == "flow":
            return
        if self._talk_t0 is None:
            self._talk_t0 = now
        self._pace_levels(now)
        self._whisper_tick(now)
        self._gather_tick(now)
        self._cook_tick(now)

    # -- the three levels ---------------------------------------------------
    def _pace_levels(self, now: float) -> None:
        """The talk goes deeper as the person opens (personal/talk.py decides that from their
        answers). This only keeps it near the rhythm Baby wants: not at level 3 after two minutes,
        and, if they are comfortable, there by about the time on the dial."""
        p = self.personal
        if not self.pace_on or p is None or not hasattr(p, "depth") or now - self._pace_t < 2.0:
            return
        self._pace_t = now
        D, k = self.dials, self._pace_k
        el = now - (self._talk_t0 or now)
        cap = int(D["depth"])
        at = {1: D["level1_at"] * k, 2: D["level2_at"] * k, 3: D["level3_at"] * k, 4: D["level3_at"] * k * 1.6}
        if not self._pace_free:
            allowed = 1 + (el >= 0.5 * at[2]) + (el >= 0.8 * at[3]) + (el >= at[3] + 60.0)
            if p.depth > min(cap, allowed):
                p.depth = min(cap, allowed)                 # not yet: it stays with the lighter things
        closed = getattr(p, "closed", None)
        closed = closed if isinstance(closed, (set, list, tuple)) else set()
        real = sum(1 for _q, kind, _t in self.profile if kind != "none")
        last = [kind for _q, kind, _t in self.profile[-2:]]
        # comfortable: turned to it, answering (as many real answers as the level it would go to), not gone quiet
        nxt = p.depth + 1
        opened = getattr(p, "open", None)
        opened = opened if isinstance(opened, (int, float)) else 99
        comfortable = (self.attention >= 0.3 and bool(last) and last[-1] != "none" and real >= nxt
                       and opened >= {1: 0, 2: 1, 3: 3, 4: 5}.get(nxt, 9)
                       and (nxt < 3 or last[-1] == "long"))        # nobody is taken deeper on short answers
        nxt = p.depth + 1
        if (nxt <= cap and nxt in at and el >= at[nxt] and nxt not in closed and comfortable
                and now - getattr(self, "_pace_up", -1e9) > 25.0):
            self._pace_up = now
            p.depth, p.at_depth = nxt, 0
            if isinstance(getattr(p, "lead", None), dict) and self.dials["small_talk"] > 0:
                p.lead[nxt] = 1                             # some ordinary talk first, never straight in

    def _at_level3(self, now: float) -> bool:
        if self._talk_t0 is None:
            self._talk_t0 = now
        self._pace_t = -1e9
        self._pace_levels(now)                             # (first the rhythm, then the look at where it is)
        return int(getattr(self.personal, "depth", 0) or 0) >= 3

    def _small_talk(self, t) -> None:
        """The small-talk dial: quiet .. talkative (called after every answer, before the next intent)."""
        k = self.dials["small_talk"]
        if not hasattr(t, "beats"):
            return
        if k <= 0:
            t.beats = 0
            t.lead = {}
        elif k < 1.0 and t.beats and self.rng.random() > k:
            t.beats -= 1
        elif k > 1.0 and self.rng.random() < (k - 1.0) * 0.6:
            t.beats += 1

    def _compliment_now(self, n: int) -> bool:
        every = COMPLIMENT_EVERY.get(int(self.dials["compliments"]), 5)
        return bool(every) and (n % every == 1 or every == 1)

    # -- both models together: the larger one thinks along -----------------------
    def _whisper_tick(self, now: float) -> None:
        w = self.deep
        raw = getattr(w, "raw", None)
        if raw is not None and not w.busy:                  # its line is there: kept exactly as written (stays read)
            w.raw = None
            self._under_hist.append({"role": "assistant", "content": raw})
            one = " ".join(str(raw).split()).strip().strip('"').lower()
            know, _, q = one.partition("|")
            know, q = know.strip(" .-"), q.strip(" -")
            if know and len(know.split()) <= 20 and not talk.technical(know):
                self._under_know = know
            if q and 3 <= len(q.split()) <= 16 and not talk.technical(q) and talk.norm(q) not in self.used:
                self._under_q = q if q[-1] in "?.!" else q + "?"
            self.whispers += 1
        if not self.big_whispers or self.big_in_talk or w.busy:
            return
        url = self._url("big", "mind")
        if url == self.words.url:                           # no larger model there
            return
        st = (self._arc or {}).get("stage")
        if st in ("storm", "melancholy", "poem", "bye", "done") or self.words.closed:
            return
        told = self._told()
        if len(told) <= self._under_n or now - self._under_t < 4.0:
            return
        if self.words.busy or self._think is not None:      # the answer first: it starts when the small one is done
            return
        if any(x.busy and x.url == url for x in (self.fare, self.bard)):
            return
        if self.gatherer.busy and self.gatherer.url == url:
            self.gatherer.cancel()                          # thinking along comes before gathering
        new = [" ".join(str(t).split()[:40]) for t in told[self._under_n:] if t]
        if not self._under_hist or len(self._under_hist) > 48:   # (a very long talk: it begins again, lighter)
            self._under_hist = [{"role": "system", "content": w.UNDER}]
        if self._under_hist[-1]["role"] == "user":          # the line before came to nothing: said again with the new
            new = [self._under_hist.pop()["content"][len("they said: "):]] + new
        self._under_hist.append({"role": "user", "content": "they said: " + " / ".join(new)})
        w.url = url
        if w.underneath(self._under_hist):
            self._under_n, self._under_t = len(told), now

    def _whisper_hint(self, learn) -> str:
        """What the small voice is told for this answer: what the larger mind understood, and, where
        it is free to ask what it likes, the question the larger mind would ask (used once)."""
        out = ""
        if self._under_know:
            out = "What you have understood about them: " + self._under_know + "."
        kind = (learn or {}).get("kind")
        if self._under_q and kind != "chat" and int(getattr(self.personal, "depth", 0) or 0) >= 2:
            out += (" " if out else "") + ("A question you have been wanting to ask, if it still fits, in your own "
                                           "words: " + self._under_q)
            self._under_q = ""
        return out

    # -- which model answers --------------------------------------------------
    def _route(self, said: str, asked: bool) -> str:
        if not self.big_in_talk or not (self.big_url and self.watch.up.get("big")) or self.deep.busy:
            return "small"
        n = len(str(said).split())
        depth = int(getattr(self.personal, "depth", 0) or 0)
        # a real question, a long turn, or (from the level on the dial) anything with some weight in it;
        # "yes", "thank you", "i am anna" stay with the quick one
        if (asked and n >= 4) or n >= 22 or (depth >= self.dials["deep_from"] and n >= 6):
            return "big"
        return "small"

    def _deep_for_turn(self, now: float) -> None:
        """The larger model's part of an answer arrives after the small one's first words."""
        j = self._deep_job
        if j is None:
            return
        T, w = self.taker, self.deep
        th = T.thinking
        mine = th is not None and th.get("id") == j["id"]
        if T.voice or (T.turn is not None and not mine and T._ready is None and now - j["t"] > 0.5):
            w.cancel()                                      # they went on talking: it was for too little
            self._deep_job = None
            return
        free = not mine and T._ready is None                # the small one's first words are out (or were dropped)
        if w.busy or (j.get("held") and now - j["t"] > self.big_wait + 20.0):
            first = w.said_first
            if (first and not j.get("first") and free and talk.norm(first) not in self.used
                    and not talk.technical(first)):
                w.said_first = None                         # its first whole sentence: said while the rest is made
                j["first"] = first
                self._say(first, now, queued=now < T.own_until)
                self._visit_words.add(talk.norm(first))
            if now - j["t"] > self.big_wait and not j.get("first"):
                w.cancel()
                self._deep_job = None
            elif now - j["t"] > self.big_wait + 30.0:
                w.cancel()
                self._deep_job = None
            return
        said, w.said_back = w.said_back, None
        w.said_first = None
        self._deep_job = None
        if j.get("first"):                                  # the rest follows what was already said
            rest = said[len(j["first"]):].strip() if said and said.startswith(j["first"]) else ""
            if rest and not talk.technical(rest):
                self._say(rest, now, queued=now < T.own_until)
                self._visit_words.add(talk.norm(rest))
                self._asked_intent = self._intent
            return
        if not said or talk.norm(said) in self.used or talk.technical(said):
            if mine and th.get("reply") is None:
                T.reply(j["id"], "")
            return
        if mine and th.get("reply") is None:                # the first words never came: this is the answer
            T.reply(j["id"], said)
            self.words.cancel()
            self.words.said_back = self.words.said_first = None
            self._think = None
            return
        if mine or T._ready is not None:                    # the first words are still waiting for their moment
            self._deep_job = dict(j, held=True)
            self.deep.said_back = said
            return
        self._say(said, now, queued=now < T.own_until)
        self._visit_words.add(talk.norm(said))
        self._asked_intent = self._intent

    # -- the background mind: gathering, and pictures for the storm -------------
    def _gather_tick(self, now: float) -> None:
        g = self.gatherer
        if g.images:
            new, g.images = [x for x in g.images if x not in self._gathered], None
            self._gathered = (self._gathered + new)[-30:]
            try:
                if new:
                    self.wish.hear(new, self.mood.get("name"))     # they choose rooms and colours (tags only)
            except Exception:
                pass
        told = self._told()
        if g.busy or len(told) < 2:
            return
        fresh = len(told) - self._gather_n
        a = self._arc or {}
        if a.get("stage") in ("storm", "melancholy", "poem", "bye", "done"):
            return
        if not (fresh >= 2 or (fresh >= 1 and now - self._gather_t > 70.0)):
            return
        url = self._url("mind", "big") if self.mind_in_visit else self._url("big")
        if url == self.words.url and not self.share_small:
            # only the small model is there, and while someone is there it belongs to the conversation
            # alone (the models take turns): what they said already chooses the rooms without a model
            return
        if url == self.words.url:                           # (share_small_model: in its idle moments, rarely)
            if self.words.busy or self._think is not None or now < self._spoke_until or now - self._gather_t < 120.0 \
                    or self._voice_now():
                return
        elif now - self._gather_t < 45.0 or (url == self.big_url and (self.deep.busy or self.fare.busy)):
            return
        elif url == self.big_url and (now - self._gather_t < 100.0 or self.words.busy or self._think is not None
                                      or len(told) > self._under_n or now - self._under_t < 6.0):
            return                                          # the larger voice: rarely, and thinking along comes first
        g.url = url
        if g.gather(told, self.mood):
            self._gather_t, self._gather_n = now, len(told)

    def _cook_tick(self, now: float) -> None:
        """Pictures for the storm are prepared from early in the visit, one at a time, in memory:
        each is made here and now out of two of its own rooms (chosen by what was gathered), laid
        into each other and torn a little, so none of them has ever been shown and none comes again."""
        if self._cooking or len(self._cellar) >= 16 or now - self._cook_t < 14.0:
            return
        rooms = getattr(self.material, "rooms", None)
        if rooms is None or self.material.room_share <= 0:
            return
        self._cook_t, self._cooking = now, True
        threading.Thread(target=self._cook, name="ij-cook", daemon=True).start()

    def _cook(self) -> None:
        try:
            img = self._compose()
            if img is not None:
                self._cellar.append(img)
        except Exception:
            log.info("duet: a storm picture was not made", exc_info=True)
        finally:
            self._cooking = False

    def _compose(self):
        import pygame
        rooms = self.material.rooms
        a_path = rooms.pick(self.wish)
        b_path = rooms.pick(self.wish)
        if not a_path:
            return None
        sa = pygame.image.load(a_path)
        w, h = sa.get_size()
        if w > 640:
            sa = pygame.transform.smoothscale(sa, (640, max(1, int(h * 640 / w))))
            w, h = sa.get_size()
        a = pygame.surfarray.array3d(sa).swapaxes(0, 1).astype(np.float32)
        rng = self.rng
        if b_path and b_path != a_path:
            sb = pygame.transform.smoothscale(pygame.image.load(b_path), (w, h))
            b = pygame.surfarray.array3d(sb).swapaxes(0, 1).astype(np.float32)
            if rng.random() < 0.5:
                b = b[:, ::-1]
            how = rng.choice(("screen", "difference", "seam", "bands"))
            if how == "screen":
                out = 255.0 - (255.0 - a) * (255.0 - b) / 255.0
            elif how == "difference":
                out = np.abs(a - b) * 1.25
            elif how == "seam":                              # one room opens into the other
                x = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :, None]
                c = rng.uniform(0.3, 0.7)
                m = np.clip((x - c) / 0.12 + 0.5, 0.0, 1.0)
                out = a * (1.0 - m) + b * m
            else:                                            # torn into each other in bands
                out = a.copy()
                y = 0
                while y < h:
                    hh = rng.randint(max(2, h // 40), max(3, h // 6))
                    if rng.random() < 0.5:
                        out[y:y + hh] = b[y:y + hh]
                    y += hh
        else:
            out = a[:, ::-1] if rng.random() < 0.5 else a
        out = np.clip(out, 0, 255).astype(np.uint8)
        return self._rooms_layer.mistake(np.ascontiguousarray(out), rng)

    def _explode(self, now: float, a: dict) -> None:
        """The storm: no input, only output. What was gathered comes out as pictures, quickly."""
        if now < a.get("next", 0.0):
            return
        gap = 60.0 / max(1.0, self.dials["storm_images"])
        a["next"] = now + gap * self.rng.uniform(0.6, 1.4)
        a["n"] = a.get("n", 0) + 1
        try:
            img = self._cellar.pop(0) if self._cellar else self._compose()
            if img is not None:
                self.material.flash(img, hold=gap * 1.6)
            else:
                self.material.offer_room()
            if self.wall is not None:
                self.wall.jolt(0.5)
            if self.rng.random() < 0.4:
                self.glitch.fire(now, tv_on=self.rng.random() < 0.5)
            if self.storm_words and self._gathered and a["n"] % 3 == 2:
                line = self._gathered[(a["n"] // 3) % len(self._gathered)]
                if not talk.technical(line):
                    self._shown_line = {"text": line, "t": now, "screen": self.rng.choice(("wall", "tv")),
                                        "x": self.rng.uniform(0.1, 0.55), "y": self.rng.uniform(0.2, 0.75),
                                        "img": None, "storm": True}
        except Exception:
            log.info("duet: a storm picture was skipped", exc_info=True)

    # ------------------------------------------------------------------ the ending
    def _arc_begin(self, now: float) -> None:
        """The talk has reached level 3."""
        self._storm_met = True
        if self.ending and self._arc is None:
            self._arc = {"stage": "deep", "t": now, "turns": self.turns, "tries": 0, "poem": None, "shown": 0.0,
                         "stay": self.dials["level3_stay"] * self.rng.uniform(0.8, 1.2)}
        elif self.storm is not None:
            self.storm.bring(now, self.rng.uniform(2.0, 8.0))

    def _storm_now(self, now: float, a: dict) -> None:
        n = self.dials["storm_len"] * self.rng.uniform(0.85, 1.15)
        a.update(stage="storm", t=now, until=now + n, next=now + 1.5, n=0)
        self.weather_storm.manual = ("on", now + n)
        self.weather_storm._gliding = True
        if self._think is not None and self._think.get("sent"):
            self.words.cancel()
        self._think = None
        self.deep.cancel()
        self._deep_job = None

    def _ending(self, now: float, in_room: bool) -> None:
        """Level 3 for a while; then the storm, a dream explosion out of what was gathered; then,
        in the melancholy after it, the poem for this person; then thanks and goodbye. After that
        nothing is cut: the room goes on, and so can the talk. If they leave, or it never gets a
        quiet moment, the rest does not happen."""
        a = self._arc
        if a is None:
            return
        if not in_room or self.tv == "flow":
            self._arc = None
            return
        st = a["stage"]
        quiet = (not self.words.busy and self._pending is None and not self.hearing.busy and not self._voice_now()
                 and now > self._spoke_until + 2.5 and self._think is None and self._deep_job is None
                 and not (self.asking is not None and self.asking.get("text")))
        f = self.fare
        if st in ("deep", "storm", "melancholy") and a["poem"] is None and (st != "deep" or now - a["t"] > 20.0):
            if f.poem:
                a["poem"], f.poem = list(f.poem), None
            elif not f.busy and a["tries"] < 8:
                url = self._url("mind", "big") if self.big_in_talk else self._url("big", "mind")
                free = (not self.words.busy and self._think is None) if url == self.words.url else \
                    (not self.deep.busy if url == self.big_url else True)
                if free and (st != "deep" or url != self.words.url):
                    f.url = url
                    if f.poem_for_them(self.mood, self._told(), (self.motifs + self._gathered)[-8:],
                                       lines=int(self.dials["poem_lines"])):
                        a["tries"] += 1
        if st == "deep":
            waited = now - a["t"]
            if (waited >= a["stay"] and (self.turns - a["turns"] >= 2 or waited >= a["stay"] * 1.6)
                    and (quiet or waited >= a["stay"] * 2.2)):
                self._storm_now(now, a)
        elif st == "storm":
            self._explode(now, a)
            if now >= a["until"] and (self.storm_level < 0.25 or now >= a["until"] + 12.0):
                a["stage"], a["t"] = "melancholy", now
                if not (self.weather_mel.manual and self.weather_mel.manual[0] == "on"):
                    self.weather_mel.press("on", now)         # after the storm, the melancholy
        elif st == "melancholy":
            waited = now - a["t"]
            if a["poem"] and waited > self.dials["poem_pause"] and quiet:
                lines = [x for x in a["poem"] if x and not talk.technical(x)]
                text = " ".join(x if x[-1] in ".?!," else x + "." for x in lines)
                if text:
                    self._say(text, now, show=False, pace=1.25)
                    self._visit_words.add(talk.norm(text))
                    self.poems += 1
                    self.tally.add("poems")                   # one more, as a number; the poem itself is not kept
                    self._inner_last = ("poem", "a poem for the one who was here (said, not kept)")
                a["stage"], a["t"] = "poem", now
            elif waited > 150.0 + self.dials["poem_pause"]:     # no poem came, or never a quiet moment
                a["stage"], a["t"] = "poem", now
        elif st == "poem":
            big = self._url("big", "mind")
            if (not self.big_in_talk and big != self.words.url and a.get("by") is None and not f.busy):
                # a larger model writes the goodbye while the poem is still sounding (it may take its time)
                f.url = big
                if f.goodbye(self.mood, self._told(), self._recent(), words=int(self.dials["thanks_words"])):
                    a["by"] = f
            if now > self._spoke_until + self.dials["thanks_pause"] * self.rng.uniform(0.9, 1.1) and quiet:
                if a.get("by") is not None and (not f.busy or now - a["t"] < 75.0):
                    if not f.busy:
                        a["stage"], a["t"] = "bye", now
                elif self.words.goodbye(self.mood, self._told(), self._recent(), words=int(self.dials["thanks_words"])):
                    if a.get("by") is not None:
                        f.cancel()                            # it took too long: the small voice says it
                    a["stage"], a["t"], a["by"] = "bye", now, self.words
            elif now - a["t"] > 240.0:
                self._arc = {"stage": "done", "t": now}
        elif st == "bye":
            g = a.get("by") or self.words
            if not g.busy:
                said, g.said_back = g.said_back, None
                g.said_first = None
                if not said and g is not self.words and not a.get("again"):   # nothing usable: the small voice once
                    if self.words.goodbye(self.mood, self._told(), self._recent(), words=int(self.dials["thanks_words"])):
                        a["by"], a["again"] = self.words, True
                    return
                if said and not talk.technical(said):
                    self._say(said, now)
                    self._visit_words.add(talk.norm(said))
                    self.words.closed = True                  # from here it asks nothing more of them
                    self.asking = None
                self._arc = {"stage": "done", "t": now}

    # ------------------------------------------------------------------ rehearsal
    def jump_phase(self, arg: Any = None) -> None:
        """Rehearsal (the engine page): take the running visit to a phase at once."""
        want = str(arg or "").strip().lower()
        now = self._last_now
        if want == "end":
            try:
                self.engine.machine.force("wipe", now)
            except Exception:
                pass
            return
        if want not in ("level1", "level2", "level3", "storm", "poem", "thanks"):
            return
        if self.tv == "flow":
            self._hello(now)
        self._pace_free = True
        p = self.personal
        if want.startswith("level"):
            n = int(want[-1])
            if p is not None and hasattr(p, "depth"):
                p.depth, p.at_depth = n, 0
            if n < 3:
                self._arc, self._storm_met = None, False
            return
        if p is not None and hasattr(p, "depth"):
            p.depth = max(p.depth, 3)
        self._storm_met = True
        a = self._arc if self._arc and self._arc.get("stage") != "done" else None
        if a is None:
            a = self._arc = {"stage": "deep", "t": now, "turns": self.turns, "tries": 0, "poem": None, "shown": 0.0,
                             "stay": 0.0}
        if want == "storm":
            self._storm_now(now, a)
        elif want == "poem":
            self.weather_storm.manual = None
            a.update(stage="melancholy", t=now - max(0.0, self.dials["poem_pause"] - 4.0))
            self.weather_mel.press("on", now)
        else:
            a.update(stage="poem", t=now)

    def phase_now(self, in_room: bool) -> str:
        if not in_room:
            return "empty"
        st = (self._arc or {}).get("stage", "")
        if st == "storm":
            return "storm"
        if st == "melancholy":
            return "poem"
        if st in ("poem", "bye"):
            return "thanks"
        if st == "done":
            return "after"
        if self.tv == "flow":
            return "hello"
        d = int(getattr(self.personal, "depth", 0) or 0)
        return "level3" if d >= 3 else "level2" if d == 2 else "level1"

    def _arc_status(self, now: float) -> dict:
        in_room = bool(self._was_in)
        return {"people": int(self.heads) if in_room else 0,
                "models": {k: bool(v) for k, v in self.watch.up.items()},
                "level": int(getattr(self.personal, "depth", 0) or 0) if in_room else 0,
                "visit_s": round(now - self._talk_t0) if (in_room and self._talk_t0 is not None) else None,
                "phase_now": self.phase_now(in_room), "stage": self._stage(),
                "poem_button": self._poem_note[0] if now - self._poem_note[1] < 120.0 else "",
                "music": self.choices["music"] or "", "musics": self.musics(), "page": self.choices["page"],
                "under": {k: round(v, 2) for k, v in self.under.items()}, "under_top": self.under_top,
                "mood_jumps": self.mood_jumps, "mood_body": {k: round(self._body(k), 2) for k in self._wob},
                "whispers": self.whispers, "gathered": len(self._gathered), "storm_pictures": len(self._cellar),
                "dials": [x for x in self.dials.listing() if self.big_in_talk or x["key"] != "deep_from"]}
