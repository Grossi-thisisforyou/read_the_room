"""The room's ears (Baby, 2026-12-01): sentences cut by a speech detector, turned into words as they
end, never the room's own voice, wiped with the visit, and never sent out in the state."""
import importlib.machinery
import importlib.util
import os
import time

import numpy as np
import pytest

from showengine import hear

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IJ_ROOM = os.path.join(ROOT, "deploy", "pi", "ij-room")


class Seg:
    def __init__(self, text, p=0.1):
        self.text, self.no_speech_prob = text, p


class FakeModel:
    def __init__(self, text=" Hello there, is anybody home?"):
        self.text, self.calls = text, 0

    def transcribe(self, audio, **kw):
        self.calls += 1
        return [Seg(self.text)], None


def ears(text=" Hello there, is anybody home?", level=0.1):
    h = hear.Hearing({"speech_min_level": 0.01}, model=FakeModel(text))
    asked = []
    h.room._fetch = lambda t0, t1: asked.append((t0, t1)) or np.full(int(16000 * (t1 - t0)), level, np.float32)
    got = []
    h.room.listen_events(got.append)
    return h, got, asked


def say(r, t0, t1):
    r.on_event({"ev": "voice_start", "t": t0})
    r.on_event({"ev": "voice_end", "t": t1, "seg": {"id": 1, "t0": t0 - 0.3, "t1": t1 + 0.2, "final": True}})
    while r._q:
        t0q, t1q, gen = r._q.pop()
        r._one(t0q, t1q, gen)


def test_a_sentence_becomes_words_with_a_greeting_event():
    h, got, asked = ears()
    now = time.time()
    say(h.room, now - 3.0, now - 0.5)
    names = [e["event"] for e in got]
    assert names == ["voice_start", "voice_end", "final", "greeting"]
    st = h.room.state()
    assert st["transcript"]["final"] == "Hello there, is anybody home?" and st["transcript"]["greeting"]
    assert st["recent"][-1]["final"].endswith("?") and asked and not st["transcribing"]


def test_its_own_voice_an_empty_room_and_old_sentences_are_never_transcribed():
    h, got, asked = ears()
    now = time.time()
    h.room.own_voice(now - 3.5, now - 1.0)
    say(h.room, now - 3.0, now - 0.5)
    assert asked == [] and h.room.state()["transcript"] is None
    assert [e["event"] for e in got] == []                  # not even voice_start/voice_end
    h.room._own.clear()
    h.room.present = False
    say(h.room, now - 3.0, now - 0.5)
    assert asked == []
    h.room.present = True
    say(h.room, now - 40.0, now - 38.0)                       # its turn came too late
    assert asked == [] and h.room.dropped >= 3


def test_faint_sound_and_made_up_words_are_dropped():
    h, got, asked = ears(level=0.001)
    now = time.time()
    say(h.room, now - 3.0, now - 0.5)
    assert asked and h.room.state()["transcript"] is None
    h, got, asked = ears(text=" Thank you.")
    say(h.room, now - 3.0, now - 0.5)
    assert h.room.state()["transcript"] is None


def test_every_word_goes_with_the_visit():
    h, got, asked = ears(" I grew up by the sea.")
    now = time.time()
    say(h.room, now - 3.0, now - 0.5)
    assert h.room.state()["recent"]
    h.room.wipe()
    st = h.room.state()
    assert st["transcript"] is None and st["recent"] == []


def test_greetings_and_tidy():
    assert hear.GREETING.search("hi.") and hear.GREETING.search("well, hello there!")
    assert hear.GREETING.search("good evening") and not hear.GREETING.search("this is high art")
    assert hear.tidy(" i grew up by the sea") == "i grew up by the sea."
    assert hear.tidy("Thank you.") == "" and hear.tidy("is anyone home?") == "is anyone home?"


def test_the_duet_greets_answers_and_keeps_words_out_of_the_state():
    from test_duet import duet_engine, run, HERE_DATA, EMPTY
    eng, clock, duet, audio = duet_engine()
    duet.hearing = h = hear.Hearing({}, model=FakeModel())
    h.room.listen_events(duet._room_events.append)
    run(eng, clock, 1.0, EMPTY)
    assert eng.state["room"]["ears"] in ("off", "loudness", "vad")
    tr = {"final": "Hello there.", "t": time.time(), "t0": time.time() - 1, "dur": 1.0, "words": 2, "greeting": True}
    h.room.transcript = tr
    h.room.recent.append(tr)
    duet._room_events += [dict(h.room.state(), event="final"), dict(h.room.state(), event="greeting")]
    run(eng, clock, 0.2, HERE_DATA)
    assert duet.room_greetings == 1 and duet.room["transcript"]["final"] == "Hello there."
    out = eng.state["room"]
    assert "recent" not in out and "final" not in (out["transcript"] or {})
    assert "Hello there" not in repr(eng.state)
    # a sentence that ends while it waits for an answer is the answer
    duet.asking = {"q": "who are you?", "from": clock.t - 2.0, "until": clock.t + 16.0, "voiced": 0.0, "last": clock.t}
    tr2 = dict(tr, final="I am Kim.", greeting=False, t=time.time())
    h.room.transcript = tr2
    duet._room_events.append(dict(h.room.state(), event="final"))
    run(eng, clock, 0.1, HERE_DATA)
    assert duet.asking is None or duet.asking.get("text") == "I am Kim"
    duet._forget()
    assert h.room.state()["recent"] == [] and duet.room == {}


def _ij_room():
    if not os.path.exists(IJ_ROOM):
        pytest.skip("deploy/pi/ij-room not in this tree")
    loader = importlib.machinery.SourceFileLoader("ij_room_under_test", IJ_ROOM)
    spec = importlib.util.spec_from_loader("ij_room_under_test", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    if not hasattr(mod, "Voice"):
        pytest.skip("ij-room without the speech detector")
    return mod


def test_the_detector_cuts_sentences_even_on_loudness_alone():
    R = _ij_room()
    v = R.Voice()
    v.ok = False                                   # the fallback: Ears' loudness guess
    t, evs = 1000.0, []
    pattern = [False] * 5 + [True] * 20 + [False] * 10 + [True] * 2 + [False] * 10
    for voiced in pattern:
        t += 0.1
        v.feed(b"\0\0" * 1600, t, voiced)
        evs += v.events
        v.events = []
    kinds = [e["ev"] for e in evs]
    assert kinds == ["voice_start", "voice_end", "voice_start", "voice_end"]
    assert "seg" in evs[1] and 1.9 < evs[1]["seg"]["t1"] - evs[1]["seg"]["t0"] < 2.8
    assert "seg" not in evs[3]                     # 0.2 s: a click, not a sentence


def test_the_tap_hands_out_a_stretch_by_time():
    R = _ij_room()
    tap = R.Tap(port=0)
    x = (np.arange(16000 * 3) % 30000).astype(np.int16)
    tap.feed(x.tobytes(), 103.0)                  # three seconds that ended at t = 103
    got = np.frombuffer(tap.stretch(101.0, 102.0), np.int16)
    assert len(got) == 16000 and got[0] == x[16000]
