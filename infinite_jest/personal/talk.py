"""The room gets to know a person by asking, and lets the answers change the show.

Nothing here is a script. `Talk.next()` hands the local model an *intent* (what the
room would like to learn) plus what the person already said; the model phrases the
question itself. An intent is used once per visit. Depth rises only when the person
opens up, and falls when they pull back. Answers live in this object for the visit
and are gone on `reset()`; nothing is written to disk or logged.

The room never comments on silence or short answers. It simply stays where it is.
"""

import json
import os
import random
import re

_HERE = os.path.dirname(__file__)
MAX_DEPTH = 4

FEEL = re.compile(r"\b(feel\w*|felt|love\w*|miss\w*|afraid|scared|fear\w*|hope\w*|lonely|alone|happy|sad|cry\w*|cried|"
                  r"tears?|grief|lost|lose|losing|died|dead|death|home|mother|father|dream\w*|wish\w*|remember\w*|"
                  r"fühl\w*|lieb\w*|vermiss\w*|angst|hoff\w*|wein\w*|traum\w*|heimat)\b", re.I)
DECLINE = re.compile(r"\b(rather not|don'?t want to|no comment|skip|pass|next|none of your|not telling|private|"
                     r"lieber nicht|keine ahnung|weiß nicht|i don'?t know|dunno)\b", re.I)
ASKS_BACK = re.compile(r"\b(and you|what about you|do you|are you|und du|und sie)\b.*\?|\?\s*$", re.I)

WARM = re.compile(r"\b(love\w*|joy\w*|light|sun\w*|warm\w*|laugh\w*|bliss\w*|happy|home|dance\w*|sea|summer|garden|"
                  r"child\w*|free\w*|peace\w*|glück\w*|sonne|lach\w*)\b", re.I)
DARK = re.compile(r"\b(loss|lost|dead|death|died|grief|alone|lonely|dark\w*|cold|fear\w*|afraid|war|empty|gone|"
                  r"miss\w*|cry\w*|cried|pain\w*|hurt\w*|night|winter|tod|verlust|allein|kalt|leer)\b", re.I)
FAST = re.compile(r"\b(run\w*|city|loud|fast|dance\w*|party|work\w*|busy|rush\w*|club|techno|drum\w*|fire|storm)\b", re.I)
SLOW = re.compile(r"\b(quiet|still\w*|slow\w*|sleep\w*|wait\w*|silence|silent|sea|snow|fog|breath\w*|rest\w*|ruhe|stille)\b", re.I)
STOP = set("the a an and or but if so of to in on at for with from by is are was were be been am i me my you your it its "
           "this that these those there here not no yes very just really like about what when where who how why then "
           "than as have has had do does did will would could should can think thing things something maybe well also "
           "they them their we our he she his her one some any all much many more most when ever never always still "
           "ich du und der die das ein eine nicht ist war mit von zu im in auf für es".split())


def digest(answer):
    """What one spoken answer gives the show. Word lists only; the local model may add to it.
    Returns motifs (the person's own image words), tone (-1 dark .. 1 warm), pace (0 slow .. 1 fast),
    and how open the answer was (0..3)."""
    text = " ".join((answer or "").split())
    words = re.findall(r"[^\W\d_]{3,}", text.lower())
    motifs = []
    for w in words:
        if w not in STOP and w not in motifs:
            motifs.append(w)
    warm, dark = len(WARM.findall(text)), len(DARK.findall(text))
    fast, slow = len(FAST.findall(text)), len(SLOW.findall(text))
    tone = 0.0 if warm == dark else (warm - dark) / float(warm + dark)
    pace = 0.5 if fast == slow else 0.5 + 0.5 * (fast - slow) / float(fast + slow)
    opened = 0
    if DECLINE.search(text) or len(words) <= 2:
        opened = 0
    else:
        opened += 1 if len(text.split()) >= 12 else 0
        opened += 1 if FEEL.search(text) else 0
        opened += 1 if ASKS_BACK.search(text) else 0
    names = [m for m in re.findall(r"(?<![.!?]\s)(?<!^)\b[A-ZÄÖÜ][\wÀ-ſ]{2,}", text)]
    return {"motifs": motifs[:8], "names": names[:4], "tone": round(tone, 2), "pace": round(pace, 2),
            "opened": opened, "declined": bool(DECLINE.search(text)), "words": len(text.split())}


def feed(intent, d):
    """Turn a digested answer into nudges for the show. Small pushes, never a cut:
    the show keeps dreaming and bends toward the person."""
    out = {}
    feeds = intent.get("feeds", [])
    if "image" in feeds and d["motifs"]:
        out["paint"] = d["motifs"][:4]                 # subjects for the next paintings, in the room's own style
    if "words" in feeds and d["motifs"]:
        out["wall_words"] = d["motifs"][:3]            # may surface on the wall later, changed, never as a quote back at once
    if "music" in feeds or "mood" in feeds:
        weight = 0.15 + 0.1 * intent.get("depth", 0)   # deeper answers move the room more
        out["mood_bend"] = {"tone": round(d["tone"] * weight, 3), "pace": round((d["pace"] - 0.5) * weight, 3)}
    return out


class Talk:
    """One visitor's conversation. Works the same for a stranger and for a guest with a file."""

    def __init__(self, seed=None, path=None, known=None):
        with open(path or os.path.join(_HERE, "questions.json"), encoding="utf-8") as f:
            self.intents = json.load(f)["intents"]
        self.rng = random.Random(seed)
        self.known = known or {}        # from a guest file: e.g. {"name": "..."}; never mentioned as a source
        self.reset()

    def reset(self):
        """Call when the visitor leaves. Their words are gone after this."""
        self.used, self.heard, self.open, self.depth, self.closed = set(), [], 0, 0, set()
        self.at_depth = 0

    # -- what to ask -------------------------------------------------------
    def next(self):
        """An intent to ask about now, or None when it is better to say nothing and let the show speak."""
        pool = [i for i in self.intents if i["id"] not in self.used and i["depth"] <= self.depth
                and i["depth"] not in self.closed]
        if not pool:
            return None
        top = max(i["depth"] for i in pool)
        pick = self.rng.choice([i for i in pool if i["depth"] == top])
        self.used.add(pick["id"])
        self.at_depth += 1
        return pick

    def prompt(self, intent):
        """Messages for the local model. It writes the question; the seeds only show the kind."""
        said = " / ".join(h["text"] for h in self.heard[-3:]) or "(nothing yet)"
        name = self.known.get("name", "")
        return [
            {"role": "system", "content":
                "You are a room that is curious about the person standing in it. Ask ONE short, open question, "
                "in their language, in plain warm words. Build on what they just said when you can. Never mention "
                "screens, cameras, files, data or how you work. Never comment on silence or short answers. "
                "Do not copy the examples; they only show the kind of question."},
            {"role": "user", "content":
                f"You would like to learn: {intent['learn']}.\nExamples of the kind: {' | '.join(intent['seeds'])}\n"
                f"Their name: {name or 'unknown'}.\nWhat they said so far: {said}\nYour one question:"},
        ]

    # -- what an answer does -----------------------------------------------
    def hear(self, intent, answer):
        """Take in an answer. Returns the nudges for the show (see feed)."""
        d = digest(answer)
        self.heard.append({"intent": intent["id"], "text": " ".join((answer or "").split())[:300]})
        if d["declined"] and intent["depth"] >= 2:
            self.closed.add(intent["depth"])           # they pulled back: leave that depth alone for good
            self.depth = max(0, intent["depth"] - 1)
        else:
            self.open += d["opened"]
            # go deeper only after at least one real exchange here and enough openness for the next level
            need = {1: 1, 2: 2, 3: 4, 4: 6}
            nxt = self.depth + 1
            while nxt in self.closed:
                nxt += 1
            if nxt <= MAX_DEPTH and self.at_depth >= 1 and self.open >= need[nxt] and (nxt < 4 or d["opened"] >= 2):
                self.depth, self.at_depth = nxt, 0
        return feed(intent, d)
