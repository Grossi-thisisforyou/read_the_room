# Personal: the room gets to know you by asking

Personalization through conversation. Works for a stranger and for a guest with a file.

- `questions.json`: 21 things the room would like to learn, at five depths: your name and what
  it means, where your journey began, what fills your days, what you love, and last loss, bliss
  and a good cry. They are intents, not lines. The local model phrases each question itself,
  builds on what the person just said, and no intent is used twice in a visit.
- `talk.py`: `Talk.next()` picks what to ask, `Talk.prompt()` builds the request for the local
  model, `Talk.hear()` takes the answer in and returns nudges for the show, `Talk.reset()`
  forgets the person.

## Going deeper

Depth rises only when the person opens up: longer answers, feeling words, a question back.
Short answers keep the room at the surface, and the room never remarks on that. The deepest
questions need an open answer right before them. If someone pulls back ("I'd rather not"),
that depth is closed for the rest of the visit.

## What an answer does to the show

| From the answer | Becomes |
|---|---|
| Their own image words (a house, the sea, a name) | Subjects for the next paintings, in the room's own style |
| The same words | Words that may surface on the wall later, changed, never quoted straight back |
| Warm or dark, fast or slow | A small bend of the mood, the music and the tide. Deeper answers bend more |
| How open the answer was | Whether the next question goes deeper |

Nudges, never cuts: the show keeps dreaming and leans toward the person.

Words are kept in memory for the visit only. Nothing is written to disk or logged.

```bash
python3 -m unittest discover -s infinite_jest/personal/tests -t .
```
