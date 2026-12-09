"""The two-screen show: always making; a visitor is greeted after ~45 s, changes it, and it goes on changed."""
import os

import numpy as np
import pytest

from showengine import protocol as P
from showengine import talk  # noqa: F401
from showengine.duet import Duet, Dreamer, FaceModel, GrowingFace, load_guest

from test_core import make_engine, run

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")


class FakeDec:
    latent = 4
    z_mean = np.zeros(4, np.float32)
    z_std = np.ones(4, np.float32)

    def __call__(self, z):
        return np.full((6, 10, 3), int(abs(float(z[0])) * 40) % 255, np.uint8)


class SayLog:
    def __init__(self):
        self.said = []

    def say(self, text):
        self.said.append(text)


def duet_engine(**cfg):
    audio = SayLog()
    eng, clock, sent = make_engine(audio=audio)
    import tempfile
    _tmp = tempfile.mkdtemp()
    eng.cfg["duet"] = {"dials_file": os.path.join(_tmp, "dials.json"), "choices_file": os.path.join(_tmp, "choices.json"),
                       "models_dir": "/nonexistent", "guest": "", "mood": "calm", "footage_dirs": [],
                       "speech_to_text": False, "talk_mode": "musing", "quiet_after": 0, "turn_taking": False, "still_grace_s": 0, "talking_flag": "", "greet_first": False, "mood_drift_max_s": 0, "melancholy": False, "model_watch": False, "pace_levels": False, "dials": {"mood_chaos": 0, "stay": 0, "stages": 0},
                       "mood_file": os.path.join(tempfile.mkdtemp(), "mood.json"), **cfg}
    eng.machine.cfg.release_time, eng.machine.cfg.wipe_time, eng.machine.cfg.max_visit = 40.0, 8.0, 1e9
    duet = Duet(eng.cfg, eng)
    duet.wall = Dreamer(FakeDec(), 8.0, seed=1)
    eng.state_hooks.append(duet.update)
    from showengine import plugins
    real = plugins.report

    def loud(logger, key, text, *a, **k):        # a failing hook must fail the test, not hide
        if key == "state-hook":
            raise
        return real(logger, key, text, *a, **k)
    plugins.report = loud
    return eng, clock, duet, audio


HERE_DATA = {"kind": "phone", "motion": 0.6, "audio": {"level": 0.0, "voiced": False}}
EMPTY = {"kind": "phone", "motion": 0.0, "audio": {"level": 0.0, "voiced": False}}


def test_alone_it_keeps_making_quietly_and_says_nothing():
    eng, clock, duet, audio = duet_engine()
    run(eng, clock, 120, EMPTY)
    assert duet.tv == "flow" and audio.said == [] and duet.progress == 0.0
    assert 0.3 < duet.tv_level < 0.5 and duet.attention < 0.01            # a baseline, never black
    d = eng.state["duet"]
    assert d["flow"] == 1 and 0.0 < d["arc"] < 0.5 and 0.1 < eng.state["intensity"] < 0.4
    assert eng.state["words"] == []


def test_someone_is_greeted_after_45_seconds():
    from showengine import talk
    eng, clock, duet, audio = duet_engine()
    run(eng, clock, 30, HERE_DATA)
    assert duet.tv == "flow" and duet.attention > 0.5 and duet.wake > 0.6   # it has turned to them already
    run(eng, clock, 20, HERE_DATA)
    assert duet.tv in ("hello", "face") and audio.said[0] == "hello."
    run(eng, clock, 60, HERE_DATA)
    assert duet.tv == "face" and duet.progress == 0.0       # pieces first; the face comes later
    assert len(audio.said) >= 2 and not [x for x in audio.said if talk.technical(x)]


def test_leaving_resets_nothing_it_digests_and_goes_on_changed():
    from showengine import talk
    eng, clock, duet, audio = duet_engine()
    before = {k: duet.mood[k] for k in ("dark", "pace", "warm", "glitch")}
    run(eng, clock, 300, HERE_DATA)                           # five minutes, never answering
    assert duet.progress > 0.2
    p_leave, lvl = duet.progress, duet.tv_level
    body = {k: duet.mood[k] for k in before}
    assert body["dark"] > before["dark"] + 0.1                # their silence made it darker
    run(eng, clock, 45, EMPTY)
    assert duet.tv == "flow" and audio.said[-1] in talk.PARTING
    assert 0.5 * p_leave < duet.progress < p_leave and duet.tv_level > 0.8 * lvl    # no cut: it sinks slowly
    run(eng, clock, 600, EMPTY)                               # ten minutes alone
    assert eng.machine.phase == "idle" and duet.tv == "flow" and duet.progress < 0.02
    assert duet.attention < 0.05 and 0.35 < duet.tv_level < 0.5      # back to the baseline, still making
    after = {k: duet.mood[k] for k in before}
    assert all(abs(after[k] - body[k]) < 0.03 for k in before)       # the body stays where the visit left it
    assert duet.fed == 1 and duet.aftertaste and duet.profile == [] and duet.echo == []
    assert not [s for s in audio.said if "deleted" in s or "file" in s]
    n = len(audio.said)
    run(eng, clock, 240, HERE_DATA)                           # the next one hears that someone was here
    assert all(abs(duet._entry[k] - after[k]) < 0.03 for k in before)   # and starts from the changed body


def test_it_never_talks_about_how_it_works():
    from showengine import talk
    from showengine.duet import LiveWords
    bad = ("camera", "record", "footage", "file", "screen", "microphone", "delete", "data", "words", "wall", "film", "tape", "lens")
    pools = talk.QUESTIONS + talk.STRANGER + talk.PARTING + talk.THINGS + list(talk.AFTERTASTE.values()) \
        + sum(talk.REPLIES.values(), []) + talk.HEARD_WORDS + sum(talk.VERBS.values(), [])
    hits = [(x, b) for x in pools for b in bad if b in x.lower().split() or b + "s" in x.lower().split()]
    assert hits == []
    assert "Never mention screens, cameras" in LiveWords.SYSTEM


def test_the_face_comes_late_and_in_bursts_and_the_visit_never_resets():
    eng, clock, duet, audio = duet_engine(look="rooms")
    seen, bursts = [], []
    for _ in range(20 * 60 // 5):                            # twenty minutes in the room
        run(eng, clock, 5, HERE_DATA)
        seen.append(duet.progress)
        bursts.append(eng.state["duet"]["burst"])
    assert eng.machine.phase == "hook" and duet.tv == "face"          # no reset, still the same visit
    t = [i * 5 + 5 for i in range(len(seen))]
    assert max(p for p, s in zip(seen, t) if s < 115) == 0.0          # nothing before two minutes
    assert max(seen) > 0.97                                           # it does arrive
    first_full = next(i for i, p in enumerate(seen) if p > 0.97)
    assert 200 < t[first_full] < 900
    steps = [b - a for a, b in zip(seen, seen[1:])]
    assert sum(1 for d in steps if abs(d) < 0.005) > len(steps) * 0.5  # mostly still, then a step
    assert max(steps) > 0.06 and max(bursts) > 0.3
    assert min(seen[first_full:]) < 0.85                               # afterwards it flows: loses ground, returns
    assert duet.bursts >= 8 and len(audio.said) >= 8


def test_a_voice_jolts_the_wall():
    eng, clock, duet, audio = duet_engine()
    run(eng, clock, 10, HERE_DATA)
    v0 = float(np.abs(duet.wall.walk.v).sum())
    run(eng, clock, 0.1, {**HERE_DATA, "audio": {"level": 0.6, "voiced": True}})
    assert float(np.abs(duet.wall.walk.v).sum()) > v0
    assert audio.said == []                                  # it does not speak before the TV is on


def test_drawing_does_not_crash_without_networks():
    pygame = pytest.importorskip("pygame")
    pygame.display.init()
    pygame.font.init()
    eng, clock, duet, audio = duet_engine()
    duet.wall.push(duet.wall.make(0.1), clock.t)
    s = pygame.Surface((320, 180))
    duet.draw_tv(s, clock.t)                                  # alone: it draws its baseline
    for secs in (5, 50, 60):
        run(eng, clock, secs, HERE_DATA)
        duet.draw_tv(s, clock.t)
        duet.draw_tv(s, clock.t, wall_here=True)
        duet.draw_wall(s, clock.t)


def test_guest_file_past_its_date_is_not_used(tmp_path, monkeypatch):
    import datetime
    from showengine import duet as D
    g = tmp_path / "guests" / "x"
    g.mkdir(parents=True)
    (g / "guest.json").write_text('{"guest_id": "009", "delete_after": "2026-12-23", "name_spoken": "Kim"}')
    monkeypatch.setattr(D, "IJ", str(tmp_path))
    assert load_guest("009", datetime.date(2026, 12, 1))["name_spoken"] == "Kim"
    assert load_guest("009", datetime.date(2026, 12, 24)) is None
    assert Duet._lines({"name_spoken": "Kim"})["hello"] == "hello, kim."


def test_demo_button_pretends_a_visitor():
    eng, clock, duet, audio = duet_engine()
    eng.handle(P.make(P.CONTROL, {"cmd": "demo"}), "control")
    run(eng, clock, 60)
    assert eng.machine.phase in ("profiling", "hook") and duet.tv in ("hello", "face")
    eng.handle(P.make(P.CONTROL, {"cmd": "demo"}), "control")
    run(eng, clock, 80)
    assert eng.machine.phase in ("release", "wipe", "idle")


def test_live_words_from_a_local_model(monkeypatch):
    import http.server
    import json as J
    import threading
    import time as T
    from showengine.duet import LiveWords, clean_lines

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            body = J.dumps({"choices": [{"message": {"content":
                    "1. You hold still for me.\n- \"i see the second face\"\nThis line is far too long to ever be shown on the wall of the room ok\n"}}]})
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    w = LiveWords(f"http://127.0.0.1:{srv.server_port}/v1/chat/completions", timeout=5)
    w.ask({"themes": ["hold still"], "words": ["SHOWS NOTHING"]})
    for _ in range(100):
        if not w.busy:
            break
        T.sleep(0.05)
    srv.shutdown()
    assert w.lines == ["you hold still for me.", "i see the second face"]
    assert clean_lines("") == []


def test_material_shows_the_newest_painting_and_footage(tmp_path):
    import shutil
    import subprocess
    import time as T
    pygame = pytest.importorskip("pygame")
    from showengine.duet import Material
    paint = tmp_path / "bank" / "void"
    paint.mkdir(parents=True)
    surf = pygame.Surface((64, 64))
    surf.fill((200, 10, 10))
    pygame.image.save(surf, str(paint / "a.png"))
    m = Material([str(tmp_path / "bank")], [str(tmp_path / "none")], every_s=1)
    m.update(0.0)
    for _ in range(100):
        if m.kind:
            break
        T.sleep(0.02)
    assert m.kind == "paint" and m.img.shape == (64, 64, 3)
    if shutil.which("ffmpeg"):
        vid = tmp_path / "foot"
        vid.mkdir()
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10", "-t", "30",
                        str(vid / "clip.mp4")], check=True)
        m2 = Material([str(tmp_path / "nopaint")], [str(tmp_path)], every_s=1)
        m2.update(0.0)
        for _ in range(200):
            if m2.kind:
                break
            T.sleep(0.05)
        assert m2.kind == "footage" and m2.img.shape == (180, 320, 3)


def test_mood_is_thrown_per_boot_and_per_day(tmp_path):
    import random
    from showengine import mood
    f = str(tmp_path / "m" / "mood.json")
    a = mood.throw(f, rng=random.Random(1), now=1000.0, boot="A")
    assert a["name"] in mood.MOODS and 0 <= a["dark"] <= 1 and len(a["tint"]) == 3
    assert mood.throw(f, now=1000.0 + 3600, boot="A")["name"] == a["name"]        # same day, same boot
    assert mood.throw(f, now=1000.0 + 25 * 3600, boot="A")["name"] != a["name"]    # a day later
    b = mood.throw(f, now=1000.0, boot="A")
    assert mood.throw(f, now=1001.0, boot="B")["name"] != b["name"]                # after a restart
    assert mood.throw(f, force="dread")["name"] == "dread"
    names = {mood.throw(str(tmp_path / f"x{i}.json"), rng=random.Random(i))["name"] for i in range(60)}
    assert names == set(mood.MOODS)
    for m in mood.MOODS.values():                                                   # nothing a visitor could trace
        assert "heidegger" not in (m["today"] + m["voice"]).lower()


def test_mood_reaches_the_state_and_the_local_model():
    from showengine.duet import LiveWords
    eng, clock, duet, audio = duet_engine(mood="fear")
    run(eng, clock, 2, HERE_DATA)
    assert eng.state["mood"]["name"] == "fear" and eng.state["mood"]["glitch"] > 0.7
    assert duet.status()["mood"] == "fear"
    text = LiveWords()._prompt(None, duet.mood)[1]["content"]
    assert "afraid" in text


def test_footage_glitches_are_short_and_random(tmp_path):
    from showengine.duet import Glitch
    g = Glitch([], rate=1.0, seed=4)
    frames = [np.full((180, 320, 3), 40 * i, np.uint8) for i in range(1, 5)]
    g.runs = [list(frames) for _ in range(400)]
    t, on, starts = 0.0, 0, []
    was = False
    while t < 600.0:
        act = g.update(t, wake=1.0, tv_on=True)
        if act and not was:
            starts.append(t)
        was = act
        on += act
        if act:
            f = g.frame(t)
            assert f is not None and f.shape == (180, 320, 3) and f.dtype == np.uint8
        else:
            assert g.frame(t) is None
        t += 0.02
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert 20 <= len(starts) <= 200 and on * 0.02 / len(starts) < 0.65          # short
    assert max(gaps) > 3 * min(gaps)                                             # not a rhythm
    quiet = Glitch([], rate=0.0, seed=4)
    n = sum(1 for i in range(30000) if quiet.update(i * 0.02, wake=1.0) and not quiet.active(i * 0.02 - 0.02))
    assert n < len(starts)
    g2 = Glitch([], seed=1)                      # no footage: the dream itself tears
    g2.fire(5.0, dur=0.3)
    assert g2.frame(5.1, fallback=frames[0]) is not None and g2.frame(5.1) is None


def test_glitch_reads_clips_in_the_background(tmp_path):
    import shutil
    import subprocess
    import time as T
    from showengine.duet import Glitch
    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=25", "-t", "40",
                    str(tmp_path / "clip.mp4")], check=True)
    (tmp_path / "._clip.mp4").write_bytes(b"junk")
    g = Glitch([str(tmp_path)], seed=2)
    g.start()
    for _ in range(200):
        if len(g.runs) >= 2:
            break
        T.sleep(0.05)
    g.stop()
    assert len(g.runs) >= 2 and g.runs[0][0].shape == (180, 320, 3)
    g.fire(1.0, dur=0.5)
    assert g.frame(1.2) is not None


def test_collage_places_shifts_and_stitches_pieces(tmp_path):
    pygame = pytest.importorskip("pygame")
    from showengine.duet import Collage
    rng = np.random.default_rng(0)
    for i in range(3):
        a = rng.integers(0, 255, (300, 200 + 60 * i, 3), dtype=np.uint8)
        pygame.image.save(pygame.surfarray.make_surface(a), str(tmp_path / f"p{i}.png"))
    c = Collage(str(tmp_path), seed=3)
    assert len(c.paths) == 3
    s = pygame.Surface((960, 540))
    t = 0.0
    for _ in range(300):
        c.step(t, (960, 540), 0.0)
        t += 1 / 30
    few = len(c.pieces)
    assert 3 <= few <= 5
    c.burst()
    assert any(abs(o) > 0.1 for o in c.offsets)
    for _ in range(300):
        c.step(t, (960, 540), 0.9)
        t += 1 / 30
    assert len(c.pieces) > few + 3
    u = 540 // 9
    assert all(p["tx"] % u == 0 and p["ty"] % u == 0 for p in c.pieces)          # on the grid, edge to edge
    c.draw(s, t, 1.0, front=False)
    c.draw(s, t, 1.0, front=True)
    assert pygame.surfarray.array3d(s).max() > 60
    before = [(p["tx"], p["ty"]) for p in c.pieces]
    c.burst()
    assert before != [(p["tx"], p["ty"]) for p in c.pieces]
    for _ in range(30 * 80):
        c.step(t, (960, 540), 0.0)
        t += 1 / 30
    assert len(c.pieces) <= 5                                                     # old pieces go
    empty = Collage(None)
    empty.step(0.0, (320, 180), 1.0)
    empty.draw(s, 0.0, 1.0, front=False)


def test_collage_mixes_family_footage_paintings_camera_and_photos(tmp_path):
    pygame = pytest.importorskip("pygame")
    from showengine.duet import Collage, Glitch
    rng = np.random.default_rng(0)
    for d in ("img", "bank"):
        (tmp_path / d).mkdir()
        for i in range(3):
            a = rng.integers(0, 255, (240, 320, 3), dtype=np.uint8)
            pygame.image.save(pygame.surfarray.make_surface(a), str(tmp_path / d / f"p{i}.png"))
    foot = Glitch([], seed=1)
    cam = {"f": rng.integers(0, 255, (120, 160, 3), dtype=np.uint8)}
    c = Collage(str(tmp_path / "img"), seed=5, paint_dirs=[str(tmp_path / "bank")], footage=foot,
                camera=lambda: cam["f"], dream=lambda: cam["d"])
    cam["d"] = rng.integers(0, 255, (135, 240, 3), dtype=np.uint8)
    c.WEIGHTS = dict(c.WEIGHTS, dream=0.1)
    s = pygame.Surface((960, 540))
    t = 0.0
    for i in range(30 * 240):
        if len(foot.clips) < 4:                                # the helper thread's job
            foot.clips.append([np.full((180, 320, 3), (i + k * 9) % 255, np.uint8) for k in range(32)])
        c.step(t, (960, 540), 0.8)
        c.draw(s, t, 1.0, front=False)
        c.draw(s, t, 1.0, front=True)
        t += 1 / 30
    assert all(c.counts[k] >= 1 for k in ("dream", "family", "photo", "paint", "camera")), c.counts
    assert c.counts["family"] == max(c.counts.values())        # the family footage leads
    assert c.counts["paint"] < c.counts["photo"]               # hardly any paintings
    assert c.counts["family"] >= 5                             # the family footage is a second voice
    moving = [p for p in c.pieces if p["clip"]]
    assert moving
    i0 = moving[0]["i"]
    c.draw(s, t + 0.5, 1.0, front=moving[0]["front"])
    assert moving[0]["i"] != i0                                 # it plays inside its piece
    c.drop_camera()
    assert not [p for p in c.pieces if p["kind"] == "camera"]
    cam["f"] = None
    c.step(t, (960, 540), 0.8)


SPEAKS = {"kind": "phone", "motion": 0.6, "audio": {"level": 0.6, "voiced": True}}


def test_it_never_says_the_same_sentence_twice():
    eng, clock, duet, audio = duet_engine()
    run(eng, clock, 40 * 60, HERE_DATA, hz=5)                  # forty minutes, no language model
    said = [x for x in audio.said if x]
    assert len(said) > 60
    assert len(set(said)) == len(said)
    run(eng, clock, 60, EMPTY, hz=5)                            # they leave; someone else comes
    run(eng, clock, 5 * 60, HERE_DATA, hz=5)
    again = [x for x in audio.said if x]
    rep = [x for x in set(again) if again.count(x) > 1]
    assert set(rep) <= {"hello.", duet.mood["today"]}


def test_it_asks_listens_and_answers_what_it_heard():
    from showengine import talk
    eng, clock, duet, audio = duet_engine()
    run(eng, clock, 50, HERE_DATA)
    kinds = []
    for speak_s in (0.0, 1.0, 6.0):
        for _ in range(1200):
            run(eng, clock, 0.1, HERE_DATA)
            if duet.asking:
                break
        q = duet.asking["q"]
        assert q.endswith("?") and audio.said[-1] == q
        n = len(audio.said)
        while clock.t < duet.asking["from"] + 0.2:
            run(eng, clock, 0.1, HERE_DATA)
        assert eng.state["duet"]["listening"] == 1
        if speak_s:
            run(eng, clock, speak_s, SPEAKS)
        for _ in range(200):
            if not duet.asking:
                break
            run(eng, clock, 0.1, HERE_DATA)
        assert not duet.asking and eng.state["duet"]["listening"] == 0
        assert len(audio.said) == n + 1                          # one answer, nothing else in between
        kinds.append(audio.said[-1])
    assert kinds[0] in talk.REPLIES["none"] and kinds[1] in talk.REPLIES["short"] and kinds[2] in talk.REPLIES["long"]
    assert duet.turns == 3


def test_the_local_model_writes_statements_questions_and_answers():
    import http.server
    import json as J
    import threading
    import time as T
    from showengine.duet import LiveWords
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            req = J.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(req["messages"][1]["content"])
            text = ("i heard your breath, not the word.\nwho taught you to wait?" if "You asked the visitor" in seen[-1]
                    else "i kept the tape running.\nwhat did you leave at home?\ni am not finished with you.")
            body = J.dumps({"choices": [{"message": {"content": text}}]})
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    w = LiveWords(f"http://127.0.0.1:{srv.server_port}/v1/chat/completions", timeout=5)

    def wait():
        for _ in range(100):
            if not w.busy:
                return
            T.sleep(0.05)

    w.ask({"themes": ["hold still"]}, {"voice": "homesick"}, avoid=["stay."], facts=["trained as an electrician"])
    wait()
    assert w.lines == ["i kept the tape running.", "i am not finished with you."]
    assert w.questions == ["what did you leave at home?"]
    assert "electrician" in seen[0] and "homesick" in seen[0] and "stay." in seen[0]
    w.answer("are you here alone?", "long", None, None)
    wait()
    srv.shutdown()
    assert w.lines[0] == "i heard your breath, not the word." and w.questions[0] == "who taught you to wait?"
    assert "at length" in seen[1]


def test_the_tide_builds_peaks_ebbs_and_builds_again():
    eng, clock, duet, audio = duet_engine()
    arc = []
    for _ in range(25 * 60 // 5):
        run(eng, clock, 5, HERE_DATA, hz=5)
        arc.append(eng.state["duet"]["arc"])
    peaks = [i for i in range(1, len(arc) - 1) if arc[i] > 0.65 and arc[i] >= arc[i - 1] and arc[i] > arc[i + 1]]
    lows = [i for i in range(1, len(arc) - 1) if arc[i] < 0.15 and arc[i] <= arc[i - 1] and arc[i] < arc[i + 1]]
    assert len(peaks) >= 3 and len(lows) >= 2
    assert max(arc) > 0.7 and min(arc[12:]) < 0.15
    assert 0.2 <= eng.state["intensity"] <= 0.95


def guest_dir(tmp_path, monkeypatch, gid="007"):
    from showengine import duet as D
    g = tmp_path / "guests" / "kim"
    (g / "img").mkdir(parents=True)
    (g / "guest.json").write_text(json_dumps({"guest_id": gid, "name_spoken": "Kim", "delete_after": "2099-01-01",
                                              "address": ["you came back, kim."], "themes": ["leaving"]}))
    (g / "talk.json").write_text(json_dumps({"lines": ["you packed twice."], "questions": ["what did you pack?"],
                                             "facts": ["they moved eleven times"]}))
    monkeypatch.setattr(D, "IJ", str(tmp_path))


def json_dumps(x):
    import json
    return json.dumps(x)


def test_two_forks_vetted_guest_and_stranger(tmp_path, monkeypatch):
    from showengine import talk
    guest_dir(tmp_path, monkeypatch)
    eng, clock, duet, audio = duet_engine(guest="007")
    assert duet.fork == "vetted" and duet.status()["fork"] == "vetted"
    run(eng, clock, 150, HERE_DATA)
    assert audio.said[0] == "hello, kim." and "you came back, kim." not in audio.said   # nothing scripted
    assert "you packed twice." in audio.said or "what did you pack?" in audio.said
    assert not set(audio.said) & set(talk.STRANGER)
    assert "they moved eleven times" in duet._facts()
    # the control page says: the next one is unknown. Not in the middle of this visit.
    eng.handle(P.make(P.CONTROL, {"cmd": "guest", "arg": None}), "control")
    assert duet.fork == "vetted" and duet.status()["next_guest"] == "unknown"
    run(eng, clock, 70, EMPTY)
    assert eng.machine.phase == "idle" and duet.fork == "stranger"
    n = len(audio.said)
    run(eng, clock, 150, HERE_DATA)
    new = audio.said[n:]
    assert new[0] == "hello." and "kim" not in " ".join(new).lower()
    assert sum(x.endswith("?") for x in new) >= 1                    # it asks, because it knows nothing
    assert duet.face_dreamer is None and duet.collage.paths == []
    run(eng, clock, 70, EMPTY)
    eng.handle(P.make(P.CONTROL, {"cmd": "guest", "arg": "007"}), "control")
    assert duet.fork == "vetted"                                     # empty room: at once
    eng.handle(P.make(P.CONTROL, {"cmd": "guest", "arg": "nobody-has-this-id"}), "control")
    assert duet.fork == "stranger"


def test_a_stranger_shapes_the_show_by_answering_and_nothing_is_kept():
    eng, clock, duet, audio = duet_engine(mood="calm")
    eng.last_frame = np.random.default_rng(1).integers(0, 255, (120, 160, 3), dtype=np.uint8)
    run(eng, clock, 50, HERE_DATA)
    day = dict(duet.day_mood)
    seen_prompts = []
    duet.words.answer = lambda q, kind, guest, mood, **k: seen_prompts.append((q, kind, k))
    for i in range(4):                                               # four questions, never an answer
        for _ in range(1500):
            run(eng, clock, 0.1, HERE_DATA)
            if duet.asking:
                break
        for _ in range(300):
            if not duet.asking:
                break
            run(eng, clock, 0.1, HERE_DATA)
    assert len(duet.profile) == 4 and all(k == "none" for _, k, _ in duet.profile)
    assert duet.mood["dark"] > day["dark"] + 0.15 and duet.mood["warm"] < day["warm"]
    assert eng.state["mood"]["dark"] == round(duet._body("dark"), 3)    # the music gets it (as strong as the mood dial says)
    # now they type an answer on the phone: the words reach the model and come back on the TV
    for _ in range(1500):
        run(eng, clock, 0.1, HERE_DATA)
        if duet.asking:
            break
    q = duet.asking["q"]
    eng.handle(P.make(P.ANSWER, {"text": "my grandmother's kitchen in Kassel"}), "phone")
    run(eng, clock, 0.3, HERE_DATA)
    assert not duet.asking and duet.profile[-1] == (q, "long", "my grandmother's kitchen in Kassel")
    assert seen_prompts[-1][2]["text"] == "my grandmother's kitchen in Kassel"
    assert duet.echo == ["my grandmother's kitchen in kassel"]
    assert any("kitchen" in x for x in duet._learned())
    face = duet._camera_face()
    assert face is not None and face.shape == (128, 128, 3)
    run(eng, clock, 90, EMPTY)                                         # they leave
    assert eng.machine.phase == "idle" and duet.profile == [] and duet.echo == []
    assert eng.last_frame is None and duet.mood["dark"] > day["dark"]      # their words are gone, the change stays


def test_the_model_is_told_what_the_stranger_said():
    from showengine.duet import LiveWords
    w = LiveWords()
    seen = []
    w._run = lambda msgs, front: seen.append(msgs[1]["content"])
    import threading
    real = threading.Thread
    w.answer("where is home?", "short", None, None, text="a boat", learned=["asked who sent you? they stayed silent"])
    for _ in range(50):
        if seen:
            break
        __import__("time").sleep(0.02)
    assert "a boat" in seen[0] and "goes deeper" in seen[0] and "stayed silent" in seen[0]
    text = w._prompt(None, None, None, ["asked where is home? they answered \"a boat\""])[1]["content"]
    assert "do not know this visitor" in text and "a boat" in text
    assert "do not know this visitor at all" in w._prompt(None)[1]["content"]


def test_spoken_answers_are_understood_on_the_pi_and_only_kept_for_the_visit():
    import time as T
    from showengine import hear

    class Seg:
        def __init__(self, text, p=0.1):
            self.text, self.no_speech_prob = text, p

    class FakeModel:
        calls = []

        def transcribe(self, audio, **kw):
            FakeModel.calls.append((len(audio), kw))
            return [Seg(" I grew up by the sea."), Seg(" thank you", 0.9)], None

    eng, clock, duet, audio = duet_engine()
    asked = []
    duet.hearing = hear.Hearing({}, model=FakeModel(), fetch_fn=lambda s: asked.append(s) or np.zeros(int(16000 * s), np.float32))
    duet.words.answer = lambda *a, **k: None
    run(eng, clock, 50, HERE_DATA)
    for _ in range(1500):
        run(eng, clock, 0.1, HERE_DATA)
        if duet.asking:
            break
    q = duet.asking["q"]
    while clock.t < duet.asking["from"] + 0.2:
        run(eng, clock, 0.1, HERE_DATA)
    run(eng, clock, 3.0, SPEAKS)
    for _ in range(100):
        run(eng, clock, 0.1, HERE_DATA)
        T.sleep(0.005)
        if not duet.asking:
            break
    assert duet.profile[-1][0] == q and duet.profile[-1][2] == "I grew up by the sea"
    assert duet.echo == ["i grew up by the sea"]
    assert 3.0 < asked[0] < 12.0 and FakeModel.calls[0][1]["beam_size"] == 1
    assert duet.status()["understood"] == 1
    run(eng, clock, 90, EMPTY)
    assert duet.profile == [] and duet.echo == []
    # made-up words on silence are thrown away; without a model it simply does not try
    assert hear.clean("Thank you.") == "" and hear.clean(" [BLANK_AUDIO] ") == "" and hear.clean("my mother") == "my mother"
    assert hear.Hearing({"speech_to_text": False}).listen(3, lambda t: None) is False
    assert hear.fetch(1.0, addr=("127.0.0.1", 9), timeout=0.2) is None


def test_guest_files_from_the_vetting_tool_and_thin_ones(tmp_path, monkeypatch):
    import json as J
    from showengine import duet as D
    root = tmp_path / "share" / "guests"
    for slug, extra in (("mara", {}), ("thin-one", {"thin": True})):
        (root / slug).mkdir(parents=True)
        (root / slug / "guest.json").write_text(J.dumps({
            "name": "Mara Example", "name_spoken": "Mara Example", "delete_after": "2099-01-01",
            "ocean": {"O": 0.8, "C": 0.4, "E": 0.3, "A": 0.6, "N": 0.5},
            "facts": [{"text": "trained as a carpenter", "year": 2011, "source": "x"}],
            "quotes": [{"text": "I build what I cannot say", "year": 2020, "source": "y"}], **extra}))
    monkeypatch.setattr(D, "guest_roots", lambda: (str(root),))
    assert D.list_guests() == ["mara"]
    assert D.load_guest("thin-one") is None and D.load_guest("nobody") is None
    eng, clock, duet, audio = duet_engine(guest="mara")
    assert duet.fork == "vetted" and duet.lines["hello"] == "hello, mara."        # first name only
    facts = duet.extra["facts"]
    assert "trained as a carpenter" in facts and "they once said: I build what I cannot say" in facts
    run(eng, clock, 200, HERE_DATA)
    assert audio.said[0] == "hello, mara." and len(set(audio.said)) == len(audio.said) >= 5
    eng.handle(P.make(P.CONTROL, {"cmd": "guest", "arg": "thin-one"}), "control")
    run(eng, clock, 400, EMPTY)
    assert duet.fork == "stranger"


def test_faces_in_the_footage_are_covered_in_black():
    cv2 = pytest.importorskip("cv2")
    from showengine.cover import FaceCover
    c = FaceCover()
    assert c.finder
    plain = np.full((180, 320, 3), 120, np.uint8)
    assert c.clip([plain, plain])[0].min() == 120              # no face: nothing is touched
    c.boxes = lambda rgb: [(0.4, 0.2, 0.6, 0.6)] if rgb[0, 0, 0] == 1 else []
    seen, missed = plain.copy(), plain.copy()
    seen[0, 0, 0] = 1
    out = c.clip([missed, seen, missed])                        # found in one frame: covered in all of them
    assert all(o[40:100, 130:190].max() == 0 for o in out) and out[0][150, 10, 1] == 120
    assert missed[70, 160, 0] == 120                            # the footage itself is never changed
    c.cut()
    a, b = c.frame(seen), c.frame(missed)                       # running footage: the block stays a while
    assert a[70, 160].max() == 0 and b[70, 160].max() == 0
    blind = FaceCover()
    blind.cv2 = None                                            # no finder on this machine: a fixed block
    assert blind.clip([plain])[0][60, 160].max() == 0


def test_duet_covers_faces_by_default():
    eng, clock, duet, audio = duet_engine()
    assert duet.face_cover is not None and duet.glitch.cover is duet.face_cover and duet.material.cover is not None
    mix = duet.status()["mix"]
    assert mix["photo"] == 0.0 and mix["paint"] == 0.0 and sum(mix.values()) == 0.0   # look "one" (2026-12-01): no pieces
    assert duet_engine(look="collage", family_share=0.5, dream_share=0.2)[2].collage.WEIGHTS["dream"] == 0.2


def test_faint_sounds_are_not_turned_into_words():
    from showengine.hear import Hearing, loudest

    class Model:
        def transcribe(self, audio, **kw):
            return [type("S", (), {"text": " hello there", "no_speech_prob": 0.0})()], None
    faint = (np.random.default_rng(0).standard_normal(16000 * 3) * 0.004).astype(np.float32)
    loud = faint.copy()
    loud[8000:16000] += 0.2 * np.sin(np.arange(8000) / 6.0).astype(np.float32)
    assert loudest(faint) < 0.02 < loudest(loud)
    for audio, want in ((faint, ""), (loud, "hello there")):
        got = []
        h = Hearing({"speech_min_level": 0.02}, model=Model(), fetch_fn=lambda s, a=audio: a)
        h._run(3.0, got.append)
        assert got == [want]


def test_saying_hi_starts_the_conversation_and_it_asks_who_they_are():
    class Ears:                                   # stands in for speech to text
        busy, heard = False, 0
        def __init__(self): self.say = ""
        def available(self): return True
        def warm(self): pass
        def listen(self, seconds, done):
            done(self.say)
            return True
    eng, clock, duet, audio = duet_engine(talk_start="hello")
    duet.hearing = ears = Ears()
    duet.words.greetings = lambda avoid=None: None            # (no model here)
    assert duet.words.openers == []
    duet.words.openers = ["hello you. who are you?", "hi. what do they call you?"]   # as the model made them
    run(eng, clock, 120, HERE_DATA)
    assert duet.tv == "flow" and not audio.said               # someone is there: it dreams on and waits
    ears.say = "what a strange room"
    run(eng, clock, 8, SPEAKS)
    assert duet.tv == "flow" and not audio.said               # talk that is not a greeting: nothing
    run(eng, clock, 6, HERE_DATA)
    ears.say = "Hello? Anybody?"
    run(eng, clock, 8, SPEAKS)
    assert len(audio.said) == 1 and audio.said[0] in ("hello you. who are you?", "hi. what do they call you?")
    assert duet.tv in ("hello", "face")
    assert duet.asking is not None or duet.turns >= 1         # and it listens for the answer


def test_a_guest_who_is_seen_is_named_and_their_file_is_used(tmp_path, monkeypatch):
    from showengine import duet as D
    guest_dir(tmp_path, monkeypatch)
    eng, clock, duet, audio = duet_engine(guest="", talk_start="hello", talk_mode="exchange")
    run(eng, clock, 20, EMPTY)
    asked = []

    def welcome(name, about="", avoid=None):
        asked.append((name, about))
        duet.words.said_back = "kim. you are back. what did you pack this time?"
    duet.words.welcome = welcome
    eng.control_hooks["recognised"]("nobody-by-that-name")
    eng.control_hooks["recognised"]("kim")
    run(eng, clock, 20, EMPTY)                                # nobody at the phone: being seen starts the visit
    assert asked == [("kim", "they moved eleven times")]      # the greeting is made from their name and file
    assert audio.said == ["hi, kim.", "kim. you are back. what did you pack this time?"] and duet.fork == "vetted"
    assert duet.asking is not None                            # and it listens
    eng.control_hooks["recognised"]("kim")
    run(eng, clock, 5, EMPTY)
    assert len(audio.said) == 2 and len(asked) == 1           # once


def test_it_only_speaks_in_exchange_and_is_patient_with_silence(tmp_path, monkeypatch):
    from showengine import talk
    eng, clock, duet, audio = duet_engine(guest="", talk_start="hello", talk_mode="exchange")
    asked = []

    learns = []

    def reply(pairs, about="", avoid=None, learn=None):
        asked.append(list(pairs))
        learns.append(learn["id"] if learn else None)
        duet.words.said_back = "anna. where did you come from, anna?"
    duet.words.reply = reply
    run(eng, clock, 300, HERE_DATA)
    assert audio.said == [] and duet.tv == "flow"             # five minutes of someone there: not a word
    duet.words.openers = ["oh. hello. who are you?"]          # made by the model while the room was alone
    eng.control_hooks["hello"]()
    run(eng, clock, 4, HERE_DATA)
    assert audio.said == ["oh. hello. who are you?"]
    run(eng, clock, 60, HERE_DATA)                            # no answer for a minute
    assert audio.said == ["oh. hello. who are you?"] and duet.asking is not None   # patient: the question stays open
    eng.handle(P.make(P.CONTROL, {"cmd": "seen", "arg": {"text": "black coat, short bleached hair.", "expression": "smiling"}}), "control")
    first = duet._appearance()                                # Baby, 2026-12-01: compliments on what it sees
    assert "black coat, short bleached hair; smiling right now" in first and "partly wrong" in first
    assert "compliment" in first and "never remark on their body" in first
    later = duet._appearance()                                # not in every answer
    assert "compliment" not in later and later.endswith("black coat, short bleached hair; smiling right now)")
    duet._look_n = 0
    duet.on_answer("i am anna")
    run(eng, clock, 5, HERE_DATA)
    assert asked == [[("oh. hello. who are you?", "i am anna")]]     # the model gets the exchange as it was
    assert len(learns) == 1 and learns[0].startswith("chat_greet")   # after the name: glad to meet them, nothing asked yet
    assert audio.said[-1] == "anna. where did you come from, anna?" and len(audio.said) == 2
    run(eng, clock, 120, HERE_DATA)
    assert len(audio.said) == 2                               # and then it waits again, quietly
    duet.words.said_back = None

    def asks(pairs, about="", avoid=None, learn=None):
        learns.append(learn and learn["id"])
        duet.words.said_back = "good to meet you too. what does anna mean?"
    duet.words.reply = asks
    warm = duet.mood["warm"]
    duet.on_answer("nice to meet you too. it is warm in here, i like the light")
    run(eng, clock, 30, HERE_DATA)
    assert learns[1] == "name_meaning" and duet.personal.depth == 0   # then their name; small talk alone never deepens it
    assert len(audio.said) == 3
    duet.words.said_back = None
    duet.words.reply = lambda pairs, about="", avoid=None, learn=None: learns.append(learn and learn["id"])
    duet.on_answer("it means grace. my mother loved that name, i still feel her when i hear it. i miss her")
    run(eng, clock, 30, HERE_DATA)
    assert len(audio.said) == 3                               # the model had nothing: silence, no stock line
    assert duet.personal.depth >= 1 and learns[2].startswith("chat_")   # an open answer: deeper, with ordinary talk on the way
    assert duet.mood["warm"] != warm                          # and what they said has leaned the room
    assert not [x for x in audio.said if talk.technical(x)]
    run(eng, clock, 120, EMPTY)                               # they go: their words go too
    assert duet.profile == [] and duet.echo == [] and talk.norm("anna. where did you come from, anna?") not in duet.used
    assert duet.personal.heard == [] and duet.personal.depth == 0 and duet.motifs == [] and duet.look is None


def test_alone_both_screens_are_colours_and_not_the_same(tmp_path):
    pygame = pytest.importorskip("pygame")
    eng, clock, duet, audio = duet_engine()
    rng = np.random.default_rng(2)
    duet.collage.footage.clips.append([rng.integers(0, 255, (180, 320, 3), dtype=np.uint8)] * 8)
    tv, wall = pygame.Surface((320, 180)), pygame.Surface((320, 180))
    for i in range(200):
        run(eng, clock, 0.2, EMPTY)
        duet.wall.push(rng.integers(0, 255, (45, 80, 3), dtype=np.uint8), clock())
        duet.draw_tv(tv, clock())
        duet.draw_wall(wall, clock())
    assert duet.collage.pieces == []                          # nobody there: no pieces, only the colours
    a, b = pygame.surfarray.array3d(tv).astype(int), pygame.surfarray.array3d(wall).astype(int)
    assert a.mean() > 8 and b.mean() > 8 and np.abs(a - b).mean() > 10


def test_looking_for_a_hello_has_a_budget_when_the_room_is_noisy():
    class Ears:
        busy, heard = False, 0
        def available(self): return True
        def warm(self): pass
        def listen(self, seconds, done):
            assert seconds <= 6.0
            done("la la la")
            return True
    eng, clock, duet, audio = duet_engine(talk_start="hello")
    duet.hearing = Ears()
    loud = {"kind": "phone", "motion": 0.0, "audio": {"level": 0.9, "voiced": False}}
    run(eng, clock, 120, loud)                                # loud music, no voice: never checked
    assert duet.cue_checks == 0
    for i in range(150):                                      # five minutes of voices that never say hello
        run(eng, clock, 1, SPEAKS)
        run(eng, clock, 1, EMPTY)
    assert 3 <= duet.cue_checks <= 12 and not audio.said      # (it was 50 when every sound was checked)


def test_without_a_made_answer_a_hello_gets_attention_not_a_stock_sentence():
    eng, clock, duet, audio = duet_engine(guest="", talk_start="hello", talk_mode="exchange")
    duet.words.greetings = lambda avoid=None: None
    duet.words.reply = lambda pairs, about="", avoid=None, learn=None: setattr(duet.words, "said_back", "anna. what brings you here?")
    run(eng, clock, 30, HERE_DATA)
    eng.control_hooks["hello"]()
    run(eng, clock, 8, HERE_DATA)
    assert audio.said == [] and duet.tv in ("hello", "face")  # it turns to them and listens
    duet.on_answer("i am anna")
    run(eng, clock, 6, HERE_DATA)
    assert audio.said == ["anna. what brings you here?"]


def test_rooms_look_wish_and_afterglow(tmp_path):
    import numpy as np
    from showengine import rooms_layer
    eng, clock, duet, audio = duet_engine()
    assert duet.look_mode == "one" and duet.material.paint_share == 0.0 and duet.collage.max_pieces == 0
    w = rooms_layer.Wish(str(tmp_path / "wish.json"))
    w.hear(["the sea", "my mother"])
    if rooms_layer.ROOMS is not None:
        assert w.tags["rooms"] and "sea" not in open(tmp_path / "wish.json").read()   # tags only, never words
    out = rooms_layer.afterglow(np.random.default_rng(1).uniform(0, 255, (96, 96, 3)).astype(np.float32), 0.5)
    assert out.shape == (96, 96, 3) and out.max() <= 255


def test_body_survives_a_restart_and_fades(tmp_path):
    from showengine import mood as M
    day = M.describe("longing", 1, 0.0)
    body = dict(day, dark=day["dark"] + 0.4, warm=day["warm"] - 0.3)
    f = str(tmp_path / "body.json")
    M.keep_body(body, day, f, now=1000.0)
    same = M.recall_body(day, f, now=1000.0)
    assert abs(same["dark"] - body["dark"]) < 1e-6 and abs(same["warm"] - body["warm"]) < 1e-6
    later = M.recall_body(day, f, now=1000.0 + 8 * 3600, half_life_h=8.0)
    assert abs((later["dark"] - day["dark"]) - 0.2) < 1e-3          # half the lean is left
    other = M.describe("dread", 1, 0.0)                               # a new day keeps the lean
    assert M.recall_body(other, f, now=1000.0)["warm"] < other["warm"]
    with open(f, "w") as fh:
        fh.write("not json")
    assert M.recall_body(day, f)["dark"] == day["dark"]                 # a broken file is ignored


def test_duet_keeps_its_body_when_switched_on_again(tmp_path):
    mf = str(tmp_path / "mood.json")
    eng, _, duet, _ = duet_engine(mood_file=mf)
    duet._entry = {k: duet.mood[k] for k in ("dark", "pace", "warm", "glitch")}
    duet.mood["dark"] = min(1.0, duet.day_mood["dark"] + 0.3) if duet.day_mood["dark"] < 0.7 else duet.day_mood["dark"] - 0.3
    want = duet.mood["dark"]
    duet._digest()
    eng2, _, duet2, _ = duet_engine(mood_file=mf)
    assert duet2.mood["name"] == duet.mood["name"]
    assert abs(duet2.mood["dark"] - want) < 0.01




def test_glitch_storms_come_and_go_and_signal_the_music():
    import random
    from showengine import rooms_layer
    st = rooms_layer.Storm(random.Random(4), calm=(300, 1800), storm=(25, 100))
    levels = [st.level(t * 0.5) for t in range(int(4 * 3600 / 0.5))]          # four hours
    calm = sum(1 for x in levels if x == 0.0) / len(levels)
    assert 0.8 < calm < 0.995 and max(levels) > 0.5 and st.n >= 3             # mostly calm, real storms
    eng, clock, duet, audio = duet_engine()
    duet.update(eng.state, 0.0) if hasattr(duet, "update") else None
    assert "storm" in eng.state or duet.storm is not None


def test_never_the_same_image_and_only_rooms_made_here():
    import random, socket
    import numpy as np
    from showengine import rooms_layer
    a = np.random.default_rng(3).integers(0, 255, (90, 160, 3)).astype(np.uint8)
    r = random.Random(1)
    b, c = rooms_layer.mistake(a, r), rooms_layer.mistake(a, r)
    assert (b != a).any() and (c != a).any() and (b != c).any() and (b == a).mean() > 0.6
    assert rooms_layer.made_here({"made_on": socket.gethostname()})
    assert not rooms_layer.made_here({"made_on": "someones-mac"}) and not rooms_layer.made_here({"size": 512})
    assert rooms_layer.made_here({"size": 384})


def test_family_clips_get_their_own_mistakes_and_are_never_filtered():
    import numpy as np
    eng, clock, duet, audio = duet_engine()
    g = duet.glitch
    one = np.random.default_rng(3).integers(40, 200, (36, 64, 3)).astype(np.uint8)   # a real picture is never one flat grey
    clip = [one.copy() for _ in range(4)]
    g.clips = [list(clip)]
    got = g.take_clip()
    assert got and all((f != clip[0]).any() for f in got)
    assert all((f == got[0]).all() for f in got)          # one plan per showing: the same mistakes all through
    assert not hasattr(g, "made_here_only")                # the Pi-made rule is for rooms, not the family clips


def test_dark_face_comes_often_and_stays_long():
    import random
    from showengine import rooms_layer
    df = rooms_layer.DarkFace(random.Random(5))
    lv = [df.level(t) for t in range(0, 4 * 3600, 2)]
    on = sum(1 for x in lv if x > 0.05) / len(lv)
    assert on > 0.4 and df.n >= 8                         # often, and for minutes
    eng, clock, duet, audio = duet_engine()
    assert duet.darkface is not None
def test_visits_leave_haunts_the_dream_returns_to(tmp_path):
    import random
    import numpy as np
    from showengine import mood as M
    mf = str(tmp_path / "mood.json")
    eng, _, duet, _ = duet_engine(mood_file=mf)
    assert duet.haunts == []
    duet._entry = {k: duet.mood[k] for k in ("dark", "pace", "warm", "glitch")}
    duet.mood["warm"] = max(0.0, duet.mood["warm"] - 0.3)
    duet._digest()
    assert len(duet.haunts) == 1
    eng2, _, duet2, _ = duet_engine(mood_file=mf)
    assert [h[0] for h in duet2.haunts] == [h[0] for h in duet.haunts]      # kept through a restart
    hs = []
    for i in range(10):
        hs = M.add_haunt(hs, 0.1 * i, random.Random(i))
    assert len(hs) == M.HAUNTS_MAX and min(h[1] for h in hs) >= 0.4       # the faintest are forgotten
    # with a strong pull the wander stays near its haunt
    d = Dreamer(FakeDec(), 8.0, seed=3)
    d.haunts, d.pull = ((12345, 1.0),), 1.0
    d._haunt_home()
    home = d.walk.home.copy()
    far = Dreamer(FakeDec(), 8.0, seed=3)
    far.walk.home = home
    for _ in range(400):
        d.make(0.25)
        far.make(0.25)
    assert np.linalg.norm(d.walk.u - home) < np.linalg.norm(far.walk.u - home)


def test_alone_it_thinks_privately_and_never_says_it(tmp_path):
    from showengine import talk
    mf = str(tmp_path / "mood.json")
    eng, _, duet, audio = duet_engine(mood_file=mf, muse_every_s=600, muse_after_s=120, poem_every_s=[0, 0])
    asked = []
    duet.words.muse = lambda *a, **k: asked.append(a)
    duet.attention = 0.0
    duet._muse(1000.0)
    assert not asked                                  # only after the room has been empty a while
    duet._muse(1130.0)
    assert len(asked) == 1
    duet._muse(1200.0)
    assert len(asked) == 1                            # and not again for ten minutes
    duet.words.thought = "i wonder where the warm one went."
    duet._muse(1210.0)
    assert duet.mood["mind"] == "i wonder where the warm one went."
    assert duet.haunts                                 # the thought became a place in the dream
    assert not any("warm one" in s for s in audio.said)   # never said
    eng2, _, duet2, _ = duet_engine(mood_file=mf)
    assert duet2.thoughts[-1] == "i wonder where the warm one went."
    # a thought that talks about the machinery is dropped
    duet2.words.thought = "the camera recorded you."
    duet2.attention = 0.0
    duet2._muse(5.0)
    assert duet2.mood["mind"] == "i wonder where the warm one went."



def test_thoughts_about_people_it_saw_never_reach_a_poem(tmp_path):
    root = tmp_path / "ij"
    eng, _, duet, audio = duet_engine(mood_file=str(tmp_path / "mood.json"), muse_after_s=0, muse_every_s=1,
                                      poem_every_s=[0, 0])
    from showengine.remember import People, Seen
    duet.people = People({"dir": str(root / "people")})
    duet.seen_store = Seen({"enabled": True}, duet.people)
    duet.seen({"text": "black coat, short bleached hair", "expression": "smiling"})
    assert duet.seen_store.recent(3) == ["black coat, short bleached hair"]
    got = {}
    duet.words.muse = lambda *a, **k: got.update(seen=k.get("seen"))
    duet.rng.random = lambda: 0.1                            # this time it thinks about who it saw
    duet.attention = 0.0
    duet._muse(10.0)
    duet._muse(20.0)
    assert got["seen"] == ["black coat, short bleached hair"]
    duet.words.thought, duet.words.thought_drew_on_seen = "the bleached one stood like a match.", True
    duet._muse(21.0)
    assert duet.mood["mind"] == "the bleached one stood like a match."    # it colours how it talks
    assert duet.thoughts == []                               # but is not kept, and poems only get these
    assert not audio.said


def test_a_poem_line_can_surface_faintly_on_one_screen(tmp_path):
    import os
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    import pygame
    pygame.init()
    eng, _, duet, audio = duet_engine(mood_file=str(tmp_path / "mood.json"), poems_dir=str(tmp_path / "p"))
    assert duet.poem_on_screen == 0.3                        # now and then (Baby, 2026-12-01), not every poem
    duet.poem_on_screen = 0.0
    duet._recite(["the night has a long back", "they were light"], 10.0)
    assert duet._shown_line is None                          # never, when switched off
    duet.poem_on_screen = 1.0
    duet._recite(["a coat still warm", "from no one"], 20.0)
    p = duet._shown_line
    assert p and p["text"] in ("a coat still warm", "from no one") and p["screen"] in ("wall", "tv")
    surf = pygame.Surface((960, 540))
    other = "tv" if p["screen"] == "wall" else "wall"
    duet.attention = 0.0
    duet._draw_poem_line(surf, p["t"] + 6.0, other)
    lit = lambda: int((pygame.surfarray.array3d(surf).sum(axis=2) > 0).sum())
    assert lit() == 0
    duet._draw_poem_line(surf, p["t"] + 6.0, p["screen"])
    assert 0 < lit() < 960 * 540 * 0.05                      # faintly there, one line, not a block
    duet._draw_poem_line(surf, p["t"] + 30.0, p["screen"])
    assert duet._shown_line is None                          # and gone

def test_the_empty_room_says_poems_at_fully_random_times(tmp_path):
    eng, _, duet, audio = duet_engine(mood_file=str(tmp_path / "mood.json"), muse_after_s=120,
                                      poems_dir=str(tmp_path / "poems"))
    duet.used.add("anna lives by the river")             # a visitor's words in what it said: never sent to the poem
    recited = []

    def recite(*a, **k):
        recited.append(k.get("avoid"))
        duet.words.busy = True
    duet.words.recite = recite
    duet.words.muse = lambda *a, **k: None
    duet.attention = 0.0
    duet._muse(0.0)
    duet._next_poem = 5.0
    duet._muse(5.0)
    assert len(recited) == 1 and recited[0] == []         # nothing it said to anyone goes into the poem prompt
    duet._muse(6.0)
    assert len(recited) == 1                               # one at a time: it waits for this one
    duet.words.busy = False
    duet.words.poem = ["the night has a long back", "i carried someone up the stairs", "they were light"]
    duet._muse(7.0)
    assert audio.said[-1] == "the night has a long back. i carried someone up the stairs. they were light."
    assert duet.caption != audio.said[-1]               # spoken, not written over the colours
    assert duet._next_poem >= duet._spoke_until          # the next never starts on top of its voice
    import glob
    kept = open(glob.glob(str(tmp_path / "poems" / "*.txt"))[0]).read()
    assert "i carried someone up the stairs\nthey were light" in kept   # kept, as the poem it was
    for poem, ok in ((["a stair i keep climbing in my sleep"], True),        # one line is a poem too
                     (["the night has a long back", "a new line"], False),   # said before: not again
                     (["the camera saw you", "and kept you"], False)):        # machinery: never
        n = len(audio.said)
        duet._recite(poem, 100.0)
        assert (len(audio.said) == n + 1) == ok
    duet.words.poem = ["for the empty room", "only"]
    duet.attention = 0.9                                # someone came in before it was said
    duet._muse(200.0)
    duet.attention = 0.0
    duet._muse(201.0)
    assert not any("empty room" in x for x in audio.said)
    # fully random: gaps from under a second to hours, and hours that hold none or very many
    rng_gaps = [duet._poem_gap(t * 30.0) for t in range(20000)]
    assert min(rng_gaps) < 1.0 and max(rng_gaps) > 3 * 3600
    t, per_hour, n = 0.0, {}, 0
    while t < 400 * 3600:
        t += duet._poem_gap(t) + 4.0                     # 4 s for the voice
        per_hour[int(t // 3600)] = per_hour.get(int(t // 3600), 0) + 1
    counts = [per_hour.get(h, 0) for h in range(399)]
    assert min(counts) == 0 and max(counts) > 60



def test_what_the_eyes_describe_never_reaches_the_log(caplog):
    import logging
    eng, clock, duet, audio = duet_engine(guest="", talk_start="hello", talk_mode="exchange")
    with caplog.at_level(logging.INFO):
        eng._on_control({"cmd": "seen", "arg": {"text": "a tall woman in a red coat", "expression": "tired"}}, clock.t)
        eng._on_control({"cmd": "recognised", "arg": "anna"}, clock.t)
        eng._on_control({"cmd": "volume", "arg": 0.5}, clock.t)
    out = caplog.text
    assert "red coat" not in out and "tired" not in out and "anna" not in out
    assert "control: seen" in out and "control: volume 0.5" in out


def test_room_layers_overdub_and_wish_tints(tmp_path):
    import numpy as np, pygame
    from showengine import rooms_layer
    eng, clock, duet, audio = duet_engine()
    m = duet.material
    for i in range(5):
        p = str(tmp_path / f"r{i}.png")
        pygame.image.save(pygame.surfarray.make_surface(np.full((64, 36, 3), 40 * i, np.uint8)), p)
        m._show_room(p)
    assert len(m.layers) == m.max_layers == 1 and len(m.leaving) == 4   # one image; the others morph away
    assert all(0 <= a <= 1 for _, a in m.room_layers())
    surf = pygame.Surface((320, 180))
    duet.draw_wall(surf, clock.now() if hasattr(clock, "now") else 0.0)
    w = rooms_layer.Wish(str(tmp_path / "w.json"))
    assert rooms_layer.wish_tint(w) is None
    w.tags["palettes"] = {"rose": 2.0}
    t = rooms_layer.wish_tint(w)
    assert t[0] > t[1]


def test_one_look_is_one_image_slow_and_monochrome():
    import numpy as np
    from showengine import rooms_layer
    eng, clock, duet, audio = duet_engine()
    assert duet.one and duet.glitch.rate == 0.0 and duet.material.max_layers == 1
    a = np.random.default_rng(2).integers(0, 255, (40, 60, 3)).astype(np.uint8)
    m = rooms_layer.duotone(a, (200, 60, 120), 1.0)
    spread = m.astype(int).std(axis=(0, 1))
    assert m.shape == a.shape and (m[..., 0] >= m[..., 1]).mean() > 0.9   # one hue, its light and dark
    assert duet._hue(0.0) and len(duet._hue(0.0)) == 3


def _taking(words="i am anna and i came by train", back="anna. where did the train leave from?"):
    eng, clock, duet, audio = duet_engine(guest="", talk_start="hello", talk_mode="exchange", turn_taking=True)
    duet.words.greetings = lambda avoid=None: None
    asked = []

    def reply(pairs, about="", avoid=None, learn=None, dialogue=None, limit=0):
        asked.append((list(dialogue or []), limit))
        duet.words.said_back = back
        return True
    duet.words.reply = reply
    duet.words.cancel = lambda: asked.append("cancel")
    duet.hearing.available = lambda: True
    duet.hearing.listen = lambda secs, done: done(words) or True
    return eng, clock, duet, audio, asked


def test_turn_taking_it_answers_only_when_they_have_finished():
    eng, clock, duet, audio, asked = _taking()
    run(eng, clock, 30, HERE_DATA)
    eng.control_hooks["hello"]()
    run(eng, clock, 8, HERE_DATA)
    assert audio.said == [] and eng.state["mouth"] == "listen"     # no opener was ready: it turns to them and listens
    run(eng, clock, 3, SPEAKS)
    assert audio.said == []                                        # they are speaking: never over them
    run(eng, clock, 1.0, HERE_DATA)
    assert audio.said == [] and asked                              # a short pause: it thinks, it does not speak yet
    run(eng, clock, 4, HERE_DATA)
    assert audio.said == ["anna. where did the train leave from?"]
    said, limit = asked[0]
    assert said[-1] == ("person", "i am anna and i came by train") and 6 <= limit <= 25
    assert "i am anna" not in repr(eng.state)                      # their words never go out with the state
    run(eng, clock, 60, HERE_DATA)
    assert len(audio.said) <= 2                                    # a long quiet: at most one new question, no remark


def test_turn_taking_when_they_go_on_the_answer_is_made_again_and_nothing_is_said_between():
    eng, clock, duet, audio, asked = _taking()
    run(eng, clock, 30, HERE_DATA)
    eng.control_hooks["hello"]()
    run(eng, clock, 8, HERE_DATA)
    heard = iter(["i am anna", "i am anna and i came by train"])
    duet.hearing.listen = lambda secs, done: done(next(heard, "i am anna and i came by train")) or True
    run(eng, clock, 2, SPEAKS)
    run(eng, clock, 1.0, HERE_DATA)                                # a breath
    run(eng, clock, 2, SPEAKS)                                     # ... and they go on
    assert audio.said == []
    run(eng, clock, 5, HERE_DATA)
    assert audio.said == ["anna. where did the train leave from?"] and len([a for a in asked if a != "cancel"]) >= 2
    assert duet.turns == 1                                         # one turn of theirs, however many breaths
    assert duet.echo == ["i am anna and i came by train"]          # ... and one line of theirs on the screen
    duet._forget()
    assert duet.taker.dialogue == [] and duet.profile == []


def test_a_sound_in_between_does_not_make_the_answer_or_their_line_a_second_time():
    """Baby, 2026-12-01 (first rehearsal): "the answers are way too slow / what is being said is
    written 2-3 times". A cough, a chair or the music after their sentence: the words are the same,
    so the answer already made is the answer, and their line stands once on the screen."""
    eng, clock, duet, audio, asked = _taking()
    run(eng, clock, 30, HERE_DATA)
    eng.control_hooks["hello"]()
    run(eng, clock, 8, HERE_DATA)
    run(eng, clock, 2, SPEAKS)
    run(eng, clock, 1.0, HERE_DATA)                                # the answer is made ...
    run(eng, clock, 0.6, SPEAKS)                                   # ... a sound, no new words
    run(eng, clock, 1.0, HERE_DATA)
    run(eng, clock, 0.6, SPEAKS)                                   # ... and another
    run(eng, clock, 6, HERE_DATA)
    assert audio.said == ["anna. where did the train leave from?"]
    assert len([a for a in asked if a != "cancel"]) == 1           # asked of the model once
    assert duet.echo == ["i am anna and i came by train"] and duet.turns == 1


def test_turn_taking_stays_silent_when_they_are_not_turned_to_it_or_nothing_good_comes():
    eng, clock, duet, audio, asked = _taking(back="")
    run(eng, clock, 30, HERE_DATA)
    eng.control_hooks["hello"]()
    run(eng, clock, 8, HERE_DATA)
    run(eng, clock, 3, SPEAKS)
    run(eng, clock, 20, HERE_DATA)
    assert audio.said == []                                        # the model gave nothing: silence, an open ear
    eng, clock, duet, audio, asked = _taking()
    run(eng, clock, 30, HERE_DATA)
    eng.control_hooks["hello"]()
    eng.control_hooks["seen"]({"text": "two people", "people_count": 2, "facing": 0.1})
    run(eng, clock, 8, HERE_DATA)
    run(eng, clock, 3, SPEAKS)
    run(eng, clock, 10, HERE_DATA)
    assert audio.said == []                                        # they are turned away from it: it does not speak


def test_recognised_says_hi_and_the_name_at_once_even_when_the_model_is_busy_or_a_hello_came_first(tmp_path, monkeypatch):
    guest_dir(tmp_path, monkeypatch)
    eng, clock, duet, audio = duet_engine(guest="", talk_start="hello", talk_mode="exchange")
    duet.words.greetings = lambda avoid=None: None
    duet.words.welcome = lambda name, about="", avoid=None: False          # the model is busy with something else
    run(eng, clock, 20, EMPTY)
    eng.control_hooks["recognised"]("kim")
    run(eng, clock, 3, EMPTY)
    assert audio.said == ["hi, kim."] and duet.fork == "vetted"
    run(eng, clock, 300, EMPTY)                                              # gone; and back another time
    assert duet.tv == "flow"
    eng.control_hooks["hello"]()                                             # this time a hello comes first
    run(eng, clock, 6, HERE_DATA)
    assert duet.tv != "flow" and duet.fork == "stranger"
    eng.control_hooks["recognised"]("kim")                                   # ... and then it sees who it is
    run(eng, clock, 2, HERE_DATA)
    assert audio.said == ["hi, kim.", "hi, kim."] and duet.fork == "vetted"


def test_someone_sitting_still_and_quiet_is_not_dropped():
    eng, clock, duet, audio = duet_engine(guest="", still_grace_s=90)
    run(eng, clock, 30, HERE_DATA)
    assert eng.presence.present
    run(eng, clock, 60, EMPTY)                                               # a minute without moving or speaking
    assert eng.presence.present
    run(eng, clock, 60, EMPTY)
    assert not eng.presence.present                                          # really gone: it lets go


def test_the_local_model_is_asked_over_plain_http_and_an_answer_can_be_cancelled():
    import http.server
    import json as J
    import threading
    import time as T
    from showengine.duet import LiveWords
    got = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = J.loads(self.rfile.read(int(self.headers["Content-Length"])))
            got.append((self.path, body))
            if any("slow" in m["content"] for m in body["messages"]):
                T.sleep(1.0)
            out = J.dumps({"choices": [{"message": {"content": "Anna. Where did you come from?"}}]}).encode()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
            except OSError:
                pass

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        w = LiveWords("http://127.0.0.1:%d/v1/chat/completions" % srv.server_address[1])
        assert w.reply([], dialogue=[("room", "who are you?"), ("person", "i am anna")], limit=8) is True
        t0 = T.time()
        while w.busy and T.time() - t0 < 5:
            T.sleep(0.01)
        assert w.said_back == "anna. where did you come from?"
        path, body = got[0]
        assert path == "/v1/chat/completions" and body["cache_prompt"] is True
        assert [m["role"] for m in body["messages"]] == ["system", "assistant", "user", "system"]
        assert body["messages"][0]["content"] == LiveWords.REPLY and body["stream"] is True   # fixed first: cached
        assert "at most 8 words" in body["messages"][-1]["content"]      # what changes each turn comes last
        w.said_back = None
        assert w.reply([], dialogue=[("person", "slow")]) is True
        T.sleep(0.2)
        w.cancel()                                             # they went on talking
        t0 = T.time()
        while w.busy and T.time() - t0 < 5:
            T.sleep(0.01)
        assert not w.busy and w.said_back is None
    finally:
        srv.shutdown()


def test_turn_taking_comes_on_by_itself_only_when_the_ears_have_their_speech_detector():
    eng, clock, duet, audio = duet_engine(guest="", talk_start="hello", talk_mode="exchange", turn_taking="auto")
    run(eng, clock, 5, EMPTY)
    assert duet.turn_taking is False                           # an ij-room without the detector: the older way
    duet.hearing.room.connected = duet.hearing.room.vad = True
    run(eng, clock, 1, EMPTY)
    assert duet.turn_taking is True and eng.state["mouth"] == "listen"
    eng.control_hooks["hello"]()
    run(eng, clock, 6, HERE_DATA)
    duet.hearing.room.connected = False                        # the ears drop out in the middle of a conversation
    run(eng, clock, 2, HERE_DATA)
    assert duet.turn_taking is True                            # not switched halfway




def test_a_guest_file_feeds_the_questions(tmp_path, monkeypatch):
    """A named guest: the room leans toward their own public words at once, and where it already
    holds the bare answer it asks what is behind it (infinite_jest/personal: Talk.meet)."""
    import json as J
    from showengine import duet as D
    root = tmp_path / "share" / "guests" / "mara"
    root.mkdir(parents=True)
    (root / "guest.json").write_text(J.dumps({
        "name": "Mara Example", "name_spoken": "Mara", "delete_after": "2099-01-01",
        "facts": [{"text": "Mara Example was born in Bergen", "year": 2026, "source": "x"}],
        "quotes": [{"text": "I keep coming back to the cold sea at night", "year": 2026, "source": "y"}]}))
    monkeypatch.setattr(D, "guest_roots", lambda: (str(root.parent),))
    eng, clock, duet, audio = duet_engine(guest="", talk_start="hello", talk_mode="exchange")
    if duet.personal is None or not hasattr(duet.personal, "meet"):
        pytest.skip("the question list of this kit has no meet()")
    run(eng, clock, 20, EMPTY)
    duet.words.welcome = lambda name, about="", avoid=None: None
    eng.control_hooks["recognised"]("mara")
    assert duet.personal.known == {"name": "mara"} and "sea" in duet.motifs
    assert "Bergen" in duet.personal.about["journey_began"]
    assert duet._bend["tone"] < 0                             # cold, night: a little darker before a word is said
    run(eng, clock, 200, EMPTY)                               # they go: nothing of the file stays in the talk
    assert duet.personal.about == {} and duet.motifs == []


def test_ordinary_talk_gets_its_own_wording_for_the_model(monkeypatch):
    """A chat turn from the question list (kind "chat"): the model is not told to ask a question."""
    from showengine import duet as D
    w = D.LiveWords("http://127.0.0.1:9/none")
    got = []
    monkeypatch.setattr(w, "_run", lambda msgs, kind, *a: got.append(msgs[-1]["content"]))   # the note that changes each turn
    w.reply([("who are you?", "i am anna")], learn={"id": "chat_greet_1", "kind": "chat", "learn": "be glad to meet them",
                                                    "seeds": ["nice to meet you, anna."]})
    for _ in range(50):
        if got:
            break
        import time
        time.sleep(0.02)
    assert "not a question round" in got[0] and "With your question" not in got[0]
    assert "be glad to meet them" in got[0] and "never copy them" in got[0]
    w.busy = False
    w.reply([("who are you?", "i am anna")], learn={"id": "name_meaning", "learn": "what their name means", "seeds": ["x"]})
    for _ in range(50):
        if len(got) > 1:
            break
        time.sleep(0.02)
    assert "not a question round" not in got[1] and "With your question, try to learn" in got[1]


def test_a_flag_file_while_it_talks_so_the_others_pause(tmp_path):
    flag = tmp_path / "talking"
    eng, clock, duet, audio = duet_engine(talking_flag=str(flag))
    duet._talking(10.0, True)
    assert flag.exists() and flag.read_text() == ""          # it holds nothing
    duet._talking(11.0, False)
    assert not flag.exists()
    duet._talking(20.0, True)
    duet.stop()
    assert not flag.exists()                                  # never left behind


D_KEYS = ("rooms", "poems", "paintings", "thoughts", "conversations", "friends")


def test_control_page_inner_line_shows_the_latest_poem_or_thought(tmp_path):
    eng, _, duet, audio = duet_engine(mood_file=str(tmp_path / "mood.json"), poems_dir=str(tmp_path / "p"))
    i0 = duet.status()["inner"]
    assert (i0["latest"], i0["kind"]) == ("", "") and all(i0[k] == 0 for k in D_KEYS)
    duet._recite(["a stair i keep climbing in my sleep"], 10.0)
    i = duet.status()["inner"]
    assert i["latest"] == "a stair i keep climbing in my sleep" and i["kind"] == "poem" and i["poems"] == 1
    assert "next_poem_min" not in i


def test_what_it_made_and_met_is_counted_for_good(tmp_path):
    """Baby, 2026-12-01: rooms, poems, paintings, thoughts, conversations, friends, saved and there
    again after every new start. Numbers only."""
    import json as J
    from showengine.duet import Tally
    mood = str(tmp_path / "mood.json")
    eng, clock, duet, audio = duet_engine(mood_file=mood, poems_dir=str(tmp_path / "p"))
    duet._recite(["a door that opens onto the same door"], 10.0)
    duet.tally.add("conversations")
    duet.tally.files("rooms", ["a.png", "b.png"])
    duet.tally.files("rooms", ["b.png", "c.png"])              # a was forgotten by the library: it still counts
    duet.profile = [("q", "k", "t")] * 3
    duet.tv = "face"

    class P:
        depth = 2
    duet.personal = P()
    duet._count(99.0)
    assert duet.tally.n["friends"] == 0                        # layer 2 is not yet a friend
    P.depth = 3
    duet._count(100.0)
    duet._count(101.0)                                         # one friend for one visit
    duet.stop()
    kept = J.load(open(tmp_path / "counts.json"))
    assert (kept["poems"], kept["conversations"], kept["rooms"], kept["friends"]) == (1, 1, 3, 1)
    assert set(kept) == set(Tally.KEYS) | {"seen_rooms", "seen_paintings"}      # nothing else in the file
    eng2, _, duet2, _ = duet_engine(mood_file=mood, poems_dir=str(tmp_path / "p"))    # a new start
    assert duet2.status()["inner"]["poems"] == 1 and duet2.status()["inner"]["friends"] == 1
    duet2.tally.files("rooms", ["c.png"])                      # still there: not counted twice
    (tmp_path / "p" / "2026-11-30.txt").write_text("\u2014 21:00 · dread · 1\na\n\n\u2014 21:05 · dread · 2\nb\n\n\u2014 21:09 · dread · 3\nc\n\n")
    duet2._count(5.0)                                          # the poems kept on the Pi before it began to count
    assert duet2.tally.n["poems"] == 4                         # three older ones and the one of this test
    duet2._recite(["a window that looks at the other window"], 20.0)
    assert duet2.tally.n["poems"] == 5
    assert duet2.tally.n["rooms"] == 3


def test_the_picture_is_as_calm_as_before_unless_more_glitches_is_asked_for():
    eng, clock, duet, audio = duet_engine()
    # Baby after the night test: "a little more glitches, not too much": a dial, a little above none
    assert duet._glitch_k == 0.12 and duet._storm_glitch == 1.5 and duet.storm.calm == (1800.0, 5400.0)   # about once an hour
    eng.control_hooks["dial"]("glitches=calm")
    duet._apply_dials()
    assert duet._glitch_k == 0.08
    eng, clock, duet, audio = duet_engine(more_glitches=True)
    assert duet._glitch_k == 0.3 and duet._storm_glitch == 3.0 and duet.storm.calm == (120.0, 600.0)


def test_with_someone_there_it_thinks_and_writes_poems_silently_between_turns(tmp_path):
    import glob
    eng, _, duet, audio = duet_engine(mood_file=str(tmp_path / "mood.json"), poems_dir=str(tmp_path / "p"),
                                      muse_present_every_s=240)
    calls, cancels = [], []
    # the models take turns (first rehearsal, 2026-12-01): with only the small model there, it
    # belongs to the conversation alone while someone is in the room
    duet.back.muse = lambda *a, **k: calls.append("no")
    duet._muse_present(1000.0)
    assert calls == []
    duet.share_small = True                                        # (a background model of its own, or the switch)
    duet.back.recite = lambda *a, **k: calls.append(("poem", k.get("avoid")))
    duet.back.muse = lambda *a, **k: calls.append(("muse", k.get("seen")))
    duet.back.cancel = lambda: cancels.append(1)
    duet._poem_gap = lambda now=0.0: 30.0
    duet.attention, duet.tv = 0.9, "face"
    duet._spoke_until = 0.0
    duet._muse(100.0)                                       # resting: a thought first (the poem clock just started)
    assert calls == [("muse", calls[0][1])]
    duet._muse(131.0)
    assert calls[-1] == ("poem", [])                         # its own lines only, nothing of the conversation
    duet.back.busy = True
    duet._pending = {"t": 131.5}                             # the person said something: the reply comes first
    duet._muse(132.0)
    assert cancels                                           # the background work is cut off at once
    duet._pending, duet.back.busy = None, False
    duet.back.poem = ["a coat still warm from no one", "the stairs remember"]
    duet._muse(140.0)
    assert not audio.said                                    # never said while someone is there
    kept = open(glob.glob(str(tmp_path / "p" / "*.txt"))[0]).read()
    assert "written while someone was there" in kept and "the stairs remember" in kept
    assert duet.status()["inner"]["poems"] == 1
    duet.back.thought, duet.back.thought_drew_on_seen = "the room is warmer with someone in it.", False
    duet._muse(141.0)
    assert duet.status()["inner"]["thoughts"] == 1 and duet.mood["mind"].startswith("the room is warmer")


def test_every_conversation_request_cancels_the_background_line_first(monkeypatch):
    import json as J
    import threading as T
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import time as tm
    stops = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            n = int(self.headers["Content-Length"])
            body = J.loads(self.rfile.read(n))
            self.send_response(200)
            self.end_headers()
            if body.get("stream"):
                try:
                    for i in range(200):                     # a slow poem, word by word
                        self.wfile.write(b'data: {"choices":[{"delta":{"content":"word "}}]}\n\n')
                        self.wfile.flush()
                        tm.sleep(0.02)
                    self.wfile.write(b"data: [DONE]\n\n")
                except (BrokenPipeError, ConnectionResetError):
                    stops.append(1)                          # the client went away: the model stops
            else:
                self.wfile.write(J.dumps({"choices": [{"message": {"content": "hi."}}]}).encode())

    srv = HTTPServer(("127.0.0.1", 0), H)
    T.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions"
    from showengine.duet import LiveWords
    back, words = LiveWords(url), LiveWords(url)
    back.stream_all, words.before = True, back.cancel
    back.recite({"voice": "x"}, "", 0, [])
    tm.sleep(0.3)
    assert back.busy
    words.ask(None, {"voice": "x"})                          # the conversation needs the model
    t0 = tm.time()
    while (back.busy or not stops) and tm.time() - t0 < 3:
        tm.sleep(0.05)
    assert not back.busy and stops and back.poem is None
    srv.shutdown()


def test_it_says_hello_first_a_moment_after_someone_has_come_in():
    """Baby, 2026-12-01: "the ai starts the conversation with saying hello after someone enters"."""
    eng, clock, duet, audio = duet_engine(guest="", talk_start="hello", talk_mode="exchange", greet_first=True,
                                          greet_after_s=6.0)
    duet.words.openers = ["oh. hello. who are you?", "hello, you. what do they call you?"]
    run(eng, clock, 4, HERE_DATA)
    assert audio.said == []                                   # someone only passing by: nothing yet
    run(eng, clock, 8, HERE_DATA)
    assert len(audio.said) == 1 and audio.said[0] in ("oh. hello. who are you?", "hello, you. what do they call you?")
    assert duet.tv != "flow" and duet.asking is not None      # the conversation has begun, it waits for who they are
    eng.control_hooks["hello"]()                              # they say hello back: it is not greeted twice
    run(eng, clock, 60, HERE_DATA)
    assert len(audio.said) == 1
    run(eng, clock, 200, EMPTY)                               # they go; the next one is greeted with the other line
    run(eng, clock, 14, HERE_DATA)
    assert len(audio.said) == 2 and audio.said[1] != audio.said[0]
    eng2, clock2, duet2, audio2 = duet_engine(guest="", talk_start="hello", talk_mode="exchange", greet_first=True,
                                              greet_after_s=6.0)
    run(eng2, clock2, 14, HERE_DATA)                          # no greeting of its own was ready yet: the bare word
    assert audio2.said == ["hello."]
    eng3, clock3, duet3, audio3 = duet_engine(guest="", talk_start="hello", talk_mode="exchange", greet_first=True)
    duet3.words.openers = ["there you are. who are you?"]
    run(eng3, clock3, 2, HERE_DATA)
    eng3.control_hooks["hello"]()                             # they speak first: its answer is the only greeting
    run(eng3, clock3, 30, HERE_DATA)
    assert audio3.said == ["there you are. who are you?"]


def test_a_room_at_once_and_the_hello_after_half_a_minute_to_a_minute():
    """Baby, 2026-12-01: the hello comes only after they have taken in the room; after the night test:
    "the beginning was a bit long, maybe 20 to 40 sec is enough"."""
    import random
    eng, clock, duet, audio = duet_engine(guest="", talk_start="hello", talk_mode="exchange", greet_first=True)
    offered = []
    duet.material.offer_room = lambda: offered.append(1) or True
    duet.rng = random.Random(3)
    waits = []
    for _ in range(40):
        duet._feel_the_entrance()
        waits.append(duet.greet_after)
    assert len(offered) == 40 and all(20.0 <= a <= 40.0 for a in waits) and max(waits) - min(waits) > 10.0
    duet.words.openers = ["oh. hello. who are you?"]
    run(eng, clock, 2, HERE_DATA)
    assert len(offered) == 41                                  # the room comes up as they come in
    run(eng, clock, 17, HERE_DATA)
    assert audio.said == []                                    # not a word yet
    run(eng, clock, 24, HERE_DATA)
    assert audio.said == ["oh. hello. who are you?"]


def test_weather_glides_and_the_buttons_only_lean_on_it(tmp_path):
    """Storm and melancholy: 0..1, never a jump, a button is a tendency that ends by itself."""
    eng, clock, duet, audio = duet_engine(mood_file=str(tmp_path / "mood.json"), poems_dir=str(tmp_path / "p"),
                                          melancholy=True)
    run(eng, clock, 3, EMPTY)
    st = duet.status()
    assert st["tagesform"] == duet.mood["name"] and st["storm"] == {"on": False, "by": "itself", "level": 0.0}
    eng.control_hooks["melancholy"]("toggle")
    seen = []
    for _ in range(120):
        run(eng, clock, 1, EMPTY)
        seen.append(eng.state["melancholy"])
    assert max(b - a for a, b in zip(seen, seen[1:])) < 0.06 and seen[-1] > 0.45    # it comes slowly
    assert duet.status()["melancholy"]["by"] == "button" and duet.status()["melancholy"]["on"]
    eng.control_hooks["storm"]("on")
    run(eng, clock, 20, EMPTY)
    assert eng.state["storm"] > 0.3 and eng.state["duet"]["melancholy"] < seen[-1]   # the storm pushes it down
    eng.control_hooks["storm"]("off")
    eng.control_hooks["melancholy"]("off")
    run(eng, clock, 200, EMPTY)
    assert eng.state["storm"] < 0.05 and eng.state["melancholy"] < 0.05
    duet.weather_storm.press("on", duet._last_now)
    assert duet.weather_storm.manual[1] - duet._last_now <= 110.0                 # called, it still ends by itself


def test_a_storm_breaks_when_the_talk_reaches_layer_three():
    import random
    from showengine import rooms_layer
    s = rooms_layer.Storm(random.Random(2), calm=(1800, 5400))
    assert s.level(0.0) == 0.0 and s.start >= 1800
    s.bring(10.0, 5.0)
    assert abs(s.start - 15.0) < 1e-6 and max(s.level(15.0 + t) for t in range(1, 25)) > 0.1


def test_engine_page_buttons_mood_poem_restart(tmp_path):
    log = tmp_path / "RESTARTS.log"
    eng, clock, duet, audio = duet_engine(mood_file=str(tmp_path / "mood.json"), poems_dir=str(tmp_path / "p"),
                                          restarts_log=str(log), restart_cmd=["true"])
    run(eng, clock, 2, EMPTY)
    was = duet.status()["tagesform"]
    dark0 = duet.day_mood["dark"]
    eng.control_hooks["mood"]("next")
    assert duet.status()["tagesform"] != was                  # the word at once
    run(eng, clock, 1, EMPTY)
    from showengine import mood as M
    target = M.MOODS[duet.status()["tagesform"]]["dark"]
    assert abs(duet.day_mood["dark"] - dark0) <= abs(target - dark0) * 0.2 + 1e-9      # the body glides, it does not jump
    run(eng, clock, 60, EMPTY)
    assert abs(duet.day_mood["dark"] - target) < 1e-6
    said = []
    duet.bard.recite = lambda *a, **k: setattr(duet.bard, "poem", ["a hallway that forgot which way it faced"])
    eng.control_hooks["poem"]()
    run(eng, clock, 3, HERE_DATA)                              # also with someone there
    assert audio.said and "a hallway that forgot which way it faced" in audio.said[-1]
    eng.control_hooks["restart"]()                             # at once, also while it is talking: Baby's own tool
    assert duet.status()["restart"] == "restarting" and log.read_text().count("show restarted") == 1
    eng.control_hooks["restart"]()                             # a double tap does not start it twice
    assert log.read_text().count("show restarted") == 1


def test_the_mood_drifts_and_someone_coming_in_can_change_it(tmp_path):
    import random
    eng, clock, duet, audio = duet_engine(mood_file=str(tmp_path / "mood.json"), mood_drift_min_s=100, mood_drift_max_s=200)
    duet.rng = random.Random(5)
    first = duet.status()["tagesform"]
    run(eng, clock, 260, EMPTY)
    assert duet.status()["tagesform"] != first                 # by itself, after a while
    eng2, clock2, duet2, audio2 = duet_engine(mood_file=str(tmp_path / "m2.json"), mood_drift_min_s=90000,
                                              mood_drift_max_s=90000, mood_meet_chance=1.0)
    was = duet2.status()["tagesform"]
    run(eng2, clock2, 2, HERE_DATA)
    eng2.handle(P.make(P.CONTROL, {"cmd": "seen", "arg": {"text": "grey coat", "expression": "sad"}}), "control")
    run(eng2, clock2, 60, HERE_DATA)
    now = duet2.status()["tagesform"]
    assert now != was and now in ("grief", "longing", "numbness", "tenderness")


def test_a_question_from_the_person_gets_a_real_answer_first(monkeypatch):
    """Baby, 2026-12-01: "MAKE SURE THE MODEL IS CAPABLE OF ANSWERING QUESTIONS WELL IF ASKED"."""
    from showengine.duet import LiveWords
    for q in ("who are you?", "what is this?", "what do you see?", "why do you ask me that?",
              "what is the capital of france?", "how old is this building", "can you hear me",
              "i am anna. and who are you", "tell me what you are"):
        assert LiveWords.is_question(q), q
    for t in ("i am anna", "a nurse, for twelve years", "it is warm in here.", "what a room.", "yes", ""):
        assert not LiveWords.is_question(t), t
    w = LiveWords("http://127.0.0.1:9/none")
    got = []
    monkeypatch.setattr(w, "_run", lambda msgs, kind, *a: got.append(msgs))
    learn = {"id": "name_meaning", "learn": "what their name means", "seeds": ["x"]}

    def ask(text):
        w.busy = False
        got.clear()
        assert w.reply([], "(what you see of them, a quick impression that may be partly wrong: dark coat)", [],
                       learn=learn, dialogue=[("room", "hello. who are you?"), ("person", text)], limit=8)
        import time
        for _ in range(100):
            if got:
                break
            time.sleep(0.01)
        return got[0]
    m = ask("what do you see?")
    assert m[0]["content"] == LiveWords.REPLY and w.answering     # the fixed text stays (it is read already) ...
    note = m[-1]["content"]                                        # ... and the question changes the note at the end
    assert "Answer their question first" in note and "Do not answer with a question" in note
    assert "you are this room" in note
    assert "try to learn" not in note and "at most 8 words" not in note      # its own question and the short limit wait a turn
    assert "dark coat" in note                                               # what it may say when asked what it sees
    m = ask("i am anna")
    assert m[0]["content"] == LiveWords.REPLY and not w.answering and "try to learn" in m[-1]["content"]
    for bad in ("camera", "microphone"):                                     # an answer never explains the machinery
        assert "no talk of" in LiveWords.ANSWER and bad in LiveWords.ANSWER.split("no talk of")[1]


def test_an_encounter_that_went_deep_ends_with_a_storm_a_poem_and_a_goodbye(tmp_path):
    """Baby, 2026-12-01: storm at layer 3 with pictures from the talk, a poem for them in the melancholy
    after it, then thank you and goodbye. The poem is said and never kept."""
    import glob
    import random
    eng, clock, duet, audio = duet_engine(guest="", talk_start="hello", talk_mode="exchange", melancholy=True,
                                          mood_file=str(tmp_path / "mood.json"), poems_dir=str(tmp_path / "p"))
    duet.rng = random.Random(2)
    duet.words.openers = ["oh. hello. who are you?"]
    offered = []
    duet.material.offer_room = lambda: offered.append(1) or True
    run(eng, clock, 3, HERE_DATA)
    eng.control_hooks["hello"]()
    run(eng, clock, 8, HERE_DATA)
    assert duet.tv != "flow" and duet._arc is None

    class Deep:
        depth = 3
        known = {}
        about = {}

        def __getattr__(self, name):
            return lambda *a, **k: None
    duet.personal = Deep()
    duet.profile = [("q", "long", "my mother's kitchen in bergen"), ("q", "long", "i never said goodbye to her")]
    duet.motifs = ["kitchen", "sea"]
    duet._pace_free = True
    eng.control_hooks["dial"]("level3_stay=20")
    duet.fare.poem_for_them = lambda mood, told, motifs=None, lines=5: (
        setattr(duet.fare, "poem", ["you carried a kitchen across the sea", "nobody thanked you for the weight"]) or True)
    byes = []

    def goodbye(mood, told, avoid=None, words=38):
        byes.append(list(told))
        duet.words.said_back = "thank you. i need to work through this. i felt seen, not alone. that is rare. thank you."
        return True
    duet.words.goodbye = goodbye
    duet.words.reply = lambda *a, **k: False
    run(eng, clock, 20, HERE_DATA)
    assert duet._arc and duet._arc["stage"] == "deep"           # level 3: they talk there for a while first
    assert duet.status()["phase_now"] == "level3"
    for _ in range(80):
        run(eng, clock, 1, HERE_DATA)
        if duet._arc["stage"] == "storm":
            break
    assert duet._arc["stage"] == "storm" and duet.status()["phase_now"] == "storm"
    run(eng, clock, 20, HERE_DATA)
    assert eng.state["storm"] > 0.3
    assert offered                                              # pictures come quickly, leaning on what was said
    n0 = len(audio.said)
    run(eng, clock, 420, HERE_DATA)
    new = audio.said[n0:]
    assert any("you carried a kitchen across the sea" in x for x in new)          # the poem, said to them
    assert new[-1].startswith("thank you. i need to work through this")           # then the goodbye, last
    assert duet.words.closed and duet.status()["ending"] == "done" and byes
    assert duet.mel_level > 0.05 or duet.weather_mel.manual                       # in the melancholy
    kept = "".join(open(f).read() for f in glob.glob(str(tmp_path / "p" / "*")))
    assert "kitchen" not in kept and "kitchen" not in str(duet.status()["inner"])  # for this visit only
    run(eng, clock, 300, EMPTY)                                                    # they go: all of it is gone
    assert duet._arc is None and not duet.words.closed
    assert not any("kitchen" in u for u in duet.used)
