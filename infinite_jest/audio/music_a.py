"""Music option a (noir): the everyday music of deep.py, identical in all three options, with its own
melancholy and storm (engine state "melancholy" and "storm", 0..1).

  melancholy: lush brass-string pads with seventh and ninth chords, a breathy sax-like voice, no drums.
  storm: hard dark industrial techno, faster, a distorted bass riff, claps on 2 and 4.

Select with audio_style = "music_a" in engine.toml, or live with the control command "music".
"""
from . import deep as _deep


class DeepSynth(_deep.DeepSynth):
    FLAVOR = 1


visit_state = _deep.visit_state
