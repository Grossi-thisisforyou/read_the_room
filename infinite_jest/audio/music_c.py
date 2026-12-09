"""Music option c (rain): the everyday music of deep.py, identical in all three options, with its own
melancholy and storm (engine state "melancholy" and "storm", 0..1).

  melancholy: slow electric-piano chords in soft rain, a quiet voice.
  storm: thunder that grows a hard, faster beat.

Select with audio_style = "music_c" in engine.toml, or live with the control command "music".
"""
from . import deep as _deep


class DeepSynth(_deep.DeepSynth):
    FLAVOR = 3


visit_state = _deep.visit_state
