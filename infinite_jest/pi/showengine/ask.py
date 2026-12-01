"""Ask the room's language model one thing, the way the show would, and print what it says.

    python3 -m showengine.ask "who are you?" "what is this?" "what do you see?"

For rehearsal and for checking, on the Pi, how well the local model answers questions (run it
while nobody is in the room: each line costs the model a few seconds). Nothing is kept."""
from __future__ import annotations

import sys
import time

from .duet import LiveWords

DEFAULT = ["who are you?", "what is this?", "what do you see?", "why do you ask me that?",
           "what is the capital of france?", "i am anna. i work as a nurse."]


def main(argv: list[str]) -> int:
    url = "http://127.0.0.1:8080/v1/chat/completions"
    lines = [a for a in argv if not a.startswith("--")] or DEFAULT
    for a in argv:
        if a.startswith("--url="):
            url = a[6:]
    w = LiveWords(url)
    seen = "(what you see of them, a quick impression that may be partly wrong: dark coat, light scarf)"
    for q in lines:
        t0 = time.time()
        first = None
        if not w.reply([], seen, [], dialogue=[("room", "hello. who are you?"), ("person", q)]):
            print("busy"); return 1
        while w.busy and time.time() - t0 < 60:
            if first is None and w.said_first:
                first = time.time() - t0
            time.sleep(0.02)
        print("%-34s %s  ->  %s   [first words %.1f s, all %.1f s]" % (
            q, "(answer)" if w.answering else "(talk)  ", w.said_back or "(nothing usable)",
            first if first is not None else -1.0, time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
