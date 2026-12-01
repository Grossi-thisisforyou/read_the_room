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
DECLINE = re.compile(r"\b(rather not|don'?t want to|no comment|none of your|not telling|not going to say|"
                     r"lieber nicht|möchte ich nicht|will ich nicht)\b", re.I)
# said on their own these mean "not that one"; inside a longer answer they are just words
DECLINE_SHORT = re.compile(r"\b(skip|pass|next|private|dunno|i don'?t know|no idea|keine ahnung|weiß nicht|weiter)\b", re.I)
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
           "ich du und der die das ein eine nicht ist war mit von zu im in auf für es "
           "feel feels felt feeling born grew grow went come came going gone got get gets made make makes know knew "
           "said say says tell told want wanted need needed time times day days year years lot kind sort back into "
           "over after before because around every everything anything nothing people person place way little big "
           "good bad new old first last long too only even again each other another same such own while since until "
           "above below near under behind through across along inside outside dort hier oben unten fine okay yeah nope sure pass skip rather talk once now today these lately probably actually guess mean means meant call called name named use used "
           "see saw look looked keep kept take took give gave let put being doing having don didn doesn isn wasn "
           "aren can't cannot won't i'm i've it's that's there's which whom whose them than were been both between "
           "mein meine dein deine sein ihre wir sie aber oder wenn dann noch schon sehr auch nur wie was wo wer "
           "habe hat hatte bin bist sind waren wird werden kann immer wieder heute jeden einen einem einer den dem des".split())
# a word right after one of these is most likely a thing or a place: those make the best pictures
BEFORE_A_THING = set("the a an my our his her their your this that in on by at near under behind of from with into "
                     "der die das den dem ein eine einen meinem meiner mein meine im am vom zum zur bei".split())


def digest(answer):
    """What one spoken answer gives the show. Word lists only; the local model may add to it.
    Returns motifs (the person's own image words), tone (-1 dark .. 1 warm), pace (0 slow .. 1 fast),
    and how open the answer was (0..3)."""
    text = " ".join((answer or "").split())
    words = re.findall(r"[^\W\d_]{3,}", text.lower())
    # after "the", "my", "in" ... comes a thing: "the cold sea" gives sea first, then cold
    heads, mods, rest, run = [], [], [], None
    for tok in re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)?|[.,;:!?]", text.lower()):
        plain = len(tok) >= 3 and tok not in STOP and "'" not in tok and tok.isalpha()
        if run is not None and plain:
            run.append(tok)
            continue
        if run:
            heads.append(run[-1])
            mods.extend(reversed(run[:-1]))
        run = [] if tok in BEFORE_A_THING or tok.endswith("'s") else None
        if plain:
            rest.append(tok)
    if run:
        heads.append(run[-1])
        mods.extend(reversed(run[:-1]))
    motifs = []
    for w in heads + mods + rest:                       # things and places first, then whatever else is theirs
        if w not in motifs:
            motifs.append(w)
    declined = bool(DECLINE.search(text) or (len(text.split()) <= 4 and DECLINE_SHORT.search(text)))
    warm, dark = len(WARM.findall(text)), len(DARK.findall(text))
    fast, slow = len(FAST.findall(text)), len(SLOW.findall(text))
    tone = 0.0 if warm == dark else (warm - dark) / float(warm + dark)
    pace = 0.5 if fast == slow else 0.5 + 0.5 * (fast - slow) / float(fast + slow)
    opened = 0
    if declined or len(words) <= 2:
        opened = 0
    else:
        opened += 1 if len(text.split()) >= 12 else 0
        opened += 1 if FEEL.search(text) else 0
        opened += 1 if ASKS_BACK.search(text) else 0
    names = [m for m in re.findall(r"(?<![.!?]\s)(?<!^)\b[A-ZÄÖÜ][\wÀ-ſ]{2,}", text)]
    return {"motifs": motifs[:8], "names": names[:4], "tone": round(tone, 2), "pace": round(pace, 2),
            "opened": opened, "declined": declined, "words": len(text.split())}


# A guest file may already hold the bare answer to something the room would ask. Then the room does
# not ask for the fact; it asks what is behind it. (intent id -> what such a fact sounds like)
ALREADY = {
    "journey_began": r"\b(born|grew up|raised|native of|childhood in|geboren|aufgewachsen)\b",
    "who_taught": r"\b(studied|trained|graduated|student of|taught by|apprentice\w*|academy|conservatory|"
                  r"studierte|ausbildung|hochschule|schauspielschule)\b",
    "changed": r"\b(moved to|relocated|has lived in|lives in|based in|since 20\d\d|zog nach|lebt in)\b",
    "every_day": r"\b(works? (as|on|at|with)|is working|currently|these days|arbeitet)\b",
    "fav_artwork": r"\b(favou?rite|admire\w*|inspired by|lieblings\w*)\b.*\b(paint\w*|artist|sculpt\w*|picture|film|maler\w*|bild)\b",
    "fav_book": r"\b(favou?rite|loves?|inspired by|lieblings\w*)\b.*\b(book|novel|poem|writer|author|buch|roman|gedicht)\b",
    "fav_music": r"\b(favou?rite|loves?|listens? to|lieblings\w*)\b.*\b(music|song|album|band|composer|techno|musik|lied)\b",
}
ALREADY = {k: re.compile(v, re.I) for k, v in ALREADY.items()}


def _texts(guest, *keys):
    out = []
    for key in keys:
        for it in guest.get(key) or []:
            t = (it.get("text") if isinstance(it, dict) else str(it)) or ""
            t = " ".join(t.split())
            if t:
                out.append(t)
    return out


def feed(intent, d):
    """Turn a digested answer into nudges for the show. Small pushes, never a cut:
    the show keeps dreaming and bends toward the person."""
    out = {}
    if d["declined"]:
        return out                                     # "not that one" is not material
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
            data = json.load(f)
        self.intents, self.chat = data["intents"], data.get("chat") or []
        self.rng = random.Random(seed)
        self.reset()
        self.known = known or {}        # from a guest file: e.g. {"name": "..."}; never mentioned as a source

    def reset(self):
        """Call when the visitor leaves. Their words, and anything from their file, are gone after this."""
        self.used, self.heard, self.open, self.depth, self.closed = set(), [], 0, 0, set()
        self.at_depth, self.deep_run = 0, 0
        self.beats, self.beat_kind, self.chats, self.last_chat = 0, None, 0, None   # ordinary talk owed before the next question
        self.lead, self.chat_run, self.then = {}, 0, None               # talk owed before the first question of a deeper level
        self.known, self.about = {}, {}
        self.first_question = None

    def meet(self, guest):
        """A booked guest with a file walks in. The same conversation, but the room does not ask for
        what it already holds: for those things it asks what is behind them. Returns a first nudge
        for the show, made from their own public words, so the room leans toward them before they
        have said anything. A thin or missing file changes nothing: the person is met as a stranger.
        Nothing here is ever said as a source; the room never explains how it knows."""
        self.about = {}
        if not guest or guest.get("thin"):
            return {}
        first = str(guest.get("name_spoken") or str(guest.get("name") or "").split(" ")[0]).strip()
        if first:
            self.known = {"name": first}
        facts, own = _texts(guest, "facts"), _texts(guest, "quotes", "themes")
        for text in facts + own:
            for iid, pat in ALREADY.items():
                if iid not in self.about and pat.search(text):
                    self.about[iid] = text[:140]
        seen = digest(" . ".join(own or facts[:4]))     # their own words first; facts only when there are none
        out = {}
        if seen["motifs"]:
            out["paint"], out["wall_words"] = seen["motifs"][:4], seen["motifs"][:3]
        if seen["tone"] or seen["pace"] != 0.5:
            out["mood_bend"] = {"tone": round(seen["tone"] * 0.15, 3), "pace": round((seen["pace"] - 0.5) * 0.15, 3)}
        if guest.get("hook"):
            out["room"] = str(guest["hook"])            # the vetter's first room for them
        return out

    # -- what to ask -------------------------------------------------------
    def next(self):
        """An intent to ask about now, or None when it is better to say nothing and let the show speak."""
        if self.beats > 0 and self.chat and self.chat_run < 2:
            self.beats -= 1
            return self._chat()                         # some ordinary talk first: it is company, not an interview
        self.beats = 0
        pool = [i for i in self.intents if i["id"] not in self.used and i["depth"] <= self.depth
                and i["depth"] not in self.closed]
        if not pool:
            return None
        if self.first_question:                         # right after the hello and the greeting: their name
            want = [i for i in pool if i["id"] == self.first_question and not self.known.get("name")]
            self.first_question = None
            if want:
                self.used.add(want[0]["id"])
                self.at_depth += 1
                self.chat_run = 0
                return want[0]
        depths = sorted({i["depth"] for i in pool})
        if self.deep_run >= 2 and len(depths) > 1 and depths[-1] == MAX_DEPTH:
            depths = depths[:-1]                        # never a third heavy question in a row: come up for air
        d = depths[-1]
        if len(depths) > 1 and self.rng.random() < 0.3:
            d = depths[-2]                              # it wanders; it does not climb a ladder
        if self.then in depths:
            d = self.then                               # the talk was the way in: now the question it led to
        if self.lead.get(d, 0) > self.chat_run and self.chat:
            self.then = d
            return self._chat()                         # never straight into a deeper level
        self.lead.pop(d, None)
        self.then = None
        pick = self.rng.choice([i for i in pool if i["depth"] == d])
        self.deep_run = self.deep_run + 1 if d == MAX_DEPTH else 0
        self.used.add(pick["id"])
        self.at_depth += 1 if d == self.depth else 0    # only questions at this level count toward the next one
        self.chat_run = 0
        return self._behind(pick)

    def _chat(self):
        """A turn of ordinary warm talk. A kind, never a line: the model words it from what was just said."""
        kinds = {c["kind"]: c for c in self.chat}
        kind, self.beat_kind = self.beat_kind, None
        if kind not in kinds:
            left = [k for k in kinds if k not in ("greet", "thanks", self.last_chat)] or list(kinds)
            kind = self.rng.choice(left)
        c = kinds[kind]
        self.chats += 1
        self.chat_run += 1
        self.last_chat = kind
        quiet = kind == "thanks"
        return {"id": f"chat_{kind}_{self.chats}", "kind": "chat", "chat": kind, "depth": self.depth, "feeds": ["mood"],
                "question": not quiet, "seeds": list(c["seeds"]),
                "learn": c["do"] + ("" if quiet else ". If you ask anything, only something light and easy about this "
                                    "moment; nothing about their past or their feelings yet")}

    def _owe(self, n, kind=None):
        self.beats, self.beat_kind = max(self.beats, n), kind or self.beat_kind

    def _behind(self, intent):
        """If the room already holds the bare answer, the thing to learn becomes what is behind it."""
        fact = self.about.get(intent["id"])
        if not fact:
            return intent
        out = dict(intent)
        out["known"] = fact
        out["seeds"] = ["What was that like, from the inside?", "What did that leave in you?", "What do you still carry from there?"]
        out["learn"] = (f"{intent['learn']}. You already sense this about them: \"{fact}\". Do not ask for that fact "
                        "and never say how you know it; ask what it was like, what is behind it")
        return out

    def prompt(self, intent):
        """Messages for the local model. It writes the question; the seeds only show the kind."""
        said = " / ".join(h["text"] for h in self.heard[-3:]) or "(nothing yet)"
        name = self.known.get("name", "")
        if intent.get("kind") == "chat":
            return [
                {"role": "system", "content":
                    "You are a room that enjoys the company of the person standing in it. This is ordinary warm talk "
                    "between two who are getting to know each other, not a question round. Answer what they just said "
                    "in one short line, in their language, in plain warm words. Never mention screens, cameras, files, "
                    "data or how you work. Never comment on silence or short answers. Do not copy the examples."},
                {"role": "user", "content":
                    f"Now: {intent['learn']}.\nExamples of the kind: {' | '.join(intent['seeds'])}\n"
                    f"Their name: {name or 'unknown'}.\nWhat they said so far: {said}\nYour one line:"},
            ]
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
        if intent.get("kind") == "chat":                # small talk builds a little trust and leans the mood; no more
            self.open += min(1, d["opened"])
            return {} if d["declined"] else feed({"feeds": ["mood"], "depth": 0}, d)
        if intent["id"] == "hello":                     # they said who they are: be glad to meet them, then their name
            self.first_question = "name_meaning"
            self._owe(1, "greet")
            self.open += d["opened"]
            return feed(intent, d)
        if d["declined"] and intent["depth"] >= 2:
            self.closed.add(intent["depth"])           # they pulled back: leave that depth alone for good,
            self.closed.add(MAX_DEPTH)                 # and the heaviest questions with it
            self._owe(1, "light")                      # and ease off with something light
            self.depth = max(0, intent["depth"] - 1)
        else:
            self.open += d["opened"]
            # go deeper only after at least one real exchange here and enough openness for the next level
            need = {1: 1, 2: 2, 3: 4, 4: 6}
            nxt = self.depth + 1
            while nxt in self.closed:
                nxt += 1
            if nxt <= MAX_DEPTH and self.at_depth >= (1 if nxt == 1 else 2) and self.open >= need[nxt] and (nxt < 4 or d["opened"] >= 2):
                self.depth, self.at_depth = nxt, 0
                self.lead[nxt] = 1 if nxt <= 2 else 2  # before anything deeper: some ordinary talk, more of it further down
                self._owe(1)                           # and first of all a warm word for what they just gave
        if intent["depth"] == MAX_DEPTH and not d["declined"]:
            self._owe(1, "thanks")                     # a heavy answer is thanked and left to rest
        elif not self.beats and self.rng.random() < 0.35:
            self._owe(1)                               # and now and then in between
        return feed(intent, d)
