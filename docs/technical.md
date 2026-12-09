# Technical breakdown

State as of Dec 9, 2026 (opening day). Everything runs on one Raspberry Pi 5, offline during the show.

## Hardware

| Part | What it does |
|---|---|
| Raspberry Pi 5, 16 GB, Active Cooler, 27 W supply | Runs the whole show |
| 256 GB microSD card | System, code, models |
| TV | Conversation, faces, the room's words |
| The room's projection system | The dream wall |
| Insta360 X4 as USB webcam | Seeing the room |
| RØDE USB microphone | Hearing |
| Fender speaker, by cable through a small USB sound adapter | Voice and music (the Pi 5 has no headphone jack) |
| Stone case, 3D printed | See [the shell](shell.md) |
| Mac | Updates over the room network; the Pi has no keyboard |

The Pi boots straight into the show. A watchdog restarts parts that crash.

## Software

- **Show engine** (`infinite_jest/pi`, Python asyncio, pygame, numpy): runs both screens,
  the conversation, the arc of a visit, mood and music. Control page on port 8765.
- **Arc**: hello, three levels of intimacy, storm, melancholy, poem, goodbye, as
  tendencies, not a fixed sequence. Rehearsal dials name both ends (shorter/longer,
  lighter/deeper, quiet/talkative, gentle/violent).
- **Conversation**: voice activity, then speech to text, then the small model answers at
  once, one line per turn. The larger model thinks along beside the talk and passes the
  small one ideas for deeper turns; it never makes the visitor wait. A ledger keeps
  any sentence from being said twice.
- **Mood**: wanders constantly, with chance and seven undertones; it drives hue,
  darkness, pace, glitch and the synthesiser.
- **Pictures**: the painter makes new rooms in the background; the dream net morphs
  between them on the wall; small pixel "mistakes" keep any image from repeating exactly.
- **Music**: synthesised live in numpy, no samples. Three options and a free jazz engine,
  switchable live. Quiet in the everyday, full in the storm.
- **CPU plan**: one core each for the engine, the senses, the painter, and the
  conversation, with soft limits.

## The AI models

| Model | Job | Runs as | Status |
|---|---|---|---|
| Qwen2.5-1.5B-Instruct, Q4_K_M (1.1 GB) | Quick voice | llama.cpp server, port 8080 | On the Pi |
| Qwen3-4B-Instruct-2507, Q4_K_M (2.5 GB) | Deeper voice | llama.cpp server, port 8083 | On the Pi |
| Qwen2.5-3B-Instruct, Q4_K_M | Fallback if the 4B does not run | port 8083 | On the Pi, spare |
| Qwen2.5-7B-Instruct, Q4_K_M (4.7 GB) | Background mind: thinking between turns, poems | port 8082 | On the Pi, switched off by default (memory is tight with it) |
| SmolVLM2-500M-Video-Instruct, Q8_0 | Describes what the camera sees, in words | llama.cpp server, port 8081 | On the Pi |
| YuNet 2023mar | Finds faces, so they can be covered | ONNX / OpenCV | On the Pi |
| MobileFaceNet expression (2022) | Reads facial expression | ONNX | On the Pi |
| Silero VAD v6 | Hears when someone speaks | ONNX | On the Pi |
| faster-whisper base.en, int8 | Speech to text | CTranslate2 | On the Pi |
| Piper | The room's voice | ONNX Runtime | On the Pi |
| SD-Turbo + TAESD | Paints new pictures, 1 step | stable-diffusion.cpp | On the Pi |
| Dream net (own, about 2 MB) | The live wall image | numpy | On the Pi |

The engine works with none, one or all of the language models, and falls back to the
small one if a larger one is not running.

## Updates

Updates reach the Pi as one zip built from the show engine branch, checked by SHA-256
and installed by a script that keeps the Pi's own settings. Large model files travel by
USB stick or over the room network.
