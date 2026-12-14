# INFINITE JEST

**A performance installation by J R A. Room 401, The New School, 72 Fifth Avenue, New York.
Dec 9 to Dec 22, 2026, 5 to 10 PM, closed Saturdays.**
Book at [jasperengelhardt.com/visit.html](https://jasperengelhardt.com/visit.html).

**Up again at 72 Fifth Avenue from Dec 22, 2026.**

*The best performance you have ever seen.*

**Fabricated proximity, scaling intimacy.**

An automated, adaptive performance that runs on a Raspberry Pi 5 hidden in the room. It
talks with each visitor, reads them, and plays to them with images, music, voice and
questions. A piece about dark data and custom-made intimacy.

What the device does that it could not do before: a single-board computer, with no
internet during the show, holds a ten-minute spoken conversation, sees and hears the
room, paints its own pictures and composes its own music, all at once and all on its
own CPU.

![A room the Pi dreamed](docs/media/stills/pi/room-pool-lilac.jpg)

Final project for *Small Linux Devices, Large Language Models* (PSAM 5600 B, Parsons
School of Design, Fall 2026). Release:
[v1.0 "Opening night"](https://github.com/Grossi-thisisforyou/read_the_room/releases/tag/v1.0).
Course card: [mfadt/sld-fall-2026](https://github.com/mfadt/sld-fall-2026/blob/main/projects/Grossi-thisisforyou-read-the-room.md).

## Where it stands (Dec 9, 2026, opening day)

- The show runs on the Pi in room 401 and opens to visitors tonight.
- The quick voice answers every turn; the larger voice thinks along beside it.
- Music and voice play through a speaker by cable (the Bluetooth speaker was dropped).
- Known limits are listed under [Known behaviour](#known-behaviour).

## Documentation: opening, Dec 9, 2026

<a href="docs/media/video/opening-audience.mp4"><img src="docs/media/video/opening-audience.jpg" width="32%"></a> <a href="docs/media/video/opening-tv-words.mp4"><img src="docs/media/video/opening-tv-words.jpg" width="32%"></a>

Two phone videos from the opening in room 401 (click a still, then "View raw" to play).
Left: the audience in front of the dream wall ([video, 17 s](docs/media/video/opening-audience.mp4)).
Right: the TV with the room's own words, "i feel isolated here. i miss the company we
shared before." ([video, 16 s](docs/media/video/opening-tv-words.mp4)). A few seconds in
which a visitor's face could be seen were cut out.

## How it works

![How the room works](docs/media/diagrams/concept.svg)

Diagrams of the concept, of how pictures, sound and words are made, of the mood, of the
arc of a visit and of the technical setup, plus a screenshot of the control page:
**[docs/how-it-works.md](docs/how-it-works.md)**.

## How a visit goes

One person at a time (the room counts if more come in). There is no fixed script.

- **Hello** after 20 to 40 seconds, then a real conversation. The room listens to what
  you say and answers; it moves through three levels of intimacy, reaching the deepest
  around six to seven minutes in.
- **The storm.** A glitch storm, a "dream explosion" of the room's own pictures, with
  music that swells to full.
- **Melancholy and a poem.** Then the room finds its own way to thank you and say goodbye,
  around ten minutes in. It can go on if you stay.
- **Mood.** The room's mood wanders all the time and changes picture, colour, pace,
  glitch and sound, with some chance in it.
- **Empty room.** It keeps dreaming: new pictures, and poems spoken into the empty room
  at random times.
- **Never twice.** No sentence, image or melody is meant to repeat. Everything is made
  on the Pi, live.

## System

```
 mic ──► voice activity ─► speech to text ─┐
                                           ├─► show engine ─┬─► TV (talk, faces, words)
 camera ─► faces · expression · words ─────┘   arc · mood    ├─► projection (dream wall)
                                                dials        └─► speaker (voice, music)
 language models (quick voice, deeper voice) · painter · dream net
```

| Part | What it is |
|---|---|
| Computer | Raspberry Pi 5, 16 GB, Active Cooler, 256 GB card, 3D-printed stone case |
| Screens | A TV for the conversation, the room's projection for the dream wall (both HDMI) |
| Camera | Insta360 X4 as a USB webcam |
| Microphone | RØDE USB mic |
| Speaker | Fender speaker by cable through a small USB sound adapter (the Pi 5 has no headphone jack) |
| Control | A web page on the Pi: load, heat, volumes, music switch, rehearsal dials, counts |

![The control page](docs/media/interface/control-page.jpg)

Software: Python (asyncio, pygame, numpy) show engine, llama.cpp, stable-diffusion.cpp,
ONNX Runtime, faster-whisper, Piper. Music is synthesised live in numpy, no samples.
More in [the technical breakdown](docs/technical.md).

## Models

All run on the Pi's CPU, offline.

| Model | Job |
|---|---|
| Qwen2.5-1.5B-Instruct, Q4_K_M | Quick voice: every turn of the conversation |
| Qwen3-4B-Instruct-2507, Q4_K_M | Deeper voice: thinks along and feeds the quick voice |
| Qwen2.5-3B-Instruct, Q4_K_M | Spare for the deeper voice |
| Qwen2.5-7B-Instruct, Q4_K_M | Background mind; installed, switched off by default (memory) |
| SmolVLM2-500M-Video-Instruct, Q8_0 | Eyes: describes what the camera sees, in words |
| YuNet + MobileFaceNet expression | Finds faces (to cover them) and reads expression |
| Silero VAD v6 | Hears when someone speaks |
| faster-whisper base.en | Speech to text |
| Piper | The room's spoken voice |
| SD-Turbo + TAESD | Paints new pictures in the background |
| Dream net (own) | The live, never-repeating wall image |

## Run it

### On a laptop (no Pi, no camera)

```bash
git clone https://github.com/Grossi-thisisforyou/read_the_room.git
cd read_the_room/infinite_jest/pi
pip install aiohttp pygame numpy
python3 -m showengine --windowed --simulate --debug
```

Fake visitors walk in and out. Open http://localhost:8765/ for the control page.
Without the language models the room falls back to quiet; the full conversation
needs the models below.

### On a Raspberry Pi 5

1. Raspberry Pi OS (64-bit, Bookworm or later) on a 256 GB card; a TV and a projector on
   the two HDMI ports; USB mic, USB webcam, USB sound adapter to a speaker.
2. Clone this repo onto the Pi and give it internet once.
3. `cd read_the_room/infinite_jest/pi && bash install.sh`: installs the engine and makes
   it start at every power-on.
4. `sudo bash ../dream/install_ai.sh`: the painter and the quick voice (reads the model
   files from a USB stick or `~/models`).
5. Put the Qwen `.gguf` files into `~/models`, then `sudo bash ../dream/install_minds.sh`
   for the deeper voice (add `--mind` for the 7B).
6. Set the sound card and screens in `~/.config/infinite-jest/engine.toml`
   (`aplay -l` lists the cards). Check with `journalctl -u infinite-jest -f`.

Honest note: the show was installed in room 401 through update kits from a Mac, not by
following these steps from a blank card. Steps 1 to 6 are the path those kits automate;
the hearing and seeing services (ij-room, ij-vision) still arrive only through the kits.
See [Known behaviour](#known-behaviour).

### Tests

```bash
cd infinite_jest/pi
SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy python3 -m pytest -q \
  --ignore=tests/test_clock.py --ignore=tests/test_privacy_integration.py
```

On Dec 9: 183 passed, 11 failed, 5 skipped. The failures and the two ignored files are
tests from the November version (phone and profiler) that the current show no longer
uses.

## Known behaviour

- Answers take a few seconds; on a busy Pi the quick voice has measured 2 to 6 tokens
  per second.
- Storm pictures are new mixes of the room's own pictures, not freshly painted: the
  painter rests during a visit to keep the talk quick.
- The 7B background mind is off by default: with it loaded the Pi runs short of memory.
- Remembering a returning visitor after a spoken yes is designed but not wired in.
- English only.
- The hearing and seeing services and some Pi settings are delivered by update kits and
  are not yet in this repository; the [Pi README](infinite_jest/pi/README.md) still
  describes the November version with the Nokia N900.
- Old tests fail (see above).

## Samples

Current music, rendered by the show's own synthesiser (single takes; it never plays the
same way twice). Click a file, then "View raw" to play.

| Option | Melancholy | Storm |
|---|---|---|
| 1 Noir | [listen](docs/media/audio/current/1_noir_melancholy.mp3) | [listen](docs/media/audio/current/1_noir_storm.mp3) |
| 2 Cathedral | [listen](docs/media/audio/current/2_cathedral_melancholy.mp3) | [listen](docs/media/audio/current/2_cathedral_storm.mp3) |
| 3 Rain | [listen](docs/media/audio/current/3_rain_melancholy.mp3) | [listen](docs/media/audio/current/3_rain_storm.mp3) |
| Free jazz | [grief](docs/media/audio/current/free_jazz_grief.mp3) | [anger](docs/media/audio/current/free_jazz_anger.mp3) |

Pictures from the show:

<img src="docs/media/stills/pi/room-lift-rose.jpg" width="48%"> <img src="docs/media/stills/pi/darkface-wall.jpg" width="48%">

Older samples and stills: [docs/samples.md](docs/samples.md). The room:
[docs/room-401.md](docs/room-401.md).

## Privacy, in short

As in the [terms](https://jasperengelhardt.com/terms.html):

- The piece does not look anyone up before a visit. It works only from what happens in
  the room.
- In the room, speech is turned into text on the Pi; the sound is discarded at once.
  What you say is kept for your visit only.
- The camera's view is described in words; no picture is stored. Faces are covered on
  screen. The descriptions stay on the Pi until Dec 23, 2026.
- No guest data is in this repository.

## Co-authors and attribution

Made by [@Grossi-thisisforyou](https://github.com/Grossi-thisisforyou) with
**Claude Opus 5.5** and **Claude Fable 5.2** (Anthropic), through Claude Code. Every
commit a model helped with carries a `Co-Authored-By:` trailer naming it. How the work was
directed, and links to the working sessions: [ATTRIBUTION.md](ATTRIBUTION.md). Key
milestones and dead ends: [docs/process-log.md](docs/process-log.md).

## More

| | |
|---|---|
| [How it works](docs/how-it-works.md) | Concept, generation, mood, arc, interface, setup (diagrams) |
| [Technical breakdown](docs/technical.md) | Hardware, software, models |
| [Process log](docs/process-log.md) | Milestones, models, dead ends |
| [Room 401](docs/room-401.md) | Photos, floor plan |
| [Research](docs/research.md) | Background on personality profiling |
| [The shell](docs/shell.md) | The 3D-printed stone case |
| [Booking](docs/booking.md) | Sign-up page and terms |
| [References](docs/references.md) | Sources and software |
| [Release notes](docs/release-notes-v1.0.md) | What v1.0 does, what is broken, how to run it |

The booking page lives in [Grossi-thisisforyou/jasperengelhardt](https://github.com/Grossi-thisisforyou/jasperengelhardt).

## Other work this semester

INFINITE JEST (which grew out of *Read the Room*) is the main project. Alongside it:

| Project | What it is | Where |
|---|---|---|
| **Five Dimensions** | A live performance in Isadora with a Raspberry Pi 5 and a Nokia N900: four walls of video, four family voices from the Second World War | [Grossi-thisisforyou/five-dimensions](https://github.com/Grossi-thisisforyou/five-dimensions) |
| **Stillroom** | A small Mac app that composes and plays endless ambient piano music from a seed, with its own key, tempo and chords; you shape the mood, the room and the tape sound and can record to WAV | [Grossi-thisisforyou/stillroom](https://github.com/Grossi-thisisforyou/stillroom) |
| **Website** | jasperengelhardt.com, with the INFINITE JEST booking page and terms | [jasperengelhardt.com](https://jasperengelhardt.com) · [repo](https://github.com/Grossi-thisisforyou/jasperengelhardt) |

## License and conduct

Code and documentation: [MIT](LICENSE). Chosen on purpose: the course asks for open
work, and a permissive license lets other students and artists take the engine apart
and reuse it, in art or not, with credit. Contributors follow the [Code of Conduct](CODE_OF_CONDUCT.md).

Made at Parsons School of Design, The New School, Fall 2026.
