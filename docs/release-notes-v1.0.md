# INFINITE JEST v1.0 "Opening night" (Dec 9, 2026)

The version that opens to visitors in room 401, The New School, 72 Fifth Avenue,
Dec 9 to 22, 2026, 5 to 10 PM, closed Saturdays.
Book: [jasperengelhardt.com/visit.html](https://jasperengelhardt.com/visit.html).

## What it does

A Raspberry Pi 5, offline, runs a whole room: it hears a visitor (RØDE mic, Silero VAD,
faster-whisper), sees them in words (Insta360 X4, SmolVLM2), talks with them (Qwen2.5 1.5B
answers each turn, Qwen3 4B thinks along), speaks (Piper), paints new rooms in the
background (SD-Turbo), morphs them on the wall (its own dream net), and composes dark,
live music in numpy. A visit has a hello, three levels of intimacy, a glitch storm,
melancholy, a poem and a goodbye, as tendencies, never a fixed script.

## What is known broken or missing

- Answers take a few seconds when the Pi is busy.
- Storm pictures are remixes of the room's own pictures, not freshly painted.
- The 7B background mind is off by default (memory).
- Remembering returning visitors is not wired in. English only.
- The hearing and seeing services reach the Pi through update kits and are not yet in
  this repository; the engine's own README still describes the November N900 version.
- 11 old tests (phone and profiler era) fail; 183 pass.

## How to run it

See [Run it](../README.md#run-it) in the README: a laptop simulation in three commands,
and the Pi install steps.

## Changes since the November versions

The Nokia N900 controller, the OCEAN profiler and pre-visit research were dropped. The
show became one long, always-dreaming conversation with two screens, local language
models and live music. Sound moved from a Bluetooth speaker to a cabled speaker on
opening day.
