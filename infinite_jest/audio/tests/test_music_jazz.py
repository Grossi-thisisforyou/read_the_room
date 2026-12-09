import numpy as np

from infinite_jest.audio.music_jazz import DeepSynth


def _run(s, state, n):
    out = []
    for _ in range(n):
        s.set_state(state)
        out.append(s.render_block())
    return np.concatenate(out)


def test_interface_and_hostile_states():
    for B in (512, 1024):
        s = DeepSynth(block=B, seed=7)
        for st in (None, 5, "x", {"mood": "bad"}, {"storm": float("nan"), "melancholy": -3},
                   {"phase": "wipe"}, {"mood": {"seed": "zz", "dark": 2}},
                   {"storm": 1, "duet": {"attention": 1, "listening": 1}}):
            o = _run(s, st, 120)
            assert o.dtype == np.int16 and o.shape == (120 * B, 2)
        assert s.errors == 0


def test_plays_and_storm_is_louder():
    s = DeepSynth(seed=3)
    mood = {"dark": 0.7, "pace": 0.5, "warm": 0.4, "glitch": 0.4, "seed": 11}
    calm = _run(s, {"duet": {"attention": 1, "arc": 0.5, "flow": 1}, "mood": mood}, 1500).astype(float)
    storm = _run(s, {"storm": 1, "duet": {"attention": 1, "arc": 0.5, "flow": 1}, "mood": mood}, 1500).astype(float)
    rc, rs = np.sqrt((calm[500:] ** 2).mean()), np.sqrt((storm[500:] ** 2).mean())
    assert rc > 300 and rs > 1.5 * rc


def test_fade_out_to_silence():
    s = DeepSynth(seed=1)
    _run(s, {"duet": {"attention": 1}}, 300)
    s.mg_target = 0.0
    o = _run(s, {"duet": {"attention": 1}}, 150)
    assert np.abs(o[-1024:]).max() == 0


def test_themes_follow_the_day():
    a, b = DeepSynth(seed=1), DeepSynth(seed=2)
    st = {"mood": {"seed": 99}}
    a.set_state(st)
    b.set_state(st)
    assert a.heads == b.heads and a.home == b.home
