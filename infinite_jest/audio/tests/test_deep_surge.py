"""DeepSynth (deep industrial techno with dream passages) and its selection as the default.

    python3 -m pytest infinite_jest/audio/tests/test_deep.py -q
"""
import random
import time
import unittest

import numpy as np

from infinite_jest.audio import deep_surge as D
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
        def hf(x):
            m = np.asarray(x, np.float64).mean(axis=1)
            X = np.abs(np.fft.rfft(m)) ** 2
            f = np.fft.rfftfreq(len(m), 1.0 / SR)
            return X[(f > 400) & (f < 2000)].sum() / X.sum()
        self.assertGreater(hf(storm), 2.0 * hf(calm))       # torn, growling mids, not a bright hiss
        st["duet"]["storm"] = 0.0
        render(s, 30.0, st)
        self.assertLess(s.storm, 0.05)
        top = {"storm": 0.8}
        s.set_state(top)
        self.assertAlmostEqual(s.t_storm, 0.8)

    def test_stoersignal_and_deep_horn(self):
        s = held(0.0, 0.3)
        s.att_hold = 0.0
        render(s, 3.0)
        self.assertGreater(s.g["stoer"], 0.05)       # the droning signal is there even alone
        s.att_hold = 1.0
        render(s, 6.0)
        self.assertGreater(s.fh, 0.3)                # someone arrives: the deep horn sounds
        self.assertTrue(26.0 <= s.fhf <= 60.0)

    def test_surge_gets_loud_on_the_bass_and_never_over_a_voice(self):
        s = held(1.0, 0.9)
        st = D.visit_state(100.0, enter=0.0, waves=((0, 1000, 1.0),))
        render(s, 6.0, st)
        before = render(s, 4.0, st)
        s.surge_rest = 0.0
        s._surge(20.0)
        render(s, 5.0, st)
        during = render(s, 4.0, st)
        self.assertGreater(s.surge, 0.9)
        self.assertGreater(rms_db(during), rms_db(before) + 4.0)
        st["duet"]["listening"] = 1
        render(s, 2.0, st)
        self.assertLess(s.surge, 0.1)              # someone is answering: it gives way at once
        s._surge(20.0)
        self.assertEqual(s.surge_t, 0.0)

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

    def test_it_plays_only_when_asked_for(self):
        from infinite_jest.audio import deep
        s = E._make_synth({"audio_style": "deep_surge", "audio_seed": 4}, 0.5)
        self.assertIsInstance(s, D.DeepSynth)
        self.assertEqual(s.seed, 4)
        s = E._make_synth({}, 0.5)                   # the default is the earlier music (Baby, 2026-12-01)
        self.assertIsInstance(s, deep.DeepSynth)
        self.assertNotIsInstance(s, D.DeepSynth)


if __name__ == "__main__":
    unittest.main()
