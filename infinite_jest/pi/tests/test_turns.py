"""Run: python3 test_turns.py  (no pytest needed; also works under pytest)."""
from showengine.turns import TurnTaker


class Sim:
    """Drives a TurnTaker at 20 Hz and plays the show's part: transcripts and model replies."""

    def __init__(self, words=None, reply="that sounds warm. who made it?", reply_after=3.0, attention=0.9):
        self.t = TurnTaker()
        self.t.set_orientation(attention=attention, people=1)
        self.now, self.log = 0.0, []
        self.words = list(words or [])
        self.reply, self.reply_after = reply, reply_after
        self.jobs = []                     # (due, fn)

    def run(self, seconds, voice=False, level=0.05):
        for _ in range(int(seconds * 20)):
            self.now += 0.05
            self.t.on_voice(voice, self.now, level)
            for due, fn in [j for j in self.jobs if j[0] <= self.now]:
                self.jobs.remove((due, fn))
                fn()
            for a in self.t.tick(self.now):
                self.log.append((round(self.now, 2), a))
                if a[0] == "transcribe":
                    w = self.words.pop(0) if self.words else ""
                    self.jobs.append((self.now + 1.0, lambda w=w, i=a[3]: self.t.on_transcript(w, self.now, i)))
                elif a[0] == "think":
                    tid = a[1]
                    self.jobs.append((self.now + self.reply_after, lambda tid=tid: self.t.reply(tid, self.reply)))
                elif a[0] == "speak":
                    self.t.spoke(a[1], self.now, 0.08 * len(a[1]))
        return self

    def kinds(self):
        return [a[0] for _, a in self.log]

    def said(self):
        return [a[1] for _, a in self.log if a[0] == "speak"]


def test_it_listens_by_default_and_never_speaks_into_silence():
    s = Sim().run(120)
    assert s.log == []


def test_it_answers_once_they_have_finished():
    s = Sim(["my grandmother cooked soup."]).run(1).run(3, voice=True).run(8)
    assert s.kinds() == ["transcribe", "think", "speak"]
    t_speak = s.log[-1][0]
    assert t_speak - 4.0 >= 2.0                        # not before their pause was long enough


def test_a_trailing_and_makes_it_wait_longer():
    a = Sim(["we went to the sea."], reply_after=0.05).run(1).run(3, voice=True).run(8)
    b = Sim(["we went to the sea and"], reply_after=0.05).run(1).run(3, voice=True).run(8)
    assert b.log[-1][0] - a.log[-1][0] >= 0.5


def test_they_go_on_talking_and_the_reply_is_dropped():
    s = Sim(["i grew up", "i grew up by the sea, in a small house."], reply_after=4.0)
    s.run(1).run(2, voice=True).run(2.2).run(3, voice=True).run(10)
    k = s.kinds()
    assert "cancel" in k and k[-1] == "speak" and k.count("speak") == 1
    think = [a for _, a in s.log if a[0] == "think"][-1]
    assert "small house" in think[2][-1][1]


def test_it_stops_when_they_talk_over_it():
    s = Sim(["tell me"], reply="that is a long answer that goes on and on for quite some time indeed.", reply_after=0.5)
    s.run(1).run(2, voice=True).run(5)
    assert s.kinds()[-1] == "speak"
    s.run(1, voice=True, level=0.04)                   # its own voice in the mic
    assert "stop_voice" not in s.kinds()
    s.run(0.5, voice=True, level=0.2)                  # someone louder than its echo
    assert s.kinds()[-1] == "stop_voice" and s.t.state == "listen"


def test_no_reply_or_a_late_one_means_silence():
    s = Sim(["something"], reply="").run(1).run(2, voice=True).run(10)
    assert "speak" not in s.kinds()
    s = Sim(["something"], reply_after=30).run(1).run(2, voice=True).run(20)
    assert "speak" not in s.kinds() and "cancel" in s.kinds()


def test_not_turned_to_it_or_people_talking_to_each_other_it_keeps_quiet():
    s = Sim(["hello there"], attention=0.1).run(1).run(2, voice=True).run(10)
    assert "speak" not in s.kinds()
    s = Sim(["did you see that"])
    s.t.set_orientation(attention=0.9, people=2, crosstalk=True)
    s.run(1).run(2, voice=True).run(10)
    assert "speak" not in s.kinds()


def test_a_long_quiet_gets_one_fresh_question_then_patience():
    s = Sim(["i am anna."], reply_after=0.5).run(1).run(2, voice=True).run(8)
    assert s.kinds()[-1] == "speak"
    s.run(120)
    assert s.kinds().count("ask_fresh") == 1
    s.run(1, voice=True).run(80)                      # only their voice resets it
    assert s.kinds().count("ask_fresh") >= 1


def test_short_turns_get_short_replies_and_slow_talk_a_slower_voice():
    s = Sim(["yes."]).run(1).run(1, voice=True).run(8)
    think = [a for _, a in s.log if a[0] == "think"][0]
    assert think[3] == 6
    s2 = Sim(["well i think that the house was " + "very " * 45 + "old."]).run(1).run(6, voice=True).run(8)
    assert [a for _, a in s2.log if a[0] == "think"][0][3] == 25
    slow = Sim(["we lived there."]).run(1).run(5, voice=True).run(8)
    assert [a for _, a in slow.log if a[0] == "speak"][0][2] > 1.05


def test_a_sound_without_words_is_not_answered():
    s = Sim([""]).run(1).run(0.5, voice=True).run(15)
    assert "think" not in s.kinds() and s.t.turn is None


def test_forget_clears_everything_they_said():
    s = Sim(["my name is anna."], reply_after=0.5).run(1).run(2, voice=True).run(8)
    assert s.t.dialogue
    s.t.forget()
    assert s.t.dialogue == [] and s.t.turn is None and s.t.pauses == []


if __name__ == "__main__":
    fails = 0
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            try:
                f()
                print("ok  ", n)
            except AssertionError as e:
                fails += 1
                import traceback
                print("FAIL", n)
                traceback.print_exc()
    raise SystemExit(1 if fails else 0)
