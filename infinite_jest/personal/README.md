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

Never three of the heaviest questions in a row, and it wanders between depths instead of climbing
a ladder. Pulling back also closes the heaviest questions for that visit.

## Ordinary talk between the questions

The room is company, not an interview. After the hello it is first glad to meet the person, and
only then asks about their name. Every time the talk goes a level deeper there is ordinary warm
talk first (one turn before the lighter levels, two before the deepest ones): staying with what
they said, giving a small thing of its own, something light about the evening. A heavy answer is
thanked and left to rest. Someone who pulls back is met with something light. And now and then
there is a turn of it in between. About four turns in ten are ordinary talk, never three in a row.

These are kinds, not lines (`chat` in `questions.json`): `Talk.next()` returns them with
`"kind": "chat"`, and the local model words each one fresh from what was just said. Small talk
builds a little trust but never deepens the talk on its own.

## A guest with a file

`Talk.meet(guest)` takes a guest file from the vetter. The conversation is the same one, with two
differences. Where the file already holds the bare answer (where they were born, where they
trained, what they work on), the room does not ask for it: it asks what is behind it, and never
says how it knows. And the room leans toward their own public words (pictures, mood, first room)
before they have said anything. A thin file changes nothing: that person is met as a stranger.

## Made-up visitors

`python3 -m infinite_jest.personal.sim` plays four invented people (open, brief, guarded, German)
through the conversation and prints what each is asked and what their answers hand to the show.

## What an answer does to the show

| From the answer | Becomes |
|---|---|
| Their own image words, things and places first (the sea, a kitchen, a name) | Subjects for the next paintings, in the room's own style |
| The same words | Words that may surface on the wall later, changed, never quoted straight back |
| Warm or dark, fast or slow | A small bend of the mood, the music and the tide. Deeper answers bend more |
| How open the answer was | Whether the next question goes deeper |

Nudges, never cuts: the show keeps dreaming and leans toward the person.

Words are kept in memory for the visit only. Nothing is written to disk or logged.

```bash
python3 -m unittest discover -s infinite_jest/personal/tests -t .
```
