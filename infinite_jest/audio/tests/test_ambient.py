"""AmbientSynth (the generative ambient / dark engine) and its selection in the worker.

    python3 -m pytest infinite_jest/audio/tests/test_ambient.py -q
"""
import random
import time
import unittest

import numpy as np

from infinite_jest.audio import ambient as A
from infinite_jest.audio import engine as E

SR = 48000
HOOK = {"phase": "hook", "intensity": 0.8}


def render(synth, seconds, state=None):
    n = int(seconds * SR / synth.B)
    out = np.empty((n * synth.B, 2), np.int16)
    for i in range(n):
        if state is not None:
            synth.set_state(state(i * synth.B / SR) if callable(state) else state)
        out[i * synth.B:(i + 1) * synth.B] = synth.render_block()
    return out


def rms(x):
    x = np.asarray(x, np.float64) / 32768.0
    return float(np.sqrt(np.mean(x * x)))


def low_share(x, fmax=80.0):
    m = np.asarray(x, np.float64).mean(axis=1)
    X = np.abs(np.fft.rfft(m * np.hanning(len(m)))) ** 2
    f = np.fft.rfftfreq(len(m), 1.0 / SR)
    return float(X[f < fmax].sum() / X.sum())


def forced(kind, seed=3, settle=6.0, tide=0.8):
    s = A.AmbientSynth(seed=seed)
    s.auto_sections = False
    s.tide_hold = tide                  # pin the long wave, so each test measures one thing
    s.force_section(kind, 1.0)
    render(s, settle, HOOK)
    return s


class Basics(unittest.TestCase):
    def test_block_shape_and_dtype(self):
        s = A.AmbientSynth(seed=1)
        self.assertEqual(s.B, 1024)
        for _ in range(5):
            b = s.render_block()
            self.assertEqual(b.shape, (1024, 2))
            self.assertEqual(b.dtype, np.int16)
        self.assertEqual(s.silence().shape, (1024, 2))
        s.close()

    def test_same_seed_same_music_and_seed_zero_differs(self):
        a = render(A.AmbientSynth(seed=5), 3.0, HOOK)
        b = render(A.AmbientSynth(seed=5), 3.0, HOOK)
        self.assertTrue(np.array_equal(a, b))
        c = A.AmbientSynth(seed=0)
        time.sleep(0.002)
        d = A.AmbientSynth(seed=0)
        self.assertNotEqual(c.seed, d.seed)
        self.assertFalse(np.array_equal(render(c, 3.0, HOOK), render(d, 3.0, HOOK)))

    def test_sixty_seconds_of_random_state_stays_finite_and_below_full_scale(self):
        r = random.Random(11)
        s = A.AmbientSynth(seed=11)
        st = {}

        def state(t):
            if r.random() < 0.08:
                st["phase"] = r.choice(A.PHASES)
            if r.random() < 0.02:
                s.force_section(r.choice(("ambient", "dark")), r.uniform(0.3, 4.0))
            st["intensity"] = r.random()
            st["heard"] = r.choice((0.0, 0.0, 0.0, 1.0, r.random()))
            st["glitch"] = r.choice((0.0, 0.0, 0.0, 1.0))
            st["steer"] = {"x": r.uniform(-1, 1), "y": r.uniform(-1, 1), "shake": r.random()}
            st["duet"] = {"tv": r.choice(("black", "hello", "face", "reveal", "gone")), "wake": r.random(),
                          "progress": r.random(), "burst": r.choice((0.0, 0.0, 1.0))}
            st["mood"] = {"name": "x", "dark": r.random(), "pace": r.random(), "warm": r.random(),
                          "glitch": r.random(), "seed": r.randrange(1 << 30)}
            if r.random() < 0.01:
                s.wipe()
            return dict(st)
        out = render(s, 60.0, state)
        self.assertEqual(s.errors, 0)
        self.assertLess(int(np.abs(out.astype(np.int32)).max()), int(0.95 * 32768))
        self.assertGreater(rms(out), 1e-3)
        for arr in (s.hall.buf, s.gring, s.sring, s.vph, s.vg, s.delay.buf):
            self.assertTrue(np.isfinite(arr).all())

    def test_malformed_state_never_raises(self):
        s = A.AmbientSynth(seed=2)
        nan, inf = float("nan"), float("inf")
        junk = [None, 3, "x", [], {"phase": 7}, {"phase": None, "intensity": "loud"},
                {"intensity": nan, "heard": inf, "glitch": "yes"}, {"steer": [1, 2]},
                {"steer": {"x": nan, "y": {}, "shake": None}}, {"duet": 5}, {"duet": {"tv": 3, "burst": []}},
                {"duet": {"tv": "reveal", "wake": nan, "progress": "a", "burst": inf}},
                {"mood": "blue"}, {"mood": {"dark": nan, "pace": None, "warm": [], "glitch": {}, "seed": "x"}},
                {"mood": {"seed": 1e300, "name": 4}}, {"mood": {"seed": inf}}, {"phase": "wipe", "heard": 1},
                {"phase": "hook", "intensity": -5, "heard": 9, "glitch": 2, "mood": {"dark": 7, "seed": -3}}]
        for j in junk:
            s.set_state(j)
            s.set_sensor(j)
            b = s.render_block()
            self.assertEqual(b.shape, (1024, 2))
        self.assertEqual(s.errors, 0)

    def test_render_error_is_survived(self):
        s = A.AmbientSynth(seed=2)
        render(s, 1.0, HOOK)
        s.hall.buf[:] = np.nan                      # as if something had blown up
        b = s.render_block()
        self.assertFalse(b.any())
        self.assertEqual(s.errors, 1)
        out = render(s, 4.0, HOOK)
        self.assertEqual(s.errors, 1)
        self.assertGreater(rms(out[-SR:]), 1e-3)


class Moods(unittest.TestCase):
    def test_ambient_and_dark_passages_differ(self):
        amb = render(forced("ambient"), 20.0, HOOK)
        drk = render(forced("dark"), 20.0, HOOK)
        la, ld = low_share(amb), low_share(drk)
        self.assertLess(la, 0.4)
        self.assertGreater(ld, 0.4)
        self.assertGreater(ld, la + 0.25, "the dark passage carries far more sub than the ambient one")

        def swing(x):        # dark has pulses: the 100 ms loudness envelope moves much more
            m = x.astype(np.float64).mean(axis=1) / 32768.0
            e = np.sqrt(np.mean(m[:len(m) // 4096 * 4096].reshape(-1, 4096) ** 2, axis=1))
            return float(np.std(20 * np.log10(e + 1e-6)))
        self.assertGreater(swing(drk), swing(amb) + 0.5)

    def test_mood_dark_sets_the_share_of_dark_time(self):
        def share(dark):
            s = A.AmbientSynth(seed=9)
            s.set_state({"phase": "idle", "mood": {"dark": dark, "pace": 0.5, "warm": 0.5, "glitch": 0.5, "seed": 4}})
            n = int(3 * 3600 / s.k)
            hits = 0
            for _ in range(n):                    # the control layer alone: three hours in a second or two
                s._control()
                hits += s.dk > 0.5
            return hits / n
        lo, hi = share(0.02), share(0.98)
        self.assertLess(lo, 0.2)
        self.assertGreater(hi, 0.75)

    def test_sections_last_about_one_to_four_minutes(self):
        s = A.AmbientSynth(seed=6)
        durs = []
        for _ in range(200):
            s._next_section()
            durs.append(s.sec_left)
        self.assertGreaterEqual(min(durs), 45.0)
        self.assertLessEqual(max(durs), 240.0)

    def test_mood_seed_fixes_the_key_for_the_day(self):
        keys = set()
        for seed in (1, 2, 3):
            s = A.AmbientSynth(seed=seed)
            s.set_state({"mood": {"dark": 0.5, "pace": 0.5, "warm": 0.7, "glitch": 0.2, "seed": 77}})
            s._new_chord()
            keys.add((s.pc, s.scale))
        self.assertEqual(len(keys), 1)

    def test_reveal_turns_a_dark_passage_tender(self):
        s = forced("dark")
        self.assertGreater(s.dk, 0.95)
        render(s, 8.0, dict(HOOK, duet={"tv": "reveal"}))
        self.assertLess(s.dk, 0.05)
        self.assertEqual(s._deg(s.deg + 2) - s._deg(s.deg), 4, "the reveal chord has a major third")
        render(s, 1.0, dict(HOOK, duet={"tv": "gone"}))
        self.assertFalse(s.reveal)


class Reactions(unittest.TestCase):
    def _twin(self, kind, seed=3):
        return forced(kind, seed), forced(kind, seed)

    def test_heard_rising_edge_is_audible_once(self):
        for kind in ("ambient", "dark"):
            a, b = self._twin(kind)
            calls = []
            orig = b._heard
            b._heard = lambda: (calls.append(1), orig())[1]
            quiet = render(a, 1.0, dict(HOOK, heard=0.0))
            loud = np.concatenate([render(b, 0.5, dict(HOOK, heard=1.0)),        # jumps to 1 ...
                                   render(b, 0.5, dict(HOOK, heard=0.6))])       # ... and decays: no retrigger
            self.assertEqual(len(calls), 1, kind)
            diff = rms(loud.astype(np.int32) - quiet)
            self.assertGreater(diff, 0.15 * rms(quiet), kind)
            render(b, 0.3, dict(HOOK, heard=0.1))
            render(b, 0.1, dict(HOOK, heard=1.0))
            self.assertEqual(len(calls), 2, kind)

    def test_burst_changes_chord_and_drops_into_or_out_of_the_dark(self):
        s = forced("ambient", settle=30.0)
        deg, base = s.deg, rms(render(s, 2.0, HOOK))
        notes = set(s.vnote[s.vt > 0])
        out = render(s, 3.0, dict(HOOK, duet={"tv": "face", "burst": 1.0}))
        self.assertEqual(s.sec, "dark")
        self.assertGreater(s.dk, 0.9)
        self.assertTrue(s.deg != deg or set(s.vnote[s.vt > 0]) != notes)
        self.assertGreater(rms(out), 1.15 * base, "a burst comes with a swell")
        # held high it does not fire again; a second burst shortly after only changes the chord
        render(s, 1.0, dict(HOOK, duet={"tv": "face", "burst": 0.7}))
        self.assertEqual(s.sec, "dark")
        render(s, 0.2, dict(HOOK, duet={"tv": "face", "burst": 0.0}))
        render(s, 0.2, dict(HOOK, duet={"tv": "face", "burst": 1.0}))
        self.assertEqual(s.sec, "dark")
        render(s, 26.0, dict(HOOK, duet={"tv": "face", "burst": 0.0}))
        render(s, 3.0, dict(HOOK, duet={"tv": "face", "burst": 1.0}))
        self.assertEqual(s.sec, "ambient")

    def test_glitch_repeats_the_buffer_at_once_and_stops_when_it_drops(self):
        CALM = dict(HOOK, mood={"glitch": 0.0})      # no spontaneous stutters in this test
        for kind in ("ambient", "dark"):
            a, b = self._twin(kind)
            ref = render(a, 0.3, dict(CALM, glitch=0.0))
            b.set_state(dict(CALM, glitch=1.0))
            first = b.render_block()
            self.assertTrue(b.st_on, kind)
            self.assertGreater(rms(first.astype(np.int32) - ref[:1024]), 0.2 * rms(ref[:1024]), kind)
            L = b.st_loop.shape[1]
            rest = render(b, 0.3, dict(CALM, glitch=0.9)).astype(np.float64).mean(axis=1)
            x, y = rest[2048:2048 + 8192], rest[2048 + L:2048 + L + 8192]
            self.assertGreater(float(np.corrcoef(x, y)[0, 1]), 0.9, "%s: the loop repeats every %d samples" % (kind, L))
            b.set_state(dict(CALM, glitch=0.1))
            b.render_block()
            self.assertFalse(b.st_on, kind)
            after = render(b, 0.3, dict(CALM, glitch=0.0)).astype(np.float64).mean(axis=1)
            self.assertLess(abs(float(np.corrcoef(after[2048:2048 + 8192], after[2048 + L:2048 + L + 8192])[0, 1])),
                            0.9, kind)

    def test_stuck_glitch_flag_lets_go(self):
        s = forced("ambient")
        render(s, 4.0, dict(HOOK, glitch=1.0))
        self.assertFalse(s.st_on)

    def test_wipe_sinks_then_returns_as_idle(self):
        s = forced("ambient")
        before = rms(render(s, 4.0, HOOK))
        wipe = {"phase": "wipe", "intensity": 0.9, "heard": 1.0}
        out = render(s, 6.0, wipe)
        self.assertLess(rms(out[4 * SR:]), 0.1 * before, "near-nothing a few seconds into the wipe")
        out = render(s, 16.0, wipe)                       # the show may keep saying "wipe" for a while
        self.assertEqual(s.phase, "idle")
        self.assertFalse(s.wiping)
        self.assertGreater(rms(out[-4 * SR:]), 0.2 * before, "the room's music comes back")
        self.assertLess(rms(out[-4 * SR:]), before, "idle is quieter than a visit")
        s.wipe()                                          # the engine's wipe event works the same way
        self.assertTrue(s.wiping)

    def test_idle_is_quieter_than_a_visit(self):
        a = forced("ambient")
        idle = rms(render(a, 12.0, {"phase": "idle", "intensity": 0.1})[4 * SR:])
        visit = rms(render(a, 12.0, HOOK)[4 * SR:])
        self.assertGreater(idle, 0.01)
        self.assertLess(idle, 0.8 * visit)

    def test_steer_x_shifts_the_balance(self):
        def bal(x):
            s = forced("ambient")
            out = render(s, 4.0, dict(HOOK, steer={"x": x, "y": 0.0, "shake": 0.0})).astype(np.float64)
            return rms(out[:, 0]) / rms(out[:, 1])
        self.assertGreater(bal(-1.0), bal(1.0) * 1.1)


class Tide(unittest.TestCase):
    def test_arc_is_followed_and_ebb_to_peak_is_at_least_10_db(self):
        for kind in ("ambient", "dark"):
            lv = {}
            for arc in (0.0, 1.0):
                s = forced(kind, tide=None, settle=1.0)
                st = dict(HOOK, duet={"tv": "face", "arc": arc})
                render(s, 10.0, st)
                self.assertAlmostEqual(s.tide, arc, delta=0.03)
                lv[arc] = (rms(render(s, 15.0, st)), int((s.vg > 0.01).sum()), s.padlp.fc_last)
            self.assertGreater(20 * np.log10(lv[1.0][0] / lv[0.0][0]), 10.0, kind)
            self.assertEqual(lv[0.0][1], 1, "%s: one pad voice left at the ebb" % kind)
            self.assertGreaterEqual(lv[1.0][1], 5, kind)
            self.assertGreater(lv[1.0][2], 3.0 * lv[0.0][2], "%s: the filter opens with the tide" % kind)

    def test_arc_is_smoothed_and_missing_arc_falls_back_to_the_internal_tide(self):
        s = forced("ambient", tide=None, settle=1.0)
        render(s, 10.0, dict(HOOK, duet={"arc": 0.0}))
        render(s, 1.0, dict(HOOK, duet={"arc": 1.0}))
        self.assertTrue(0.2 < s.tide < 0.6, "about 2 s of smoothing, got %.2f" % s.tide)
        s.set_state(dict(HOOK, duet={"tv": "face"}))
        self.assertIsNone(s.arc)
        s.set_state(dict(HOOK, duet={"arc": "x"}))
        self.assertIsNone(s.arc)

    def test_internal_waves_differ_and_keep_their_shape(self):
        s = A.AmbientSynth(seed=8)
        s.set_state(HOOK)
        waves, cur, last_i = [], [], s.wave_i
        for _ in range(int(3600 / s.k)):                 # an hour of the control layer
            s._control()
            if s.wave_i != last_i:
                waves.append((len(cur) * s.k, max(cur), s.feats.copy(), tuple(s.chord_order[:3])))
                cur, last_i = [], s.wave_i
            cur.append(s.tide)
        waves = waves[1:]                                 # the first one starts part-way in
        self.assertGreaterEqual(len(waves), 8)
        lens = [w[0] for w in waves]
        self.assertGreaterEqual(min(lens), 140.0)
        self.assertLessEqual(max(lens), 370.0)
        self.assertGreater(max(lens) - min(lens), 60.0)
        peaks = [w[1] for w in waves]
        self.assertGreater(max(peaks) - min(peaks), 0.1)
        self.assertGreater(len({frozenset(w[2]) for w in waves}), 2, "waves bring different voice types")
        self.assertLess(A.wave_shape(0.3), 0.4)           # a long build ...
        self.assertEqual(A.wave_shape(0.7), 1.0)          # ... a plateau ...
        self.assertEqual(A.wave_shape(0.9), 0.0)          # ... a quick fall and a bare ebb

    def test_idle_waves_are_lower_and_slower(self):
        s = A.AmbientSynth(seed=8)
        s.set_state({"phase": "idle"})
        tides, u0 = [], s.wave_u
        for _ in range(int(60 / s.k)):
            s._control()
        du_idle = s.wave_u - u0
        for _ in range(int(1800 / s.k)):
            s._control()
            tides.append(s.tide)
        self.assertLess(max(tides), 0.62)
        self.assertGreater(min(tides[2000:]), 0.25)
        v = A.AmbientSynth(seed=8)
        v.set_state(HOOK)
        for _ in range(int(60 / v.k)):
            v._control()
        self.assertGreater(v.wave_u - u0, 1.8 * du_idle)

    def test_fifteen_minutes_rise_and_fall_twice(self):
        """The internal tide, heard: the 20 s RMS series has at least two peaks and two
        troughs that are 8 dB or more apart."""
        s = A.AmbientSynth(seed=12)
        st = dict(HOOK, mood={"name": "t", "dark": 0.5, "pace": 0.9, "warm": 0.5, "glitch": 0.3, "seed": 2})
        n20 = int(20 * SR / s.B)
        series = []
        for _ in range(45):
            acc = 0.0
            for _ in range(n20):
                s.set_state(st)
                b = s.render_block().astype(np.float64) / 32768.0
                acc += float(np.mean(b * b))
            series.append(10 * np.log10(acc / n20 + 1e-12))
        self.assertEqual(s.errors, 0)
        # zigzag with 8 dB of hysteresis
        highs = lows = 0
        ext, up = series[0], None
        for v in series[1:]:
            if up is not False and v < ext - 8.0:
                highs += 1
                up, ext = False, v
            elif up is not True and v > ext + 8.0:
                lows += 1
                up, ext = True, v
            elif (up is not False and v > ext) or (up is False and v < ext):
                ext = v
        self.assertGreaterEqual(highs, 2, series)
        self.assertGreaterEqual(lows, 2, series)

    def test_listening_ducks_about_8_db_within_a_second_and_holds(self):
        for kind in ("ambient", "dark"):
            s = forced(kind)
            base = rms(render(s, 4.0, HOOK))
            calls = []
            for name in ("_bell", "_glass", "_pulse", "_grain", "_stutter", "_gap", "_new_chord"):
                setattr(s, name, lambda *a, _n=name, **k: calls.append(_n))
            lis = dict(HOOK, heard=1.0, duet={"tv": "face", "listening": 1})
            render(s, 1.0, lis)
            self.assertLess(s.lg, 0.45, kind)
            held = rms(render(s, 4.0, lis))
            self.assertEqual(calls, [], "%s: nothing new while the room listens" % kind)
            db = 20 * np.log10(held / base)
            self.assertLess(db, -5.0, kind)
            self.assertGreater(db, -16.0, kind)
            for name in ("_bell", "_glass", "_pulse", "_grain", "_stutter", "_gap", "_new_chord"):
                delattr(s, name)
            render(s, 2.0, dict(HOOK, duet={"tv": "face", "listening": 0}))
            self.assertGreater(s.lg, 0.95, kind)
            self.assertGreater(rms(render(s, 4.0, HOOK)), 0.6 * base, kind)

    def test_burst_on_the_crest_is_bigger(self):
        lo, hi = forced("ambient", tide=0.3), forced("ambient", tide=0.95)
        for s in (lo, hi):
            s.set_state(dict(HOOK, duet={"burst": 1.0}))
            s.render_block()
        self.assertGreater(hi.sw_t, lo.sw_t + 0.3)
        self.assertGreater(len(hi.pending), len(lo.pending))


class Signal(unittest.TestCase):
    def test_volume_and_master_gain_glide_like_the_techno_synth(self):
        s = forced("ambient")
        ref = rms(render(s, 2.0, HOOK))
        s.volume = 0.45
        half = rms(render(s, 2.0, HOOK)[SR:])
        self.assertAlmostEqual(half / ref, 0.5, delta=0.2)
        s.mg_target = 0.0                                  # the worker's stop fade
        for _ in range(8):
            s.mg = max(0.0, s.mg - 0.15)
            last = s.render_block()
        self.assertEqual(s.mg, 0.0)
        self.assertLess(rms(s.render_block()), 1e-3)
        self.assertLess(int(np.abs(last[-64:]).max()), 400)

    def test_no_dc_and_no_block_boundary_steps(self):
        for kind in ("ambient", "dark"):
            x = render(forced(kind), 20.0, HOOK).astype(np.float64) / 32768.0
            self.assertLess(float(np.abs(x.mean(axis=0)).max()), 1e-3, kind)
            d = np.abs(np.diff(x, axis=0)).max(axis=1)
            i = np.arange(1, len(x))
            edge, mid = d[i % 1024 == 0], d[i % 1024 == 500]
            self.assertLess(edge.mean(), 1.3 * mid.mean() + 1e-4, kind)
            self.assertLess(np.quantile(edge, 0.99), 2.0 * np.quantile(mid, 0.99) + 1e-3, kind)

    def test_low_end_is_mono(self):
        for kind in ("ambient", "dark"):
            x = render(forced(kind), 12.0, HOOK).astype(np.float64)
            f = np.fft.rfftfreq(len(x), 1.0 / SR)
            w = np.hanning(len(x))
            mid = np.abs(np.fft.rfft((x[:, 0] + x[:, 1]) * w)) ** 2
            side = np.abs(np.fft.rfft((x[:, 0] - x[:, 1]) * w)) ** 2
            band = (f > 20) & (f < 60)
            self.assertLess(side[band].sum(), 0.01 * mid[band].sum(), kind)

    def test_average_render_time(self):
        """Budget: under 2.0 ms per 1024-sample block on the build machine (a Pi 5 is ~3x slower
        and a block lasts 21.3 ms)."""
        for kind in ("ambient", "dark"):
            s = forced(kind, settle=3.0)
            ms = []
            for _ in range(3):                      # best of three, so a busy machine does not fail it
                t0 = time.perf_counter()
                for _ in range(400):
                    s.set_state(HOOK)
                    s.render_block()
                ms.append((time.perf_counter() - t0) / 400 * 1e3)
            self.assertLess(min(ms), 2.0, "%s: %.2f ms per block" % (kind, min(ms)))


class Worker(unittest.TestCase):
    def test_ambient_and_techno_are_selectable(self):
        from infinite_jest.audio.synth import TechnoSynth
        s = E._make_synth({"audio_style": "ambient", "audio_seed": 4}, 0.5)
        self.assertIsInstance(s, A.AmbientSynth)
        self.assertAlmostEqual(s.volume, 0.5)
        self.assertEqual(s.seed, 4)
        s.close()
        s = E._make_synth({"audio_style": "techno"}, 0.5)
        try:
            self.assertIsInstance(s, TechnoSynth)
        finally:
            s.close()

    def test_new_keys_reach_the_synth(self):
        self.assertIn("audio_style", E._CFG_KEYS)
        for k in ("mood", "duet", "heard", "glitch"):
            self.assertIn(k, E._STATE_KEYS)
        eng = E.AudioEngine({"audio_style": "techno", "audio_sink": "null"})
        self.assertEqual(eng.cfg["audio_style"], "techno")
        eng.on_state({"phase": "hook", "heard": 1.0, "glitch": 0.0, "duet": {"tv": "face", "burst": 1.0},
                      "mood": {"name": "n", "dark": 0.3, "seed": 5}, "secret": 1})
        self.assertEqual(set(eng._last_state), {"phase", "heard", "glitch", "duet", "mood"})

    def test_demo_script_is_safe_at_any_length(self):
        out = A.render_demo(None, seconds=6.0, seed=2)
        self.assertEqual(out.shape, (6 * SR // 1024 * 1024, 2))
        for t in (0.0, 50.0, 100.1, 150.0, 216.0, 235.0, 330.0, 350.0):
            st = A.demo_state(t)
            self.assertIn(st["phase"], A.PHASES)


if __name__ == "__main__":
    unittest.main()


def test_flow_mode_has_no_wipe_and_follows_attention():
    """The continuous piece: phases come from duet.attention, and a wipe changes nothing."""
    import numpy as np
    from infinite_jest.audio.ambient import AmbientSynth

    def rms(s, n):
        return float(np.sqrt(np.mean([np.mean((s.render_block().astype(np.float64) / 32768.0) ** 2) for _ in range(n)])))

    s = AmbientSynth(seed=3, volume=0.9)
    duet = {"flow": 1, "attention": 1.0, "arc": 0.8, "tv": "face"}
    s.set_state({"phase": "wipe", "intensity": 0.8, "duet": duet})      # the engine wipes its data; the music goes on
    for _ in range(300):
        s.render_block()
    assert s.phase == "hook" and not s.wiping
    loud = rms(s, 200)
    s.wipe()
    assert not s.wiping
    assert rms(s, 200) > 0.5 * loud
    s.set_state({"phase": "idle", "intensity": 0.2, "duet": dict(duet, attention=0.0, arc=0.2)})
    for _ in range(500):
        s.render_block()
    assert s.phase == "idle" and 0.0 < rms(s, 200) < loud
