import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))

from showengine.remember import People


def at(y, m, d):
    t = datetime.datetime(y, m, d, 12).timestamp()
    return lambda: t


class FakeTalk:
    def __init__(self):
        self.depth, self.open, self.used, self.closed = 2, 3, {"name_meaning", "journey"}, {3}
        self.heard = [{"intent": "journey", "text": "it began in a small town by the sea"}]
        self.known = {}


def test_off_by_default_writes_nothing(tmp_path):
    p = People({"dir": str(tmp_path / "people")}, now=at(2026, 12, 2))
    assert p.agree("Mara") is None
    assert not os.path.exists(tmp_path / "people")


def test_remembers_someone_who_agreed_and_picks_up_where_they_left(tmp_path):
    p = People({"enabled": True, "dir": str(tmp_path / "people")}, now=at(2026, 12, 2))
    pid = p.agree("Mara Something")
    assert pid.startswith("mara-")
    p.keep(pid, FakeTalk(), motifs=["sea", "lamp"], left_body={"warm": 0.2, "secret": 9})
    rec = p.recall(pid)
    assert rec["name"] == "Mara" and rec["visits"] == 1 and rec["depth"] == 2
    assert rec["notes"] == ["it began in a small town by the sea"] and rec["left_body"] == {"warm": 0.2}
    t = FakeTalk()
    t.used, t.depth, t.closed, t.heard = set(), 0, set(), []
    People.restore(t, rec)
    assert t.used == {"name_meaning", "journey"} and t.depth == 2 and t.closed == {3}
    assert t.known["name"] == "Mara" and t.heard
    assert "met Mara before" in People.for_model(rec)
    open(os.path.join(tmp_path, "people", pid, "face.npy"), "w").close()     # Eyes' face match
    p.forget(pid)
    assert not os.path.exists(tmp_path / "people" / pid)                      # name and face go together


def test_everything_goes_on_dec_23_even_with_a_slow_clock(tmp_path):
    d = str(tmp_path / "people")
    pid = People({"enabled": True, "dir": d}, now=at(2026, 12, 10)).agree("Ana")
    assert pid
    # Pi clock a week behind: it says Dec 16 when it is really Dec 23
    People({"enabled": True, "dir": d}, now=at(2026, 12, 16))
    assert not os.path.exists(d)
    # and once it is past, nobody new can be remembered
    assert People({"enabled": True, "dir": d}, now=at(2026, 12, 16)).agree("Bo") is None


def test_real_time_from_the_control_page_makes_it_forget_sooner(tmp_path):
    d = str(tmp_path / "people")
    p = People({"enabled": True, "dir": d, "clock_ahead_days": 0}, now=at(2026, 12, 5))
    assert p.agree("Ana")
    p.saw_real_time(datetime.datetime(2026, 12, 23, 9).timestamp())
    assert not os.path.exists(d)


def test_old_or_unagreed_records_are_purged(tmp_path):
    d = tmp_path / "people"
    p = People({"enabled": True, "dir": str(d), "forget_on": "2027-06-01"}, now=at(2026, 12, 1))
    pid = p.agree("Ana")
    (d / "zed-0000").mkdir()
    (d / "zed-0000" / "record.json").write_text('{"name": "Zed"}')      # no yes: must not exist
    later = People({"enabled": True, "dir": str(d), "forget_on": "2027-06-01"}, now=at(2026, 12, 3))
    assert later.ids() == [pid]
    much_later = People({"enabled": True, "dir": str(d), "forget_on": "2027-06-01"}, now=at(2026, 12, 30))
    assert much_later.ids() == []


def test_bad_ids_never_touch_other_folders(tmp_path):
    p = People({"enabled": True, "dir": str(tmp_path / "people")}, now=at(2026, 12, 2))
    p.forget("../../etc")
    assert p.recall("../x") is None


def test_seen_words_are_kept_only_when_switched_on_and_go_on_dec_23(tmp_path):
    from showengine.remember import Seen
    root = tmp_path / "ij"
    off = Seen({}, People({"dir": str(root / "people")}, now=at(2026, 12, 10)), now=at(2026, 12, 10))
    assert off.add("black coat, short bleached hair", "smiling") is False and not (root / "seen").exists()
    people = People({"enabled": True, "dir": str(root / "people")}, now=at(2026, 12, 10))
    s = Seen({"enabled": True}, people, now=at(2026, 12, 10))
    assert s.add("black coat, short bleached hair.", "smiling", visit=1)
    assert not s.add("black coat, short bleached hair.", "smiling", visit=1)      # the same again: once
    s.add("red scarf, tall", "", visit=2)
    assert sorted(s.recent(5)) == ["black coat, short bleached hair", "red scarf, tall"]
    pid = people.agree("Mara")
    s.add("green raincoat", "laughing", visit=3, pid=pid)
    assert s.of(pid) == ["green raincoat"] and "green raincoat" not in s.recent(5)
    people.forget(pid)
    assert s.of(pid) == []                                   # name, face and how they looked go together
    late = Seen({"enabled": True}, People({"enabled": True, "dir": str(root / "people")}, now=at(2026, 12, 16)),
                now=at(2026, 12, 16))                        # really Dec 23 (the Pi runs a week behind)
    assert not (root / "seen").exists() and late.add("anything") is False
