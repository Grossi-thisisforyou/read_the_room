"""The room remembers people who said yes (Baby, 2026-11-30): "have it stay so the pi learns
about the people and would recognize them when they come back, only until dec. 22",
"put name and face together".

OFF by default (engine.toml [remember] enabled = false). It stays off until the changed terms
are published.

What it is
- One folder per person on the Pi: ~/.local/share/infinite-jest/people/<id>/
  record.json  (written here)  and  face.npy  (written by Eyes, the face match).
  Name and face live together, so forgetting a person deletes both at once.
- A folder is only made for someone who agreed, in words, to be remembered (`agree`). Without
  that, nothing about a visit is written, as before.
- What is kept: their first name, how many times they came, how deep the conversation got,
  which kinds of question were already asked (so it never asks them again), a few short notes
  of what they told it, their own image words, and which way they left the room's body.
- Nothing leaves the Pi. No times of day, no recordings, no pictures (except the face match Eyes keeps).

When it is all forgotten
- On 2026-12-23 every folder is deleted. The Pi's clock runs about a week behind, so the date
  is checked against the Pi's clock moved forward by `clock_ahead_days` (default 7), and against
  any real time the control page has passed in (`saw_real_time`). The earliest wins.
- `purge()` runs at start, every hour while the show runs, and from the nightly ij-purge timer.
- A record also goes after `max_age_days` (default 23) of Pi time since it was first written,
  in case the clock is set wrong in the other direction.
- `forget(id)` (a person asks) and `forget_all()` (control page) delete at once.
"""
from __future__ import annotations

import datetime
import json
import logging
import os
import re
import secrets
import shutil
import time

log = logging.getLogger("showengine.remember")

FORGET_ON = datetime.date(2026, 12, 23)
NOTE_MAX, NOTES_KEEP, MOTIFS_KEEP = 160, 12, 16


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    return s[:24] or "someone"


def _clean(text: str, n: int = NOTE_MAX) -> str:
    t = " ".join(str(text or "").split())[:n]
    try:
        from .visit import visible_text
        t = visible_text(t, n)
    except Exception:
        pass
    return t


class People:
    def __init__(self, cfg: dict | None = None, now=time.time):
        c = cfg or {}
        self.enabled = bool(c.get("enabled", False))
        self.dir = os.path.expanduser(c.get("dir") or "~/.local/share/infinite-jest/people")
        self.forget_on = datetime.date.fromisoformat(str(c.get("forget_on") or FORGET_ON.isoformat()))
        self.clock_ahead_s = float(c.get("clock_ahead_days", 7.0)) * 86400.0
        self.max_age_s = float(c.get("max_age_days", 23.0)) * 86400.0
        self._now = now
        self._real_skew = None          # real time minus Pi time, once the control page told us
        if self.enabled:
            self.purge()

    # ------------------------------------------------------------- time
    def saw_real_time(self, real_epoch: float) -> None:
        """Real time from a trusted device (the control page's browser). Used only to forget sooner."""
        try:
            skew = float(real_epoch) - self._now()
        except (TypeError, ValueError):
            return
        if abs(skew) < 400 * 86400:
            self._real_skew = skew if self._real_skew is None else max(self._real_skew, skew)
            self.purge()

    def _latest_today(self) -> datetime.date:
        """The latest the date could be: the Pi's clock moved forward, or real time if known."""
        t = self._now() + max(self.clock_ahead_s, self._real_skew or 0.0)
        return datetime.date.fromtimestamp(t)

    def expired(self) -> bool:
        return self._latest_today() >= self.forget_on

    # ------------------------------------------------------------- store
    def _path(self, pid: str) -> str:
        if not re.fullmatch(r"[a-z0-9-]{1,40}", pid or ""):
            raise ValueError("bad person id")
        return os.path.join(self.dir, pid)

    def _read(self, pid: str) -> dict | None:
        try:
            with open(os.path.join(self._path(pid), "record.json")) as f:
                rec = json.load(f)
            return rec if isinstance(rec, dict) and rec.get("agreed") else None
        except (OSError, ValueError):
            return None

    def _write(self, pid: str, rec: dict) -> None:
        d = self._path(pid)
        os.makedirs(d, mode=0o700, exist_ok=True)
        tmp = os.path.join(d, "record.json.tmp")
        with open(tmp, "w") as f:
            json.dump(rec, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, os.path.join(d, "record.json"))

    def ids(self) -> list[str]:
        try:
            return sorted(x for x in os.listdir(self.dir) if re.fullmatch(r"[a-z0-9-]{1,40}", x))
        except OSError:
            return []

    # ------------------------------------------------------------- consent and forgetting
    def agree(self, first_name: str) -> str | None:
        """They said yes to being remembered. Returns their id (Eyes stores the face under it)."""
        if not self.enabled or self.expired():
            return None
        name = _clean(first_name, 30).split(" ")[0] if first_name else ""
        pid = f"{_slug(name)}-{secrets.token_hex(2)}"
        self._write(pid, {"agreed": True, "name": name, "first": self._now(), "visits": 0,
                          "depth": 0, "open": 0, "asked": [], "closed": [], "notes": [],
                          "motifs": [], "left_body": {}})
        log.info("remember: a new person agreed to be remembered")
        return pid

    def forget(self, pid: str) -> None:
        try:
            shutil.rmtree(self._path(pid), ignore_errors=True)
        except ValueError:
            pass

    def forget_all(self) -> None:
        for pid in self.ids():
            self.forget(pid)

    def purge(self) -> int:
        """Delete what must go: everything after the last day, old records, records without a yes."""
        if self.expired():
            n = len(self.ids())
            self.forget_all()
            try:
                os.rmdir(self.dir)
            except OSError:
                pass
            return n
        n = 0
        for pid in self.ids():
            rec = self._read(pid)
            if rec is None or self._now() - float(rec.get("first") or 0) > self.max_age_s \
                    or float(rec.get("first") or 0) > self._now() + 86400:
                self.forget(pid)
                n += 1
        return n

    # ------------------------------------------------------------- a visit
    def recall(self, pid: str) -> dict | None:
        """What the room knows of someone who has come back (None if not remembered)."""
        if not self.enabled or self.expired():
            return None
        return self._read(pid)

    def keep(self, pid: str, talk=None, notes: list[str] | None = None, motifs: list[str] | None = None,
             left_body: dict | None = None) -> None:
        """At the end of their visit: fold this visit into what it remembers of them. `talk` is the
        personal.talk.Talk of the visit (depth, kinds of question asked, what they said)."""
        rec = self.recall(pid)
        if rec is None:
            return
        rec["visits"] = int(rec.get("visits", 0)) + 1
        if talk is not None:
            rec["depth"] = max(int(rec.get("depth", 0)), int(getattr(talk, "depth", 0)))
            rec["open"] = int(rec.get("open", 0)) + int(getattr(talk, "open", 0))
            rec["asked"] = sorted(set(rec.get("asked", [])) | set(getattr(talk, "used", set())))
            rec["closed"] = sorted(set(rec.get("closed", [])) | set(getattr(talk, "closed", set())))
            notes = list(notes or []) + [h.get("text", "") for h in getattr(talk, "heard", [])]
        rec["notes"] = ([n for n in rec.get("notes", [])] + [_clean(n) for n in (notes or []) if _clean(n)])[-NOTES_KEEP:]
        m = list(rec.get("motifs", []))
        for w in motifs or []:
            w = _clean(w, 30).lower()
            if w and w not in m:
                m.append(w)
        rec["motifs"] = m[-MOTIFS_KEEP:]
        if left_body:
            rec["left_body"] = {k: round(float(v), 3) for k, v in left_body.items()
                                if k in ("dark", "pace", "warm", "glitch")}
        self._write(pid, rec)

    @staticmethod
    def restore(talk, rec: dict) -> None:
        """Pick up where they left off: no question kind twice, the depth they had reached, the
        depths they closed stay closed, and what they said last time is in what it has heard."""
        talk.used = set(rec.get("asked", []))
        talk.closed = set(rec.get("closed", []))
        talk.depth = int(rec.get("depth", 0))
        talk.open = int(rec.get("open", 0))
        talk.heard = [{"intent": "before", "text": n} for n in rec.get("notes", [])[-3:]]
        if hasattr(talk, "known"):
            talk.known = dict(talk.known or {}, name=rec.get("name", ""))

    @staticmethod
    def for_model(rec: dict) -> str:
        """A few words for the local model about someone it has met before."""
        bits = [f"You have met {rec.get('name') or 'this person'} before"
                + (f", {rec['visits']} times" if int(rec.get("visits", 0)) > 1 else "") + "."]
        if rec.get("notes"):
            bits.append("Things they told you then: " + " / ".join(rec["notes"][-4:]) + ".")
        if rec.get("motifs"):
            bits.append("Their own image words: " + ", ".join(rec["motifs"][-6:]) + ".")
        bits.append("Pick up where you left off. Do not ask them again what they already told you.")
        return " ".join(bits)


class Seen:
    """What the eyes saw, in words only (Baby, 2026-12-01: "harvest data and keep it, for the
    subconscious and also for recognition, and say it openly"). OFF by default ([seen] enabled =
    false) until the new terms text is live.

    - Words only: how someone was dressed, their hair, their expression. Never a picture, never
      anything they said, never a name.
    - Someone not remembered: lines go to <root>/seen/<Pi date>.jsonl with only the visit number.
    - Someone who said yes to being remembered: lines go into their own folder
      (people/<id>/seen.jsonl), so forgetting them deletes these too.
    - Everything is deleted on the same day and by the same clock rules as People (Dec 23).
    - The subconscious may think about it (private thoughts colour conversations). Poems never
      get it: they are saved and copied off the Pi, so nothing seen may end up in one.
    """

    KEEP_PER_DAY = 400

    def __init__(self, cfg: dict | None = None, people: "People | None" = None, now=time.time):
        c = cfg or {}
        self.enabled = bool(c.get("enabled", False))
        self.people = people or People({"enabled": False}, now=now)
        root = os.path.dirname(self.people.dir.rstrip("/"))
        self.dir = os.path.expanduser(c.get("dir") or os.path.join(root, "seen"))
        self._now = now
        self._last = ""
        if self.enabled:
            self.purge()

    def add(self, text: str, expression: str = "", visit: int = 0, pid: str | None = None) -> bool:
        if not self.enabled or self.people.expired():
            return False
        t = _clean(text, 160).rstrip(". ")
        e = _clean(expression, 20).lower()
        if not t and not e:
            return False
        key = f"{t}|{e}|{pid}"
        if key == self._last:
            return False
        self._last = key
        try:
            if pid and self.people.recall(pid) is not None:
                path = os.path.join(self.people._path(pid), "seen.jsonl")
            else:
                os.makedirs(self.dir, mode=0o700, exist_ok=True)
                day = datetime.date.fromtimestamp(self._now()).isoformat()
                path = os.path.join(self.dir, f"{day}.jsonl")
            if os.path.exists(path) and sum(1 for _ in open(path)) >= self.KEEP_PER_DAY:
                return False
            with open(path, "a") as f:
                f.write(json.dumps({"text": t, "expression": e, "visit": int(visit)}) + "\n")
            os.chmod(path, 0o600)
            return True
        except (OSError, ValueError):
            return False

    def _lines(self, path: str) -> list[dict]:
        out = []
        try:
            with open(path) as f:
                for raw in f:
                    try:
                        d = json.loads(raw)
                        if isinstance(d, dict):
                            out.append(d)
                    except ValueError:
                        pass
        except OSError:
            pass
        return out

    def recent(self, n: int = 3, rng=None) -> list[str]:
        """A few different people it has seen lately (anonymous days only), as short phrases."""
        if not self.enabled or self.people.expired():
            return []
        try:
            days = sorted(x for x in os.listdir(self.dir) if x.endswith(".jsonl"))[-3:]
        except OSError:
            return []
        seen, out = set(), []
        for day in reversed(days):
            for d in reversed(self._lines(os.path.join(self.dir, day))):
                k = (day, d.get("visit"))
                if k in seen or not d.get("text"):
                    continue
                seen.add(k)
                out.append(d["text"])
        if rng is not None:
            rng.shuffle(out)
        return out[:n]

    def of(self, pid: str) -> list[str]:
        """How someone who agreed to be remembered has looked on their visits."""
        if self.people.recall(pid) is None:
            return []
        try:
            return [d.get("text", "") for d in self._lines(os.path.join(self.people._path(pid), "seen.jsonl"))][-6:]
        except ValueError:
            return []

    def forget_all(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def purge(self) -> None:
        if self.people.expired():
            self.forget_all()
            return
        cut = self._now() - self.people.max_age_s
        try:
            for x in os.listdir(self.dir):
                try:
                    day = datetime.date.fromisoformat(x.split(".")[0])
                except ValueError:
                    continue
                if datetime.datetime(day.year, day.month, day.day).timestamp() < cut:
                    os.remove(os.path.join(self.dir, x))
        except OSError:
            pass
