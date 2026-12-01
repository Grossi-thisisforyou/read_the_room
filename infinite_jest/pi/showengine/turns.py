"""When the room speaks and when it listens (Mouth, 2026-11-30).

A small turn-taking brain for the duet. It does no I/O and keeps no clock of its own: the show
feeds it what the orientation centre knows (voice on/off with a level, transcripts, attention,
how many people there are and whether they talk to each other, when its own voice plays) and
calls tick(now). tick returns actions for the show to carry out:

    ("transcribe", t0, t1, tx_id) make words of the microphone from t0 to t1 (seconds, show clock);
                                  hand them to on_transcript(text, now, tx_id)
    ("think", turn_id, dialogue, max_words)
                                  ask the local model for a reply to the dialogue (list of
                                  ("room"|"person", text)); hand the result to reply(turn_id, text)
    ("cancel", turn_id)           they went on talking: drop that request (close the connection)
    ("speak", text, length_scale) say it (Piper length_scale: >1 is slower)
    ("stop_voice",)               they started talking over it: cut the voice now
    ("ask_fresh", max_words)      a long quiet while they are still turned to it: one new question
                                  from the question arc, given back with spoke(text) when said

Baby's rules (2026-11-25): listening is the default; it never remarks on silence, never fills a
pause, never says a fixed line, and says nothing when someone leaves. A pause is allowed to be.
Everything said by the person lives only in this object and is gone with forget().
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from statistics import median

CONTINUERS = {"and", "but", "so", "because", "um", "uh", "like", "or", "then", "if", "when", "the", "a", "my"}


@dataclass
class TurnConfig:
    start_pause: float = 2.0          # pause that ends a turn before it knows the person's own pauses
    min_pause: float = 1.2
    max_pause: float = 3.5
    pause_factor: float = 1.6         # x the person's median pause inside a turn
    continuer_extra: float = 1.0      # "and...", "um...": wait longer
    question_less: float = 0.4        # they asked something: answer a little sooner
    early_s: float = 0.7              # start making words / a reply this far into a pause
    reply_wait_s: float = 12.0        # a reply that takes longer is dropped: silence instead
    min_attention: float = 0.4        # below this they are not turned to it: it does not speak
    barge_s: float = 0.25             # their voice this long over its own: it stops
    barge_ratio: float = 1.8          # ... and this much louder than its own voice in the mic
    quiet_ask_s: float = 30.0         # a quiet this long, attention >= quiet_attention: one new question
    quiet_attention: float = 0.6
    min_words: int = 6
    max_words: int = 25
    history: int = 6                  # exchanges kept for the model


@dataclass
class _Turn:
    start: float
    voiced: float = 0.0
    words: list = field(default_factory=list)
    finals: list = field(default_factory=list)   # transcripts of this turn, in order
    pending_tx: bool = False
    tx_id: int = 0                    # which transcript is current (an older one that comes late is dropped)
    tx_done: bool = False


class TurnTaker:
    def __init__(self, cfg: TurnConfig | None = None):
        self.cfg = cfg or TurnConfig()
        self.forget()

    # ------------------------------------------------------------------ inputs
    def forget(self) -> None:
        """The visit is over: every word of theirs goes."""
        self.state = "listen"                 # listen | hold | think | speak
        self.dialogue: list = []              # ("room"|"person", text)
        self.turn: _Turn | None = None
        self.voice = False
        self.voice_t = -1e9                   # last time a voice was on
        self.voice_on_t = -1e9                # when the current voice started
        self.pauses: list = []                # their pauses inside a turn
        self.own_until = -1e9                 # its own voice plays until then
        self.echo: list = []                  # mic levels while it speaks (its own voice, heard back)
        self.barge_from: float | None = None
        self.attention = 0.0
        self.people = 0
        self.crosstalk = False
        self.thinking: dict | None = None     # {"id", "t", "reply"}
        self._next_id = 0
        self._ready: dict | None = None       # a finished reply waiting for its moment
        self.quiet_since = -1e9
        self.quiet_asked = False
        self.out: list = []

    def on_voice(self, active: bool, now: float, level: float = 0.0) -> None:
        """From the microphone feed (call at its rate, not the picture's)."""
        if now < self.own_until:                           # it is speaking: is that them, or its own echo?
            if not active:
                self.barge_from = None
                return
            self.echo.append(level)
            self.echo = self.echo[-200:]
            ref = median(self.echo) if len(self.echo) >= 5 else None
            if ref is not None and level > ref * self.cfg.barge_ratio:
                self.barge_from = self.barge_from if self.barge_from is not None else now
                if now - self.barge_from >= self.cfg.barge_s:
                    self.out.append(("stop_voice",))
                    self.own_until = now
                    self.barge_from = None
                    self.state = "listen"
                    self._start_voice(now)
            else:
                self.barge_from = None
            return
        if active and not self.voice:
            self._start_voice(now)
        elif not active and self.voice:
            self.voice = False
            if self.turn is not None:
                self.turn.voiced += now - self.voice_on_t
        if active:
            self.voice_t = now

    def _start_voice(self, now: float) -> None:
        if self.turn is not None and self.voice_t > self.turn.start:
            gap = now - self.voice_t
            if 0.15 < gap < self.cfg.max_pause:
                self.pauses = (self.pauses + [gap])[-20:]      # a pause inside their turn
        if self.thinking is not None:                          # they go on: the reply was for too little
            self.out.append(("cancel", self.thinking["id"]))
            self.thinking = None
        self._ready = None
        if self.turn is None:
            self.turn = _Turn(start=now)
        else:                                                  # the turn goes on: its words are made again, whole
            self.turn.finals, self.turn.pending_tx, self.turn.tx_done = [], False, False
            self.turn.tx_id += 1
        self.voice, self.voice_on_t, self.voice_t = True, now, now
        self.state = "listen"
        self.quiet_asked = False

    def on_transcript(self, text: str, now: float, tx_id: int | None = None) -> None:
        """Words for the segment asked for with ("transcribe", t0, t1, tx_id)."""
        if self.turn is None or (tx_id is not None and tx_id != self.turn.tx_id):
            return
        self.turn.pending_tx, self.turn.tx_done = False, True
        t = " ".join(str(text or "").split())
        if t:
            self.turn.finals.append(t)

    def set_orientation(self, attention: float = 0.0, people: int = 0, crosstalk: bool = False) -> None:
        self.attention, self.people, self.crosstalk = float(attention), int(people), bool(crosstalk)

    def reply(self, turn_id: int, text: str | None) -> None:
        """The model's answer for ("think", turn_id, ...). Empty or late: it stays silent."""
        if self.thinking is not None and self.thinking["id"] == turn_id:
            self.thinking["reply"] = (text or "").strip()

    def spoke(self, text: str, now: float, seconds: float) -> None:
        """It said something (also a hello, a name, a fresh question): its voice plays this long."""
        self.dialogue = (self.dialogue + [("room", text)])[-2 * self.cfg.history:]
        self.own_until = now + seconds
        self.quiet_since = now + seconds
        self.state = "speak"

    # ------------------------------------------------------------------ the clock
    def tick(self, now: float) -> list:
        out, self.out = self.out, []
        if self.state == "speak" and now >= self.own_until:
            self.state = "listen"
        tr = self.turn
        if tr is not None and not self.voice:
            silent = now - self.voice_t
            if silent >= self.cfg.early_s and not tr.pending_tx and not tr.tx_done:
                tr.pending_tx = True
                out.append(("transcribe", tr.start - 0.3, self.voice_t + 0.2, tr.tx_id))
                self.state = "hold"
            if tr.finals and self.thinking is None and self._ready is None:
                said = " ".join(tr.finals)
                self._next_id += 1
                self.thinking = {"id": self._next_id, "t": now, "reply": None, "said": said}
                out.append(("think", self._next_id, self.dialogue + [("person", said)], self._max_words(tr)))
                self.state = "think"
            th = self.thinking
            if th is not None and th["reply"] is not None:
                self._ready, self.thinking = dict(th), None
            elif th is not None and now - th["t"] > self.cfg.reply_wait_s:
                out.append(("cancel", th["id"]))
                self.thinking = None
                self._close_turn(tr, "")                      # nothing good came: silence, an open ear
            if self._ready is not None and silent >= self._pause_needed(tr) and self._may_speak(now):
                r, self._ready = self._ready, None
                self._close_turn(tr, r["reply"])
                if r["reply"]:
                    out.append(("speak", r["reply"], self._length_scale(tr)))
            if self.turn is tr and not tr.finals and tr.tx_done and silent > self.cfg.max_pause + 6.0:
                self.turn = None                              # a sound without words: nothing to answer
                self.state = "listen"
        elif tr is None and self.state == "listen" and not self.voice and now >= self.own_until:
            if (not self.quiet_asked and self.dialogue and now - max(self.quiet_since, self.voice_t) >= self.cfg.quiet_ask_s
                    and self.attention >= self.cfg.quiet_attention and not self.crosstalk):
                self.quiet_asked = True                       # one question, then it waits for them
                out.append(("ask_fresh", self.cfg.min_words + 4))
        return out

    # ------------------------------------------------------------------ helpers
    def _close_turn(self, tr: _Turn, reply: str) -> None:
        said = " ".join(tr.finals)
        if said:
            self.dialogue = (self.dialogue + [("person", said)])[-2 * self.cfg.history:]
        self._last_turn = tr
        self.turn = None
        self.state = "listen"
        self.quiet_since = self.voice_t

    def _may_speak(self, now: float) -> bool:
        return (self.attention >= self.cfg.min_attention and not self.crosstalk and now >= self.own_until)

    def _pause_needed(self, tr: _Turn) -> float:
        c = self.cfg
        base = c.pause_factor * median(self.pauses) if len(self.pauses) >= 3 else c.start_pause
        p = min(c.max_pause, max(c.min_pause, base))
        last = " ".join(tr.finals).strip()
        word = re.sub(r"[^a-z']", "", last.split()[-1].lower()) if last.split() else ""
        if word in CONTINUERS or (last and last[-1] not in ".?!"):
            p += c.continuer_extra
        if last.endswith("?"):
            p -= c.question_less
        return max(c.min_pause * 0.5, p)

    def _max_words(self, tr: _Turn) -> int:
        n = len(" ".join(tr.finals).split())
        return int(min(self.cfg.max_words, max(self.cfg.min_words, round(0.6 * n))))

    def _length_scale(self, tr: _Turn) -> float:
        n = len(" ".join(tr.finals).split())
        rate = n / tr.voiced if tr.voiced > 0.3 else 2.5        # words a second
        return round(1.0 + 0.15 * min(1.0, max(0.0, (2.5 - rate) / 1.5)), 3)
