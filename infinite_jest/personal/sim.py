"""Play made-up visitors through the conversation, without the show and without a model, to see what
each kind of person would be asked and what their answers would hand to the show.

    python3 -m infinite_jest.personal.sim            # all of them
    python3 -m infinite_jest.personal.sim guarded    # one

The visitors are invented. The questions printed are the things the room wants to learn; in the
room the local model words them itself.
"""
import sys

from .talk import Talk

# invented people: what they say at each depth (a list is used in turn, the last one repeats)
PEOPLE = {
    "open": {0: ["My name means light, my grandmother chose it and I still feel her when someone says it. What is yours?",
                 "I left a long day outside, I felt tired on the train but I love walking into dark rooms."],
             1: ["It began in a small harbour town, I remember the smell of the boats and my father's coat. Do you know the sea?"],
             2: ["I think about leaving my job every day, I am afraid and I hope at the same time."],
             3: ["A painting of a red room that I saw as a child, I dream of it still and I miss that museum."],
             4: ["Loss is the empty chair at the table in winter. I cried last week on the bridge, and I felt lighter after. And you?"]},
    "brief": {0: ["Sam.", "Fine.", "Nothing."], "chat": ["Hi.", "Yeah.", "Okay."]},
    "guarded": {0: ["It is just a name, my parents liked the sound of it I think.",
                    "I came from work, it was a loud day in the city and I ran here."],
                1: ["I grew up in a flat above a bakery, I remember the warm smell in the stairs every morning. Why do you ask?"],
                2: ["I'd rather not talk about that."],
                3: ["A film about a storm at sea."], 4: ["Pass."]},
    "deutsch": {0: ["Mein Name bedeutet Frieden, meine Mutter hat ihn gewählt und ich liebe ihn bis heute. Und du?"],
                1: ["Am Meer, in einem kleinen Haus mit Garten, ich vermisse die Stille dort und ich träume oft davon."],
                2: ["Ich habe Angst vor dem Winter und hoffe auf einen neuen Anfang in dieser Stadt, fühlt sich das für dich auch so an?"],
                3: ["Ein Lied, das meine Mutter gesungen hat, ich weine immer wenn ich es höre und ich liebe es trotzdem."],
                4: ["Verlust ist für mich die leere Wohnung in der Nacht. Ich habe gestern geweint und fühlte mich danach leicht."]},
}


CHAT = ["Nice to meet you too.", "Yes, it is cold out, I walked here along the river.", "Ha, thank you.", "It is quiet in here, I like it."]


def play(who, turns=22, seed=7, guest=None):
    """Returns the visit as a list of steps: (depth, intent id, answer, nudges)."""
    says, t, at, out = PEOPLE[who], Talk(seed=seed), {}, []
    if guest:
        t.meet(guest)
    if not guest:                       # a stranger says hello and who they are; the room has not asked anything yet
        t.hear({"id": "hello", "depth": 0, "feeds": ["words", "mood"]}, says.get("hello", "Hi, I am Sam."))
    for _ in range(turns):
        i = t.next()
        if i is None:
            break                       # nothing left that fits: the room says nothing and lets the show speak
        key = "chat" if i.get("kind") == "chat" else i["depth"]
        lines = says.get(key) or (CHAT if key == "chat" else says[max(k for k in says if k != "chat" and k <= key)])
        n = at.get(key, 0)
        at[key] = n + 1
        answer = lines[min(n, len(lines) - 1)]
        out.append((i["depth"], i["id"], answer, t.hear(i, answer)))
    return out, t


def main(argv):
    for who in (argv or list(PEOPLE)):
        steps, t = play(who)
        print(f"\n== {who}: {len(steps)} turns, {sum(1 for x in steps if x[1].startswith('chat_'))} of them ordinary talk, deepest {max(s[0] for s in steps)}, ends at depth {t.depth} ==")
        for depth, iid, answer, nudge in steps:
            print(f"  {'   ~' if iid.startswith('chat_') else f'[{depth}]'} {iid}: \"{answer[:70]}\"")
            for k, v in nudge.items():
                print(f"        {k}: {v}")


if __name__ == "__main__":
    main(sys.argv[1:])
