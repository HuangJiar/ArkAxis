"""No Windows input. Exercise native PC controls, pause confirmation and legacy routing."""

import sys
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from arkdot.assist.panel import inspect_entry
from arkdot.plan.audit import audit
from arkdot.engine.live import native_recording
from arkdot.battle.clock import Mode
from arkdot.battle.keys import BattleKeys
from arkdot.assist.native import NativePlay
from arkdot.battle.trial import current_ticket
from arkdot.battle.replay import compile_replay
from tests.test_assist import opening
from tests.test_battle import wait_plan
from tests.test_recording import Axis, MAA, reading


class NativeControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e = Axis(MAA, {})

    def test_two_distinct_pause_keys_and_e_q_are_released(self):
        import win32con

        for action, code in [("skill", 69), ("retreat", 81), (None, None)]:
            ptr = Mock(strokes=0)
            with patch("pc.key", return_value=False), patch("win32api.keybd_event") as send:
                keys_sent = BattleKeys(ptr)
                keys_sent.pair(75, command=action)
                self.assertEqual(keys_sent.pause_count, 2)
                self.assertEqual(ptr.strokes, int(code is not None))
                keys = [32, code, 27] if code else [32, 27]
                self.assertEqual(
                    [(c.args[0], c.args[2]) for c in send.call_args_list],
                    [(vk, f) for vk in keys for f in (0, win32con.KEYEVENTF_KEYUP)],
                )

    def test_stop_mid_key_releases_and_no_escape(self):
        ptr = Mock(strokes=0)
        ptr.delay.side_effect = InterruptedError("F8")
        with patch("pc.key", return_value=False), patch("win32api.keybd_event") as send:
            with self.assertRaises(InterruptedError):
                BattleKeys(ptr).pair(40, (0.5, 0.4))
            self.assertEqual([c.args[0] for c in send.call_args_list], [])
            with self.assertRaises(InterruptedError):
                BattleKeys(ptr).pair(40)
            self.assertEqual([(c.args[0], c.args[2]) for c in send.call_args_list], [(32, 0), (32, 2)])

    def test_select_inside_pause_pair(self):
        ptr = Mock(strokes=0)
        ptr.move.return_value = (18, 51)
        ptr.io.h = 22
        actions = []
        with (
            patch("pc.key", return_value=False),
            patch("win32api.GetCursorPos", return_value=(18, 51)),
            patch("win32gui.WindowFromPoint", return_value=22),
            patch("win32api.keybd_event", side_effect=lambda vk, *a: actions.append(vk)),
            patch("win32api.mouse_event", side_effect=lambda flag, *a: actions.append(flag)),
        ):
            BattleKeys(ptr).pair(40, (0.34, 0.55))
        self.assertEqual(actions, [32, 32, 2, 4, 27, 27])

    def test_no_keys_if_unarmed_or_game_has_lost_focus(self):
        ptr = Mock(strokes=0)
        ptr.io.write = False
        with patch("win32api.keybd_event") as send:
            with self.assertRaisesRegex(RuntimeError, "只读"):
                BattleKeys(ptr).tap("skill")
            ptr.io.write = True
            ptr.io.check.side_effect = InterruptedError("游戏失去焦点")
            with self.assertRaises(InterruptedError):
                BattleKeys(ptr).tap("space")
            send.assert_not_called()

    def test_held_control_is_named_and_never_released_by_helper(self):
        for vk, label in [(1, "鼠标左键"), (16, "Shift"), (32, "空格"), (69, "E"), (81, "Q")]:
            ptr = Mock(strokes=0)
            with (
                patch("pc.key", side_effect=lambda code: code == vk),
                patch("win32api.keybd_event") as key,
                patch("win32api.mouse_event") as mouse,
                self.assertRaisesRegex(RuntimeError, label),
            ):
                BattleKeys(ptr).pair(42, (0.2, 0.3))
            ptr.move.assert_not_called()
            key.assert_not_called()
            mouse.assert_not_called()

    def test_load_transition_and_reconfirm_roster(self):
        engine = Mock()
        engine.pc.game.return_value = 22
        io = engine.pc.Client.return_value = Mock(h=22, pid=13)
        a = SimpleNamespace(members=("风笛",), kind="行动编队")
        b = SimpleNamespace(members=("风笛", "琴柳"), kind="行动编队")
        with (
            patch("win32process.GetWindowThreadProcessId", return_value=(0, 13)),
            patch("arkdot.battle.clock.read_hud", return_value=None),
            patch("arkdot.battle.screen.squad_layout", side_effect=[None, None, True]),
            patch("arkdot.battle.trial.squad_layout", return_value=True),
            patch("arkdot.battle.trial.prebattle", side_effect=[a, b, b]),
            patch("time.sleep"),
        ):
            ticket = inspect_entry(engine, True)["formation"]
        self.assertEqual(ticket, dict(window=22, pid=13, members=list(b.members), kind=b.kind))
        self.assertEqual(io.grab.call_count, 6)
        with patch("arkdot.battle.trial.squad_layout", return_value=None), patch("time.sleep"):
            with self.assertRaisesRegex(RuntimeError, "未能连续确认"):
                current_ticket(engine, io)

    def test_recorded_jobs_never_fall_back_to_afa(self):
        doc = opening()
        self.assertFalse(native_recording(doc, {"window": 1}))
        doc["actions"][0]["_record"] = {"dp": 17}
        self.assertTrue(native_recording(doc, {"window": 1, "pid": 2}))
        self.assertFalse(native_recording(doc, {"window": 1, "mode": "afa"}))
        self.assertFalse(native_recording(doc, {"window": 1, "mode": "cost"}))

    def test_legacy_entry_has_battle_reader_and_portraits(self):
        from threading import Event

        from arkdot.engine.live import old_editor_session
        from arkdot.battle.trial import Trial

        doc = opening()
        doc["actions"][3]["at"] = dict(dp=-1, tick=48)
        self.assertTrue(native_recording(doc, {"window": 22}))
        io = SimpleNamespace(h=22, pid=13, write=True)
        entry = dict(window=22, pid=13, formation={"kind": "编队", "members": ["可露希尔"]})
        with patch("arkdot.assist.panel.inspect_entry", return_value=entry):
            obj = old_editor_session(io, doc, compile_replay(doc, native=True), Mock(), Event())
        self.assertTrue(obj.use_native)
        self.assertEqual(obj.formation, entry["formation"])
        self.assertIsNotNone(Trial(io, obj.formation, obj.engine, Mock()).reader)
        self.assertIs(obj.engine.portraits, self.e.portraits)
        self.assertFalse(io.cancel())

    def test_repeated_directional_drag(self):
        doc = opening()
        a = doc["actions"][0]
        a["_record"] = {"evidence": ""}
        b = deepcopy(a)
        b["_record"]["evidence"] = "扣费 17 → 3"
        doc["actions"] = [a, b]
        self.assertTrue(audit(self.e, doc)[0].duplicate)
        a["_record"]["evidence"] = "扣费 17 → 3"
        self.assertNotIn(0, audit(self.e, doc))

    def session(self, policy="late"):
        s = Mock(plan={}, cursor=SimpleNamespace(index=1, policy=policy), selected=False)
        obj = NativePlay(s)
        obj.keys = Mock()
        obj.keys.pair.return_value = 33.5
        return obj

    def test_no_blind_key_loop(self):
        obj = self.session()
        r = reading(0, 17, 7, Mode(1, True))
        obj.read = Mock(return_value=(None, r))
        obj.after_pair = Mock(return_value=(None, r))
        with self.assertRaisesRegex(RuntimeError, "稳定推进"):
            obj.seek(compile_replay(wait_plan(17, 9))[0], 0)
        self.assertEqual(obj.keys.pair.call_count, 2)

    def test_two_taps_reach_first_recorded_target(self):
        obj = self.session()
        obj.read = Mock(return_value=(None, reading(0, 17, 7, Mode(1, True))))
        obj.after_pair = Mock(side_effect=[(None, reading(0, 17, k, Mode(1, True))) for k in (8, 9)])
        _, r = obj.seek(compile_replay(wait_plan(17, 9))[0], 0)
        self.assertEqual(r.native, 9)
        self.assertEqual(obj.keys.pair.call_count, 2)
        obj.keys.tap.assert_not_called()

    def test_resume_if_panel_selected_no_second_click(self):
        obj = self.session()
        obj.s.selected = True
        panel = reading(0, 3, 12, Mode(0.2, True))
        field = reading(0, 3, 13, Mode(1, True))
        obj.seek = Mock(return_value=(None, panel))
        obj.paused = Mock(return_value=(None, panel))
        obj.after_pair = Mock(return_value=(None, field))
        with patch("cards.ready", return_value=True):
            obj.act(compile_replay(opening())[2])
        self.assertEqual(obj.keys.pair.call_count, 1)
        self.assertEqual(obj.keys.pair.call_args.kwargs["command"], "skill")
        obj.pointer.stroke.assert_not_called()

    def test_wrong_operator_or_unready_blocks_e(self):
        obj = self.session()
        panel = reading(0, 3, 12, Mode(0.2, True))
        obj.seek = Mock(return_value=(None, panel))
        obj.paused = Mock(return_value=(None, panel))
        obj.s.selected = True
        t = compile_replay(opening())[2]
        obj.s.check_panel.side_effect = RuntimeError("实际选中其他干员")
        with self.assertRaisesRegex(RuntimeError, "实际选中"):
            obj.act(t)
        obj.s.check_panel.side_effect = None
        with patch("cards.ready", return_value=False), self.assertRaisesRegex(RuntimeError, "就绪"):
            obj.act(t)
        obj.keys.pair.assert_not_called()

    def test_explicit_pulse_is_one_pair_only_and_preserves_offset(self):
        from arkdot.assist.cursor import Cursor, progress_label, time_label

        plan = wait_plan(17, 9)
        plan["actions"].insert(0, {"op": "pulse"})
        with self.assertRaises(ValueError):
            compile_replay(plan)
        targets = compile_replay(plan, native=True)
        t = targets[0]
        r = reading(0, 17, 7, Mode(1, True))
        c = Cursor(targets, 0, "late", 0.25)
        self.assertIs(c.align(r), t)
        self.assertIn("双键", time_label(c.current))
        self.assertIn("Esc", progress_label(t, r))
        self.assertEqual(c.offset, 0.25)
        obj = self.session()
        obj.paused = Mock(return_value=(None, r))
        obj.after_pair = Mock(return_value=(None, reading(0, 17, 8, Mode(1, True))))
        obj.act(t)
        obj.keys.pair.assert_called_once()
        obj.keys.pair.reset_mock()
        obj.after_pair.return_value = (None, r)
        with self.assertRaisesRegex(RuntimeError, "F7"):
            obj.pulse(t)
        obj.keys.pair.assert_called_once()
        obj.keys.pair.reset_mock()
        obj.paused.return_value = (None, reading(0, 17, 7, Mode(2, True)))
        with self.assertRaisesRegex(RuntimeError, "常速"):
            obj.pulse(t)
        obj.keys.pair.assert_not_called()

    def test_spike_keeps_step_and_strict_never_chases(self):
        t = compile_replay(wait_plan(12, 4))[0]
        obj = self.session()
        r = reading(0, 15, 20, Mode(1, True))
        with self.assertRaisesRegex(RuntimeError, "目标已过"):
            obj.check_time(t, r)
        obj.last_verified = 0
        self.assertLess(obj.check_time(t, r), 0)
        self.assertEqual(obj.s.cursor.index, 1)
        obj.s.cursor.policy = "exact"
        with self.assertRaisesRegex(RuntimeError, "目标已过"):
            obj.check_time(t, r)

    def test_one_missed_pause_recovers_once(self):
        obj = self.session()
        live = reading(0, 17, 12, Mode(1, False))
        paused = reading(0, 17, 14, Mode(1, True))
        obj.read = Mock(return_value=(None, live))
        obj.paused = Mock(return_value=(None, paused))
        self.assertEqual(obj.after_pair()[1], paused)
        obj.keys.tap.assert_called_once_with("space")
        obj.keys.pair.assert_not_called()

    def test_bright_map_speed_unknown_still_verifies_pause_before_e(self):
        # OF-7, Texas selected. The background through the hidden speed
        # button was white. The pause bars were intact on both running frames.
        obj = self.session()
        live = reading(0, 14, 4, Mode(None, False))
        panel = reading(0, 14, 5, Mode(0.2, True))
        frames = iter([live, live, panel, panel])

        def sample(predicate, reason, timeout):
            frame = next(frames)
            self.assertTrue(predicate(frame), reason)
            return None, frame

        obj.s.sample.side_effect = sample
        self.assertEqual(obj.after_pair()[1], panel)
        obj.keys.tap.assert_called_once_with("space")
        obj.keys.pair.assert_not_called()
        obj.keys.reset_mock()
        obj.s.armed = obj.s.controls.automatic = True
        obj.s.controls.cancelled.return_value = False
        frames = iter([live, live, panel, panel])
        obj.pause_on_error()
        obj.keys.tap.assert_called_once_with("space")
        obj.keys.pair.assert_not_called()

    def test_no_recovery_tap_while_aiming_or_if_pause_unreadable(self):
        obj = self.session()
        for state in (Mode(0.2, False, True), Mode(1, None), Mode()):

            def missing(predicate, reason, timeout):
                self.assertFalse(predicate(reading(0, 14, 4, state)))
                raise RuntimeError(reason)

            obj.s.sample.side_effect = missing
            with self.assertRaisesRegex(RuntimeError, "双键结果"):
                obj.after_pair()
            obj.keys.tap.assert_not_called()

    def test_reselect_only_if_board_has_returned_and_never_repeat_q(self):
        doc = opening()
        doc["actions"][2]["op"] = "retreat"
        t = compile_replay(doc)[2]
        obj = self.session()
        board = (None, reading(0, 3, 11, Mode(1, True)))
        panel = (None, reading(0, 3, 13, Mode(0.2, True)))
        obj.seek = Mock(return_value=board)
        obj.after_pair = Mock(side_effect=[board, panel, panel])
        obj.paused = Mock(side_effect=[board, panel])
        with self.assertRaisesRegex(RuntimeError, "面板仍在"):
            obj.act(t)
        self.assertEqual(
            [c.kwargs.get("command") for c in obj.keys.pair.call_args_list], [None, None, "retreat"]
        )
        self.assertIsNone(obj.last_verified)

    def test_multiple_timers_and_shifted_trap(self):
        obj = self.session()
        row = {"op": "deploy", "name": "棋子", "at": {"dp": 25, "tick": 5}, "tile": [1, 4], "face": "N"}
        unit = SimpleNamespace(step=SimpleNamespace(kind=row["op"], name=row["name"]))
        obj.s.targets = [unit, unit]
        obj.s.plan = {"portraits": {"棋子": "chip"}}
        obj.s.scale = 0.9
        obj.origins["棋子"] = (0.124, 0.93)
        with (
            patch("cards.locate", side_effect=ValueError),
            patch("cooldown.timers", return_value=[(238, 12), (560, 23)]),
        ):
            self.assertEqual(obj.cooling(unit, Mock()), 12)
            obj.s.cursor.index = 0
            self.assertIsNone(obj.cooling(unit, Mock()))
            obj.s.cursor.index = 1
        with (
            patch("cards.locate", return_value=((0.124, 0.93), 0.95)),
            patch("cooldown.timers", return_value=[(560, 23)]),
        ):
            self.assertIsNone(obj.cooling(unit, Mock()))

    def test_busy_tile_resists_brightness_changes_and_flashes(self):
        import numpy as np
        from arkdot.assist.native import piece_on_tile

        # Mid-game flash briefly makes a dark orb blend into the lit board.
        # Test both running and paused states with a striped "wooden" background.
        def picture(bg, piece=None):
            im = np.full((540, 960, 3), bg, dtype=np.uint8)
            im[:, 475:478] = 39
            im[522:537, 207:231:2] = 2
            if piece is not None:
                im[264:277, 474:487] = piece
            return im

        pos = (0.5, 0.5)
        before = picture(117, 32)
        busy = picture(234, 97)
        clear = picture(117)
        live = picture(234)
        self.assertTrue(piece_on_tile(before, pos, paused=True))
        self.assertTrue(piece_on_tile(busy, pos, paused=False))
        self.assertFalse(piece_on_tile(clear, pos, paused=True))
        self.assertFalse(piece_on_tile(live, pos, paused=False))
        self.assertTrue(piece_on_tile(clear, (1, 1), paused=True))
        obj = self.session()
        obj.s.plan = dict(stage="OF-7", portraits={"棋子": "chip"})
        target = SimpleNamespace(step=SimpleNamespace(name="棋子", tile=(1, 4), kind="deploy"))
        obj.s.targets = [target, target]
        running = reading(0, 45, 11, Mode(1, False))
        obj.read = Mock(side_effect=[(im, running) for im in (busy, live, live, live, busy, live, live, live)])
        obj.freeze = Mock(side_effect=[(before, None), (clear, None)])
        start = (0.20, 0.93)
        with patch("cards.locate", return_value=(start, 0.94)), patch("plan.project", return_value=pos):
            changed = before.copy()
            changed[522:537, 207:231] = 255
            self.assertFalse(obj.wait_for_tile(target, changed, start, before))
            obj.keys.tap.assert_not_called()
            self.assertTrue(obj.wait_for_tile(target, before, start, before))
            self.assertEqual(obj.freeze.call_count, 2)
            self.assertEqual(obj.keys.tap.call_count, 2)
            obj.s.cursor.policy = "exact"
            self.assertFalse(obj.wait_for_tile(target, before, start, before))
            self.assertEqual(obj.keys.tap.call_count, 2)

    def test_pause_on_error_checks_two_frames_and_honors_yield(self):
        live = reading(0, 17, 4, Mode(1, False))
        paused = reading(0, 17, 4, Mode(1, True))
        obj = self.session()
        obj.s.armed = obj.s.controls.automatic = True
        obj.s.controls.cancelled.return_value = True
        obj.read = Mock(side_effect=[(None, live), (None, paused), (None, live), (None, live)])
        obj.freeze = Mock()
        obj.pause_on_error()
        obj.read.assert_not_called()
        obj.s.controls.cancelled.return_value = False
        obj.pause_on_error()
        obj.freeze.assert_not_called()
        obj.pause_on_error()
        obj.freeze.assert_called_once_with(live)
        obj.s.io.check.side_effect = InterruptedError("失去焦点")
        obj.pause_on_error()
        obj.freeze.assert_called_once_with(live)

    def test_max_label_is_an_integer_boundary_never_a_pulse(self):
        from dataclasses import replace
        import numpy as np
        from arkdot.battle.clock import max_label, native_position

        bar = np.full((111, 242), 60, dtype=np.uint8)
        bar[98:106] = 146
        self.assertFalse(max_label(bar))
        bar[95:107, 105:152:2] = 246
        self.assertTrue(max_label(bar))
        self.assertTrue(max_label((bar * 0.61).astype(np.uint8)))
        bar[99:106, :70] = 248
        self.assertFalse(max_label(bar))
        unreadable = replace(reading(0, 99, 0, Mode(1, True)), pixels=None, native=None)
        self.assertIsNone(native_position(unreadable).pixels)
        raw = replace(unreadable, capped=True)
        cap = native_position(raw)
        self.assertEqual((cap.dp, cap.tick(30)), (99, 0))
        self.assertIsNone(raw.pixels)
        obj = self.session()
        obj.paused = Mock(return_value=(None, cap))
        target = compile_replay(opening())[0]
        with self.assertRaisesRegex(RuntimeError, "满费"):
            obj.pulse(target)
        with self.assertRaisesRegex(RuntimeError, "已满"):
            obj.check_time(replace(target, when={"dp": 99, "tick": 1}), cap)
        obj.keys.pair.assert_not_called()

    def test_deploy_only_retries_same_unspent_card_and_moves_inside_tile(self):
        doc = opening()
        doc["actions"][0]["tile"] = [7, 1]
        doc["actions"][0]["at"] = dict(dp=14, tick=15)
        target = compile_replay(doc, native=True)[0]
        start = (0.45, 0.924)
        im = object()
        first = reading(0, 14, 7, Mode(1, True))
        miss = reading(0.6, 14, 18, Mode(1, False))
        again = reading(0.7, 14, 20, Mode(1, True))
        aiming = reading(1, 15, 3, Mode(0.2, None, True))
        after = reading(1.5, 1, 11, Mode(1, True))

        def play(policy="late", landing=again):
            obj = self.session(policy)
            obj.s.cursor.index = 0
            obj.s.plan = doc
            obj.s.origin.return_value = start
            obj.seek = Mock(side_effect=[(im, first), (im, again)])
            obj.available = Mock(side_effect=lambda t, image, r: (image, r))
            obj.paused = Mock(side_effect=[(im, first), (im, again)])
            obj.live = Mock(side_effect=[(im, r) for r in (miss, miss, miss, aiming, miss)])
            obj.read = Mock(return_value=(im, miss))
            obj.freeze = Mock(side_effect=[(im, landing), (im, after)])
            return obj

        with patch("portraits.resolve", return_value=(start, 0.88)):
            obj = play()
            obj.act(target)
            self.assertEqual(obj.last_verified, 0)
            self.assertEqual(len(obj.pointer.stroke.call_args_list), 3)
            drop, retry, face = obj.pointer.stroke.call_args_list
            self.assertEqual(drop.args, (start, target.step.path[1]))
            self.assertEqual(retry.args[0], start)
            self.assertTrue(drop.kwargs["quick"])
            self.assertFalse(retry.kwargs["quick"])
            self.assertAlmostEqual(drop.args[1][0] - retry.args[1][0], 0.004)
            self.assertAlmostEqual(retry.args[1][1] - drop.args[1][1], 0.010)
            self.assertEqual(face.args, (retry.args[1], target.step.path[2]))
            for obj in (play("exact"), play(landing=after)):
                with self.assertRaisesRegex(RuntimeError, "未确认选向"):
                    obj.act(target)
                self.assertIsNone(obj.last_verified)
                self.assertEqual(obj.pointer.stroke.call_count, 1)
        with patch("portraits.resolve", return_value=((0.62, 0.92), 0.99)):
            obj = play()
            with self.assertRaisesRegex(RuntimeError, "卡片位置"):
                obj.act(target)
            self.assertIsNone(obj.last_verified)
            self.assertEqual(obj.pointer.stroke.call_count, 1)
        with patch("portraits.resolve", return_value=(start, 0.88)):
            doc["actions"][0]["drop"] = list(target.step.path[1])
            obj = play()
            obj.act(target)
            self.assertEqual(obj.pointer.stroke.call_args_list[1].args[1], target.step.path[1])

    def test_clear_cursor_and_refine_while_still_held(self):
        from arkdot.battle.replay import Pointer

        io = Mock(h=42, write=True)
        io.check.return_value = (1912, 1076)
        with (
            patch("win32gui.ClientToScreen", return_value=(153, 119)),
            patch("win32gui.WindowFromPoint", return_value=42),
            patch("win32api.GetCursorPos", return_value=(1013, 1113)) as pos,
            patch("win32api.mouse_event") as press,
            patch("pc.key", return_value=False) as key,
        ):
            p = Pointer(io)
            p.move = Mock(return_value=(1013, 1113))
            p.delay = Mock()
            self.assertTrue(p.uncover_bar())
            p.move.assert_called_once_with((0.805, 0.38))
            press.assert_not_called()
            key.return_value = True
            with self.assertRaisesRegex(RuntimeError, "鼠标仍按下"):
                p.uncover_bar()
            key.return_value = False
            pos.return_value = (300, 330)
            self.assertFalse(p.uncover_bar())
            pos.return_value = (1013, 1113)
            for ready, moves in ((True, 19), (False, 22)):
                p.move.reset_mock()
                press.reset_mock()

                def hover():
                    self.assertEqual([a.args[0] for a in press.call_args_list], [2])
                    return ready

                p.stroke((0.45, 0.924), (0.605, 0.16), quick=True, placement=True, hover=hover)
                self.assertEqual(p.move.call_count, moves)
                self.assertAlmostEqual(p.move.call_args.args[0][1], 0.16)
                self.assertEqual([a.args[0] for a in press.call_args_list], [2, 4])
            press.reset_mock()
            with self.assertRaises(InterruptedError):
                p.stroke(
                    (0.45, 0.924),
                    (0.605, 0.16),
                    quick=True,
                    placement=True,
                    hover=Mock(side_effect=InterruptedError()),
                )
            self.assertEqual([a.args[0] for a in press.call_args_list], [2, 4])

    def test_retry_requires_clear_portrait_and_respects_exact_drop(self):
        from arkdot.assist.native import confirm_unspent_card, upper_release

        start = (0.45, 0.92)
        with patch("cards.locate", return_value=(start, 0.84)):
            confirm_unspent_card(None, start, "可露希尔", "bound")
        with patch("cards.locate", return_value=(start, 0.68)):
            with self.assertRaisesRegex(RuntimeError, "未重复拖动"):
                confirm_unspent_card(None, start, "可露希尔", "bound")
        with self.assertRaisesRegex(RuntimeError, "暂无头像"):
            confirm_unspent_card(None, start, "", None)
        self.assertEqual(upper_release((0.65, 0.16), automatic=False), (0.65, 0.16))
        self.assertEqual(upper_release((0.65, 0.65), automatic=True), (0.65, 0.65))

    def test_high_tile_hold_and_final_mouse_checks(self):
        from arkdot.battle.replay import Pointer

        io = Mock(h=42, write=True)
        io.check.return_value = (1920, 1080)
        with (
            patch("win32gui.ClientToScreen", return_value=(0, 0)),
            patch("win32gui.WindowFromPoint", return_value=42),
            patch("win32api.GetCursorPos", return_value=(100, 100)) as pos,
            patch("win32api.mouse_event") as mouse,
            patch("pc.key", return_value=False),
        ):
            ptr = Pointer(io)
            ptr.move = Mock(return_value=(100, 100))
            waits = []
            ptr.delay = waits.append
            for end, quick, pause in [
                ((0.6, 0.16), True, 0.13),
                ((0.61, 0.70), True, 0.038),
                ((0.6, 0.16), False, 0.32),
            ]:
                waits.clear()
                ptr.stroke((0.958, 0.931), end, quick=quick, placement=True)
                self.assertEqual(waits[-2], pause)
            mouse.reset_mock()
            pos.side_effect = [(100, 100), (108, 100)]
            with self.assertRaisesRegex(RuntimeError, "松手前"):
                ptr.stroke((0.958, 0.931), (0.6, 0.16), quick=True, placement=True)
            self.assertEqual([c.args[0] for c in mouse.call_args_list], [2, 4])

    def test_f8_during_pair_releases_pointer(self):
        ptr = Mock(strokes=0)
        ptr.move.return_value = (18, 51)
        ptr.io.h = 22
        ptr.delay.side_effect = [None, None, InterruptedError("F8")]
        with (
            patch("pc.key", return_value=False),
            patch("win32api.GetCursorPos", return_value=(18, 51)),
            patch("win32gui.WindowFromPoint", return_value=22),
            patch("win32api.keybd_event") as keys,
            patch("win32api.mouse_event") as mouse,
        ):
            with self.assertRaises(InterruptedError):
                BattleKeys(ptr).pair(40, (0.34, 0.55))
        self.assertEqual([c.args[0] for c in mouse.call_args_list], [2, 4])
        self.assertEqual([c.args[0] for c in keys.call_args_list], [32, 32])
