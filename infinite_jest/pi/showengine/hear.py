"""The room understands what is said to it (Baby's decisions, 2026-11-25 and 2026-12-01).

While someone is in the room, each sentence said is turned into words as soon as it ends
(RoomEars, below; never the room's own voice). The room may also ask for the seconds after
one of its questions (Hearing.listen): the sound is taken from the room's microphone program
(ij-room keeps the last half minute in memory and hands it over on 127.0.0.1), turned
into text by a small speech model on the Pi itself (faster-whisper, offline), and the
sound is dropped at once. The text lives in memory for the visit and is wiped with it.
Nothing is written to disk, nothing leaves the Pi, and nothing is logged.

Needs: the faster_whisper package (wheels unpacked to ~/.local/share/infinite-jest/pylib
by dream/install_ai.sh) and a model folder (model.bin etc.) in ~/models/whisper/<name>/.
Without them the room goes on as before: it hears that someone speaks, not what.
"""
from __future__ import annotations

import logging
import os
import socket
import sys
import threading

import numpy as np

log = logging.getLogger("showengine.hear")
PYLIB = os.path.expanduser("~/.local/share/infinite-jest/pylib")
MODEL_DIRS = ("~/models/whisper", "/mnt/ij-stick/ij-offline/whisper")
RATE = 16000
# what small speech models make up when there was no real speech
GHOSTS = {"you", "thank you", "thanks for watching", "thank you for watching", "bye", "so", "the", "okay",
          "thanks", "i", "uh", "um", "hmm", "oh"}


def find_model(want: str = "") -> str | None:
    for d in MODEL_DIRS:
        d = os.path.expanduser(d)
        try:
            names = sorted(n for n in os.listdir(d) if os.path.exists(os.path.join(d, n, "model.bin")))
        except OSError:
            continue
        for n in names:
            if want and want in n:
                return os.path.join(d, n)
        if names:
            return os.path.join(d, names[0])
    return None


def fetch(seconds: float, addr=("127.0.0.1", 8769), timeout: float = 2.0) -> np.ndarray | None:
    """The last `seconds` of the microphone from ij-room's memory: float32 mono at 16 kHz."""
    try:
        with socket.create_connection(addr, timeout=timeout) as s:
            s.sendall(("%.1f\n" % max(0.5, min(30.0, seconds))).encode())
            s.settimeout(timeout)
            parts = []
            while True:
                b = s.recv(65536)
                if not b:
                    break
                parts.append(b)
        raw = b"".join(parts)
        raw = raw[: len(raw) // 2 * 2]
        return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0 if raw else None
    except OSError:
        return None


def clean(text: str) -> str:
    text = " ".join(str(text or "").split()).strip(" .,!?-").strip()
    if text.lower() in GHOSTS or len(text) < 2 or text.startswith(("[", "(")):
        return ""
    return text[:160]


def loudest(audio) -> float:
    """The loudest fifth of a second (RMS, 0..1): faint sounds make the model invent sentences."""
    a = np.asarray(audio, np.float32)
    n = RATE // 5
    if len(a) < n:
        return float(np.sqrt(np.mean(a ** 2))) if len(a) else 0.0
    a = a[:len(a) // n * n].reshape(-1, n)
    return float(np.sqrt((a ** 2).mean(axis=1)).max())


class Hearing:
    def __init__(self, cfg: dict | None = None, model=None, fetch_fn=None):
        cfg = cfg or {}
        self.on = bool(cfg.get("speech_to_text", True))
        self.lang = cfg.get("speech_language", "en") or None   # "" in the config: the model works it out
        self.threads = int(cfg.get("speech_threads", 2))
        self.want = str(cfg.get("speech_model", ""))
        self.min_level = float(cfg.get("speech_min_level", 0.0))   # ignore anything fainter (0 = off)
        self._model = model
        self._tried = model is not None
        self._fetch = fetch_fn or fetch
        self._lock = threading.Lock()
        self._tlock = threading.Lock()      # one transcription at a time (sentences and listen())
        self.busy = False
        self.ears_on = bool(cfg.get("ears_sentences", True))     # needs the patched ij-room; without it nothing changes
        self.room = RoomEars(self)
        self.heard = 0
        self.ms = 0.0

    def available(self) -> bool:
        return self.on and (self._model is not None or (not self._tried and find_model(self.want) is not None))

    def warm(self) -> None:
        """Load the model before the first visitor (a few seconds)."""
        if self.on and not self._tried:
            threading.Thread(target=self._load, name="ij-hear-load", daemon=True).start()
        if self.on and self.ears_on:
            self.room.start()

    def words(self, audio) -> str:
        """Sound (float32, 16 kHz) to words with their end punctuation; "" for nothing usable."""
        import time
        model = self._load()
        if model is None:
            return ""
        with self._tlock:
            t0 = time.perf_counter()
            segs, _info = model.transcribe(audio, language=self.lang, beam_size=1, vad_filter=False,
                                           condition_on_previous_text=False, without_timestamps=True)
            text = tidy(" ".join(s.text for s in segs if getattr(s, "no_speech_prob", 0.0) < 0.6))
            self.ms = (time.perf_counter() - t0) * 1000.0
        if text:
            self.heard += 1
        return text

    def _load(self):
        with self._lock:
            if self._tried:
                return self._model
            self._tried = True
            path = find_model(self.want)
            if path is None:
                return None
            try:
                if os.path.isdir(PYLIB) and PYLIB not in sys.path:
                    sys.path.append(PYLIB)
                from faster_whisper import WhisperModel
                self._model = WhisperModel(path, device="cpu", compute_type="int8", cpu_threads=self.threads)
                log.info("speech to text: %s", os.path.basename(path))
            except Exception as e:
                log.warning("speech to text is not available (%s: %s)", type(e).__name__, e)
            return self._model

    def listen(self, seconds: float, done) -> bool:
        """Turn the last `seconds` into text and call done(text) from a helper thread
        ("" when nothing was understood). False when it cannot even try."""
        if not self.on or self.busy or (self._tried and self._model is None):
            return False
        self.busy = True
        threading.Thread(target=self._run, args=(seconds, done), name="ij-hear", daemon=True).start()
        return True

    def _run(self, seconds: float, done) -> None:
        import time
        text = ""
        try:
            model = self._load()
            audio = self._fetch(seconds) if model is not None else None
            if audio is not None and self.min_level > 0.0 and loudest(audio) < self.min_level:
                audio = None                                   # too faint to be someone speaking to it
            if audio is not None and len(audio) > RATE // 3:
                with self._tlock:
                    t0 = time.perf_counter()
                    segs, _info = model.transcribe(audio, language=self.lang, beam_size=1, vad_filter=False,
                                                   condition_on_previous_text=False, without_timestamps=True)
                    text = clean(" ".join(s.text for s in segs if getattr(s, "no_speech_prob", 0.0) < 0.6))
                    self.ms = (time.perf_counter() - t0) * 1000.0
                audio = None                                   # the sound is gone; only the words remain
                if text:
                    self.heard += 1
        except Exception as e:
            log.warning("speech to text failed (%s)", type(e).__name__)   # never the words, never the sound
        finally:
            self.busy = False
            try:
                done(text)
            except Exception:
                pass


# ---------------------------------------------------------------- the room's ears (Ears, 2026-12-01)
# Baby, 2026-12-01: "a very quick check: what is happening, what is said". ij-room's speech
# detector says when someone starts and stops speaking (10 times a second); each sentence is
# turned into words as soon as it ends, newest first, while someone is in the room. The room's
# own voice is never transcribed. Words live in memory for the visit (wipe_room) and nothing else
# is kept: the sound is fetched from ij-room's half minute, used once and dropped.
import re as _re
import time as _time
from collections import deque as _deque

GREETING = _re.compile(r"(^|[^a-z])(hello|hallo|hullo|hi|hey|hiya|howdy|good (evening|morning|afternoon|day)"
                       r"|anybody (there|home)|anyone (there|home))([^a-z]|$)")


def tidy(text: str) -> str:
    """The words as said, with their end punctuation ("" for what the model makes up on noise)."""
    t = " ".join(str(text or "").split()).strip()
    if not clean(t):
        return ""
    t = t.lstrip(" .,-")[:200]
    return t if t[-1:] in ".?!" else t + "."


def fetch_stretch(t0: float, t1: float, addr=("127.0.0.1", 8769), timeout: float = 2.0) -> np.ndarray | None:
    """A stretch of ij-room's last half minute by time (epoch seconds), float32 at 16 kHz."""
    try:
        with socket.create_connection(addr, timeout=timeout) as s:
            s.sendall(("seg %.3f %.3f\n" % (t0, t1)).encode())
            s.settimeout(timeout)
            parts = []
            while True:
                b = s.recv(65536)
                if not b:
                    break
                parts.append(b)
        raw = b"".join(parts)
        raw = raw[: len(raw) // 2 * 2]
        return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0 if raw else None
    except OSError:
        return None


class RoomEars:
    """The ears' half of the room's orientation: is someone speaking, what was just said.

    Owned by Hearing (hearing.room). The engine merges room.state() into its orientation and
    calls room.wipe() with the visit; Mouth calls room.own_voice(start, end) for each line the
    room says; listeners added with room.listen_events(fn) get every event at once
    (voice_start, voice_end, final, greeting) from a helper thread."""

    STALE = 20.0          # a sentence older than this when its turn comes is skipped
    ECHO_TAIL = 0.4       # the room's own voice rings on this long after playback ends

    def __init__(self, hearing: "Hearing", addr=("127.0.0.1", 8769), fetch_fn=None):
        self.h = hearing
        self.addr = addr
        self._fetch = fetch_fn or (lambda t0, t1: fetch_stretch(t0, t1, addr))
        self.present = True                 # the engine sets this: nothing is transcribed in an empty room
        self.vad = False                    # ij-room has its speech detector (else: loudness)
        self.connected = False
        self.raw_active = False             # the detector's verdict, the room's own voice included
        self.voice_start_t = 0.0
        self.voice_end_t = 0.0
        self.level = self.floor = self.p = 0.0
        self.transcript: dict | None = None
        self.recent: _deque = _deque(maxlen=4)
        self.dropped = 0
        self._own: _deque = _deque(maxlen=8)    # (start, end) of the room's own lines
        self._q: _deque = _deque(maxlen=6)
        self._qcv = threading.Condition()
        self._working = False
        self._fns: list = []
        self._gen = 0                       # bumps with each wipe: late words of the old visit are dropped
        self._stop = threading.Event()
        self._started = False

    # -- for the engine and Mouth
    def start(self) -> None:
        if self._started or not self.h.on:
            return
        self._started = True
        threading.Thread(target=self._watch, name="ij-ears-watch", daemon=True).start()
        threading.Thread(target=self._work, name="ij-ears-words", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        with self._qcv:
            self._qcv.notify_all()

    def own_voice(self, start: float, end: float) -> None:
        """The room speaks from start to end (epoch seconds): that sound is never its visitor."""
        self._own.append((float(start), float(end)))

    def own_voice_until(self) -> float:
        return max((e for _s, e in self._own), default=0.0)

    def _is_own(self, t0: float, t1: float) -> bool:
        return any(t0 < e + self.ECHO_TAIL and t1 > s for s, e in self._own)

    def listen_events(self, fn) -> None:
        self._fns.append(fn)

    def wipe(self) -> None:
        """The visit is over: every word goes."""
        with self._qcv:
            self._q.clear()
        self._gen += 1
        self.transcript = None
        self.recent.clear()

    def state(self) -> dict:
        """The ears' fields of the orientation (flat, epoch seconds)."""
        now = _time.time()
        own = now < self.own_voice_until() + self.ECHO_TAIL
        return {
            "voice_active": bool(self.raw_active and not own),
            "voice_start_t": self.voice_start_t,
            "voice_end_t": self.voice_end_t,
            "own_voice_until": self.own_voice_until(),
            "transcribing": bool(self._working or self._q),
            "transcript": dict(self.transcript) if self.transcript else None,
            "recent": [dict(x) for x in self.recent],
            "level": self.level, "floor": self.floor, "speech_p": self.p,
            "ears": "vad" if (self.connected and self.vad) else "loudness" if self.connected else "off",
        }

    # -- inside
    def _emit(self, name: str, **extra) -> None:
        ev = dict(self.state(), event=name, **extra)
        for fn in list(self._fns):
            try:
                fn(ev)
            except Exception as e:          # noqa: BLE001 - one bad listener must not deafen the room
                log.warning("ears listener failed (%s)", type(e).__name__)

    def _watch(self) -> None:
        import json
        while not self._stop.is_set():
            try:
                with socket.create_connection(self.addr, timeout=2.0) as s:
                    s.sendall(b"watch\n")
                    s.settimeout(3.0)                    # ticks come twice a second
                    self.connected = True
                    buf = b""
                    while not self._stop.is_set():
                        b = s.recv(4096)
                        if not b:
                            break
                        buf += b
                        while b"\n" in buf:
                            line, buf = buf.split(b"\n", 1)
                            try:
                                self.on_event(json.loads(line))
                            except ValueError:
                                pass
            except OSError:
                pass
            self.connected = False
            if self.raw_active:
                self.raw_active = False
            self._stop.wait(2.0 if self.vad else 15.0)     # an ij-room without the detector: ask rarely

    def on_event(self, ev: dict) -> None:
        kind = ev.get("ev")
        t = float(ev.get("t") or _time.time())
        if kind == "tick":
            self.level = float(ev.get("level") or 0.0)
            self.floor = float(ev.get("floor") or 0.0)
            self.p = float(ev.get("p") or 0.0)
            self.vad = bool(ev.get("vad"))
            self.raw_active = bool(ev.get("active"))
            return
        if kind == "voice_start":
            self.raw_active, self.voice_start_t = True, t
            if not self._is_own(t, t + 0.1):
                self._emit("voice_start")
        elif kind in ("voice_end", "segment"):
            seg = ev.get("seg")
            if kind == "voice_end":
                self.raw_active = False
                if not self._is_own(self.voice_start_t, t):
                    self.voice_end_t = t
            if seg:
                self._queue(seg)
            if kind == "voice_end" and not self._is_own(self.voice_start_t, t):
                self._emit("voice_end")

    def _queue(self, seg: dict) -> None:
        t0, t1 = float(seg["t0"]), float(seg["t1"])
        if self._is_own(t0, t1) or not self.present or not self.h.available():
            self.dropped += 1
            return
        with self._qcv:
            self._q.append((t0, t1, self._gen))
            self._qcv.notify()

    def _work(self) -> None:
        while not self._stop.is_set():
            with self._qcv:
                while not self._q and not self._stop.is_set():
                    self._qcv.wait(1.0)
                if self._stop.is_set():
                    return
                t0, t1, gen = self._q.pop()                 # newest first: what was just said matters most
                self._working = True
            try:
                self._one(t0, t1, gen)
            except Exception as e:                          # noqa: BLE001
                log.warning("ears: sentence not understood (%s)", type(e).__name__)
            finally:
                self._working = False

    def _one(self, t0: float, t1: float, gen: int) -> None:
        if _time.time() - t1 > self.STALE or self._is_own(t0, t1) or not self.present:
            self.dropped += 1
            return
        audio = self._fetch(t0, t1)
        if audio is None or len(audio) < RATE // 4:
            return
        if self.h.min_level > 0.0 and loudest(audio) < self.h.min_level:
            return
        text = self.h.words(audio)
        audio = None                                        # the sound is gone; only the words remain
        if not text or gen != self._gen or self._is_own(t0, t1):
            return
        final = {"final": text, "t": round(t1, 3), "t0": round(t0, 3), "dur": round(t1 - t0, 2),
                 "words": len(text.split()), "greeting": bool(GREETING.search(text.lower()))}
        self.transcript = final
        self.recent.append(final)
        self._emit("final")
        if final["greeting"]:
            self._emit("greeting")
