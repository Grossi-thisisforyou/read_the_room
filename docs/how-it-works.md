# How INFINITE JEST works

The concept, how pictures, sound and words are made, the mood, the arc of a visit,
the interface and the technical setup. State: Dec 9, 2026, opening day.

## The concept

**Fabricated proximity, scaling intimacy.** A room that talks with you, reads you and plays to you, made by a machine the size of a
deck of cards. It is a piece about dark data and custom-made intimacy: the warmth you
feel is built from what the room picks up about you, in plain sight.

![How the room works](media/diagrams/concept.svg)

The room is always dreaming, one long dream. When nobody is there, it paints new rooms
and speaks poems into the empty space at random times. When someone comes in, the dream
turns toward them: it listens, sees them in words, answers, asks, and lets the pictures
and music follow the conversation. No visit is the same, because nothing is played back.

Rules the piece keeps:

- **No fixed sequence, no script.** Every line comes from the conversation; no line is
  said twice.
- **Everything is made on the Pi, live.** Pictures, music, voice. Chords may be known;
  the solo is never prepared.
- **Faces are never shown.** The camera picture is not part of the show; faces get a
  black block.
- **The visitor's speech is kept for the visit only.** See the
  [terms](https://jasperengelhardt.com/terms.html).

## Pictures, sound and words, and the mood

![How pictures, sound and words are made](media/diagrams/generation-and-mood.svg)

**Pictures.** SD-Turbo (one step, through stable-diffusion.cpp) paints new rooms in the
background while the room is quiet. The room's own small dream net morphs between them
on the projection, one image per screen, monochrome, morphing, never jumping. Small pixel
"mistakes" keep any image from repeating exactly. Good rooms are kept; the library grows
and forgets. The TV shows the conversation side: a dark face that lingers, and the
room's words in small type.

**Sound.** Synthesised live in numpy, no samples: deep horns, techno bass, noise. It
plays the whole visit, quiet in the everyday so the storm can hit, and adapts only to
the person and the mood. Four musical characters can be switched live from the control
page (three dark options and a free jazz engine).

**Words.** Speech is turned into text on the Pi (Silero VAD, faster-whisper). The quick
voice (Qwen2.5 1.5B) answers every turn, one line at a time; the deeper voice (Qwen3 4B)
thinks along beside the talk and passes it ideas, so nobody waits for the big model.
SmolVLM2 describes what the camera sees in words, which feeds compliments and
questions. Piper speaks.

**Mood.** The room has fourteen dark moods (dread, boredom, numbness, unease, longing,
fear, awe, grief, restlessness, anger, absorption, doubt, tenderness, vertigo). It does
not choose one: it wanders between them with chance in it. Each mood sets five values
(darkness, pace, warmth, glitch, colour) that change the wall, the music and the voice
at once. Glitch storms come like solar storms, with calm in between.

## The arc of a visit

![The arc of a visit](media/diagrams/arc.svg)

The arc is a set of tendencies, not a script. Each stage leans in when the moment fits,
and the room always answers a visitor's question before it returns to its own.

| Stage | What tends to happen | Typical time |
|---|---|---|
| Arrival | The room notices someone; it does not speak yet | first 20 to 40 s |
| Hello · level 1 | A greeting found in the moment, small talk, "nice to meet you" | to about 2 min |
| Level 2 | Closer questions, compliments from what it sees | 2 to 5 min |
| Level 3 | The most intimate questions | around 6 to 7 min |
| Storm | A glitch storm, a "dream explosion" of the room's own pictures; music at full | around 7 to 8 min |
| Melancholy · poem | The music falls; a poem made for this moment | around 9 min |
| Goodbye | The room finds its own way to thank you and let you go | around 10 min; it can go on if you stay |

Each stage changes picture, music and voice, so the three levels are noticeable.
Rehearsal dials on the control page stretch or shorten each stage (sooner/later,
lighter/deeper, quiet/talkative, gentle/violent) and choose whether the room moves on or
stays.

## The interface

The control page runs on the Pi (port 8765) and opens in any browser on the room's
network. It shows what the room is doing, volumes for TV and speaker, the people count,
the current mood, buttons (restart, say a poem, storm, melancholy, music), the rehearsal
dials for each stage, and the machine's load, heat and memory behind one closed line.

![The control page](media/interface/control-page.jpg)

*Screenshot of the real control page, from the engine running in simulation on a laptop
(`python3 -m showengine --simulate`); on the Pi the counts and machine values are live.*

## Technical setup

![Technical setup](media/diagrams/tech-setup.svg)

Full parts list, software and every model with its job: [technical.md](technical.md).
The room's layout and photos: [room-401.md](room-401.md). The case: [shell.md](shell.md).

## Samples

**Sound**, rendered by the show's own synthesiser (single takes; it never plays the same
way twice). On GitHub click a file, then "View raw" to play.

| Option | Melancholy | Storm |
|---|---|---|
| 1 Noir | [listen](media/audio/current/1_noir_melancholy.mp3) | [listen](media/audio/current/1_noir_storm.mp3) |
| 2 Cathedral | [listen](media/audio/current/2_cathedral_melancholy.mp3) | [listen](media/audio/current/2_cathedral_storm.mp3) |
| 3 Rain | [listen](media/audio/current/3_rain_melancholy.mp3) | [listen](media/audio/current/3_rain_storm.mp3) |
| Free jazz | [grief](media/audio/current/free_jazz_grief.mp3) | [anger](media/audio/current/free_jazz_anger.mp3) |

**Rooms the Pi dreamed**:

<img src="media/stills/pi/room-pool-lilac.jpg" width="32%"> <img src="media/stills/pi/room-lift-rose.jpg" width="32%"> <img src="media/stills/pi/darkface-wall.jpg" width="32%">

**The room at its opening**, Dec 9, 2026: [the audience before the dream wall](media/video/opening-audience.mp4)
and [the TV with the room's words](media/video/opening-tv-words.mp4).

Earlier music and stills from November: [samples.md](samples.md).
