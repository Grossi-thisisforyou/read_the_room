"""Whole simulated visits (Baby, 2026-12-01: "to navigate the full arc of the conversation, we need
to try it a couple of times"). A person talks, pauses, asks questions; the engine runs on a
simulated clock with the real turn taker and the real list of things it would like to learn; only
the language models are stand-ins here (every line they give is new), so this checks the machinery
of an encounter (when, in what order, which model), not how well a model writes.

Run this file directly to see the timelines:  python3 tests/test_arc.py"""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from showengine.dials import Dials, DIALS                       # noqa: E402
from showengine.duet import LiveWords                             # noqa: E402

from test_duet import duet_engine, run, HERE_DATA, SPEAKS, EMPTY   # noqa: E402

OPEN = ["i am anna", "nice to meet you too", "i came by train from hamburg this morning",
        "what are you?",
        "i work as a nurse, on a children's ward, for twelve years now",
        "i love it, but it takes a lot out of me. some nights i cannot sleep",
        "my mother's kitchen in bergen. the smell of cardamom and the radio on",
        "i miss her. she died in march and i never got to say goodbye",
        "why do you ask me all this?",
        "i am afraid that i will forget her voice. i already cannot hear it clearly",
        "i think i became a nurse because of her, to be near people when it matters",
        "do you ever feel alone?",
        "yes. most of the time, to be honest, even with people around me",
        "i have never said that to anyone",
        "we had a small boat. she taught me to row before i could ride a bicycle",
        "the cold water, the grey light at four in the afternoon. i think that is home",
        "i would tell her that i am fine. that i turned out fine",
        "is it strange that i am telling this to a room?",
        "it feels good to say it out loud",
        "i think i am lonelier than i let anyone see",
        "thank you for listening", "what happens to you when i leave?", "i will think about this",
        "will you remember me?", "goodbye then"]
SHY = ["hi", "tom", "fine", "i do not know", "ok", "i would rather not say", "maybe", "yes", "no", "hm", "ok", "sure"]


def visit(lines, big=True, mind=True, minutes=13.0, seed=1, gap=(9.0, 16.0), leave_at=None, dials=(), tmp=None,
          small_s=2.0, large_s=7.0, in_talk=False):
    """One visit. Returns (duet, log): log is a list of (seconds since they came in, what, detail)."""
    import tempfile
    tmp = tmp or tempfile.mkdtemp()
    eng, clock, duet, audio = duet_engine(
        guest="", talk_start="hello", talk_mode="exchange", turn_taking=True, greet_first=True, pace_levels=True,
        melancholy=True, big_in_talk=in_talk, big_model_url="http://127.0.0.1:9/big" if big else "",
        mind_model_url="http://127.0.0.1:9/mind" if mind else "",
        mood_file=os.path.join(tmp, "mood.json"), poems_dir=os.path.join(tmp, "p"),
        dials_file=os.path.join(tmp, "dials.json"), choices_file=os.path.join(tmp, "choices.json"))
    for d in dials:
        eng.control_hooks["dial"](d)
    rng = random.Random(seed)
    duet.rng = random.Random(seed)
    log, n = [], [0]
    t0 = [None]

    def at():
        return round(clock.t - t0[0], 1) if t0[0] is not None else 0.0

    def fresh(kind):
        n[0] += 1
        return "%s line number %d of this visit." % (kind, n[0])

    duet.words.greetings = lambda avoid=None: None
    duet.words.openers = ["oh. hello. who are you?"]
    duet.words.warm = lambda systems=None: log.append((at(), "warm", "small")) or True
    duet.deep.warm = lambda systems=None: log.append((at(), "warm", "big")) or True
    duet.hearing.available = lambda: True
    now_says = [""]
    duet.hearing.listen = lambda secs, done: done(now_says[0]) or True

    due = []                                                    # (when, function): the stand-ins take their time

    def later(secs, w, **result):
        w.busy = True

        def done():
            for k, v in result.items():
                setattr(w, k, v)
            w.busy = False
        due.append([clock.t + secs, done, w])

    def cancel_of(w):
        def cancel():
            for d in list(due):
                if d[2] is w:
                    due.remove(d)
            w.busy = False
        return cancel
    for w in (duet.words, duet.deep):
        w.cancel = cancel_of(w)

    def reply(pairs, about="", avoid=None, learn=None, dialogue=None, limit=0):
        theirs = dialogue[-1][1] if dialogue else ""
        q = LiveWords.is_question(theirs)
        log.append((at(), "small answers" + (" a question" if q else ""), (learn or {}).get("id", "")))
        if getattr(duet.words, "hint", ""):
            log.append((at(), "small was told", duet.words.hint))
        later(small_s, duet.words, said_back=fresh("an answer." if q else "small"))
        return True
    duet.words.reply = reply

    def underneath(history):
        assert history[0]["content"] == LiveWords.UNDER and history[-1]["role"] == "user"
        log.append((at(), "larger mind thinks along", "%d lines, on %s" % (len(history), duet.deep.url.rsplit("/", 1)[-1])))
        later(large_s + 4.0, duet.deep, raw="she still carries her mother's kitchen | what did the kitchen sound like in the morning?")
        return True
    duet.deep.underneath = underneath

    def react(dialogue):
        later(0.8, duet.words, said_back=fresh("oh"))
        return True
    duet.words.react = react

    def deep(pairs, about="", avoid=None, learn=None, dialogue=None, limit=0, after_reaction=False):
        theirs = dialogue[-1][1] if dialogue else ""
        log.append((at(), "LARGE answers" + (" a question" if LiveWords.is_question(theirs) else ""),
                    (learn or {}).get("id", "")))
        later(large_s, duet.deep, said_back=fresh("large"))
        return True
    duet.deep.reply = deep
    duet.words.another = lambda dialogue, about="", avoid=None, learn=None, limit=10: (
        setattr(duet.words, "said_back", fresh("another question?")) or True)

    def gather(told, mood=None):
        log.append((at(), "mind gathers", "%d answers, on %s" % (len(told), duet.gatherer.url.rsplit("/", 1)[-1])))
        duet.gatherer.images = ["a kitchen with no door", "cardamom light", "a ward at night", "the radio in the sea"]
        return True
    duet.gatherer.gather = gather

    def poem(mood, told, motifs=None, lines=5):
        log.append((at(), "poem being written", "on %s, %d lines" % (duet.fare.url.rsplit("/", 1)[-1], lines)))
        duet.fare.poem = ["you carried a kitchen across the sea", "nobody thanked you for the weight"][:lines]
        return True
    duet.fare.poem_for_them = poem

    def goodbye(mood, told, avoid=None, words=38):
        duet.words.said_back = "thank you. i have to go through this by myself now. i was seen. thank you."
        return True
    duet.words.goodbye = goodbye

    def late_goodbye(mood, told, avoid=None, words=38):
        log.append((at(), "goodbye being written", "on %s" % duet.fare.url.rsplit("/", 1)[-1]))
        duet.fare.busy = True
        later(20.0, duet.fare, said_back="thank you. i have to go through this by myself now. i was seen. thank you.")
        return True
    duet.fare.goodbye = late_goodbye
    flashes = []
    duet.material.flash = lambda img, hold=6.0: flashes.append(at())
    duet._compose = lambda: "picture"
    duet.material.offer_room = lambda: True
    duet._cook_tick = lambda now: (duet._cellar.append("picture") if len(duet._cellar) < 16 and duet.tv != "flow"
                                   and int(now) % 15 == 0 and (not duet._cellar or now - duet._cook_t > 14)
                                   and not setattr(duet, "_cook_t", now) else None)
    said_n, last = [0], {"phase": None, "level": None}

    def step(secs, data):
        for _ in range(int(secs * 2)):
            run(eng, clock, 0.5, data)
            for d in list(due):
                if clock.t >= d[0]:
                    due.remove(d)
                    d[1]()
            if len(audio.said) > said_n[0]:
                for x in audio.said[said_n[0]:]:
                    log.append((at(), "says", x))
                said_n[0] = len(audio.said)
            st = duet.status()
            if st["phase_now"] != last["phase"]:
                last["phase"] = st["phase_now"]
                log.append((at(), "PHASE", st["phase_now"]))
            if st["level"] != last["level"]:
                last["level"] = st["level"]
                log.append((at(), "level", st["level"]))

    run(eng, clock, 5, EMPTY)
    t0[0] = clock.t
    step(2, HERE_DATA)
    todo = list(lines)
    while at() < minutes * 60.0:
        if leave_at is not None and at() >= leave_at:
            log.append((at(), "they leave", ""))
            step(120, EMPTY)
            break
        phase = duet.status()["phase_now"]
        waiting = duet.taker.state == "listen" and clock.t >= duet._spoke_until and audio.said
        if todo and waiting and phase not in ("hello",) and duet._think is None and duet._deep_job is None:
            step(rng.uniform(1.5, 4.0), HERE_DATA)              # they think for a moment
            now_says[0] = todo.pop(0)
            log.append((at(), "THEY", now_says[0]))
            step(max(1.5, 0.35 * len(now_says[0].split())), SPEAKS)
            step(rng.uniform(*gap), HERE_DATA)
        else:
            step(2.0, HERE_DATA)
    duet._flashes = flashes
    duet._audio = audio
    return duet, log


def when(log, what, detail=None):
    return [t for t, w, d in log if w == what and (detail is None or d == detail)]


def test_an_open_person_gets_the_whole_arc_in_about_ten_minutes():
    duet, log = visit(OPEN)
    hello = when(log, "says")[0]
    assert 20.0 <= hello <= 41.0                                     # the room first, then the hello
    assert when(log, "warm", "small") and when(log, "warm", "small")[0] < hello      # the models read ahead
    l3 = when(log, "level", 3)[0] - hello
    assert 0.6 * 360 * 0.85 <= l3 <= 8.5 * 60                        # level 3 after about five to seven minutes
    storm = when(log, "PHASE", "storm")[0]
    assert storm - when(log, "level", 3)[0] >= 60.0                  # they talk at level 3 for a while first
    poem_phase = when(log, "PHASE", "poem")[0]
    assert 35.0 <= poem_phase - storm <= 100.0                       # the storm: about a minute
    in_storm = [t for t in when(log, "says") if storm + 1.0 < t < poem_phase]
    assert in_storm == []                                            # no input, only output: it says nothing
    assert len([t for t in duet._flashes if storm <= t <= poem_phase]) >= 6          # pictures, quickly
    said = [(t, d) for t, w, d in log if w == "says"]
    poem = [t for t, d in said if "you carried a kitchen across the sea" in d]
    bye = [t for t, d in said if d.startswith("thank you. i have to go through this")]
    assert poem and bye and poem[0] > poem_phase and bye[0] > poem[0]
    assert bye[0] - hello <= 12.5 * 60                               # the thank you at about ten minutes
    assert when(log, "PHASE", "after")                               # and then no cut: the visit goes on
    assert when(log, "mind gathers") and when(log, "mind gathers")[0] < when(log, "level", 3)[0]
    assert when(log, "poem being written")[0] < storm + 5.0          # the poem is on its way before the storm ends
    # quick and organic first (measured on the Pi: the larger voice needs 25 to 55 s to its first word):
    # the small voice talks alone, the larger models write the poem and the goodbye, where a pause is fine
    assert any(d.startswith("on big") for t, w, d in log if w in ("poem being written",))
    assert any(d == "on big" for t, w, d in log if w == "goodbye being written")
    assert not when(log, "LARGE answers") and not when(log, "LARGE answers a question")
    assert when(log, "small answers") and when(log, "small answers a question")
    # both together (Baby: "both working together to make it smoother and more intelligent"): the larger
    # one thinks along beside the talk, never while the small one is answering, and the small one is told
    think = when(log, "larger mind thinks along")
    assert len(think) >= 5 and all(d.endswith("on big") for t, w, d in log if w == "larger mind thinks along")
    answers = when(log, "small answers") + when(log, "small answers a question")
    assert not [t for t in think if any(0 <= t - a < 1.9 for a in answers)]
    told_ = [d for t, w, d in log if w == "small was told"]
    assert any("understood about them: she still carries" in d for d in told_)
    assert sum("been wanting to ask" in d for d in told_) >= 1
    assert duet._under_hist[0]["content"] == LiveWords.UNDER or duet._under_hist == []
    duet2, log2 = visit(OPEN, in_talk=True)                          # [duet] big_in_talk = true: as before
    assert when(log2, "LARGE answers a question") and when(log2, "small answers")
    assert any(d.startswith("on mind") for t, w, d in log2 if w in ("poem being written",))


def test_a_shy_person_is_never_pushed_to_level_3_and_gets_no_storm():
    duet, log = visit(SHY, minutes=9.0)
    levels = [d for t, w, d in log if w == "level"]
    assert max(levels) <= 2                                          # short answers: it stays with the light things
    assert not when(log, "PHASE", "storm") and not when(log, "PHASE", "thanks")


def test_someone_who_leaves_in_the_storm_gets_nothing_forced_and_is_forgotten():
    duet, log = visit(OPEN, leave_at=None, minutes=30.0, dials=("level3_at=120", "level2_at=60", "level3_stay=20"))
    storm = when(log, "PHASE", "storm")
    assert storm and storm[0] < 6 * 60                               # the dials really move the arc
    duet2, log2 = visit(OPEN, dials=("level3_at=120", "level2_at=60", "level3_stay=20"), leave_at=storm[0] + 10.0)
    assert not [d for t, w, d in log2 if w == "says" and "kitchen" in d]
    assert duet2._arc is None and duet2._gathered == [] and duet2._cellar == [] and duet2.profile == []
    assert when(log2, "PHASE", "empty")


def test_without_the_larger_models_the_small_one_does_everything():
    duet, log = visit(OPEN, big=False, mind=False)
    assert not when(log, "LARGE answers") and not when(log, "LARGE answers a question")
    assert when(log, "small answers a question")
    assert when(log, "PHASE", "storm") and when(log, "PHASE", "after")
    assert all(d.startswith("on completions") or "completions" in d for t, w, d in log if w == "poem being written")


def test_dials_have_two_named_ends_clamp_and_are_remembered(tmp_path):
    p = str(tmp_path / "dials.json")
    d = Dials(p)
    assert all(len(x["ends"]) == 2 and x["min"] <= x["default"] <= x["max"] for x in d.listing())
    assert {x["phase"] for x in d.listing()} == {"hello", "level1", "level2", "level3", "storm", "poem", "thanks", "any"}
    assert d.set("storm_len=longer") and d["storm_len"] == 70.0
    assert d.set("storm_force=violent") and d.set("storm_len=100000") and d["storm_len"] == 180.0
    assert not d.set("storm_len=;rm") and not d.set("nothing=3") and not d.set("")
    assert Dials(p)["storm_len"] == 180.0 and Dials(p)["storm_force"] == 1.1          # kept across a restart
    assert d.set("reset") and Dials(p)["storm_len"] == 60.0
    assert "who" not in open(p).read() and len(DIALS) == len(d.listing())


def test_the_page_gets_people_models_phase_and_the_dials():
    eng, clock, duet, audio = duet_engine(big_model_url="http://127.0.0.1:9/x")
    run(eng, clock, 2, EMPTY)
    st = duet.status()
    assert st["people"] == 0 and st["phase_now"] == "empty" and st["visit_s"] is None
    assert st["models"] == {"small": True, "big": True, "mind": False}
    run(eng, clock, 3, HERE_DATA)
    eng.control_hooks["seen"]({"text": "two people", "people_count": 2})
    assert duet.status()["people"] == 2 and duet.status()["phase_now"] == "hello"
    eng.control_hooks["dial"]("hello_size=bigger")
    run(eng, clock, 1, HERE_DATA)
    assert duet.hello_font == 0.06 and [x for x in duet.status()["dials"] if x["key"] == "hello_size"][0]["value"] == 6.0
    eng.control_hooks["page"]("b")
    assert eng.page_choice == "b" and duet.status()["page"] == "b"
    eng.control_hooks["page"]("../../etc")
    assert eng.page_choice == "b"


def test_rehearsal_can_jump_to_a_phase():
    eng, clock, duet, audio = duet_engine(guest="", talk_start="hello", talk_mode="exchange", melancholy=True)
    duet.words.openers = ["oh. hello. who are you?"]
    duet.material.offer_room = lambda: True
    duet._compose = lambda: None
    run(eng, clock, 3, HERE_DATA)
    eng.control_hooks["phase"]("storm")
    run(eng, clock, 6, HERE_DATA)
    assert duet.status()["phase_now"] == "storm" and eng.state["storm"] > 0.3
    eng.control_hooks["phase"]("level2")
    run(eng, clock, 1, HERE_DATA)
    assert duet.status()["phase_now"] == "level2" and duet._arc is None


def test_the_mood_reaches_colour_and_sound_and_the_dial_widens_it():
    eng, clock, duet, audio = duet_engine()
    run(eng, clock, 2, EMPTY)
    eng.control_hooks["mood"]("dread")
    run(eng, clock, 60, EMPTY)
    a = eng.state["mood"]["dark"]
    hue_a = duet._hue(clock.t)
    eng.control_hooks["dial"]("mood_force=2")
    run(eng, clock, 6, EMPTY)
    assert eng.state["mood"]["dark"] >= a and eng.state["mood"]["dark"] > 0.9
    eng.control_hooks["mood"]("tenderness")
    run(eng, clock, 60, EMPTY)
    assert eng.state["mood"]["warm"] > 0.8 and eng.state["mood"]["dark"] < a       # the music gets another body
    assert duet.status()["tagesform"] == "tenderness" and hue_a


def test_the_models_get_a_stable_start_of_the_talk_and_short_notes():
    d = [("room" if i % 2 == 0 else "person", "line %d" % i) for i in range(40)]
    starts = [LiveWords._window(d[:n])[0] for n in range(13, 40)]
    assert len(set(starts)) <= 6                                     # the start moves only every third exchange
    assert all(8 <= len(LiveWords._window(d[:n])) <= 14 for n in range(13, 40))
    assert LiveWords._window(d[:9]) == d[:9]
    note = LiveWords._avoid(["one two three four five six seven eight nine ten eleven twelve"] * 9)
    assert note.count("/") == 2 and "nine" not in note


if __name__ == "__main__":
    for name, kw in (("an open person, all three models", dict(lines=OPEN)),
                     ("an open person, only the small model", dict(lines=OPEN, big=False, mind=False)),
                     ("a shy person", dict(lines=SHY, minutes=9.0)),
                     ("level 3 at 2 minutes on the dial", dict(lines=OPEN, dials=("level3_at=120", "level2_at=60", "level3_stay=40")))):
        duet, log = visit(**kw)
        print("\n==== %s ====" % name)
        for t, w, d in log:
            if w in ("warm",):
                continue
            print("%5.0f s  %-26s %s" % (t, w, d))


def test_from_answer_to_answer_the_model_has_read_everything_but_the_last_lines(monkeypatch):
    """First rehearsal, 2026-12-01: "the answers are way too slow". What the model is sent for one
    answer begins exactly like what it was sent for the answer before (the fixed text and the talk so
    far), also right after a question of theirs, so only the new lines are read."""
    w = LiveWords("http://127.0.0.1:9/none")
    got = []
    monkeypatch.setattr(w, "_run", lambda msgs, kind, *a: got.append(msgs))
    talk_ = [("room", "hello. who are you?")]
    says = ["i am anna", "what are you?", "a nurse, for twelve years", "why do you ask?", "i like it here",
            "my mother's kitchen", "who made you?", "yes", "by train", "it rained"]
    sent = []
    for i, s in enumerate(says):
        talk_.append(("person", s))
        w.busy = False
        got.clear()
        assert w.reply([], "", ["an old line"], learn={"learn": "x", "seeds": ["a", "b", "c"]}, dialogue=list(talk_), limit=12)
        import time
        for _ in range(100):
            if got:
                break
            time.sleep(0.01)
        sent.append(got[0])
        talk_.append(("room", "room line %d?" % i))
    moved = 0
    for a, b in zip(sent, sent[1:]):
        assert a[0] == b[0] == {"role": "system", "content": LiveWords.REPLY}
        if b[:len(a) - 1] == a[:-1]:                       # all but the note at the end was read already
            continue
        moved += 1                                         # (the start of the talk moved on: every third exchange)
    assert moved <= 2
    assert "c" not in sent[0][-1]["content"].split("of that kind")[-1].split("|")[-1].strip(". ")   # two examples, not three


def test_it_stays_with_what_they_said_and_the_three_stages_are_in_voice_picture_and_sound():
    """Baby, 2026-12-01: "have the model pursue a bit more and also clearly have the 3 stages"."""
    from test_duet import duet_engine
    eng, clock, duet, audio = duet_engine(guest="", dials={"mood_chaos": 0, "stay": 2, "stages": 1})
    duet.rng.random = lambda: 0.0
    was = {"id": "hello", "depth": 0, "feeds": ["words", "mood"]}
    first = duet._learn_next({"intent": was}, "i came by train from hamburg this morning")
    assert first["kind"] == "stay" and duet._stay_hold is not None        # it stays; the next thing waits
    held = duet._stay_hold
    second = duet._learn_next({"intent": first}, "yes")                    # then the thing that waited
    assert second is held and duet._stay_hold is None
    got = []
    w = LiveWords("http://127.0.0.1:9/none")
    w._run = lambda msgs, kind, *a: got.append((msgs[-1]["content"], a))
    w.stage = duet.STAGE_VOICE[3]
    assert w.reply([], "", [], learn=first, dialogue=[("room", "hello"), ("person", "i came by train")], limit=10)
    import time
    for _ in range(100):
        if got:
            break
        time.sleep(0.01)
    note, a = got[0]
    assert "Stay with what they just said" in note and "slowly and quietly" in note and a == (29,)
    # the stages: the same four numbers the mood moves, so picture and sound follow; a dim breath between
    duet._was_in, duet._talk_t0 = True, 0.0
    base = duet._body("dark")
    for lv in (1, 2, 3):
        duet.personal.depth = lv
        for i in range(600):
            duet._stage_tick(1000.0 * lv + i * 0.1)
        if lv == 1:
            light = duet._body("dark")
    assert light < base < duet._body("dark") and duet._stage_words() > 1.0 and duet._stage_pace() > 1.0
    duet.personal.depth = 2
    duet._stage_tick(5000.0); duet._stage_tick(5000.5)
    duet.personal.depth = 3
    duet._stage_tick(5001.0)
    duet._stage_tick(5004.0)
    assert duet._stage_dip > 0.15                                           # the room dims between two stages
    duet._stage_tick(5012.0)
    assert duet._stage_dip == 0.0


def test_what_it_says_can_be_read_in_the_projection():
    """Baby, 2026-12-01: "i'd love to read also what the pi is saying ... in the projection"."""
    import pygame
    from test_duet import duet_engine
    eng, clock, duet, audio = duet_engine(guest="")
    pygame.font.init()
    duet.caption, duet.caption_t, duet._spoke_until = "oh, by train. where did it leave from?", 100.0, 104.0
    a = pygame.Surface((960, 540)); a.fill((0, 0, 0))
    duet._draw_said(a, 103.0)
    low = pygame.surfarray.array3d(a)[:, int(540 * 0.86):, :]
    assert low.max() > 60 and pygame.surfarray.array3d(a)[:, :int(540 * 0.8), :].max() == 0   # small, low on the wall
    b = pygame.Surface((960, 540)); b.fill((0, 0, 0))
    duet._draw_said(b, 125.0)
    assert pygame.surfarray.array3d(b).max() == 0                             # and gone again after it has spoken
    duet.wall_words = False
    duet._draw_said(b, 103.0)
    assert pygame.surfarray.array3d(b).max() == 0


def test_the_small_voice_is_the_room_and_never_an_assistant():
    """Measured on the Pi, 2026-12-01: asked "who are you?" the small model said "an assistant here to
    help answer questions". Who it is stands in the text it always has; and such a line is never said."""
    from showengine import talk
    assert "not an assistant" in LiveWords.REPLY and "the room itself" in LiveWords.REPLY
    assert "never an assistant" in LiveWords.ASKED
    for bad in ("i am an assistant here to help answer questions", "my name is john. what do you want to know?",
                "i am an ai designed to help and learn from conversations like this"):
        assert talk.technical(bad), bad
    assert not talk.technical("i am this room. i dream and i listen. what brought you in?")
    w = LiveWords("http://127.0.0.1:9/none")
    got = []
    w._run = lambda msgs, kind, *a: got.append(msgs)
    w.note_style = "user"                                   # ([duet] note_style: the note inside their turn)
    assert w.reply([], "", [], dialogue=[("room", "hello"), ("person", "who are you?")], limit=10)
    import time
    for _ in range(100):
        if got:
            break
        time.sleep(0.01)
    assert got[0][-1]["role"] == "user" and "who are you?" in got[0][-1]["content"] and "still the room" in got[0][-1]["content"]


def test_a_projector_that_comes_back_is_opened_again_without_a_restart(tmp_path):
    """Pecan, on the Pi, 2026-12-01: after a replug the second port was "connected" with no modes and
    the show, started with one screen, never looked again."""
    from showengine.app import Runner as App
    con = tmp_path / "card1-HDMI-A-2"
    con.mkdir()
    (con / "status").write_text("connected\n")
    (con / "modes").write_text("")
    app = App.__new__(App)
    app.cfg = {"display": {"second_connector": str(tmp_path / "card*-HDMI-A-2"), "second_screen_detect": False}}
    app._s2_next, app._s2_detect, app._s2_reopen, app._s2_tries = 0.0, -1e9, -1e9, 0

    class S2:
        failed = True
    app.screen2, app.duet = S2(), None
    assert not app._second_screen_back(100.0)                  # connected, but no picture modes yet
    (con / "modes").write_text("1920x1080\n")
    assert not app._second_screen_back(101.0)                  # (it looks every five seconds)
    assert app._second_screen_back(106.0)                      # modes are there: the display is opened anew
    assert not app._second_screen_back(120.0)                  # not again within a minute
    app.screen2.failed = False
    assert not app._second_screen_back(400.0)                  # it is open: nothing to do
