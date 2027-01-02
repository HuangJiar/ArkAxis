"""Exercise in-battle one-row sessions with mock input, offscreen Qt and OF-7 captures."""

import tempfile
import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from arkdot import appdata
import arkdot.engine.live as axis_live
from arkdot.assist.job import last_cursor
from arkdot.assist.panel import AssistDialog
from arkdot.assist.controller import Assistant, Controls
from arkdot.battle.clock import Mode
from arkdot.battle.replay import compile_replay
from arkdot.assist.timing import input_text, parse_time, paused_time, retimed
from tests.test_app import APP, MAA, Axis, AxisWindow, FloatingBall, QTest, Qt, wait_for
from tests.test_assist import opening
from tests.test_battle import wait_plan
from tests.test_recording import reading


def options(index=0):
    return dict(
        window=42,
        pid=17,
        index=index,
        policy="exact",
        automatic=False,
        writable=True,
        stepwise=True,
        follow=False,
        native=True,
    )


def waits():
    doc = wait_plan(18, 17)
    doc["pause_end"] = False
    doc["actions"] *= 2
    return doc


class StepLogic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Axis(MAA, {})

    def setUp(self):
        self.current = reading(0, 18, 17, Mode(1, True))
        self.io = Mock(h=42, pid=17, write=True)
        self.io.grab.side_effect = lambda active: self.current
        self.log, self.hints, self.positions = [], [], []
        self.save = Mock()
        self.controls = Controls()
        self.fg = 42
        for name, behavior in (
            ("pc.gui.GetForegroundWindow", lambda: self.fg),
            ("arkdot.assist.controller.read_hud", lambda im: im),
            ("arkdot.assist.timing.read_hud", lambda im: im),
            ("arkdot.battle.replay.read_hud", lambda im: im),
        ):
            p = patch(name, side_effect=behavior)
            p.start()
            self.addCleanup(p.stop)
        p = patch("arkdot.assist.controller.Pointer")
        self.pointer = p.start()
        self.addCleanup(p.stop)
        k = patch("arkdot.assist.native.BattleKeys")
        self.keys = k.start().return_value
        self.addCleanup(k.stop)

    def create(self, plan=None, index=0, **changes):
        plan = plan or waits()
        targets = compile_replay(plan, native=True, stepwise=True)
        opts = dict(options(index), **changes)
        return Assistant(
            self.io,
            plan,
            targets,
            self.log.append,
            opts,
            self.controls,
            self.hints.append,
            self.positions.append,
            self.engine,
            self.save,
        )

    def test_input_validation_and_signed_cycles(self):
        for text, want in [
            ("18", dict(dp=18, tick=0)),
            (" 18 + 17 ", dict(dp=18, tick=17)),
            ("−1＋48", dict(dp=-1, tick=48)),
            ("16+33.4％", dict(dp=16, pct=33.4)),
        ]:
            self.assertEqual(parse_time(text, 30), want)
        self.assertEqual(parse_time("-1+89", 45), dict(dp=-1, tick=89))
        for text in (
            "F1500",
            "not a time",
            "CD9.5",
            "-1+60",
            "0+30",
            "1+100%",
            "2+-1",
            "12+1.5",
            "-100",
            "99+",
        ):
            with self.assertRaises(ValueError, msg=text):
                parse_time(text, 30)

    def test_draft_is_editable_but_cannot_execute_without_time(self):
        doc = waits()
        doc["actions"][0] = dict(op="wait", at=None)
        with self.assertRaises(ValueError):
            compile_replay(doc, native=True)
        s = self.create(doc)
        self.controls.send("toggle")
        s.manual_frame(True)
        self.assertFalse(self.controls.automatic)
        self.pointer.assert_not_called()
        self.assertEqual(self.hints[-1].time_input, "")
        self.controls.send("capture")
        s.manual_frame(True)
        self.assertEqual(input_text(s.cursor.original), "18+17")
        self.assertEqual(compile_replay(doc, native=True)[0].when, dict(dp=18, tick=17))
        self.assertEqual(self.positions, [])

    def test_typed_edit_when_game_loses_focus_uses_one_slot(self):
        doc = opening()
        doc["actions"][1].update(_dp_delta=-2, _dp_long_tick=19)
        before = deepcopy(doc)
        s = self.create(doc, 1, follow=False, automatic=True, policy="late")
        self.assertFalse(self.controls.automatic)
        self.assertIsNone(s.follower)
        self.assertTrue(self.controls.send("edit", 1))
        self.assertFalse(self.controls.send("next"))
        self.assertFalse(self.controls.send("toggle"))
        s.manual_frame(False)
        self.assertFalse(self.controls.finish_edit(0, "22+12"))
        self.assertTrue(self.controls.finish_edit(1, "-1+48"))
        self.assertFalse(self.controls.send("capture"))
        s.manual_frame(False)
        self.io.grab.assert_not_called()
        self.pointer.assert_not_called()
        self.assertEqual(s.cursor.index, 1)
        self.assertEqual(s.cursor.current.when, dict(dp=-1, tick=48))
        self.assertEqual((s.cursor.current.step.dp, s.cursor.current.step.tick), (-1, 48))
        before["actions"][1]["at"] = dict(dp=-1, tick=48)
        before["actions"][1].pop("_dp_long_tick")
        self.assertEqual(doc, before)
        self.save.assert_called_once_with(before)
        self.controls.send("next")
        s.manual_frame(True)
        self.assertFalse(self.controls.send("capture", 1))
        self.assertEqual(s.cursor.index, 2)
        self.controls.send("back")
        s.manual_frame(True)
        self.assertEqual(input_text(s.cursor.current), "-1+48")
        self.assertEqual(self.positions, [2, 1])

    def test_compact_row_and_percent_captured_without_shifting_tail(self):
        doc = waits()
        doc["actions"][0] = [dict(dp=1, pct=12), "wait"]
        before = deepcopy(doc)
        s = self.create(doc)
        self.controls.send("capture")
        s.manual_frame(True)
        self.assertEqual(doc["actions"][0], [dict(dp=18, pct=self.current.percent), "wait"])
        self.assertEqual(before["actions"][1], doc["actions"][1])
        self.assertFalse(self.controls.automatic)
        self.assertEqual(s.cursor.offset, 0)
        self.assertEqual(self.io.grab.call_count, 3)
        self.assertTrue(all(not c.args[0] for c in self.io.grab.call_args_list))
        self.assertEqual(retimed(doc, 0, before["actions"][0][0]), before)

    def test_running_aiming_cap_stale_background_or_unstable_read_never_overwrite(self):
        s = self.create()
        before = deepcopy(s.plan)
        r = self.current
        for bad in (
            None,
            replace(r, mode=Mode(1, False)),
            replace(r, mode=Mode(2, None)),
            replace(r, mode=Mode(0.2, True, True)),
            replace(r, pixels=None),
            replace(r, dp=99, pixels=None, capped=True),
        ):
            self.current = bad
            self.controls.send("capture")
            s.manual_frame(True)
            self.assertTrue(s.note)
        self.current = r
        self.controls.send("capture")
        s.manual_frame(False)
        self.io.grab.side_effect = [r, replace(r, pixels=18), r]
        self.controls.send("capture")
        s.manual_frame(True)
        self.assertIn("变化", s.note)
        self.assertEqual(s.plan, before)
        self.save.assert_not_called()
        self.pointer.assert_not_called()
        self.assertEqual(s.cursor.index, 0)

    def test_no_drift_on_missed_row_and_failure_does_not_advance(self):
        s = self.create(wait_plan(12, 5))
        self.controls.send("toggle")
        s.manual_frame(True)
        with self.assertRaisesRegex(ValueError, "F3"):
            s.execute()
        s.hand_back()
        self.assertEqual(s.cursor.offset, 0)
        self.assertEqual(s.cursor.index, 0)
        self.controls.send("capture")
        s.manual_frame(True)
        self.assertEqual(s.cursor.original.when, dict(dp=18, tick=17))
        self.controls.send("toggle")
        s.manual_frame(True)
        with patch.object(s, "perform", side_effect=RuntimeError("部署未确认")):
            with self.assertRaisesRegex(RuntimeError, "部署未确认"):
                s.execute()
        self.assertEqual(s.cursor.index, 0)
        self.keys.tap.assert_not_called()

    def test_mixed_actions_respect_each_confirmed_time_and_manual_advance(self):
        doc = opening()
        doc["actions"][-1] = dict(op="retreat", name="可露希尔", tile=[8, 2], at=dict(dp=4, tick=1))
        original = deepcopy(doc)
        s = self.create(doc)
        self.current = reading(0, 17, 9, Mode(1, True))
        actual = []

        def perform(target, *extra):
            actual.append((target.step.kind, input_text(target)))
            # Include a spend and a refund. Neither is a command to advance.
            dp, tick = [(3, 7), (3, 8), (8, 5), (12, 4)][len(actual) - 1]
            self.current = reading(0, dp, tick, Mode(1, True))

        history = []

        def handle(info):
            if info.auto or info.index == 4:
                return
            token = (info.index, info.time_input)
            if token in history:
                return
            history.append(token)
            if token == (1, "3+9"):
                self.assertTrue(self.controls.send("edit", 1))
                self.assertTrue(self.controls.finish_edit(1, "3+7"))
            elif token == (2, "3+12"):
                self.current = reading(1, 4, 2, Mode(1, True))
                self.assertTrue(self.controls.send("capture", 2))
            elif token == (3, "4+1"):
                self.assertTrue(self.controls.send("capture", 3))
            else:
                self.assertTrue(self.controls.send("toggle", info.index))

        s.publish = handle
        with (
            patch.object(s, "origin"),
            patch("arkdot.assist.native.NativePlay.cooling", return_value=None),
            patch("arkdot.assist.native.NativePlay.activate", side_effect=perform),
            patch("arkdot.assist.native.NativePlay.deploy", side_effect=perform),
        ):
            self.assertTrue(s.run())
        self.assertEqual(actual, [("deploy", "17+9"), ("deploy", "3+7"), ("skill", "4+2"), ("retreat", "8+5")])
        self.assertEqual(self.positions, [0, 1, 2, 3, 4])
        self.assertEqual(len(history), 7)
        self.assertEqual(self.save.call_count, 3)
        self.assertEqual(original["actions"][0], doc["actions"][0])
        self.assertEqual(s.cursor.offset, 0)
        self.keys.tap.assert_not_called()

    def test_first_f2_cannot_linger_while_focus_is_elsewhere(self):
        s = self.create()
        self.controls.send("toggle")
        s.manual_frame(True)
        self.assertTrue(self.controls.automatic)
        self.fg = 87

        def stop(info):
            if "失去焦点" in info.warning:
                self.controls.send("stop")

        s.publish = stop
        self.assertFalse(s.run())
        self.assertFalse(self.controls.automatic)
        self.assertEqual(s.cursor.index, 0)
        self.pointer.assert_not_called()

    def test_two_f2_edges_required_even_at_identical_times_and_pause_end_false(self):
        s = self.create()
        transitions = []

        def publish(info):
            self.hints.append(info)
            if not info.auto and info.index < 2 and info.index not in transitions:
                transitions.append(info.index)
                self.controls.send("toggle")

        s.publish = publish
        with patch.object(s, "perform", wraps=s.perform) as act:
            self.assertTrue(s.run())
        self.assertEqual(transitions, [0, 1])
        self.assertEqual(self.positions, [0, 1, 2])
        self.assertEqual(act.call_count, 2)
        self.assertEqual(self.pointer.call_count, 2)
        self.assertFalse(s.armed)
        self.keys.tap.assert_not_called()
        self.keys.pair.assert_not_called()

    def test_nudge_reports_real_delta_without_changing_row_or_time(self):
        s = self.create()
        original = deepcopy(s.plan)

        def pair(ms):
            self.current = reading(1, 18, 20, Mode(1, True))
            return float(ms)

        self.keys.pair.side_effect = pair
        self.assertTrue(self.controls.send("nudge"))
        self.assertFalse(self.controls.send("capture"))

        def on_hint(info):
            if "变化 +3 格" in info.warning:
                self.controls.send("stop")

        s.publish = on_hint
        self.assertFalse(s.run())
        self.keys.pair.assert_called_once_with(32)
        self.keys.tap.assert_not_called()
        self.assertEqual(self.positions, [0])
        self.assertEqual(s.plan, original)
        self.save.assert_not_called()
        self.assertFalse(s.armed)

    def test_nudge_guard_before_any_input_and_no_hidden_start(self):
        s = self.create()
        for mode in [Mode(2, True), Mode(0.2, True), Mode(1, True, True)]:
            self.current = replace(self.current, mode=mode)
            self.controls.send("nudge")
            s.manual_frame(True)
            with self.assertRaisesRegex(RuntimeError, "常速"):
                s.execute()
            s.hand_back()
            self.assertFalse(s.nudging)
        self.controls.send("nudge")
        self.controls.send("toggle")
        s.manual_frame(True)
        self.keys.pair.assert_not_called()
        self.keys.tap.assert_not_called()
        self.assertFalse(self.controls.automatic)

    def test_function_keys_only_fire_on_fresh_edges_in_the_foreground(self):
        self.create()
        fake = Mock()
        events = [
            (42, {0x72}),
            (42, set()),
            (42, {0x72}),
            (42, {0x72}),
            (85, set()),
            (42, {0x74}),
            (42, set()),
            (42, {0x74}),
            (42, set()),
            (42, {0x70}),
            (42, {0x70}),
            (42, set()),
            (42, {0x71}),
            (42, set()),
            (42, {0x77, 0x78}),
            (42, set()),
            (42, {0x73, 0x12}),
            (42, set()),
            (42, {0x73}),
        ]

        def foreground():
            h, held = events.pop(0)
            fake.key.side_effect = lambda vk: vk in held
            return h

        fake.gui.GetForegroundWindow.side_effect = foreground
        calls = []

        def handle(action):
            calls.append(action)
            if action == "quit":
                self.controls.closed.set()

        with patch.object(self.controls, "send", side_effect=handle):
            self.controls.listen(self.io, fake)
        self.assertEqual(calls, ["sample", "nudge", "mode", "toggle", "quit"])

    def test_edit_preserved_when_exclusive_fullscreen_temporarily_minimizes(self):
        s = self.create()
        self.fg = 84
        self.controls.send("edit", 0)
        self.controls.finish_edit(0, "11+10")

        def changed(info):
            if info.time_input == "11+10":
                self.controls.send("stop")

        s.publish = changed
        with patch("pc.gui.IsIconic", return_value=True):
            self.assertFalse(s.run())
        self.io.check.assert_not_called()
        self.io.grab.assert_not_called()
        self.pointer.assert_not_called()
        self.assertEqual(s.cursor.current.when, dict(dp=11, tick=10))

    def test_loading_focus_gap_rechecks_window_and_never_restarts_formation(self):
        s = self.create(formation=dict(window=42, pid=17))
        self.controls.send("toggle")
        s.manual_frame(True)
        foreground = iter([87, 42, 87, 87, 42, 42])
        with (
            patch("arkdot.assist.controller.Trial") as trial,
            patch("pc.gui.GetForegroundWindow", side_effect=lambda: next(foreground, 42)),
        ):
            s.enter()
            self.addCleanup(s.native.close)
            trial.return_value.start.assert_called_once()
        self.assertTrue(self.controls.automatic)
        self.assertTrue(any("等待游戏回到前台" in h.status for h in self.hints))
        self.assertTrue(any("短暂失焦" in msg for msg in self.log))
        self.assertEqual([c.args[0] for c in self.io.grab.call_args_list[:2]], [False, False])
        self.keys.tap.assert_not_called()

    def test_loading_focus_timeout_or_f2_never_operates_on_background(self):
        import pc

        s = self.create()
        self.fg = 87
        with patch("arkdot.assist.controller.time.monotonic", side_effect=[0, 0, 0, 0, 2, 2]):
            with self.assertRaisesRegex(InterruptedError, "离开前台"):
                s.opening_frame(lambda r: True)
        self.controls.send("toggle")
        s.step_request(True)
        self.controls.send("toggle")

        def checked():
            if self.io.cancel():
                raise pc.EmergencyStop()

        self.io.check.side_effect = checked
        with self.assertRaises(pc.EmergencyStop):
            s.opening_frame(lambda r: True)
        self.io.grab.assert_not_called()
        self.pointer.assert_not_called()
        self.keys.tap.assert_not_called()

    def test_f1_switches_direction_without_starting_f2_runs_until_end(self):
        doc = waits()
        doc["pause_end"] = True
        s = self.create(doc)
        self.controls.send("mode")
        s.manual_frame(True)
        self.assertTrue(self.hints[-1].continuous)
        self.assertFalse(self.controls.automatic)
        self.assertEqual(s.cursor.index, 0)
        self.pointer.assert_not_called()
        self.controls.send("toggle")
        with patch.object(s, "perform", wraps=s.perform) as act:
            self.assertTrue(s.run())
        self.assertEqual(self.positions, [0, 1, 2])
        self.assertEqual(act.call_count, 2)
        self.assertEqual(self.pointer.call_count, 1)
        self.keys.tap.assert_not_called()

    def test_f1_inside_action_ends_continuous_run_at_verified_boundary(self):
        s = self.create()
        self.controls.send("mode")
        self.controls.send("toggle")

        def action(target):
            self.assertTrue(self.controls.automatic)
            self.controls.send("mode")
            self.assertTrue(self.controls.automatic)

        def on_status(info):
            if not info.auto and info.index == 1:
                self.controls.send("stop")

        s.publish = on_status
        with patch.object(s, "perform", side_effect=action) as act:
            self.assertFalse(s.run())
        self.assertEqual(act.call_count, 1)
        self.assertEqual(self.positions, [0, 1])
        self.assertFalse(self.controls.continuous)
        self.assertFalse(self.controls.automatic)

    def test_continuous_mode_never_executes_a_draft_or_untimed_row(self):
        plan = waits()
        plan["actions"][1] = dict(op="wait", at=None)
        s = self.create(plan)
        self.controls.send("mode")
        self.controls.send("toggle")

        def status(info):
            if not info.auto and info.index == 1 and "F3" in info.warning:
                self.controls.send("stop")

        s.publish = status
        with patch.object(s, "perform", wraps=s.perform) as act:
            self.assertFalse(s.run())
        self.assertEqual(act.call_count, 1)
        self.assertTrue(self.controls.continuous)
        self.assertEqual(s.cursor.index, 1)
        self.keys.tap.assert_not_called()

    def test_f3_running_or_bullet_time_takes_first_frame_and_never_advances(self):
        s = self.create()
        for speed, tick in [(1, 0), (2, 17), (0.2, 23)]:
            self.current = reading(1, 14, tick, Mode(speed, False))
            self.controls.send("sample")
            s.manual_frame(True)
            self.assertEqual(s.cursor.current.when, dict(dp=14, tick=tick))
            self.assertFalse(self.controls.automatic)
            self.assertEqual(s.cursor.index, 0)
        self.assertEqual(s.targets[1].when, dict(dp=18, tick=17))
        self.assertTrue(all(not c.args[0] for c in self.io.grab.call_args_list))
        self.pointer.assert_not_called()
        self.keys.tap.assert_not_called()

    def suspended_session(self):
        from arkdot.assist.native import NativePlay
        import time

        s = self.create(wait_plan(18, 10))
        self.controls.send("toggle")
        s.manual_frame(True)
        s.pointer = self.pointer.return_value
        s.scale = 1
        s.armed = True
        s.deadline = time.monotonic() + 60
        s.native = NativePlay(s)
        self.addCleanup(s.native.close)
        s.native.read = Mock(return_value=(None, reading(0, 18, 0, Mode(1, True))))
        s.native.live = Mock(
            side_effect=[
                (None, reading(0, 18, 0, Mode(1, False))),
                (None, reading(0, 18, 3, Mode(1, True))),
            ]
        )
        return s

    def test_hud_manual_pause_preserves_ownership_and_deadline_until_resume(self):
        s = self.suspended_session()
        original_deadline = s.deadline
        frozen = reading(0, 18, 3, Mode(1, True))
        resumed = reading(0, 18, 8, Mode(1, False))
        done = reading(0, 18, 10, Mode(1, True))
        self.io.grab.side_effect = [frozen] * 7 + [resumed]
        s.native.freeze = Mock(return_value=(None, done))
        with patch("pc.key", return_value=False):
            self.assertEqual(s.native.seek(s.cursor.original, 0), (None, done))
        self.keys.tap.assert_called_once_with("space")
        self.keys.pair.assert_not_called()
        self.assertGreater(s.deadline - original_deadline, 0.06)
        self.assertTrue(self.controls.automatic)
        self.assertTrue(any("手动暂停" in h.status and h.auto for h in self.hints))
        self.assertTrue(any("手动恢复" in l for l in self.log))
        self.assertTrue(all(not c.args[0] for c in self.io.grab.call_args_list))
        self.assertFalse(self.controls.capture_ready)

    def test_f3_retargets_wait_in_place_while_manual_pause_holds(self):
        s = self.suspended_session()
        pause = reading(0, 18, 3, Mode(1, True))
        resume = reading(0, 18, 3, Mode(1, False))
        frames = iter([pause, pause, resume])

        def grab(active):
            self.assertFalse(active)
            r = next(frames)
            if r is pause and self.io.grab.call_count == 1:
                self.assertTrue(self.controls.send("sample", 0))
                self.assertTrue(self.controls.send("mode"))
            return r

        self.io.grab.side_effect = grab
        s.native.freeze = Mock(return_value=(None, pause))
        with patch("pc.key", return_value=False):
            self.assertEqual(s.native.seek(s.cursor.original, 0), (None, pause))
        self.assertEqual(s.cursor.original.when, dict(dp=18, tick=3))
        self.assertEqual(s.cursor.index, 0)
        self.assertTrue(self.controls.continuous)
        self.assertTrue(self.controls.automatic)
        self.save.assert_called_once()
        self.keys.tap.assert_called_once_with("space")
        self.assertFalse(self.controls.send("sample", 0))

    def test_f2_during_manual_pause_never_resumes_or_repeats(self):
        import pc

        s = self.suspended_session()

        def check(active=False):
            if self.io.cancel():
                raise pc.EmergencyStop()

        self.io.check.side_effect = check

        def grab(active):
            self.controls.send("toggle")
            return reading(0, 18, 3, Mode(1, True))

        self.io.grab.side_effect = grab
        with self.assertRaises(pc.EmergencyStop):
            s.native.seek(s.cursor.original, 0)
        s.hand_back()
        self.assertEqual(s.cursor.index, 0)
        self.assertFalse(self.controls.automatic)
        self.assertFalse(self.controls.yielding.is_set())
        self.keys.tap.assert_called_once_with("space")
        self.keys.pair.assert_not_called()

    def test_f2_during_fee_wait_does_not_claim_an_action_was_interrupted(self):
        import pc
        from arkdot.battle.keys import BattleKeys

        s = self.create(wait_plan(30, 0))
        self.pointer.return_value.strokes = 0
        self.controls.send("toggle")

        def perform(target):
            s.native.keys = BattleKeys(s.pointer)
            s.native.keys.tap("space")
            self.controls.send("toggle")
            raise pc.EmergencyStop("F2")

        s.perform = perform

        def draw(info):
            if s.begun and not info.auto:
                self.hints.append(info)
                self.controls.send("stop")

        s.publish = draw
        with patch("pc.key", return_value=False), patch("win32api.keybd_event") as key:
            self.assertFalse(s.run())
            self.assertEqual([event.args[0] for event in key.call_args_list], [32, 32])
        self.assertEqual(self.positions, [0])
        self.assertFalse(s.in_gesture)
        self.assertFalse(self.hints[-1].warning)
        self.assertFalse(self.controls.automatic)

    def test_follower_recognizes_several_rows_after_f2_and_ignores_cash(self):
        follower = Mock(error="", last=0)
        follower.observe.side_effect = [None, self.current, self.current, None]
        with patch("arkdot.assist.manual_follow.Follower", return_value=follower):
            s = self.create(opening(), follow=True)
        self.controls.send("mode")
        self.controls.send("toggle")
        s.manual_frame(True)
        self.controls.send("toggle")
        self.assertTrue(self.controls.cancelled())
        s.hand_back()
        for dp, next_row in [(0, 0), (9, 1), (2, 2), (77, 2)]:
            self.current = reading(1, dp, 7)
            s.manual_frame(True)
            self.assertEqual(s.cursor.index, next_row)
            self.assertEqual(self.controls.step_index, next_row)
            self.assertFalse(self.controls.automatic)
        self.assertEqual(self.positions, [1, 2])
        self.assertEqual(
            [c.args[-1].step.kind for c in follower.observe.call_args_list],
            ["deploy", "deploy", "deploy", "skill"],
        )
        self.assertTrue(self.controls.continuous)
        self.assertFalse(self.controls.send("sample", 0))
        self.assertTrue(self.controls.send("sample", 2))
        self.pointer.assert_not_called()

    def test_f4_quit_and_f10_return_are_separate(self):
        s = self.create()
        self.controls.send("quit")
        self.assertTrue(self.controls.quit_requested)
        self.assertTrue(self.controls.cancelled())
        self.assertFalse(s.run())
        s.finish()
        self.pointer.assert_not_called()
        other = Controls()
        other.send("stop")
        self.assertFalse(other.quit_requested)
        self.assertTrue(other.closed.is_set())

    def test_double_f2_and_close_after_accepted_edit(self):
        s = self.create()
        self.controls.send("toggle")
        self.controls.send("toggle")
        s.manual_frame(True)
        self.assertFalse(self.controls.automatic)
        self.controls.send("edit", 0)
        self.controls.finish_edit(0, "17+16")
        self.controls.send("stop")
        s.finish()
        self.assertEqual(input_text(s.cursor.current), "17+16")
        self.pointer.assert_not_called()

    def test_draft_write_failure_does_not_corrupt_plan_or_cursor(self):
        s = self.create()
        self.save.side_effect = OSError("保存失败")
        self.controls.send("edit", 0)
        self.controls.finish_edit(0, "19+7")
        s.manual_frame(False)
        self.assertIn("保存失败", s.note)
        self.assertEqual(s.plan, waits())
        self.assertEqual(input_text(s.cursor.current), "18+17")
        self.assertTrue(self.controls.send("edit", 0))
        self.controls.finish_edit(0, None)
        self.assertIsNone(self.controls.request)

    def test_pulse_cannot_be_retimed(self):
        plan = waits()
        plan["actions"].insert(0, dict(op="pulse"))
        s = self.create(plan)
        self.controls.send("capture")
        s.manual_frame(True)
        self.assertIsNone(input_text(s.cursor.original))
        self.assertNotIn("at", plan["actions"][0])
        self.save.assert_not_called()

    def test_battle_session_only_and_writable(self):
        with self.assertRaises(RuntimeError):
            self.create(formation=dict(window=42))
        self.io.write = False
        with self.assertRaises(RuntimeError):
            self.create()


class StepUI(unittest.TestCase):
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
        tmp = tempfile.TemporaryDirectory(dir=appdata.ROOT / ".venv")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for module, key, path in (
            (axis_live, "RUNS", root / "runs"),
            (appdata, "PREFS", root / "prefs.json"),
        ):
            p = patch.object(module, key, path)
            p.start()
            self.addCleanup(p.stop)
        self.win = AxisWindow(self.ball, self.engine, (opening(), None, ""))
        self.win.show()
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.hide)
        self.addCleanup(self.win.shutdown)
        APP.processEvents()

    def test_selected_row_from_button_and_only_bar_drafts_supported(self):
        w = self.win
        w.list.setCurrentRow(2)
        self.assertTrue(w.step_btn.isEnabled())
        with patch.object(w, "assist") as start:
            w.step_btn.click()
            start.assert_called_once_with("step")
        entry = dict(window=42, pid=17, status="暂停")
        d = AssistDialog(w, entry, "step")
        self.addCleanup(d.deleteLater)
        d.submit.click()
        self.assertEqual(d.options, dict(options(2), follow=True))
        draft = opening()
        draft["actions"][0]["at"] = None
        w.commit(draft)
        self.assertTrue(w.step_btn.isEnabled())
        self.assertFalse(w.run_btn.isEnabled())
        doc = wait_plan()
        doc["actions"][0]["at"] = 1500
        w.commit(doc, 0)
        self.assertFalse(w.step_btn.isEnabled())

    def test_edit_take_one_row_undo_and_recover_both_snapshots(self):
        from arkdot.editor.dialogs import Logs

        w = self.win
        w.list.setCurrentRow(1)
        before = deepcopy(w.plan)
        io = Mock(h=42, pid=17, write=True)
        current = reading(0, 18, 17, Mode(1, True))
        with (
            patch("win32event.CreateMutex"),
            patch("win32api.GetLastError", return_value=0),
            patch("arkdot.session.authorized", return_value=True),
            patch.object(self.engine.pc, "Client", return_value=io),
            patch("pc.gui.IsWindow", return_value=False),
            patch("pc.gui.GetForegroundWindow", return_value=42),
            patch("pc.key", return_value=False),
            patch("arkdot.assist.controller.read_hud", return_value=current),
            patch("arkdot.assist.timing.read_hud", return_value=current),
            patch("arkdot.assist.controller.Pointer") as pointer,
        ):
            w.begin_assist(options(1))
            try:
                wait_for(lambda: w.strip.edit.isEnabled())
                strip = w.strip
                self.assertEqual("F1 逐步", strip.mode.text())
                self.assertEqual("F2 接管", strip.toggle.text())
                self.assertEqual("F3 取时", strip.capture.text())
                self.assertEqual("F4 退出", strip.quit.text())
                strip.mode.click()
                wait_for(lambda: strip.mode.text() == "F1 连续")
                self.assertFalse(w.job.controls.automatic)
                strip.mode.click()
                wait_for(lambda: strip.mode.text() == "F1 逐步")
                self.assertIn("指挥中心", strip.title.text())
                self.assertTrue(strip.windowFlags() & Qt.WindowDoesNotAcceptFocus)
                self.assertTrue(w.step_btn.isHidden())
                folder = w.job.path
                strip.edit.click()
                edit = strip.editor
                self.assertFalse(edit.windowFlags() & Qt.WindowDoesNotAcceptFocus)
                self.assertEqual(edit.field.text(), "3+9")
                edit.field.setText("-1+60")
                self.assertFalse(edit.submit.isEnabled())
                edit.field.setText("-1+48")
                self.assertTrue(edit.submit.isEnabled())
                QTest.keyClick(edit.field, Qt.Key_Return)
                wait_for(lambda: strip.time_input == "-1+48")
                self.assertIsNone(strip.editor)
                strip.edit.click()
                strip.editor.field.setText("7+10")
                QTest.keyClick(strip.editor.field, Qt.Key_Escape)
                wait_for(lambda: strip.editor is None)
                self.assertEqual(strip.time_input, "-1+48")
                strip.advance.click()
                wait_for(lambda: strip.index == 2)
                strip.capture.click()
                wait_for(lambda: strip.time_input == "18+17")
                self.assertEqual(strip.index, 2)
                self.assertEqual(w.plan, before)
                strip.finish.click()
                wait_for(lambda: w.job is None)
            finally:
                if w.job:
                    w.stop()
                    wait_for(lambda: w.job is None)
            pointer.assert_not_called()
            io.release.assert_called_once()
        after = deepcopy(before)
        after["actions"][1]["at"] = dict(dp=-1, tick=48)
        after["actions"][2]["at"] = dict(dp=18, tick=17)
        self.assertEqual(w.plan, after)
        self.assertEqual(w.index, 2)
        self.assertTrue(w.step_btn.isVisible())
        self.assertEqual(appdata.read_json(folder / "plan.json"), before)
        self.assertEqual(appdata.read_json(folder / "step-plan.json"), after)
        self.assertEqual(last_cursor(before), 0)
        self.assertEqual(last_cursor(after), 2)
        w.undo()
        self.assertEqual(w.plan, before)
        self.assertEqual(w.index, 1)
        with patch("arkdot.editor.dialogs.RUNS", axis_live.RUNS):
            for key, expected in (("draft", after), ("restore", before)):
                d = Logs(w)
                self.addCleanup(d.deleteLater)
                self.assertFalse(d.draft.isHidden())
                getattr(d, key).click()
                self.assertEqual(w.plan, expected)
                self.assertEqual(w.index, 2)

    def test_formation_waits_for_f2_and_only_offers_click_for_first_row(self):
        ticket = dict(kind="行动编队", window=42, pid=17, members=["可露希尔"])
        entry = dict(window=42, pid=17, status="行动编队", formation=ticket)
        for index in (0, 1):
            d = AssistDialog(self.win, entry, "start")
            self.addCleanup(d.deleteLater)
            self.assertTrue(d.start.isEnabled())
            d.start.setCurrentIndex(index)
            d.submit.click()
            self.assertEqual(d.options["index"], index)
            self.assertEqual(d.options.get("formation"), ticket if not index else None)
            self.assertFalse(d.options["automatic"])

    def test_f4_saves_changed_plan_as_new_file_then_quits_without_game_input(self):
        w = self.win
        io = Mock(h=42, pid=17, write=True)
        old = deepcopy(w.plan)
        savedir = axis_live.RUNS.parent / "exit-plans"
        with (
            patch("win32event.CreateMutex"),
            patch("win32api.GetLastError", return_value=0),
            patch("arkdot.session.authorized", return_value=True),
            patch.object(self.engine.pc, "Client", return_value=io),
            patch("pc.gui.IsWindow", return_value=False),
            patch("pc.gui.GetForegroundWindow", return_value=42),
            patch("pc.key", return_value=False),
            patch("arkdot.editor.window.PLANS", savedir),
            patch("arkdot.assist.controller.read_hud", return_value=reading(0, 8, 17)),
            patch("arkdot.assist.timing.read_hud", return_value=reading(0, 8, 17)),
            patch.object(self.ball, "options", {}),
            patch.object(self.ball, "quit_tool") as quit_tool,
            patch("arkdot.assist.controller.Pointer") as pointer,
        ):
            w.begin_assist(options(1))
            try:
                wait_for(lambda: w.strip.capture.isEnabled())
                folder = w.job.path
                w.strip.capture.click()
                wait_for(lambda: w.strip.time_input == "8+17")
                w.strip.quit.click()
                wait_for(lambda: w.job is None)
            finally:
                if w.job:
                    w.stop()
                    wait_for(lambda: w.job is None)
            pointer.assert_not_called()
            quit_tool.assert_called_once()
            self.assertEqual(w.path.parent, savedir)
            self.assertEqual(w.path.name, f"跟轴草稿-{folder.name}.json")
            self.assertEqual(appdata.read_json(folder / "plan.json"), old)
            self.assertEqual(appdata.read_json(w.path), w.plan)
            self.assertFalse(w.dirty)
            self.assertEqual(last_cursor(w.plan), 1)
            self.assertEqual(appdata.preferences()["last"], str(w.path))
            self.assertEqual(w.plan["actions"][1]["at"], dict(dp=8, tick=17))

    def test_f4_preserves_an_unnamed_axis_even_without_a_timing_change(self):
        w = self.win
        savedir = axis_live.RUNS.parent / "exit-plans"
        self.assertIsNone(w.path)
        self.assertFalse(w.dirty)
        with (
            patch("arkdot.editor.window.PLANS", savedir),
            patch.object(self.ball, "options", {}),
            patch.object(self.ball, "quit_tool") as quit_tool,
        ):
            w.quit_after_assist(Path("untitled"))
            quit_tool.assert_called_once()
            self.assertEqual(appdata.read_json(w.path), w.plan)

    def test_f4_save_failure_keeps_editor_open_and_original_file_untouched(self):
        w = self.win
        w.commit(retimed(w.plan, 0, dict(dp=14, tick=11)))
        old = deepcopy(w.plan)
        with (
            patch.object(w, "save_to", side_effect=OSError("写入失败")),
            patch.object(self.ball, "quit_tool") as quit_tool,
        ):
            w.quit_after_assist(Path("test"))
        quit_tool.assert_not_called()
        self.assertTrue(w.isVisible())
        self.assertTrue(w.dirty)
        self.assertIn("已取消退出", w.status_label.text())
        self.assertEqual(w.plan, old)

    def test_read_real_paused_of7_when_available(self):
        import cv2 as cv
        import numpy as np

        path = appdata.ROOT / ".arkdot/verification/OF-7/整费与部署/231106/024-ok-1-2.jpg"
        if not path.is_file():
            self.skipTest("本机没有这份 OF-7 实测截图")
        io = Mock()
        io.grab.return_value = cv.imdecode(np.fromfile(str(path), np.uint8), 1)
        t = compile_replay(opening(), native=True)[0]
        self.assertEqual(paused_time(io, t), dict(dp=-1, tick=48))
        self.assertEqual(io.grab.call_count, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
