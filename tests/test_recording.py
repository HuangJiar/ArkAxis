"""Offline tests. All inputs are generated locally. No game access or live execution."""

import json
import os
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QPA_FONTDIR"] = "C:/Windows/Fonts"
os.environ["QT_SCALE_FACTOR"] = "1"
import cv2 as cv
import numpy as np
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from arkdot import appdata
import arkdot.session as app_session
from arkdot.engine.adapter import Axis
from arkdot.editor.forms import EditAction
from arkdot.engine.live import signed_cost_guard
from arkdot.recording.panel import RecordStrip, Review, Setup
from arkdot.editor.reference import Reference
from arkdot.plan.timing import adjust, compile_editor, describe
from arkdot.editor.window import AxisWindow
from arkdot.battle.clock import HudReader, Mode, Rate, RateProbe, Reading, controls
from arkdot.desktop.ball import FloatingBall
from arkdot.operators.catalog import lookup, rate_options, roster, search
from arkdot.recording.session import Game, InputSampler
from arkdot.recording.gestures import BattleTake, Options, direction
from tests.test_app import APP, MAA, wait_for

FIXTURES = appdata.ROOT / ".venv/ruler-samples/crates/ruler-core/tests/fixtures"


def panel(reader, dp=16, bar=0.21, size=1920, slow=False, paused=False):
    image = np.full((1440, 2560, 3), 32, np.uint8)
    g = image[983:1094, 2318:]
    g[22:76, 20:34] = 255
    g[17:26, 30:57] = 255
    g[74:81, 30:57] = 255
    for i, d in enumerate(str(abs(dp))[::-1]):
        digit = reader.reader.samples[int(d)].reshape(16, 12)
        mask = cv.resize((digit * 255).astype(np.uint8), (48, 64), interpolation=cv.INTER_LINEAR) > 115
        x = 165 - i * 56
        g[11:75, x : x + 48][mask] = 255
    if dp < 0:
        image[1028:1034, 2422:2460] = 255
    g[98:108, 1 : 1 + round(240 * bar)] = 255
    right = image[:192, -480:]
    if paused:
        cv.fillConvexPoly(right, np.array([[302, 78], [318, 136], [370, 107]], np.int32), (255, 255, 255))
    else:
        for x in (298, 340):
            cv.fillConvexPoly(
                right,
                np.array([[x, 78], [x + 20, 78], [x + 34, 136], [x + 14, 136]], np.int32),
                (255, 255, 255),
            )
    if not slow:
        right[62:106, 82:110] = 255
        right[123:149, 109:129] = 255
    return (
        cv.resize(image, (size, round(size * 9 / 16)), interpolation=cv.INTER_AREA) if size != 2560 else image
    )


def reading(t, dp=16, tick=6, mode=None, width=None):
    return Reading(t, dp, round(tick * 180 / 29) if width is None else width, 1, tick, mode or Mode(1, False))


def practice_take(engine):
    take = BattleTake(engine, Options("0-2", 30))
    stage = engine.plan.level("0-2")
    tile = engine.plan.project(stage, 2, 3, False)
    drop = engine.plan.project(stage, 2, 3, True)
    take.feed(reading(0))
    take.input("down", (0.58, 0.94), 0.007)
    take.feed(reading(0.18, 17, 4, Mode(0.2, False)))
    take.input("up", drop, 0.2)
    take.input("down", drop, 0.24)
    take.feed(reading(0.32, 17, 6, Mode(0.2, True)))
    take.input("up", (drop[0] + 0.15, drop[1]), 0.33)
    take.feed(reading(0.36, -2, 6, Mode(0.2, True)))
    take.feed(reading(0.4, -2, 6, Mode(0.2, True)))
    for op, after, start in (("skill", -2, 0.6), ("retreat", 5, 1.0)):
        take.feed(reading(start, -2))
        take.input("down", tile, start + 0.01)
        take.input("up", tile, start + 0.04)
        take.feed(reading(start + 0.11, -2, 10, Mode(0.2, False)))
        menu = take.geometry.buttons[op]
        take.input("down", menu, start + 0.13)
        take.input("up", menu, start + 0.16)
        take.feed(reading(start + 0.21, after, 11))
        take.feed(reading(start + 0.24, after, 11))
    take.feed(reading(1.33, 5, 12))
    take.input("mark", None, 1.34)
    return take.finish()


class ClockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Axis(MAA, {})
        cls.reader = HudReader(cls.engine)

    def test_signed_hud_and_pause(self):
        for w in (960, 1280, 1920, 2560):
            for dp in (-6, -1, 0, 16, 99):
                with self.subTest(width=w, dp=dp):
                    im = panel(self.reader, dp, size=w, slow=dp < 0, paused=dp % 2 == 0)
                    r = self.reader.read(im, 0)
                    self.assertEqual(r.dp, dp)
                    self.assertEqual(r.mode.paused, dp % 2 == 0)
                    self.assertEqual(r.mode.speed, 0.2 if dp < 0 else 1)
                    self.assertEqual(r.tick(30), 6)
        self.assertIsNone(self.reader.read(np.zeros((720, 1280, 3), np.uint8), 0))
        self.assertIn("-3 费", self.engine.describe({"stage": "0-2", "actions": []}, panel(self.reader, -3)))

    def test_no_false_sign_with_another_digit(self):
        for dp in range(10, 100):
            r = self.reader.read(panel(self.reader, dp, size=2560), 0)
            self.assertIsNotNone(r, dp)
            self.assertEqual(r.dp, dp)

    def test_dimmed_overdraft_and_runtime_guard(self):
        import effect
        import runner

        originals = runner.Reader, effect.Reader
        with signed_cost_guard():
            for w in (960, 1280, 1920, 2560):
                pos = panel(self.reader, 2, size=w)
                self.assertEqual(runner.Reader().read(pos).dp, 2)
                self.assertEqual(effect.Reader().read_cost(pos), 2)
                for dp in range(-6, 0):
                    with self.subTest(w=w, dp=dp):
                        frame = panel(self.reader, dp, size=w, slow=True) // 2
                        reading = self.reader.read(frame, 0)
                        self.assertEqual(reading.dp, dp)
                        self.assertEqual(reading.tick(30), 6)
                        with self.assertRaisesRegex(RuntimeError, "负费"):
                            runner.Reader().read(frame)
                        with self.assertRaisesRegex(RuntimeError, "负费"):
                            effect.Reader().read_cost(frame)
        self.assertEqual((runner.Reader, effect.Reader), originals)

    def test_double_speed_does_not_learn_a_false_rate(self):
        take = BattleTake(self.engine, Options("0-2"))
        for j in range(2, 30, 2):
            t = j / 60
            take.feed(reading(t, 16, j, Mode(2, False), round(187.0056 * j / 30 - 5.8)))
        take.input("mark", None, t + 0.001)
        result = take.finish()
        self.assertIsNone(result.base)
        self.assertIn("pct", result.rows[0].action["at"])
        self.assertTrue(any("双倍速" in n for n in result.rows[0].notes))

    def test_raw_pixel_fit(self):
        for base in (30, 39, 45, 60, 90):
            for bonus in (0, 10, 13, 15):
                rate = Rate(base, bonus)
                length = 187.0056
                widths = [round(length * x / rate.period() - 0.5) for x in range(1, int(rate.period()))]
                found = RateProbe(base).fit(widths, length)
                with self.subTest(base=base, bonus=bonus):
                    self.assertIsNotNone(found)
                    self.assertAlmostEqual(found.period(), rate.period(), delta=0.4)
        self.assertIsNone(RateProbe().fit([1] * 30, 185))
        self.assertIsNone(RateProbe().fit([12, 34], 185))

    def test_sampling_independent_of_real_time(self):
        for duration, speed in ((1 / 30, 1), (1 / 6, 0.2)):
            take = BattleTake(self.engine, Options("0-2"))
            for j in range(2, 29):
                pos = round(187.0056 * j / 30 - 5.8)
                t = j * duration
                take.feed(reading(t, 30 if j < 12 else 10, j, Mode(speed, False), pos))
                for i in range(10):
                    take.feed(reading(t + i * 0.0005, 30 if j < 12 else 10, j, Mode(speed, True), pos))
            take.input("mark", None, t + 0.03)
            result = take.finish()
            self.assertEqual(result.base, 30)
            self.assertEqual(result.rows[0].action["at"], {"dp": 10, "tick": 28})

    def test_time_semantics_and_boundaries(self):
        e = self.engine
        self.assertIn("50 秒", describe(1500, {}))
        self.assertIn("16 费", describe({"dp": 16, "tick": 6}, {}))
        self.assertEqual(e.ruler.recovery(30).first(11), 331)
        self.assertEqual(e.ruler.recovery(30).first(10), 300)
        self.assertEqual(e.ruler.recovery(30).candidates(6, 6, False), (187,))
        self.assertEqual(adjust(e, {}, [1500, "wait"], -1)["at"], 1499)
        self.assertEqual(adjust(e, {}, [{"cd": 66}, "wait"], 1)["at"], {"cd": 65})
        self.assertEqual(adjust(e, {}, [{"dp": 17, "tick": 29}, "wait"], 1)["at"], {"dp": 18, "tick": 29})
        self.assertEqual(
            adjust(e, {"external_ruler": True}, [{"seconds": 5, "tick": 29}, "wait"], 1)["at"],
            {"seconds": 5, "tick": 30},
        )

    def test_whole_fee_shift_preserves_intra_fee_timing(self):
        for original, delta, expected in (
            ({"dp": 16, "tick": 6}, 1, {"dp": 17, "tick": 6}),
            ({"dp": 7, "tick": 0}, -1, {"dp": 6, "tick": 0}),
            ({"dp": 98, "pct": 99.99}, 1, {"dp": 99, "pct": 99.99}),
            ({"dp": 0, "pct": 2.37}, -1, {"dp": -1, "pct": 2.37}),
            ({"dp": -2, "tick": 59}, 1, {"dp": -1, "tick": 59}),
            ({"dp": -1, "tick": 59}, 1, {"dp": 0, "tick": 29}),
            ({"dp": -1, "tick": 17}, 1, {"dp": 0, "tick": 17}),
            ({"dp": 0, "tick": 29}, -1, {"dp": -1, "tick": 29}),
        ):
            with self.subTest(original=original):
                item = {"op": "wait", "at": original, "_record": {"dp": 16, "percent": 42.5}}
                before = deepcopy(item)
                result = adjust(self.engine, {}, item, delta)
                self.assertEqual(result["at"], expected)
                self.assertEqual(result["_record"], before["_record"])
                self.assertEqual(item, before)
        negative = [{"dp": -1, "tick": 77}, "wait"]
        self.assertEqual(adjust(self.engine, {"cycle": 45}, negative, 1)["at"], {"dp": 0, "tick": 44})
        for dp, delta in ((-99, -1), (99, 1)):
            with self.assertRaisesRegex(ValueError, "费用"):
                adjust(self.engine, {}, [{"dp": dp, "tick": 6}, "wait"], delta)

    def test_full_and_obscured_are_not_guessed(self):
        for options, dp in [
            (Options("0-2", 30), 99),
            (Options("0-2", 30, 20), 20),
            (Options("0-2", 30, no_regen=True), 8),
        ]:
            t = BattleTake(self.engine, options)
            t.feed(reading(0, dp))
            t.input("mark", None, 0.005)
            plan = t.finish().plan()
            self.assertIsNone(plan["actions"][0]["at"])
            with self.assertRaisesRegex(ValueError, "补填"):
                self.engine.preflight(plan)
        t = BattleTake(self.engine, Options("0-2"))
        t.feed(reading(0))
        t.input("mark", None, 0.25)
        t.feed(Reading(0.3, 10, None, 1, None, Mode()))
        t.input("mark", None, 0.31)
        self.assertTrue(all(row.action["at"] is None for row in t.finish().rows))

    def test_negative_zero_and_slow_stage(self):
        t = BattleTake(self.engine, Options("0-2", 60))
        for j, dp in enumerate([3, -3, -1, 0, 6]):
            t.feed(reading(j / 10, dp, 12, width=75))
            t.input("mark", None, j / 10 + 0.02)
        rows = t.finish().rows
        self.assertEqual([r.action["_record"]["period"] for r in rows], [60, 120, 120, 60, 60])
        self.assertEqual([r.action["at"]["dp"] for r in rows], [3, -3, -1, 0, 6])
        self.assertEqual(len({r.action["_record"]["percent"] for r in rows}), 1)
        self.assertEqual(Rate(60, 10).period(True), 120 / 1.1)

    def test_variable_rate_uses_measured_length(self):
        t = BattleTake(self.engine, Options("0-2", 37.5, variable=True))
        t.feed(reading(0, 22, width=90))
        t.input("mark", None, 0.01)
        self.assertEqual(t.finish().rows[0].action["at"], {"dp": 22, "pct": 50.0})

    def test_intervals_use_phase_and_not_cash_or_wall_time(self):
        # Slow map. Spending, a manual pause, negative fees, a refund and a wrap.
        t = BattleTake(self.engine, Options("0-2", 60))
        for j, (dp, pixels) in enumerate([(17, 40), (6, 59), (6, 59), (-2, 59), (-2, 78), (6, 78), (8, 97)]):
            t.feed(reading(j * 0.04, dp, mode=Mode(0.2, j in (1, 2)), width=pixels))
            t.input("mark", None, j * 0.04 + 0.01)
        t.feed(reading(0.29, 99))
        t.feed(reading(0.31, 19, width=171))
        t.input("mark", None, 0.315)
        t.feed(reading(0.34, 19, width=0))
        t.feed(reading(0.36, 20, width=15))
        t.input("mark", None, 0.37)
        t.gap()
        t.feed(reading(1, 20, width=34))
        t.input("mark", None, 1.01)
        rows = t.finish().rows
        self.assertEqual(
            [r.action["_record"].get("delta") for r in rows], [None, 6, 0, 0, 12, 0, 6, None, 10, None]
        )

    @unittest.skipUnless(FIXTURES.is_dir(), "Optional upstream ruler samples")
    def test_external_cost_width_traces(self):
        probe = RateProbe()
        traces = json.loads((FIXTURES / "recorded_cost_models.json").read_bytes())
        for item in traces:
            expected = item["n_eff"][0] / item["n_eff"][1]
            for seq in item["sequences"]:
                for part in seq:
                    fit = probe.fit(list(map(int, part.split())), 120 * 1.03892)
                    self.assertIsNotNone(fit, item["label"])
                    self.assertAlmostEqual(fit.period(), expected, places=3)

    @unittest.skipUnless(FIXTURES.is_dir(), "Optional upstream ruler samples")
    def test_external_speed_button_samples(self):
        counts = 0
        for f in (FIXTURES / "battle_buttons").glob("*/*.png"):
            code = f.parent.name
            if code in ("init", "garbage"):
                continue
            view = controls(cv.imread(str(f)))
            if code in ("deploying", "rotating"):
                self.assertTrue(view.aiming, f)
            else:
                self.assertEqual(view.speed, float(code.split("x")[0]), f)
                self.assertEqual(view.paused, code.endswith("pause"), f)
            counts += 1
        self.assertEqual(counts, 102)


class GestureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Axis(MAA, {})

    def test_deploy_direction_skill_retreat_and_refund(self):
        take = practice_take(self.engine)
        rows = take.rows
        self.assertEqual([r.action["op"] for r in rows], ["deploy", "skill", "retreat", "wait"])
        self.assertEqual(rows[0].action["tile"], [2, 3])
        self.assertEqual(rows[0].action["face"], "R")
        self.assertEqual(rows[0].action["at"], {"dp": 17, "tick": 6})
        self.assertEqual(rows[-1].action["at"], {"dp": 5, "tick": 12})
        self.assertEqual(rows[1].action["at"]["dp"], -2)
        self.assertIn("17 → -2", rows[0].source)
        self.assertIn("-2 → 5", rows[2].source)
        self.assertIn("面板", rows[1].source)
        self.assertEqual(compile_editor(self.engine, take.plan())[1].tile, (2, 3))
        with self.assertRaisesRegex(ValueError, "缺少头像"):
            self.engine.preflight(take.plan())
        draft = take.plan()
        draft["actions"][0].update(slot=1, count=10)
        self.assertIn("负费半速", self.engine.preflight(draft)[1])

    def test_repeated_identical_fee_is_not_elapsed_time(self):
        s = BattleTake(self.engine, Options("0-2", 30))
        for n in range(3):
            s.feed(reading(n * 0.25, 12, 4, Mode(0.2, True)))
            s.input("mark", None, n * 0.25 + 0.001)
        self.assertEqual([r.action["at"] for r in s.finish().rows], [{"dp": 12, "tick": 4}] * 3)

    def test_cancel_gap_and_unconfirmed_deploy(self):
        stage = self.engine.plan.level("0-2")
        target = self.engine.plan.project(stage, 2, 3, True)
        for action in ("cancel", "gap", "up"):
            t = BattleTake(self.engine, Options("0-2"))
            t.feed(reading(0))
            t.input("down", (0.82, 0.89), 0.01)
            if action == "gap":
                t.input("gap", None, 0.02)
            t.input("up", target, 0.03)
            if action == "cancel":
                t.input("cancel", None, 0.04)
            rows = t.finish().rows
            if action == "up":
                self.assertEqual(len(rows), 1)
                self.assertFalse(rows[0].keep)
            else:
                self.assertEqual(rows, [])
        for delta, face in [
            ((0.1, 0), "R"),
            ((-0.1, 0.02), "L"),
            ((0, -0.3), "U"),
            ((0.05, 0.2), "D"),
            ((0, 0.01), None),
        ]:
            self.assertEqual(direction((0, 0), delta), face)

    def test_foreground_and_pointer_are_scoped(self):
        g = Mock()
        stop = Event()
        inp = InputSampler(g, stop)
        t = Mock()
        g.active.return_value = False
        inp.poll(0)
        g.buttons.assert_not_called()
        g.position.assert_not_called()
        g.active.return_value = True
        g.buttons.side_effect = [
            (1, 0, 0, 0),
            (0, 0, 0, 0),
            (1, 0, 0, 0),
            (1, 0, 0, 0),
            (0, 0, 1, 0),
            (0, 0, 0, 1),
        ]
        g.position.return_value = (0.65, 0.91)
        for n in range(4):
            inp.poll(0.01 * n)
        g.active.return_value = False
        inp.poll(0.5)
        inp.drain(t)
        self.assertEqual(t.input.call_args_list[-1].args[0], "gap")
        self.assertEqual([c.args[0] for c in t.input.call_args_list].count("down"), 1)
        g.active.return_value = True
        inp.poll(0.61)
        inp.poll(0.62)
        self.assertTrue(stop.is_set())

    def test_wrong_window_never_grabs(self):
        g = object.__new__(Game)
        g.h = 123
        g.client = None
        g.engine = Mock()
        with (
            patch("arkdot.recording.session.gui.IsWindow", return_value=True),
            patch("arkdot.recording.session.gui.GetForegroundWindow", return_value=456),
        ):
            self.assertIsNone(g.grab())
        g.engine.pc.Client.assert_not_called()

    def test_input_counter_distinguishes_target_miss_and_no_edges(self):
        g = Mock()
        g.active.return_value = True
        idle = (0, 0, 0, 0)
        left = (1, 0, 0, 0)
        g.buttons.side_effect = [idle, left, idle, left, idle, (0, 0, 0, 1)]
        g.position.side_effect = [None, None, (0.5, 0.5), (0.5, 0.5)]
        s = InputSampler(g, Event())
        take = BattleTake(self.engine, Options("OF-7", 30))
        self.assertIn("费用", s.empty_reason(take))
        take.feed(reading(0))
        s.poll(0)
        self.assertIn("未收到左键", s.empty_reason(take))
        s.poll(0.01)
        s.poll(0.02)
        self.assertEqual(s.inputs, 0)
        self.assertIn("客户区", s.empty_reason(take))
        s.poll(0.03)
        self.assertIn("松开", s.empty_reason(take))
        s.poll(0.04)
        s.poll(0.05)
        s.drain(take)
        self.assertTrue(s.by_key)
        self.assertEqual(s.inputs, 1)
        self.assertIn("关卡", s.empty_reason(take))

    def test_button_sampler_reads_only_high_bit(self):
        g = object.__new__(Game)
        with patch("arkdot.recording.session._key_state", side_effect=[-32768, 1, 32769, 0, 1, 0x8000]):
            self.assertEqual(g.buttons(), (True, False, True, False))
            self.assertEqual(g.panel_keys(), (False, True))

    def test_overlay_drag_does_not_cancel_a_pending_deploy(self):
        g = Mock()
        g.active.return_value = True
        idle, left, right = (0, 0, 0, 0), (1, 0, 0, 0), (0, 1, 0, 0)
        g.buttons.side_effect = [idle, left, idle, left, idle, right, idle, left, idle]
        target = self.engine.plan.project(self.engine.plan.level("OF-7"), 6, 3, True)
        g.position.side_effect = [(0.5, 0.92), target, None, None, None, None, target]
        sampler = InputSampler(g, Event())
        take = BattleTake(self.engine, Options("OF-7", 30))
        take.feed(reading(0))
        for i in range(9):
            sampler.poll(i * 0.01)
            sampler.drain(take)
        self.assertEqual((sampler.inputs, sampler.releases), (1, 1))
        self.assertEqual(take.finish().rows[0].action["tile"], [6, 3])

    def test_windows_access_denial_fails_fast_instead_of_recording_zero(self):
        import ctypes

        def denied(key):
            ctypes.set_last_error(5)
            return 0

        g = object.__new__(Game)
        g.active = lambda: True
        sampler = InputSampler(g, Event())
        with patch("arkdot.recording.session._key_state", side_effect=denied):
            sampler.run()
        self.assertTrue(sampler.stop.is_set())
        self.assertIn("错误 5", sampler.error)
        self.assertEqual(sampler.inputs, 0)
        # Last error can still hold 5 after a previous, unrelated call.
        with patch("arkdot.recording.session._key_state", return_value=0):
            self.assertEqual(g.buttons(), (False, False, False, False))

    def test_game_token_denied_or_elevated_requires_authorization(self):
        import pywintypes

        with (
            patch("arkdot.session.authorized", return_value=False) as admin,
            patch("win32process.GetWindowThreadProcessId", return_value=(1, 2)),
            patch("win32api.OpenProcess") as proc,
            patch("win32security.OpenProcessToken") as token,
            patch("win32security.GetTokenInformation", side_effect=[0, 1]),
        ):
            self.assertEqual(app_session.recording_permission(321), "")
            self.assertIn("管理员", app_session.recording_permission(321))
            token.return_value.Close.assert_called()
            token.side_effect = pywintypes.error(5, "OpenProcessToken", "拒绝访问")
            self.assertIn("F9", app_session.recording_permission(321))
            self.assertEqual(proc.return_value.Close.call_count, 3)
            admin.return_value = True
            self.assertEqual(app_session.recording_permission(321), "")
            self.assertEqual(proc.call_count, 3)

    def test_actual_portrait_matching(self):
        names, _, chips = self.engine.portraits.extracted()
        idx = names.index("桃金娘")
        im = np.zeros((540, 960, 3), np.uint8)
        h, w = chips[idx].shape
        top, left = 502 - h // 2, 800 - w // 2
        im[top : top + h, left : left + w] = chips[idx][:, :, None]
        s = BattleTake(self.engine, Options("0-2", 30))
        target = self.engine.plan.project(self.engine.plan.level("0-2"), 2, 3, True)
        s.feed(reading(0), im)
        s.input("down", (800 / 960, 0.92), 0.01)
        s.input("up", target, 0.02)
        s.feed(reading(0.04, 7))
        s.feed(reading(0.08, 7))
        plan = s.finish().plan()
        self.assertEqual(plan["actions"][0]["name"], "桃金娘")
        self.assertIn("桃金娘", plan["portraits"])
        self.assertEqual(self.engine.plan.compile_live(plan)[0].name, "桃金娘")

    def test_local_operator_index(self):
        rows, _ = roster()
        self.assertEqual(len(rows), len({v["id"] for v in rows.values()}))
        self.assertGreaterEqual(len(rows), 473)
        self.assertGreaterEqual(sum(len(u["skills"]) for u in rows.values()), 1035)
        self.assertTrue({10, 13, 15}.issubset(rate_options()))
        self.assertIn("可露希尔", list(search("极限调度", "费用下限")))
        self.assertIn("忍冬", list(search("", "自然回费")))
        self.assertEqual(lookup("桃金娘")["skills"][0]["levels"][-1][-1], [14])
        self.assertEqual(lookup("可露希尔")["talents"][-1]["dp_floor_potential"], -6)


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Axis(MAA, {})
        cls.ball = FloatingBall(MAA)
        cls.ball.engine = cls.engine
        cls.ball.show()
        wait_for(lambda: not cls.ball.preparing)

    @classmethod
    def tearDownClass(cls):
        cls.ball.hide()
        cls.ball.shutdown()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=appdata.ROOT / ".venv")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        patcher = patch.object(appdata, "PREFS", self.root / "prefs.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        no_game = patch.object(self.engine.pc, "game", side_effect=RuntimeError("no game"))
        no_game.start()
        self.addCleanup(no_game.stop)
        self.win = AxisWindow(self.ball, self.engine, self.engine.startup({}))
        self.win.show()
        APP.processEvents()
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.hide)
        self.addCleanup(self.win.shutdown)

    def test_setup_and_missing_game(self):
        s = Setup(self.win)
        s.stage.setText("H7-1")
        s.update_stage()
        s.rate.setCurrentIndex(1)
        s.base.setText("37.5")
        s.apply()
        self.assertEqual(s.options.base, 37.5)
        s.deleteLater()
        with (
            patch.object(self.engine.pc, "game", side_effect=RuntimeError("no game")),
            patch.object(self.engine.pc, "Client") as client,
        ):
            with self.assertRaisesRegex(RuntimeError, "no game"):
                self.win.begin_record(s.options)
        client.assert_not_called()
        self.assertIsNone(self.win.job)
        self.assertTrue(self.win.isVisible())

    def test_session_request_and_cancel_keep_unsaved_plan(self):
        self.win.commit(practice_take(self.engine).plan(), 1)
        before = deepcopy(self.win.plan)
        with (
            patch.object(self.engine.pc, "game", return_value=1234),
            patch("arkdot.session.recording_permission", return_value="需要管理员权限"),
            patch("arkdot.recording.session.Game", return_value=Mock(h=1234)),
            patch("arkdot.recording.session.RecordJob") as job,
            patch("arkdot.session.authorized", return_value=False),
            patch("arkdot.session.DATA", self.root),
            patch("arkdot.session.launch", return_value=False) as start,
        ):
            setup = Setup(self.win)
            self.assertIn("授权", setup.submit.text())
            setup.apply()
            self.win.begin_record(setup.options)
            setup.deleteLater()
            start.assert_called_once()
            job.assert_not_called()
            self.assertEqual(self.win.plan, before)
            self.assertTrue(self.win.dirty)
            self.assertFalse(self.win.recording)
            self.assertIn("取消授权", self.win.status_label.text())
            self.assertEqual(list((self.root / "session").iterdir()), [])

    def test_session_handoff_restores_empty_axis_and_undo_review(self):
        take = practice_take(self.engine)
        self.win.last_take = take
        self.win.commit(take.plan(), 1)
        self.win.commit(dict(take.plan(), actions=[]))
        snapshot = deepcopy(self.win.plan)
        opts = Options("OF-7", None, 99, "local", True)
        with (
            patch("arkdot.session.DATA", self.root),
            patch("arkdot.session.launch", return_value=True) as start,
        ):
            self.assertTrue(app_session.restart_editor(self.win, opts))
            key = start.call_args.kwargs["handoff"]
            path = app_session.handoff_path(key)
            self.assertTrue(path.is_file())
            self.win.last_take = None
            self.win.reset_plan(self.win.saved, None)
            self.assertEqual(app_session.restore_editor(self.win, key), opts)
            self.assertFalse(path.exists())
            self.assertEqual(self.win.plan, snapshot)
            self.assertTrue(self.win.dirty)
            self.assertEqual(self.win.last_take.plan(), take.plan())
            self.win.undo()
            self.assertEqual(self.win.plan, take.plan())
            self.win.redo()
            self.assertEqual(self.win.plan, snapshot)
            with self.assertRaises(ValueError):
                app_session.handoff_path("../prefs")

    def test_record_job_real_sampler_from_press_to_review_and_f9(self):
        # Exercise both worker threads, foreground polling, the strip and
        # F9 completion. No calls to real Windows input or game capture.
        image = panel(HudReader(self.engine), 16, size=1912)
        target = self.engine.plan.project(self.engine.plan.level("OF-7"), 6, 3, True)
        g = Mock()
        g.active.return_value = True
        g.location.side_effect = AssertionError("游戏窗口不应决定录制条位置")
        g.grab.return_value = image
        g.fallback = False
        g.buttons.return_value = (0, 0, 0, 0)
        g.position.side_effect = [(0.38, 0.94), target, target, (target[0] - 0.13, target[1])]
        original = deepcopy(self.win.plan)
        with patch.object(self.win, "review") as review:
            self.win.begin_record(Options("OF-7", None, 99, "local", True), g)
            job = self.win.job
            try:
                wait_for(lambda: job.take.reads > 2)
                for i in range(2):
                    g.buttons.return_value = (1, 0, 0, 0)
                    wait_for(lambda: job.take.start is not None)
                    self.assertEqual(job.sampler.inputs, i + 1)
                    g.buttons.return_value = (0, 0, 0, 0)
                    wait_for(lambda: job.take.start is None)
                wait_for(
                    lambda: "输入 2" in self.win.strip.total.text() and "1 步" in self.win.strip.total.text()
                )
                g.buttons.return_value = (0, 0, 1, 0)
                wait_for(lambda: len(job.take.events) == 2)
                g.buttons.return_value = (0, 0, 0, 1)
                wait_for(lambda: self.win.job is None)
                review.assert_called_once()
                self.assertEqual(self.win.plan, original)
                rows = self.win.last_take.rows
                self.assertEqual([r.action["op"] for r in rows], ["deploy", "wait"])
                self.assertEqual(rows[0].action["tile"], [6, 3])
                self.assertEqual(rows[0].action["face"], "L")
                self.assertIn("pct", rows[0].action["at"])
                self.assertTrue(job.sampler.by_key)
                self.assertEqual(job.sampler.inputs, 3)
            finally:
                if self.win.job:
                    self.win.stop()
                    wait_for(lambda: self.win.job is None)

    def test_review_tweak_undo_and_reload(self):
        take = practice_take(self.engine)
        saved = deepcopy(self.win.plan)
        v = Review(self.win, take)
        v.show()
        APP.processEvents()
        self.assertIn("17 费", v.description.text())
        self.assertIn("增加 1 费", v.next.toolTip())
        v.next.click()
        self.assertEqual(take.rows[0].action["at"], {"dp": 18, "tick": 6})
        QTest.keyClick(v.list, Qt.Key_Left)
        self.assertEqual(take.rows[0].action["at"], {"dp": 17, "tick": 6})
        QTest.keyClick(v.fee, Qt.Key_Right)
        self.assertEqual(take.rows[0].action["at"], {"dp": 18, "tick": 6})
        v.list.item(3).setCheckState(Qt.Unchecked)
        v.apply()
        self.assertEqual(len(v.imported["actions"]), 3)
        self.win.commit(v.imported, v.offset)
        # This synthetic capture has no bound portrait.
        self.assertFalse(self.win.run_btn.isEnabled())
        self.assertTrue(self.win.dirty)
        self.win.undo()
        self.assertEqual(self.win.plan, saved)
        self.win.redo()
        out = self.root / "手打负费.json"
        self.win.save_to(out)
        self.assertEqual(self.engine.load(out), v.imported)
        self.win.list.setCurrentRow(1)
        self.assertIn("负费", self.win.time_info.text())
        old = deepcopy(self.win.plan["actions"][1]["at"])
        self.win.shift_time(1)
        self.assertEqual(self.win.plan["actions"][1]["at"], dict(old, dp=-1))
        v.deleteLater()

    def test_suspended_and_pending_are_editable(self):
        t = BattleTake(self.engine, Options("0-2"))
        t.feed(reading(0, 99))
        t.input("mark", None, 0.001)
        self.win.commit(t.finish().plan())
        self.assertFalse(self.win.run_btn.isEnabled())
        p = self.root / "pending.json"
        self.win.save_to(p)
        self.assertEqual(self.engine.load(p), self.win.plan)
        form = EditAction(self.win, self.win.plan["actions"][0])
        self.assertEqual(form.at.text(), "")
        form.at.setText("F1500")
        self.assertIn("50 秒", form.clock_hint.text())
        form.shift(-1)
        form.apply()
        self.win.apply_action(form.item, 0, True)
        self.assertEqual(self.win.steps[0].frame, 1499)
        self.assertTrue(self.win.run_btn.isEnabled())
        form.deleteLater()

    def test_time_hint_and_shortcuts(self):
        self.win.list.setCurrentRow(2)
        self.assertIn("50 秒", self.win.time_info.text())
        self.assertIn("50 秒", self.win.list.item(2).toolTip())
        self.win.later.click()
        self.assertEqual(self.win.steps[2].frame, 1501)
        self.win.undo()
        self.assertEqual(self.win.steps[2].frame, 1500)
        self.win.list.setCurrentRow(0)
        self.assertIn("16 费", self.win.time_info.text())
        QTest.keyClick(self.win.list, Qt.Key_Right, Qt.ControlModifier)
        self.assertEqual((self.win.steps[0].dp, self.win.steps[0].tick), (17, 6))
        self.assertIn("减少 1 费", self.win.earlier.toolTip())
        self.assertIn("增加 1 费", self.win.later.accessibleName())
        QTest.keyClick(self.win.list, Qt.Key_Left)
        self.assertEqual((self.win.steps[0].dp, self.win.steps[0].tick), (16, 6))
        self.win.later.click()
        QTest.keyClick(self.win.fee, Qt.Key_Right)
        self.assertEqual((self.win.steps[0].dp, self.win.steps[0].tick), (18, 6))
        self.win.earlier.click()
        self.assertEqual((self.win.steps[0].dp, self.win.steps[0].tick), (17, 6))

    def test_visible_fee_buttons_change_only_integer_at_18_plus_17(self):
        from arkdot.plan.timing import pretty

        w = self.win
        doc = practice_take(self.engine).plan()
        action = doc["actions"][0]
        action["at"] = {"dp": 18, "tick": 17}
        action["_dp_delta"] = -2
        before = deepcopy(doc)
        w.commit(doc, 0)
        self.assertEqual((w.earlier.text(), w.later.text()), ("−1 费", "+1 费"))
        for control, dp in ((w.later, 19), (w.earlier, 18), (w.earlier, 17), (w.later, 18)):
            self.assertTrue(control.isVisible() and control.isEnabled())
            QTest.mouseClick(control, Qt.LeftButton)
            APP.processEvents()
            expected = deepcopy(before)
            expected["actions"][0]["at"]["dp"] = dp
            self.assertEqual(w.plan, expected)
            self.assertEqual((w.steps[0].dp, w.steps[0].tick), (dp, 17))
            self.assertEqual(w.fee.when, dict(dp=dp, tick=17))
            self.assertIn(f"{dp} 费", w.time_info.text())
            self.assertIn("17", w.time_info.text())
            self.assertEqual(w.list.item(0).data(Qt.UserRole)[0], f"{dp}+17")
        # A mouse click moves focus onto the button. Arrow keys must still step DP.
        QTest.keyClick(w.later, Qt.Key_Right)
        self.assertEqual(w.fee.when, dict(dp=19, tick=17))
        QTest.keyClick(w.later, Qt.Key_Left)
        self.assertEqual(w.plan, before)
        w.resize(780, 485)
        APP.processEvents()
        self.assertLessEqual(w.time_info.sizeHint().width(), w.time_info.width())
        self.assertGreaterEqual(w.later.height(), 24)

        form = EditAction(w, w.plan["actions"][0])
        self.addCleanup(form.deleteLater)
        form.show()
        APP.processEvents()
        self.assertEqual((form.earlier.text(), form.later.text()), ("−1 费", "+1 费"))
        QTest.mouseClick(form.earlier, Qt.LeftButton)
        self.assertEqual(form.at.text(), "17+17")
        QTest.mouseClick(form.later, Qt.LeftButton)
        self.assertEqual(form.at.text(), "18+17")
        form.reject()
        take = practice_take(self.engine)
        take.rows[0].action["at"] = {"dp": 18, "tick": 17}
        view = Review(w, take)
        self.addCleanup(view.deleteLater)
        view.show()
        APP.processEvents()
        self.assertEqual((view.prev.text(), view.next.text()), ("−1 费", "+1 费"))
        for control, dp in ((view.next, 19), (view.prev, 18)):
            QTest.mouseClick(control, Qt.LeftButton)
            self.assertEqual(pretty(self.engine, view.take.rows[0].action["at"]), f"{dp}+17")
        view.reject()
        self.assertEqual(w.plan, before)

    def test_fee_arrows_keep_dragged_tick_and_preserve_undo(self):
        self.win.commit(practice_take(self.engine).plan(), 0)
        strip = self.win.fee
        QTest.mouseClick(strip, Qt.LeftButton, pos=strip.rect().center())
        dragged = deepcopy(self.win.plan)
        at = dragged["actions"][0]["at"]
        before = len(self.win.undo_stack)
        QTest.keyClick(strip, Qt.Key_Left)
        self.assertEqual(self.win.plan["actions"][0]["at"], dict(at, dp=16))
        self.assertEqual(self.win.plan["actions"][0]["_record"], dragged["actions"][0]["_record"])
        self.assertEqual(len(self.win.undo_stack), before + 1)
        self.win.undo()
        self.assertEqual(self.win.plan, dragged)
        self.win.redo()
        self.assertEqual(strip.when, dict(at, dp=16))
        self.assertIn("16 费", self.win.time_info.text())

    def test_fee_percent_and_limits_in_editor_and_form(self):
        p = practice_take(self.engine).plan()
        p["actions"][0]["at"] = {"dp": 98, "pct": 23.45}
        self.win.commit(p, 0)
        self.win.later.click()
        self.assertEqual(self.win.fee.when, {"dp": 99, "pct": 23.45})
        self.assertFalse(self.win.later.isEnabled())
        before = len(self.win.undo_stack)
        QTest.keyClick(self.win.fee, Qt.Key_Right)
        self.assertEqual(len(self.win.undo_stack), before)
        QTest.keyClick(self.win.fee, Qt.Key_Left)
        self.assertEqual(self.win.fee.when, {"dp": 98, "pct": 23.45})
        form = EditAction(self.win, self.win.plan["actions"][0])
        self.addCleanup(form.deleteLater)
        form.show()
        APP.processEvents()
        form.earlier.click()
        self.assertEqual(form.at.text(), "97+23.45%")
        QTest.keyClick(form.fee, Qt.Key_Left)
        self.assertEqual(form.at.text(), "96+23.45%")
        form.at.setText("-99+3")
        self.assertFalse(form.earlier.isEnabled())
        form.at.setText("-1+57")
        form.later.click()
        self.assertEqual(form.at.text(), "0+29")
        self.assertEqual(form.fee.maximum, 29)
        form.at.setText("0+9")
        form.at.setCursorPosition(2)
        QTest.keyClick(form.at, Qt.Key_Left)
        self.assertEqual(form.at.cursorPosition(), 1)
        self.assertEqual(form.at.text(), "0+9")
        form.reject()

    def test_fee_drag_is_one_undo_and_keeps_source(self):
        self.win.commit(practice_take(self.engine).plan())
        self.win.list.setCurrentRow(1)
        APP.processEvents()
        strip = self.win.fee
        self.assertTrue(strip.isVisible())
        original = deepcopy(self.win.plan)
        before = len(self.win.undo_stack)
        pt = strip.rect().center()
        QTest.mousePress(strip, Qt.LeftButton, pos=pt)
        pt.setX(strip.width() - 6)
        QTest.mouseMove(strip, pt)
        QTest.mouseRelease(strip, Qt.LeftButton, pos=pt)
        self.assertEqual(len(self.win.undo_stack), before + 1)
        self.assertEqual(self.win.steps[1].tick, 59)
        self.assertEqual(self.win.plan["actions"][1]["_record"], original["actions"][1]["_record"])
        self.win.undo()
        self.assertEqual(self.win.plan, original)
        form = EditAction(self.win, self.win.plan["actions"][1])
        form.at.setText("16+20%")
        self.assertTrue(form.fee.percent)
        form.at.setText("F1500")
        self.assertIsNone(form.fee.when)
        form.deleteLater()

    def test_adjust_following_after_insert_and_reload(self):
        from arkdot.editor.forms import ChangeAfter
        from arkdot.battle.replay import compile_replay

        w = self.win
        plan = {
            "stage": "OF-7",
            "cycle": 30,
            "actions": [
                dict(op="wait", at=dict(dp=14, tick=15)),
                dict(op="wait", at=dict(dp=11, tick=14), _record=dict(dp=11, period=30)),
                dict(op="pulse"),
                dict(op="wait", at=dict(dp=18, pct=24.5)),
            ],
        }
        before = deepcopy(plan)
        w.commit(plan, 0)
        d = EditAction(w, kind="deploy", tile=(7, 3), name="风笛")
        self.addCleanup(d.deleteLater)
        d.at.setText("12+5")
        d.change.input.setText("-12")
        self.assertIn("2 步", d.change.info.text())
        self.assertIn("11+14 → -1+28", d.change.info.text())
        self.assertEqual(w.plan, before)
        d.apply()
        w.apply_action(d.item, 1)
        shifted = deepcopy(w.plan)
        self.assertEqual(shifted["actions"][0], before["actions"][0])
        self.assertEqual(shifted["actions"][1]["at"], dict(dp=12, tick=5))
        self.assertEqual(shifted["actions"][2]["at"], dict(dp=-1, tick=28))
        self.assertEqual(shifted["actions"][2]["_record"], dict(dp=11, period=30))
        self.assertEqual(shifted["actions"][3], {"op": "pulse"})
        self.assertEqual(shifted["actions"][4]["at"], dict(dp=6, pct=24.5))
        self.assertEqual(compile_replay(w.plan, native=True)[2].step.dp, -1)
        self.assertIn("-12", w.change_btn.text())
        self.assertEqual(w.suggest_time(), "0+5")
        self.assertIn("-12", w.list.item(1).data(Qt.UserRole)[2])
        w.undo()
        self.assertEqual(w.plan, before)
        w.redo()
        path = self.root / "费用变化.json"
        w.save_to(path)
        saved = self.engine.load(path)
        self.assertEqual(saved, shifted)
        w.reset_plan(saved, path)
        w.list.setCurrentRow(1)
        adjuster = ChangeAfter(w)
        self.addCleanup(adjuster.deleteLater)
        self.assertEqual(adjuster.change.input.text(), "-12")
        adjuster.change.input.setText("-10")
        self.assertIn("+2 费", adjuster.change.info.text())
        adjuster.apply()
        w.apply_action(adjuster.item, 1, True)
        self.assertEqual(w.plan["actions"][2]["at"], dict(dp=1, tick=14))
        self.assertEqual(w.plan["actions"][4]["at"], dict(dp=8, pct=24.5))
        w.remove()
        self.assertEqual(w.plan, before)
        self.assertEqual(plan, before)

    def test_fee_change_review_and_exclusion(self):
        take = practice_take(self.engine)
        v = Review(self.win, take)
        self.addCleanup(v.deleteLater)
        a = dict(take.rows[0].action, _dp_delta=5)
        original = deepcopy(take.plan())
        with patch("arkdot.recording.panel.EditAction") as form:
            form.return_value.item = a
            form.return_value.exec.return_value = True
            v.edit()
        self.assertEqual(take.rows[1].action["at"]["dp"], 3)
        self.assertEqual(take.rows[3].action["at"]["dp"], 10)
        v.list.item(0).setCheckState(Qt.Unchecked)
        self.assertEqual(take.plan()["actions"], original["actions"][1:])
        v.list.item(0).setCheckState(Qt.Checked)
        self.assertEqual(take.rows[1].action["at"]["dp"], 3)
        v.apply()
        self.assertEqual(v.imported["actions"][3]["at"]["dp"], 10)

    def test_fee_adjustment_validation_reorder_duplicate(self):
        from arkdot.plan.fees import edit_rows, parse_delta, with_delta

        w = self.win
        items = [dict(op="wait", at=dict(dp=dp, tick=4)) for dp in (5, 10, 15)]
        w.commit(dict(stage="OF-7", cycle=30, actions=items), 0)
        w.apply_action(with_delta(items[0], -3), 0, True)
        w.apply_action(with_delta(w.plan["actions"][1], 2), 1, True)
        self.assertEqual([a["at"]["dp"] for a in w.plan["actions"]], [5, 7, 14])
        saved = deepcopy(w.plan)
        w.move_action(-1)
        self.assertEqual([a["at"]["dp"] for a in w.plan["actions"]], [10, 7, 14])
        w.move_action(1)
        self.assertEqual(w.plan, saved)
        w.duplicate()
        self.assertEqual(w.plan["actions"][-1]["at"]["dp"], 16)
        w.remove()
        self.assertEqual(w.plan, saved)
        with self.assertRaisesRegex(ValueError, "超出范围"):
            edit_rows(self.engine, w.plan, 0, with_delta(items[0], 90), replacing=True)
        self.assertEqual(w.plan, saved)
        for invalid in ("+", "--1", "0.5", "100", "-100", "F80"):
            with self.assertRaises(ValueError):
                parse_delta(invalid)
        self.assertEqual([parse_delta(s) for s in ("", "−8", " +5 ", "0")], [0, -8, 5, 0])

    def test_fee_change_respects_non_dp_and_restores_long_bar(self):
        from arkdot.plan.fees import edit_rows

        items = [
            dict(op="wait", at=t)
            for t in (105, dict(cd=123), dict(seconds=5, tick=29), None, dict(dp=-1, tick=48))
        ]
        items.extend([{"op": "pulse"}, [dict(dp=16, pct=23.1), "wait"]])
        baseline = deepcopy(items)
        plan = dict(stage="OF-7", cycle=30, actions=items)
        row = dict(op="wait", at=dict(dp=3, tick=3), _dp_delta=1)
        self.assertEqual(edit_rows(self.engine, plan, 0, row), (1, 2))
        self.assertEqual(items[1:5], baseline[:4])
        self.assertEqual(items[5]["at"], dict(dp=0, tick=24))
        self.assertEqual(items[-1][0], dict(dp=17, pct=23.1))
        edit_rows(self.engine, plan, 0, None, replacing=True)
        self.assertEqual(items, baseline)

    def test_bulk_shift_roundtrips_all_signed_ticks_and_percentages(self):
        from arkdot.plan.fees import edit_rows

        for cycle in (30, 45, 60, 180):
            rows = [dict(op="wait", at=dict(dp=-1, tick=t)) for t in range(cycle * 2)]
            rows += [dict(op="wait", at=dict(dp=-1, pct=77.75))]
            original = deepcopy(rows)
            plan = dict(stage="OF-7", cycle=cycle, actions=rows)
            edit_rows(self.engine, plan, 0, dict(op="wait", at=dict(dp=6, tick=4), _dp_delta=5))
            self.assertEqual(rows[-1]["at"], dict(dp=4, pct=77.75))
            for i, r in enumerate(rows[1:-1]):
                self.assertEqual(r["at"]["dp"], 4)
                self.assertLess(r["at"]["tick"], cycle)
                self.assertLessEqual(abs(r["at"]["tick"] * 2 - i), 1)
            edit_rows(self.engine, plan, 0, None, replacing=True)
            self.assertEqual(rows, original)

    def test_minus_one_tick_48_reaches_live_planner(self):
        from arkdot.battle.replay import compile_replay
        from tests.test_assist import opening

        plan = opening()
        plan["actions"].append(dict(op="retreat", name="可露希尔", tile=[8, 2], at=dict(dp=-1, tick=48)))
        w = self.win
        w.commit(plan, 4)
        self.assertEqual(w.fee.maximum, 59)
        self.assertIn("负费半速", w.time_info.text())
        self.assertFalse(w.list.item(4).data(Qt.UserRole)[3])
        self.assertTrue(w.flexible and w.run_btn.isEnabled() and w.resume_btn.isEnabled())
        for i in (None, 4):
            doc, message = self.engine.preflight(plan, i)
            self.assertIn("60 刻度", message)
            live = compile_replay(doc, native=True)[-1]
            self.assertEqual((live.step.dp, live.step.tick), (-1, 48))
            self.assertEqual(live.distance(reading(0, 0, 0)), -12)
            self.assertEqual(live.distance(reading(0, 0, 6)), -18)
        self.assertEqual(compile_replay(plan)[4].step.dp, -1)
        plan = deepcopy(plan)
        plan["actions"][4]["at"] = {"dp": -1, "pct": 80}
        self.assertEqual(compile_replay(plan)[4].step.pct, 80)
        for bad in (dict(dp=-1, tick=60), dict(dp=-100, tick=0), dict(dp=-1, pct=True), dict(dp=-1, pct=100)):
            plan["actions"][4]["at"] = bad
            with self.assertRaises(ValueError):
                compile_replay(plan, native=True)

    def test_local_reference(self):
        r = Reference(self.win, "可露希尔", pick=True)
        self.assertIn("费用下限 -5", r.body.toPlainText())
        self.assertIn("潜能 3 后 -6", r.body.toPlainText())
        r.find.setText("忍冬")
        self.assertIn("15%", r.body.toPlainText())
        r.select()
        self.assertEqual(r.chosen, "忍冬")
        r.deleteLater()

    def test_no_regeneration_stage_and_switch_back(self):
        with patch.object(self.engine.ruler, "economy", return_value=(10, 29999970, 999)) as economy:
            setup = Setup(self.win)
            self.assertEqual(setup.rate.currentData(), "none")
            self.assertEqual(setup.cap.text(), "99")
            economy.return_value = (10, 60, 50)
            setup.stage.setText("1-7")
            setup.update_stage()
            self.assertEqual(setup.rate.currentData(), "auto")
            self.assertEqual(setup.cap.text(), "50")
            setup.apply()
            self.assertEqual(setup.options.base, 60)
            setup.deleteLater()

    def assert_docked(self, strip, area=None):
        APP.processEvents()
        ball = self.ball.geometry()
        rect = strip.geometry()
        area = area or self.ball.screen().availableGeometry()
        self.assertTrue(strip.isVisible() and self.ball.isVisible())
        self.assertTrue(area.contains(rect) and area.contains(ball), (area, rect, ball))
        self.assertEqual(rect.right() + 1 + strip.GAP, ball.left())
        self.assertEqual(rect.center().y(), ball.center().y())
        self.assertGreaterEqual(
            strip.readout.width(), strip.readout.fontMetrics().horizontalAdvance(strip.readout.text())
        )
        self.assertTrue(strip.finish.isVisible())
        self.assertGreaterEqual(strip.finish.height(), 26)

    def recording_strip(self, pos):
        original = self.ball.pos()
        original_options = deepcopy(self.ball.options)
        self.addCleanup(setattr, self.ball, "options", original_options)
        self.addCleanup(self.ball.move, original)
        self.ball.move(pos)
        strip = RecordStrip(self.win)
        strip.show()
        self.addCleanup(strip.deleteLater)
        self.addCleanup(strip.close)
        return strip

    def test_strip_follows_ball_stays_expanded_and_translucent(self):
        area = self.ball.screen().availableGeometry()
        strip = self.recording_strip(QPoint(area.right() - 80, area.center().y()))
        self.assertTrue(strip.windowFlags() & Qt.WindowDoesNotAcceptFocus)
        self.assert_docked(strip)
        anchor = self.ball.pos()
        first_width = strip.width()
        for text in (
            "常速  ·  23 费 74%  ·  约 30.0 帧/费",
            "子弹时间  ·  99 费 100%  ·  约 180.0 帧/费",
            "暂停",
            "已挂起  ·  请切回游戏",
            "正在核对操作和头像",
        ):
            strip.set_status(text, 123, 456)
            self.assert_docked(strip)
            self.assertEqual(self.ball.pos(), anchor)
            self.assertEqual(strip.readout.text(), text)
            self.assertGreaterEqual(strip.width(), first_width)
            first_width = strip.width()
        self.assertEqual(strip.grab().toImage().pixelColor(111, 5).alpha(), strip.ALPHA)
        self.assertLess(strip.ALPHA, 180)
        self.ball.move(anchor - QPoint(65, 90))
        self.assert_docked(strip)
        QTest.mouseClick(self.ball, Qt.LeftButton)
        self.assertIsNone(self.ball.panel)
        self.assert_docked(strip)

    def test_strip_left_edge_is_temporary_and_drag_persists(self):
        area = self.ball.screen().availableGeometry()
        home = area.topLeft() + QPoint(8, 11)
        strip = self.recording_strip(home)
        self.assert_docked(strip)
        self.assertGreater(self.ball.x(), home.x())
        self.assertNotIn("position", appdata.preferences())
        strip.close()
        self.assertEqual(self.ball.pos(), home)
        strip = self.recording_strip(home)
        for handle in (self.ball, strip.readout, strip):
            before = self.ball.pos()
            pt = handle.rect().center()
            delta = QPoint(13, 11)
            QTest.mousePress(handle, Qt.LeftButton, pos=pt)
            QTest.mouseMove(handle, pt + delta)
            QTest.mouseRelease(handle, Qt.LeftButton, pos=pt)
            self.assertEqual(self.ball.pos(), before + delta)
            self.assert_docked(strip)
        moved = self.ball.pos()
        strip.close()
        self.assertEqual(self.ball.pos(), moved)
        self.assertEqual(appdata.preferences()["position"], [moved.x(), moved.y()])
        QTest.mouseClick(self.ball, Qt.LeftButton)
        self.assertIsNotNone(self.ball.panel)
        self.ball.close_panel()

    def test_strip_negative_monitor_and_narrow_work_area(self):
        strip = self.recording_strip(QPoint(550, 25))
        for area in [QRect(-1660, -135, 1600, 960), QRect(-340, 20, 340, 300)]:
            monitor = Mock()
            monitor.availableGeometry.return_value = area
            with patch.object(QApplication, "screenAt", return_value=monitor):
                for point in (area.bottomLeft(), area.topRight()):
                    strip.dock(point)
                    strip.set_status("选择方向  ·  19 费 80%  ·  约 30.0 帧/费", 1, 4)
                    self.assert_docked(strip, area)

    def test_background_start_stop_does_not_send_inputs(self):
        image = panel(HudReader(self.engine), 16, size=1280)

        class Demo:
            sampled = False

            def active(self):
                return True

            def grab(self):
                self.sampled = True
                return image

            def buttons(self):
                return (False, False, False, False)

        g = Demo()
        with patch.object(self.engine.pc, "Client") as client, patch.object(self.win, "review") as review:
            self.win.begin_record(Options("0-2", 30), g)
            try:
                wait_for(lambda: self.win.job.take.reads > 2)
                self.assertTrue(g.sampled)
                self.assertTrue(self.win.recording)
                self.assert_docked(self.win.strip)
                self.assertFalse(self.win.ensure_ready())
                self.assertEqual(self.win.job.take.latest.dp, 16)
            finally:
                QTest.mouseClick(self.win.strip.finish, Qt.LeftButton)
                wait_for(lambda: self.win.job is None)
            self.assertFalse(self.win.recording)
            self.assertTrue(self.win.isVisible())
            self.assertTrue(self.ball.isVisible())
            review.assert_not_called()
            client.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
