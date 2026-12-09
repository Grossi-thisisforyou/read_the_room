"""AudioEngine: runs the synth in its own process and feeds it show state.

The synth is chosen by the config key `audio_style`: "deep" (the default since
2026-11-30, DeepSynth in deep.py: deep industrial techno with dream passages),
"ambient" (AmbientSynth in ambient.py, the bells-and-pads engine before it) or
"techno" (TechnoSynth in synth.py, the older phase-driven generator).

The parent (show engine, pygame visuals) only pushes small dicts onto queues;
all synthesis happens in a spawned child process, so audio never competes
with the visuals for the GIL.

Built for an unattended multi-day show:
  * if no audio device can be opened (USB DAC not plugged in yet, or it
    disappears), the child keeps running silently in real time and retries
    every `audio_retry_s` seconds (7 by default), picking the device up as
    soon as it appears;
  * a watchdog thread in the parent restarts the child if it dies, with
    backoff (1, 2, 4 ... 30 s), logs why, and re-sends the last show state.
    on_state / on_sensor / on_wipe / stop are safe to call at any time,
    including during a restart.
"""
import threading
import multiprocessing as mp
import os
import queue
import sys
import time

_THREAD_VARS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")
_CFG_KEYS = ("audio_device", "audio_sink", "audio_latency_ms", "audio_seed",
             "audio_volume", "volume", "master_gain", "audio_retry_s", "audio_test_crash",
             "audio_style", "audio_music_device")
_STATE_KEYS = ("visitor_id", "phase", "scene", "intensity", "palette", "tempo", "hook",
               "ocean", "phase_t", "tilt", "tilt_energy", "shake", "steer", "hinge",
               "mood", "duet", "heard", "glitch", "storm", "melancholy", "music")
_SENSOR_KEYS = ("steer", "tilt", "tilt_energy", "shake", "accel")


def _plain(v, depth=0):
    """Copy to plain picklable python types (defensive against odd objects)."""
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    if depth > 3:
        return None
    if isinstance(v, dict):
        return {str(k): _plain(x, depth + 1) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x, depth + 1) for x in v]
    try:
        return float(v)
    except Exception:
        return str(v)


def _put_latest(q, item):
    try:
        q.put_nowait(item)
    except queue.Full:
        try:
            q.get_nowait()          # drop the stalest one
        except queue.Empty:
            pass
        try:
            q.put_nowait(item)
        except queue.Full:
            pass


def _drain(q):
    last = None
    try:
        while True:
            last = q.get_nowait()
    except (queue.Empty, EOFError, OSError):
        pass
    return last


def _volume(cfg):
    """audio_volume, or the show engine's own [audio] volume key."""
    return float(cfg.get("audio_volume", cfg.get("volume", 0.9)))


def _make_synth(cfg, volume):
    """The synth for cfg["audio_style"]: "deep" (default), "ambient" or "techno"."""
    style = str(cfg.get("audio_style", "deep") or "deep").strip().lower()
    seed = int(cfg.get("audio_seed", 0) or 0)
    if style == "techno":
        from .synth import TechnoSynth
        return TechnoSynth(seed=seed, volume=volume, threaded=True)
    if style == "ambient":
        from .ambient import AmbientSynth
        return AmbientSynth(seed=seed, volume=volume, threaded=True)
    if style == "deep_surge":       # the later version (Stoersignal drone, foghorn, loud bass surges): kept to compare
        from .deep_surge import DeepSynth
        return DeepSynth(seed=seed, volume=volume, threaded=True)
    if style != "deep":
        # any other music lives in its own module here (music_a.py, music_b.py, ...) with a class
        # DeepSynth: audio_style names the module. So a new music is a file, not a new program.
        try:
            import importlib
            if not style.replace("_", "").isalnum():
                raise ImportError(style)
            mod = importlib.import_module("." + style, __package__)
            return mod.DeepSynth(seed=seed, volume=volume, threaded=True)
        except Exception as e:
            print("[audio] audio_style %r could not be loaded (%s: %s); using deep" % (style, type(e).__name__, e), file=sys.stderr)
    from .deep import DeepSynth
    return DeepSynth(seed=seed, volume=volume, threaded=True)


def _worker(cfg, q_state, q_sensor, stop_ev, wipe_ev, incarnation=0, vol_val=None, q_say=None):
    from . import sinks
    from .speech import Speech
    speech = Speech()
    gain = float(cfg.get("master_gain", 1.0))
    vol = _volume(cfg)
    synth = _make_synth(cfg, vol * gain)
    style_now = str(cfg.get("audio_style", "deep") or "deep").strip().lower()
    sys.setswitchinterval(0.002)     # if the sample helper falls back to a thread, keep its GIL slices short
    retry_s = float(cfg.get("audio_retry_s", 7.0))
    want_real = str(cfg.get("audio_sink", "auto")).lower() != "null"
    crash_after = int(cfg.get("audio_test_crash", 0) or 0) if incarnation == 0 else 0
    sink = sinks.open_sink(cfg, synth.B)
    print("[audio] sink: %s" % sink.name, file=sys.stderr)
    # the music on a second speaker, the voice alone on the main output (audio_music_device = "pw:<node>")
    want_music = str(cfg.get("audio_music_device", "") or "").startswith("pw:")
    msink = sinks.open_music_sink(cfg) if want_music else None
    music_retry = time.monotonic() + retry_s
    if want_music:
        print("[audio] music sink: %s" % (msink.name if msink else "not there yet (music stays on the main output)"), file=sys.stderr)
    retry_at = time.monotonic() + retry_s if (want_real and sink.name == "null") else None
    blocks = 0
    try:
        while not stop_ev.is_set():
            st = _drain(q_state)
            if st is not None:
                want = str(st.get("music") or "").strip().lower()
                if want and want != style_now:               # another music was chosen on the engine page: swap, live
                    style_now = want
                    try:
                        new = _make_synth(dict(cfg, audio_style=want), vol * gain)
                        if getattr(new, "B", synth.B) == synth.B:
                            old, synth = synth, new
                            old.close()
                            print("[audio] music: %s" % want, file=sys.stderr)
                        else:
                            new.close()
                    except Exception as e:
                        print("[audio] music %r not started (%s)" % (want, e), file=sys.stderr)
                synth.set_state(st)
            se = _drain(q_sensor)
            if se is not None:
                synth.set_sensor(se)
            if wipe_ev.is_set():
                wipe_ev.clear()
                synth.wipe()
                speech.clear()
            if q_say is not None:
                line = _drain(q_say)
                if line:
                    speech.say(line)
            if vol_val is not None and vol_val.value != vol:   # control "volume" (glides in the synth)
                vol = vol_val.value
                synth.volume = vol * gain
            if msink is not None:
                music = synth.render_block()
                block = speech.mix(music * 0)                 # the voice alone, for the main output
                try:
                    g = float(getattr(speech, "_g", 1.0))       # the music still ducks under the voice
                    msink.write(music if g >= 0.999 else (music * g).astype(music.dtype))
                except Exception as e:
                    print("[audio] music output lost (%s); music back on the main output" % e, file=sys.stderr)
                    msink.close()
                    msink, music_retry = None, time.monotonic() + retry_s
            else:
                block = speech.mix(synth.render_block())
                if want_music and time.monotonic() >= music_retry:
                    msink = sinks.open_music_sink(cfg)
                    music_retry = time.monotonic() + retry_s
                    if msink is not None:
                        print("[audio] music output back: %s" % msink.name, file=sys.stderr)
            blocks += 1
            if crash_after and blocks >= crash_after:
                raise RuntimeError("audio_test_crash: simulated child failure")
            try:
                sink.write(block)
            except Exception as e:      # device vanished: go silent, retry later
                print("[audio] output error: %s; retrying every %.1f s" % (e, retry_s), file=sys.stderr)
                sink.close()
                sink = sinks.NullSink(synth.B)
                retry_at = time.monotonic() + retry_s
            if retry_at is not None and time.monotonic() >= retry_at:
                new = sinks.open_sink(cfg, synth.B, quiet=True)
                if new.name != "null":
                    print("[audio] output back: %s" % new.name, file=sys.stderr)
                    sink.close()
                    sink = new
                    retry_at = None
                else:
                    retry_at = time.monotonic() + retry_s
        # short fade so stopping does not click
        synth.mg_target = 0.0
        for _ in range(8):
            synth.mg = max(0.0, synth.mg - 0.15)
            try:
                sink.write(synth.render_block())
            except Exception:
                break
    except KeyboardInterrupt:
        pass
    finally:
        sink.close()
        if msink is not None:
            msink.close()
        synth.close()


class AudioEngine:
    def __init__(self, config=None):
        config = config or {}
        self.cfg = {k: _plain(config[k]) for k in _CFG_KEYS if k in config}
        self._ctx = mp.get_context("spawn")
        self._proc = None
        self._lock = threading.RLock()
        self._wanted = False
        self._watch = None
        self._last_state = None
        self.restarts = 0
        self.incarnation = 0

    @property
    def running(self):
        p = self._proc
        return p is not None and p.is_alive()

    def _spawn(self):
        ctx = self._ctx
        self._qs = ctx.Queue(maxsize=4)
        self._qx = ctx.Queue(maxsize=4)
        self._qv = ctx.Queue(maxsize=2)
        self._stop = ctx.Event()
        self._wipe = ctx.Event()
        self._vol = ctx.Value("d", _volume(self.cfg), lock=False)
        self._proc = ctx.Process(target=_worker, name="ij-audio", daemon=True,
                                 args=(self.cfg, self._qs, self._qx, self._stop, self._wipe,
                                       self.incarnation, self._vol, self._qv))
        # keep numpy's BLAS single-threaded in the audio child (the Pi also runs an LLM)
        saved = {k: os.environ.get(k) for k in _THREAD_VARS}
        for k in _THREAD_VARS:
            os.environ[k] = "1"
        try:
            self._proc.start()
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        if self._last_state is not None:
            _put_latest(self._qs, self._last_state)

    def _close_queues(self):
        for q in (getattr(self, "_qs", None), getattr(self, "_qx", None), getattr(self, "_qv", None)):
            if q is not None:
                try:
                    q.cancel_join_thread()
                    q.close()
                except Exception:
                    pass

    def _watchdog(self):
        backoff = 1.0
        healthy_since = time.monotonic()
        while True:
            time.sleep(0.5)
            with self._lock:
                if not self._wanted:
                    return
                p = self._proc
                alive = p is not None and p.is_alive()
                if alive:
                    if time.monotonic() - healthy_since > 60.0:
                        backoff = 1.0            # stable for a minute: reset the backoff
                    continue
                code = p.exitcode if p is not None else None
            print("[audio] child process died (exit code %s); restarting in %.0f s" % (code, backoff),
                  file=sys.stderr)
            time.sleep(backoff)
            backoff = min(30.0, backoff * 2.0)
            with self._lock:
                if not self._wanted:
                    return
                self._close_queues()
                self.incarnation += 1
                self.restarts += 1
                try:
                    self._spawn()
                except Exception as e:
                    print("[audio] restart failed: %r" % (e,), file=sys.stderr)
                healthy_since = time.monotonic()

    def start(self):
        with self._lock:
            if self.running:
                return
            self._wanted = True
            self._spawn()
            if self._watch is None or not self._watch.is_alive():
                self._watch = threading.Thread(target=self._watchdog, name="ij-audio-watchdog", daemon=True)
                self._watch.start()

    def on_state(self, state):
        if not isinstance(state, dict):
            return
        st = {k: _plain(state[k]) for k in _STATE_KEYS if k in state}
        self._last_state = st
        if self.running:
            try:
                _put_latest(self._qs, st)
            except Exception:
                pass

    def on_sensor(self, data):
        if not self.running or not isinstance(data, dict):
            return
        try:
            _put_latest(self._qx, {k: _plain(data[k]) for k in _SENSOR_KEYS if k in data})
        except Exception:
            pass

    def say(self, text, pace=None):
        """Speak one short line in the room's voice (needs espeak-ng; silent without it).
        pace: Piper's length_scale for this line (1.0 quick .. 1.15 slow), None for the usual."""
        if not self.running or not isinstance(text, str) or not text.strip():
            return
        try:
            _put_latest(self._qv, (text[:200], float(pace)) if pace else text[:200])
        except Exception:
            pass

    def stop_voice(self):
        """Someone began to speak over the room: its voice stops now (a line on its way is dropped)."""
        if not self.running:
            return
        try:
            from .speech import STOP
            _put_latest(self._qv, STOP)
        except Exception:
            pass

    def set_volume(self, volume):
        """The engine's control "volume" command, 0..1 (applies smoothly, survives restarts)."""
        try:
            v = min(1.0, max(0.0, float(volume)))
        except (TypeError, ValueError):
            return
        self.cfg["audio_volume"] = v
        if self.running:
            try:
                self._vol.value = v
            except Exception:
                pass

    def on_wipe(self):
        self._last_state = None          # a restarted child must not resurrect the visitor
        if self.running:
            try:
                self._wipe.set()
            except Exception:
                pass

    def stop(self):
        with self._lock:
            self._wanted = False
            if self._proc is None:
                return
            try:
                self._stop.set()
            except Exception:
                pass
            self._proc.join(timeout=3)
            if self._proc.is_alive():
                self._proc.terminate()
                self._proc.join(timeout=1)
            self._close_queues()
            self._proc = None
