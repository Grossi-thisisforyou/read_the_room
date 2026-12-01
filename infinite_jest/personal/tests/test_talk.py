import unittest

from infinite_jest.personal import Talk, digest, feed

OPEN = "I feel like my name is a promise my mother made, and I miss the house by the sea where she said it. And you?"
SHORT = "Fine."


def ask(t, small="Ha, yes."):
    """The next real question; any ordinary talk on the way gets a small answer."""
    i = t.next()
    while i and i.get("kind") == "chat":
        t.hear(i, small)
        i = t.next()
    return i


class Depth(unittest.TestCase):
    def test_starts_at_the_name_and_never_repeats(self):
        t = Talk(seed=1)
        seen = []
        for _ in range(40):
            i = ask(t)
            if not i:
                break
            seen.append(i["id"])
            t.hear(i, OPEN)
        self.assertEqual(len(seen), len(set(seen)))
        first = [x for x in Talk(seed=1).intents if x["id"] == seen[0]][0]
        self.assertEqual(first["depth"], 0)
        self.assertEqual(len(seen), len(t.intents))       # an open person can be asked everything, once

    def test_short_answers_never_reach_the_deep_questions(self):
        t = Talk(seed=2)
        depths = []
        for _ in range(40):
            i = ask(t)
            if not i:
                break
            depths.append(i["depth"])
            t.hear(i, SHORT)
        self.assertEqual(max(depths), 0)

    def test_deep_needs_an_open_last_answer(self):
        t = Talk(seed=3)
        while t.depth < 3:
            i = ask(t)
            t.hear(i, OPEN)
        i = ask(t)
        t.hear(i, "It was a book about a long winter that I read on the train to work.")
        self.assertEqual(t.depth, 3)

    def test_pulling_back_closes_that_depth(self):
        t = Talk(seed=4)
        while t.depth < 4:
            t.hear(ask(t), OPEN)
        i = ask(t)
        while i["depth"] < 4:                             # it wanders, so the heavy one may not come at once
            t.hear(i, OPEN)
            i = ask(t)
        t.hear(i, "I'd rather not talk about that.")
        for _ in range(30):
            j = ask(t)
            if not j:
                break
            self.assertLess(j["depth"], 4)
            t.hear(j, OPEN)

    def test_reset_forgets_the_person(self):
        t = Talk(seed=5)
        t.hear(ask(t), OPEN)
        t.reset()
        self.assertEqual((t.heard, t.open, t.depth, t.used), ([], 0, 0, set()))


class Feeding(unittest.TestCase):
    def test_digest(self):
        d = digest(OPEN)
        self.assertIn("sea", d["motifs"])
        self.assertEqual(d["opened"], 3)
        self.assertEqual(digest(SHORT)["opened"], 0)
        self.assertLess(digest("Everything is dark and cold since the death, I am alone at night.")["tone"], 0)
        self.assertGreater(digest("Sun on the garden, my child laughing, pure joy.")["tone"], 0)

    def test_feed_is_a_nudge_scaled_by_depth(self):
        d = digest("Everything is dark and cold since the death, I am alone at night.")
        light = feed({"feeds": ["mood"], "depth": 0}, d)["mood_bend"]["tone"]
        deep = feed({"feeds": ["mood"], "depth": 4}, d)["mood_bend"]["tone"]
        self.assertLess(deep, light)
        self.assertLess(light, 0)
        self.assertGreaterEqual(deep, -0.6)
        self.assertIn("paint", feed({"feeds": ["image"], "depth": 1}, digest("A red house by the sea in winter")))

    def test_prompt_never_talks_about_the_machine(self):
        t = Talk(seed=6, known={"name": "Mara"})
        i = t.next()
        msgs = t.prompt(i)
        self.assertIn("Mara", msgs[1]["content"])
        self.assertIn("Never mention", msgs[0]["content"])


GUEST = {"name": "Mara Lind", "name_spoken": "Mara", "thin": False, "hook": "flesh",
         "facts": [{"year": 2026, "text": "Mara Lind was born in Bergen and trained as a dancer.", "source": "x"}],
         "quotes": [{"text": "I keep coming back to the cold sea and the empty harbour at night.", "year": 2026, "source": "x"}]}


class GuestFile(unittest.TestCase):
    def test_the_file_leans_the_show_before_a_word_is_said(self):
        t = Talk(seed=1)
        first = t.meet(GUEST)
        self.assertEqual(t.known, {"name": "Mara"})
        self.assertIn("sea", first["paint"])
        self.assertLess(first["mood_bend"]["tone"], 0)
        self.assertEqual(first["room"], "flesh")

    def test_it_asks_behind_what_it_holds_and_never_names_a_source(self):
        t = Talk(seed=1)
        t.meet(GUEST)
        while t.depth < 1:
            t.hear(ask(t), OPEN)
        got = {}
        for _ in range(6):
            i = ask(t)
            got[i["id"]] = i
            t.hear(i, SHORT)
        j = got["journey_began"]
        self.assertIn("Bergen", j["learn"])
        self.assertIn("Do not ask for that fact", j["learn"])
        self.assertNotIn("Where did your journey begin?", j["seeds"])
        for word in ("file", "search", "internet", "online", "research", "source"):
            self.assertNotIn(word, t.prompt(j)[1]["content"].lower())
        self.assertEqual(t.intents[[x["id"] for x in t.intents].index("journey_began")]["learn"],
                         "the place and moment they count as their beginning")   # the list itself is untouched
        t.hear(j, OPEN)                                   # the answer still counts like any other

    def test_a_thin_file_is_a_stranger_and_reset_forgets_the_file(self):
        t = Talk(seed=1)
        self.assertEqual(t.meet(dict(GUEST, thin=True)), {})
        self.assertEqual((t.known, t.about), ({}, {}))
        t.meet(GUEST)
        t.reset()
        self.assertEqual((t.known, t.about), ({}, {}))


class Pictures(unittest.TestCase):
    def test_not_that_one_is_not_material_but_the_word_inside_a_story_is(self):
        self.assertEqual(feed({"feeds": ["image", "words", "mood"], "depth": 2}, digest("Pass.")), {})
        self.assertFalse(digest("We used to pass the old mill next to a private garden every morning.")["declined"])

    def test_never_three_heavy_questions_in_a_row(self):
        t = Talk(seed=9)
        depths = []
        for _ in range(21):
            i = ask(t)
            if not i:
                break
            depths.append(i["depth"])
            t.hear(i, OPEN)
        self.assertNotIn("444", "".join(map(str, depths[:-5])))   # until only heavy ones are left

    def test_things_and_places_come_first(self):
        m = digest("I guess it began when we moved, I remember the kitchen and my father in the garden.")["motifs"]
        self.assertEqual(m[:3], ["kitchen", "father", "garden"])
        self.assertNotIn("guess", m)


class OrdinaryTalk(unittest.TestCase):
    def test_after_the_hello_it_is_glad_to_meet_them_and_then_asks_about_the_name(self):
        t = Talk(seed=1)
        t.hear({"id": "hello", "depth": 0, "feeds": ["words", "mood"]}, "i am anna")
        c = t.next()
        self.assertEqual((c["kind"], c["chat"]), ("chat", "greet"))
        t.hear(c, "nice to meet you too")
        self.assertEqual(t.next()["id"], "name_meaning")

    def test_there_is_ordinary_talk_before_every_deeper_level(self):
        for seed in range(12):
            t, top, since_chat = Talk(seed=seed), 0, 0
            for _ in range(60):
                i = t.next()
                if not i:
                    break
                if i.get("kind") == "chat":
                    since_chat = 0
                    self.assertNotEqual(i["id"], None)
                    t.hear(i, "Ha, yes.")
                    continue
                if i["depth"] > top:                      # the first question of a new level
                    self.assertEqual(since_chat, 0, f"seed {seed}: went to depth {i['depth']} with no talk before")
                    top = i["depth"]
                since_chat += 1
                t.hear(i, OPEN)
            self.assertEqual(top, 4)

    def test_talk_is_a_kind_not_a_line_and_asks_nothing_deep(self):
        t = Talk(seed=2)
        t.hear({"id": "hello", "depth": 0, "feeds": []}, "sam")
        c = t.next()
        m = t.prompt(c)
        self.assertIn("not a question round", m[0]["content"])
        self.assertIn("Do not copy the examples", m[0]["content"])
        self.assertIn("nothing about their past", m[1]["content"])
        self.assertNotIn("silence", m[1]["content"])
        before = (t.depth, len(t.used))
        t.hear(c, OPEN)                                   # however open, small talk alone never deepens it
        self.assertEqual((t.depth, len(t.used)), before)

    def test_a_heavy_answer_is_thanked_and_pulling_back_is_met_lightly(self):
        t = Talk(seed=4)
        i = ask(t)
        while i["depth"] < 4:
            t.hear(i, OPEN)
            i = ask(t)
        t.hear(i, OPEN)
        c = t.next()
        self.assertEqual((c["chat"], c["question"]), ("thanks", False))
        t2 = Talk(seed=4)
        j = ask(t2)
        while j["depth"] < 2:
            t2.hear(j, OPEN)
            j = ask(t2)
        t2.hear(j, "I'd rather not.")
        self.assertEqual(t2.next()["chat"], "light")


class MadeUpVisitors(unittest.TestCase):
    def test_each_kind_of_person_gets_a_different_visit(self):
        from infinite_jest.personal.sim import play
        opened, t = play("open")
        self.assertEqual(max(s[0] for s in opened), 4)
        brief, _ = play("brief")
        self.assertEqual(max(s[0] for s in brief), 0)
        self.assertEqual(len([s for s in brief if not s[1].startswith("chat_")]), 3)   # three small things, then the show speaks
        guarded, g = play("guarded")
        self.assertIn(2, g.closed)
        self.assertNotIn(4, [s[0] for s in guarded])
        deutsch, _ = play("deutsch")
        self.assertEqual(max(s[0] for s in deutsch), 4)
        self.assertTrue(any("meer" in n.get("paint", []) for _d, _i, _a, n in deutsch))


if __name__ == "__main__":
    unittest.main()
