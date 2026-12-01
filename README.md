# INFINITE JEST

**A performance installation by J R A. Room 401, The New School, 72 Fifth Avenue, New York.
Dec 9 to Dec 22, 2026, 12:00 to 22:00, closed Saturdays.**
Book at [jasperengelhardt.com/visit.html](https://jasperengelhardt.com/visit.html).

*The best performance you have ever seen.*

An automated, adaptive performance that runs on a Raspberry Pi hidden in the room. It
talks with each visitor, reads them, and plays to them with images, music, voice and
questions. A piece about dark data and custom-made intimacy.

![A room the Pi dreamed](docs/media/stills/pi/room-pool-lilac.jpg)

## Where it stands (Dec 1, 2026)

- The show runs on the Pi in room 401 and is in rehearsal.
- Conversation works with the small language model. The larger models are being
  installed this week (see [models](#models)).
- Music: three options plus a free jazz version, switchable live; the final pick is open.
- Still to do: mount the ceiling camera, tune answer speed, final music choice.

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
 camera ─► faces · expression · words ─────┼─► show engine ─┬─► TV (talk, faces, words) + voice
 guest file (public research, booking) ────┘   arc · mood    ├─► projector (dream wall)
                                                dials        └─► speaker (music)
 language models (talk, deeper voice, background mind) · painter · dream net
```

| Part | What it is |
|---|---|
| Computer | Raspberry Pi 5, 16 GB, Active Cooler, 256 GB card, 3D-printed stone case |
| Screens | Room TV on HDMI 0 (talk and voice), Optoma projector on HDMI 1 (dream wall) |
| Camera | Insta360 X4 as USB webcam, ceiling mount pending |
| Microphone | RØDE USB mic |
| Speaker | JBL IRX108BT over Bluetooth for music; the voice plays through the TV |
| Control | A web page on the Pi: load, heat, volumes, music switch, rehearsal dials, counts |

Software: Python (asyncio, pygame, numpy) show engine, llama.cpp, stable-diffusion.cpp,
ONNX Runtime, faster-whisper, Piper. Music is synthesised live in numpy, no samples.
More in [the technical breakdown](docs/technical.md).

## Models

All run on the Pi's CPU, offline.

| Model | Job | Status |
|---|---|---|
| Qwen2.5-1.5B-Instruct, Q4_K_M | Quick voice: every turn of the conversation | On the Pi |
| Qwen3-4B-Instruct-2507, Q4_K_M | Deeper voice when the talk gets complex or intimate | Being installed |
| Qwen2.5-3B-Instruct, Q4_K_M | Fallback for the deeper voice | Being installed |
| Qwen2.5-7B-Instruct, Q4_K_M | Background mind: thinks between turns, writes poems | Being installed, only if memory allows |
| SmolVLM2-500M-Video-Instruct, Q8_0 | Eyes: describes what the camera sees, in words | On the Pi |
| YuNet + MobileFaceNet expression | Finds faces (to cover them) and reads expression | On the Pi |
| Silero VAD v6 | Hears when someone speaks | On the Pi |
| faster-whisper base.en | Speech to text | On the Pi |
| Piper | The room's spoken voice | On the Pi |
| SD-Turbo + TAESD | Paints new pictures in the background | On the Pi |
| Dream net (own) | The live, never-repeating wall image | On the Pi |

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

Older samples and stills: [docs/samples.md](docs/samples.md).

## Privacy, in short

As in the [terms](https://jasperengelhardt.com/terms.html):

- Before a visit, the Pi searches the web for the guest's name and reads public material
  only. The file stays on the Pi and is deleted on Dec 23, 2026.
- In the room, speech is turned into text on the Pi; the sound is discarded at once.
  What you say is kept for your visit only, unless you agree out loud to be remembered.
- The camera's view is described in words; no picture is stored. Faces are covered on
  screen. The descriptions stay on the Pi until Dec 23, 2026.
- Only after a spoken yes does the Pi keep your first name and a face description
  (numbers, not a picture) to know you if you come back.
- No guest data is in this repository.

## More

| | |
|---|---|
| [Technical breakdown](docs/technical.md) | Hardware, software, models |
| [Room 401](docs/room-401.md) | Photos, floor plan |
| [Research](docs/research.md) | Profiling from a digital footprint |
| [The shell](docs/shell.md) | The 3D-printed stone case |
| [Booking](docs/booking.md) | Sign-up page and terms |
| [References](docs/references.md) | Sources and software |

The code is in open pull requests (show engine: [#4](https://github.com/Grossi-thisisforyou/read_the_room/pull/4)).
The booking page lives in [Grossi-thisisforyou/jasperengelhardt](https://github.com/Grossi-thisisforyou/jasperengelhardt).

Made at Parsons School of Design, The New School, Fall 2026, in *Small Linux Devices,
Large Language Models*. Built with the help of Claude (Anthropic).
