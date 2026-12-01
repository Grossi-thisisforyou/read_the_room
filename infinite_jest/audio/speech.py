"""The room speaks: short lines in a low voice, mixed into the music.

With a Piper voice on the Pi (a small neural voice, offline: *.onnx + *.onnx.json in
~/voices, the piper package in ~/.local/share/infinite-jest/pylib) it sounds like a
person: soft, slightly slowed, in a little room. Without one it falls back to
espeak-ng (the old machine voice), and without that the room simply stays silent
and the show goes on. Speech is made in a background
thread inside the audio child, so a slow espeak never stalls the music, and it
is mixed into the same output stream (one ALSA device, no second aplay).

Nothing is recorded here: this only turns the show's own lines into sound.
"""
import glob
import io
import os
import shutil
import subprocess
import sys
import threading
import wave

import numpy as np

from .dsp import SR

MAX_CHARS = 140
VOICE = "en+m3"


VOICE_DIRS = ("~/voices", "~/.local/share/infinite-jest/voices", "/mnt/ij-stick/ij-offline/voices")
PYLIB = os.path.expanduser("~/.local/share/infinite-jest/pylib")
_piper = {"voice": None, "tried": False, "name": None}
_piper_lock = threading.Lock()


def available():
    return _find_voice() is not None or shutil.which("espeak-ng") is not None


def _find_voice():
    """The Piper voice file to use: the one named in <dir>/use.txt or $IJ_VOICE, else the first."""
    want = os.environ.get("IJ_VOICE", "").strip()
    for d in VOICE_DIRS:
        d = os.path.expanduser(d)
        try:
            files = sorted(f for f in glob.glob(os.path.join(d, "*.onnx")) if os.path.exists(f + ".json"))
        except OSError:
            continue
        if not files:
            continue
        if not want:
            try:
                with open(os.path.join(d, "use.txt")) as f:
                    want = f.read().strip()
            except OSError:
                pass
        for f in files:
            if want and want in os.path.basename(f):
                return f
        return files[0]
    return None


def _piper_voice():
    with _piper_lock:
        if _piper["tried"]:
            return _piper["voice"]
        _piper["tried"] = True
        path = _find_voice()
        if path is None:
            return None
        try:
            if os.path.isdir(PYLIB) and PYLIB not in sys.path:
                sys.path.append(PYLIB)
            from piper import PiperVoice
            _piper["voice"] = PiperVoice.load(path)
            _piper["name"] = os.path.basename(path)
            print("[audio] voice: %s" % _piper["name"], file=sys.stderr)
        except Exception as e:
            print("[audio] no neural voice (%s: %s); using espeak-ng" % (type(e).__name__, e), file=sys.stderr)
        return _piper["voice"]


STOP = "\x00stop"          # say(STOP): the voice is cut now (someone began to speak over it)


def _neural(text, pace=None):
    """(mono float32, sample rate) from the Piper voice, or None. pace: Piper's length_scale
    (1.0 quick .. 1.15 slow); None is the room's own unhurried 1.18."""
    v = _piper_voice()
    if v is None:
        return None
    try:
        from piper import SynthesisConfig
        cfg = SynthesisConfig(length_scale=float(pace) if pace else 1.18, noise_scale=0.6, noise_w_scale=0.9)
        parts, sr = [], 22050
        for ch in v.synthesize(text, cfg):
            parts.append(np.asarray(ch.audio_int16_array, dtype=np.float32) / 32768.0)
            sr = int(getattr(ch, "sample_rate", sr))
        return (np.concatenate(parts), sr) if parts else None
    except Exception as e:
        print("[audio] neural voice failed (%s); using espeak-ng" % e, file=sys.stderr)
        return None


def treat_soft(x, sr, drop=0.95):
    """A person's voice -> float32 stereo at SR: a touch lower, close, in a small dark room."""
    if x is None or len(x) < 16:
        return None
    n_out = int(len(x) * SR / sr / drop)
    y = np.interp(np.linspace(0, len(x) - 1, n_out), np.arange(len(x)), x).astype(np.float32)
    y = np.tanh(y * 1.3) / np.tanh(1.3)
    taps = ((0.031, 0.22), (0.047, 0.16), (0.083, 0.11), (0.139, 0.07), (0.211, 0.04))
    tail = int(0.3 * SR)
    left = np.zeros(n_out + tail, dtype=np.float32)
    right = np.zeros(n_out + tail, dtype=np.float32)
    left[:n_out] += y
    right[:n_out] += y
    for i, (t, g) in enumerate(taps):                      # a few soft reflections, different per ear
        d = int(t * SR)
        (left if i % 2 else right)[d:d + n_out] += g * y
        d2 = int(t * 1.37 * SR)
        (right if i % 2 else left)[d2:d2 + n_out] += g * 0.5 * y
    fade = int(0.01 * SR)
    left[-fade:] *= np.linspace(1, 0, fade)
    right[-fade:] *= np.linspace(1, 0, fade)
    return (np.stack([left, right], axis=1) * 0.6).astype(np.float32)


def render(text, pace=None):
    """Text -> treated stereo signal, with the best voice there is on this machine."""
    got = _neural(text, pace)
    if got is not None:
        return treat_soft(*got)
    return treat(*(_espeak(text) or (None, 1)))


def _espeak(text, speed=118, pitch=18):
    exe = shutil.which("espeak-ng")
    if exe is None:
        return None
    try:
        out = subprocess.run([exe, "-v", VOICE, "-s", str(speed), "-p", str(pitch), "-a", "160",
                              "--stdout", text], capture_output=True, timeout=10).stdout
        with wave.open(io.BytesIO(out)) as w:
            sr = w.getframerate()
            x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        return x, sr
    except Exception:
        return None


def treat(x, sr, drop=0.86):
    """Mono speech -> float32 stereo at SR: lower, dirtier, with a short slapback."""
    if x is None or len(x) < 16:
        return None
    n_out = int(len(x) * SR / sr / drop)                # slowed playback = lower and heavier
    t = np.linspace(0, len(x) - 1, n_out)
    y = np.interp(t, np.arange(len(x)), x)
    y = np.tanh(y * 2.4) / np.tanh(2.4)                  # grit
    ring = 0.75 + 0.25 * np.sin(2 * np.pi * 31.0 * np.arange(n_out) / SR)
    y = y * ring                                         # a metallic flutter
    d = int(0.19 * SR)
    pad = np.zeros(n_out + 2 * d, dtype=np.float32)
    pad[:n_out] += y
    pad[d:d + n_out] += 0.33 * y
    pad[2 * d:2 * d + n_out] += 0.12 * y
    fade = min(len(pad), int(0.01 * SR))
    pad[-fade:] *= np.linspace(1, 0, fade)
    left = pad
    right = np.concatenate([np.zeros(240, dtype=np.float32), pad[:-240]])   # 5 ms apart: wide
    return (np.stack([left, right], axis=1) * 0.55).astype(np.float32)


class Speech:
    """Lives in the audio child. say() from the loop; mix() every block."""

    def __init__(self, render=None):
        self._render = render or globals()["render"]
        self._lock = threading.Lock()
        self._queue = []          # treated signals waiting to play
        self._cur = None
        self._pos = 0
        self._busy = False
        self._gen = 0             # bumps when the voice is cut: a line still being made is dropped
        self._g = 1.0             # music gain (ducking)

    def say(self, text):
        """text: a line, or (line, pace) with Piper's length_scale, or STOP."""
        pace = None
        if isinstance(text, (tuple, list)):
            text, pace = (list(text) + [None])[:2]
        if text == STOP:
            self.hush()
            return False
        text = " ".join(str(text or "").split())[:MAX_CHARS]
        with self._lock:
            waiting = getattr(self, "_waiting", None)
            if waiting is None:
                waiting = self._waiting = []
            if not text or len(waiting) + len(self._queue) >= 3:
                return False
            waiting.append((text, pace, self._gen))      # in turn: a second line no longer drops the first
            if self._busy:
                return True
            self._busy = True
        threading.Thread(target=self._work, name="ij-speech", daemon=True).start()
        return True

    def _work(self):
        while True:
            with self._lock:
                if not self._waiting:
                    self._busy = False
                    return
                text, pace, gen = self._waiting.pop(0)
            try:
                sig = self._render(text, pace) if pace else self._render(text)
            except Exception:
                sig = None
            if sig is not None and gen == self._gen:     # not a line that was cut meanwhile
                with self._lock:
                    self._queue.append(sig)

    def _make(self, text, pace=None, gen=None):
        try:
            sig = self._render(text, pace) if pace else self._render(text)
            if sig is not None and (gen is None or gen == self._gen):   # not a line that was cut meanwhile
                with self._lock:
                    self._queue.append(sig)
        finally:
            self._busy = False

    def hush(self):
        """Stop speaking now: what waits is dropped, what plays fades out in 20 ms (no click)."""
        self._gen += 1
        with self._lock:
            self._queue = []
            self._waiting = []
            if self._cur is not None:
                end = min(len(self._cur), self._pos + int(0.02 * SR))
                cur = self._cur[:end].copy()
                n = end - self._pos
                if n > 0:
                    cur[self._pos:end] *= np.linspace(1.0, 0.0, n, dtype=np.float32)[:, None]
                self._cur = cur

    def clear(self):
        with self._lock:
            self._queue, self._cur, self._pos = [], None, 0

    @property
    def speaking(self):
        return self._cur is not None or bool(self._queue)

    def mix(self, block):
        """block: int16 (B, 2). Returns the block with the voice on top; the music ducks
        smoothly under it (a ramp across each block, so no clicks)."""
        if self._cur is None:
            with self._lock:
                if self._queue:
                    self._cur, self._pos = self._queue.pop(0), 0
        n = len(block)
        target = 0.55 if self._cur is not None else 1.0
        if self._cur is None and self._g >= 0.999:
            return block
        g0, self._g = self._g, self._g + (target - self._g) * 0.35
        if abs(self._g - target) < 0.005:
            self._g = target
        out = block.astype(np.float32) / 32768.0 * np.linspace(g0, self._g, n, dtype=np.float32)[:, None]
        if self._cur is not None:
            seg = self._cur[self._pos:self._pos + n]
            self._pos += n
            if self._pos >= len(self._cur):
                self._cur = None
            out[:len(seg)] += seg
        mag = np.abs(out)                    # voice on top of loud music: bend the peaks, don't cut them
        over = mag > 0.85
        if over.any():
            out = np.where(over, np.sign(out) * (0.85 + 0.14 * np.tanh((mag - 0.85) / 0.14)), out)
        return (np.clip(out, -1.0, 1.0) * 32767.0).astype(np.int16)
