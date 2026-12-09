"""Music option b (cathedral): the everyday music of deep.py, identical in all three options, with its own
melancholy and storm (engine state "melancholy" and "storm", 0..1).

  melancholy: a choir pad, a high pure voice, a soft heartbeat kick.
  storm: fast driving techno, rolling offbeat bass, choir stabs, claps.

Select with audio_style = "music_b" in engine.toml, or live with the control command "music".
"""
from . import deep as _deep


class DeepSynth(_deep.DeepSynth):
    FLAVOR = 2


visit_state = _deep.visit_state
