import unittest

from infinite_jest.personal import Talk, digest, feed

OPEN = "I feel like my name is a promise my mother made, and I miss the house by the sea where she said it. And you?"
SHORT = "Fine."


class Depth(unittest.TestCase):
    def test_starts_at_the_name_and_never_repeats(self):
        t = Talk(seed=1)
        seen = []
        for _ in range(40):
            i = t.next()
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
            i = t.next()
            if not i:
                break
            depths.append(i["depth"])
            t.hear(i, SHORT)
        self.assertEqual(max(depths), 0)

    def test_deep_needs_an_open_last_answer(self):
        t = Talk(seed=3)
        while t.depth < 3:
            i = t.next()
            t.hear(i, OPEN)
        i = t.next()
        t.hear(i, "It was a book about a long winter that I read on the train to work.")
        self.assertEqual(t.depth, 3)

    def test_pulling_back_closes_that_depth(self):
        t = Talk(seed=4)
        while t.depth < 4:
            t.hear(t.next(), OPEN)
        i = t.next()
        self.assertEqual(i["depth"], 4)
        t.hear(i, "I'd rather not talk about that.")
        for _ in range(30):
            j = t.next()
            if not j:
                break
            self.assertLess(j["depth"], 4)
            t.hear(j, OPEN)

    def test_reset_forgets_the_person(self):
        t = Talk(seed=5)
        t.hear(t.next(), OPEN)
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


if __name__ == "__main__":
    unittest.main()
