"""DeepSynth (deep industrial techno with dream passages) and its selection as the default.

    python3 -m pytest infinite_jest/audio/tests/test_deep.py -q
"""
import random
import time
import unittest

import numpy as np

from infinite_jest.audio import deep as D
from infinite_jest.audio import engine as E

SR = 48000


def render(synth, seconds, state=None):
    n = int(seconds * SR / synth.B)
    out = np.empty((n * synth.B, 2), np.int16)
    for i in range(n):
        if state is not None:
            synth.set_state(state(i * synth.B / SR) if callable(state) else state)
        out[i * synth.B:(i + 1) * synth.B] = synth.render_block()
    return out


def rms_db(x):
    x = np.asarray(x, np.float64) / 32768.0
    return 20.0 * np.log10(np.sqrt(np.mean(x * x)) + 1e-12)


def held(att, tide, section="machine", seed=3):
    s = D.DeepSynth(seed=seed)
    s.att_hold, s.tide_hold = att, tide
    s.auto_sections = False
    s.force_section(section, hold_s=1e9)
    s.D = 1.0 if section == "dream" else 0.0
    return s


def kick_count(x, seconds):
    """Onsets of energy below 120 Hz (the kick), per second."""
    m = np.asarray(x, np.float64).mean(axis=1) / 32768.0
    X = np.fft.rfft(m)
    f = np.fft.rfftfreq(len(m), 1.0 / SR)
    X[f > 120.0] = 0.0
    lo = np.fft.irfft(X, len(m))
    lo = lo[:len(lo) // 480 * 480]
    env = np.abs(lo).reshape(-1, 480).max(axis=1)       # 10 ms frames
    rise = np.diff(env) > 0.25 * env.max()
    return int(rise.sum()) / seconds


class Deep(unittest.TestCase):
    def test_block_shape_and_dtype(self):
        s = D.DeepSynth(seed=1)
        b = s.render_block()
        self.assertEqual(b.shape, (s.B, 2))
        self.assertEqual(b.dtype, np.int16)

    def test_same_seed_same_music(self):
        st = D.visit_state(100.0, enter=0.0, waves=((0, 1000, 1.0),))
        a = render(D.DeepSynth(seed=5), 8.0, st)
        b = render(D.DeepSynth(seed=5), 8.0, st)
        self.assertTrue(np.array_equal(a, b))

    def test_random_and_malformed_state_stays_finite_and_never_raises(self):
        s = D.DeepSynth(seed=2)
        rnd = random.Random(9)
        junk = [None, 3, "x", {"duet": "x"}, {"duet": {"arc": "nan", "attention": float("inf")}},
                {"mood": {"dark": "a", "seed": "b"}}, {"steer": [1, 2]}, {"phase": 7, "intensity": None}]
        for i in range(int(40 * SR / s.B)):
            if i % 7 == 0:
                s.set_state(rnd.choice(junk))
            else:
                s.set_state({"duet": {"flow": 1, "arc": rnd.random(), "attention": rnd.random(),
                                      "burst": rnd.random(), "listening": rnd.random() > 0.9},
                             "glitch": rnd.random() > 0.95, "heard": rnd.random(),
                             "steer": {"x": rnd.uniform(-1, 1), "y": rnd.uniform(-1, 1), "shake": rnd.random()},
                             "mood": {"dark": rnd.random(), "pace": rnd.random(), "warm": rnd.random(),
                                      "glitch": rnd.random(), "seed": rnd.randrange(1 << 30)}})
            b = s.render_block()
            self.assertEqual(b.shape, (s.B, 2))
        self.assertEqual(s.errors, 0)

    def test_render_error_is_survived(self):
        s = D.DeepSynth(seed=1)
        s.vf[:] = np.nan
        for _ in range(50):
            b = s.render_block()
        self.assertEqual(b.shape, (s.B, 2))

    def test_empty_room_is_quiet_and_has_no_open_kick(self):
        alone = render(held(0.0, 0.3), 12.0)[6 * SR:]
        here = render(held(1.0, 0.9), 12.0)[6 * SR:]
        self.assertLess(rms_db(alone), rms_db(here) - 8.0)

    def test_someone_here_at_the_top_brings_a_slow_deep_pulse(self):
        s = held(1.0, 0.9)
        x = render(s, 14.0)[6 * SR:]
        beats = s.bpm / 60.0
        self.assertGreater(kick_count(x, 8.0), 0.3 * beats)
        self.assertGreater(s.g["kick"], 0.6)
        self.assertGreater(s.g["noise"], 0.08)
        self.assertEqual(s.g["clap"], 0.0)

    def test_dream_drops_the_kick_and_brings_the_melody(self):
        s = held(1.0, 0.6, "dream")
        render(s, 4.0)
        self.assertLess(s.g["kick"], 0.2)
        self.assertGreater(s.g["lead"], 0.04)

    def test_tempo_stays_in_the_techno_range(self):
        for pace in (0.0, 1.0):
            s = held(1.0, 1.0)
            s.set_state({"mood": {"pace": pace}})
            render(s, 90.0)
            self.assertTrue(106.0 <= s.bpm <= 120.0, s.bpm)

    def test_only_the_person_brings_the_dream(self):
        s = D.DeepSynth(seed=2)
        st = D.visit_state(100.0, enter=0.0, waves=((0, 1000, 1.0),))
        render(s, 30.0, st)
        self.assertLess(s.D, 0.05)                 # nobody talking: the deep machine all along
        st["duet"]["listening"] = 1
        render(s, 20.0, st)
        self.assertGreater(s.D, 0.7)               # in conversation it falls back under the voices
        st["duet"]["listening"] = 0
        render(s, 60.0, st)
        self.assertLess(s.D, 0.1)

    def test_glitch_storm_tears_the_sound_and_then_settles(self):
        st = D.visit_state(100.0, enter=0.0, waves=((0, 1000, 1.0),))
        s = D.DeepSynth(seed=6)
        render(s, 8.0, st)
        calm = render(s, 6.0, st)
        st["duet"]["storm"] = 1.0
        render(s, 1.0, st)
        storm = render(s, 6.0, st)
        self.assertGreater(s.storm, 0.9)
        self.assertGreater(rms_db(storm), rms_db(calm) + 5.0)    # the storm hits much harder
        st["duet"]["storm"] = 0.0
        render(s, 30.0, st)
        self.assertLess(s.storm, 0.05)
        top = {"storm": 0.8}
        s.set_state(top)
        self.assertAlmostEqual(s.t_storm, 0.8)

    def test_melancholy_brings_a_singing_line_and_quiet_drums(self):
        s = held(1.0, 0.8)
        render(s, 4.0)
        k0 = s.g["kick"]
        s.set_state({"melancholy": 1.0})
        render(s, 30.0)
        self.assertGreater(s.Mm, 0.95)
        self.assertGreater(s.g["lead"], 0.3)
        self.assertLess(s.g["kick"], 0.4 * k0 + 1e-6)
        notes = set()
        for _ in range(int(60 * SR / s.B)):
            s.render_block()
            if s.la_t > 0:
                notes.add(round(s.lf_t, 1))
        self.assertGreater(len(notes), 4)          # a line, not one held note

    def test_storm_level_drives_the_beat(self):
        s = held(1.0, 0.5)
        render(s, 3.0)
        s.set_state({"storm": 1.0})
        render(s, 6.0)
        self.assertGreater(s.g["kick"], 0.8)
        self.assertGreater(s.g["hat"], 0.4)
        self.assertGreater(s.storm, 0.9)

    def test_storm_hits_much_louder_than_the_dim_usual_sound(self):
        st = D.visit_state(100.0, enter=0.0, waves=((0, 1000, 0.7),))
        s = D.DeepSynth(seed=3)
        render(s, 6.0, st)
        base = render(s, 6.0, st)
        st["storm"] = 1.0
        render(s, 4.0, st)
        storm = render(s, 6.0, st)
        self.assertGreater(rms_db(storm), rms_db(base) + 6.0)
        self.assertLess(np.abs(base.astype(float)).max() / 32767.0, 0.5)    # the usual sound runs dim

    def test_melancholy_moves_through_ballad_chords(self):
        s = held(1.0, 0.5)
        s.set_state({"melancholy": 1.0})
        seen = set()
        for _ in range(40):
            render(s, 1.0)
            seen.add(s.deg)
        self.assertGreaterEqual(len([d for d in seen if d >= 100]), 3)

    def test_three_music_options_share_the_everyday_music(self):
        from infinite_jest.audio import music_a, music_b, music_c
        outs = []
        for mod, fl in ((music_a, 1), (music_b, 2), (music_c, 3)):
            s = mod.DeepSynth(seed=4)
            self.assertEqual(s.flavor, fl)
            outs.append(render(s, 3.0, D.visit_state(100.0, enter=0.0)))
        self.assertTrue(np.array_equal(outs[0], outs[1]) and np.array_equal(outs[1], outs[2]))

    def test_each_option_plays_its_modes_cleanly(self):
        from infinite_jest.audio import music_a, music_b, music_c
        for mod in (music_a, music_b, music_c):
            s = mod.DeepSynth(seed=5)
            st = D.visit_state(100.0, enter=0.0, waves=((0, 1000, 0.7),))
            st["melancholy"] = 1.0
            a = render(s, 8.0, st)
            st["melancholy"] = 0.0
            st["storm"] = 1.0
            b = render(s, 8.0, st)
            self.assertEqual(s.errors, 0)
            self.assertGreater(rms_db(b[4 * SR:]), rms_db(a[4 * SR:]) + 5.0)

    def test_flow_never_wipes(self):
        s = D.DeepSynth(seed=1)
        s.set_state({"phase": "wipe", "duet": {"flow": 1, "attention": 0.5}})
        self.assertFalse(s.wiping)

    def test_listening_ducks(self):
        s = held(1.0, 0.9)
        st = D.visit_state(100.0, enter=0.0, waves=((0, 1000, 1.0),))
        a = render(s, 8.0, st)[4 * SR:]
        st["duet"]["listening"] = 1
        render(s, 2.0, st)
        b = render(s, 4.0, st)
        self.assertLess(rms_db(b), rms_db(a) - 4.0)

    def test_slow_work_is_spread_over_blocks(self):
        s = held(1.0, 0.9)
        render(s, 2.0)
        s.jobs.append(s._kit_gen())
        s.prep = None
        s.jobs.append(s._chord_gen(3))
        n = 0
        while s.jobs and n < 200:
            s.render_block()
            n += 1
        self.assertGreater(n, 8)           # one piece per block
        self.assertIsNotNone(s.prep)

    def test_average_render_time(self):
        s = held(1.0, 0.9)
        render(s, 3.0)
        t = time.perf_counter()
        render(s, 10.0)
        ms = (time.perf_counter() - t) / (10.0 * SR / s.B) * 1e3
        self.assertLess(ms, 4.0, "%.2f ms per block" % ms)

    def test_default_style_is_deep(self):
        s = E._make_synth({}, 0.5)
        self.assertIsInstance(s, D.DeepSynth)
        self.assertAlmostEqual(s.volume, 0.5)
        s = E._make_synth({"audio_style": "nonsense", "audio_seed": 4}, 0.5)
        self.assertIsInstance(s, D.DeepSynth)
        self.assertEqual(s.seed, 4)


if __name__ == "__main__":
    unittest.main()


def test_any_music_module_loads_by_name_and_an_unknown_one_falls_back():
    """audio_style names a module (music_a, music_b, music_c, music_jazz ...): Baby picks by ear."""
    from infinite_jest.audio import engine
    for name in ("music_a", "music_b", "music_c", "music_jazz"):
        s = engine._make_synth({"audio_style": name}, 0.5)
        try:
            assert type(s).__module__.endswith(name) and s.render_block().shape[0] == s.B
        finally:
            s.close()
    s = engine._make_synth({"audio_style": "no_such_music; rm"}, 0.5)
    try:
        assert type(s).__module__.endswith(".deep")
    finally:
        s.close()
    assert "music" in engine._STATE_KEYS            # the engine page's live switch travels with the state
