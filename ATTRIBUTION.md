# Attribution

INFINITE JEST is co-authored between [@Grossi-thisisforyou](https://github.com/Grossi-thisisforyou)
and AI models, as the course *Small Linux Devices, Large Language Models* requires.

## Models

| Model | Role |
|---|---|
| Claude Opus 5.5 (Anthropic), in Claude Code | Most of the code, docs, music synthesis, install kits |
| Claude Fable 5.2 (Anthropic), in Claude Code | Show engine work, the conversation, the arc of a visit |

The models running *inside* the piece (Qwen, SmolVLM2, faster-whisper, Piper, SD-Turbo and
others) are listed in [docs/technical.md](docs/technical.md); they are the work's material,
not its co-authors.

## The record

- Every commit a model helped with ends with a `Co-Authored-By:` trailer naming that model.
  Two commits name only "Claude" without the model; the trailer was incomplete there.
  Commits without a trailer were made by hand.
- Work happened on branches and landed through pull requests; the
  [pull request list](https://github.com/Grossi-thisisforyou/read_the_room/pulls?q=is%3Apr)
  shows each strand (engine, case, music, visuals, profiler, phone, docs).
- Commits carry a `Claude-Session:` line linking the working session they came from.
  These session transcripts are private to the author's account and can be shown on
  request (for the course review).

## How the models were directed

The artist directed; the models built. The pattern, from the sessions:

1. Baby described the experience in plain words ("always dreaming, one long dream", "no
   fixed sequences", "never repeat lines", "quicker and intuitive").
2. A model turned that into code and a sample (a rendered sound file, a still, a test).
3. Baby judged it in the room and answered with corrections; the model changed the code.
   Many strands went through ten or more rounds (the music went from v2 to v14).
4. Changes reached the Pi as update kits, checked by SHA-256, installed by one Mac thread
   that alone was allowed to change the Pi.

Dead ends were kept honest: the Nokia N900 phone controller, the OCEAN personality
profiler and pre-visit online research were all built and then dropped (the open pull
requests #7, #8 and the booking history record them).
