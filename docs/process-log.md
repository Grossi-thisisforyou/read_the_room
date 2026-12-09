# Process log: key milestones

How INFINITE JEST got from a concept to opening night, and which model co-authored each
step. Taken from the commit history and the pull requests of this repo; each commit
names its model in a `Co-Authored-By:` trailer and links its working session in a
`Claude-Session:` line (transcripts are private to the author and shown on request).

| Date | Milestone | Where | Model |
|---|---|---|---|
| Oct 7 | Concept: *Read the Room*, a duo that profiles its audience in plain sight | #1 | Claude Opus 5.5 |
| Nov 13 | Restart as INFINITE JEST: the Pi show engine, local Qwen, tilt steering from a Nokia N900 | #4 | Claude Opus 5.5 |
| Nov 14 | Hostile-input tests, privacy rules in code, watchdog; separate strands for phone app, profiler, visuals, music, case | #4 to #14 | Claude Opus 5.5 |
| Nov 18 | Phone dropped: mic in, speaker out, two screens | #4 | Claude Opus 5.5 |
| Nov 23 | Two-screen "duet": the TV face and a wall that dreams live; offline AI installer for the Pi | #4 | Claude Opus 5.5 |
| Nov 24 | Free-flowing visit, mood of the day, lines that never repeat; public docs | #4, #15 | Claude Fable 5.2, Claude Opus 5.5 |
| Nov 25 | Speech to text on the Pi; one continuous organism instead of phases | #4 | Claude Fable 5.2 |
| Dec 1 | No fixed sentences; darker moods; live music; storms and poems; the engine page; the arc with rehearsal dials; three language models | #4 | Claude Fable 5.2 |
| Dec 1 | First rehearsal in the room; answers too slow and repeating, so models take turns, one line per turn | #4 | Claude Fable 5.2 |
| Dec 1 | Pre-visit online research dropped from the piece; docs match | #17 | Claude Opus 5.5 |
| Dec 2 | The 4B thinks along beside the 1.5B; the 7B rests (memory) | #4 | Claude Fable 5.2 |
| Dec 9 | Opening day: sound moves to a cabled speaker; final docs, attribution, release | #18 | Claude Opus 5.5 |

## Dead ends, kept honest

- **Nokia N900 controller** (#7): worked; dropped Nov 18 in favour of the room's own
  mic, camera and speaker.
- **OCEAN personality profiler** (#8): built and tested; the artist was unhappy with how
  the reading felt and replaced it with real conversation.
- **Pre-visit online research** of booked visitors: designed with consent, then removed
  on Dec 1. The piece works only from the room.
- **Bluetooth speaker**: dropped on opening day for a cable.
- **7B background model**: installed, but with it loaded the Pi ran out of memory and
  slowed the talk, so it is off by default.

## How the work was split

The artist directed in plain language and judged results in the room. Each strand
(engine, music, visuals, case, booking, docs) had its own working session and branch.
Changes reached the Pi as update kits checked by SHA-256, and only one session at a time
was allowed to change the Pi.
