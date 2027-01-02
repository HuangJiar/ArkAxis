"""No live inputs. Test the same interactive cursor, mouse-release and UI paths as Windows."""

import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from arkdot import appdata
import arkdot.engine.live as axis_live
from arkdot.assist.job import last_cursor
from arkdot.assist.cursor import (
    Cursor,
    describe_action,
    progress_label,
    prompts,
    shifted,
    time_label,
)
from arkdot.assist.panel import AssistDialog, AssistStrip, inspect_entry
from arkdot.assist.controller import Assistant, Controls, Guide
from arkdot.battle.clock import Mode
from arkdot.battle.replay import Pointer, compile_replay
from tests.test_app import APP, MAA, Axis, AxisWindow, FloatingBall, Qt, wait_for
from tests.test_battle import sample, wait_plan
from tests.test_recording import reading


def opening():
    return {
        "stage": "OF-7",
        "cycle": 30,
        "clock": "bar",
        "pause_end": True,
        "actions": [
            dict(op="deploy", name="可露希尔", at=dict(dp=17, tick=9), tile=[8, 2], face="D", _skill=2),
            dict(op="deploy", name="指挥中心", at=dict(dp=3, tick=9), tile=[7, 4], face="N"),
            dict(op="skill", name="可露希尔", at=dict(dp=3, tick=12), tile=[8, 2], _skill=2),
            dict(op="wait", at=dict(dp=20, tick=0)),
        ],
    }


class AssistLogic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Axis(MAA, {})

    def test_signed_alignment_does_not_change_original_or_skip_cost_drops(self):
        plan = opening()
        before = deepcopy(plan)
        c = Cursor(compile_replay(plan), 0)
        current = c.align(reading(0, 22, 12))
        self.assertEqual(current.when, dict(dp=22, tick=12))
        self.assertEqual((current.step.dp, current.step.tick), (22, 12))
        self.assertEqual((c.original.step.dp, c.original.step.tick), (17, 9))
        self.assertIn("向下", describe_action(current))
        c.index += 1
        self.assertEqual(c.current.when, dict(dp=8, tick=12))
        self.assertIn("指挥中心", describe_action(c.current))
        c.index += 1
        self.assertEqual(time_label(c.current), "8 费 · 刻度 15")
        self.assertIn("可露希尔 开 S2", describe_action(c.current))
        self.assertIn("现在", progress_label(c.current, reading(0, 8, 15)))
        c.jump(0)
        self.assertEqual(c.offset, 0)
        self.assertEqual(plan, before)
        t = compile_replay(wait_plan(-1, 30))[0]
        self.assertEqual(shifted(t, 1).when, dict(dp=0, tick=15))
        self.assertEqual(shifted(shifted(t, 1), -1).when, t.when)

    def test_percent_and_policy(self):
        doc = wait_plan()
        doc["actions"][0]["at"] = dict(dp=20, pct=50)
        ts = compile_replay(doc)
        now = sample(15, 81)
        self.assertIs(Cursor(ts, 0).align(now), ts[0])
        c = Cursor(ts, 0, "now")
        self.assertEqual(c.align(now).when, dict(dp=15, pct=50))
        self.assertIn("条长 50%", time_label(c.current))
        with self.assertRaisesRegex(ValueError, "已过原时机"):
            Cursor(ts, 0, "exact").align(sample(21, 81))
        with self.assertRaisesRegex(ValueError, "不可读"):
            c.align(reading(0, 16, width=None).__class__(0, 16, None, 1, None, Mode(1, False)))

    def session(self, doc=None, *, auto=True, write=True, start=0, policy="late", ticket=None):
        import pc

        doc = doc or wait_plan(9)
        io = Mock(h=42, pid=17, write=write)
        self.shots = []
        self.log = []
        self.checkpoints = []
        controls = Controls(auto)

        def check(active=False):
            if io.cancel() and not (io.stopping is True):
                raise pc.EmergencyStop()
            return (1920, 1080)

        io.check.side_effect = check
        io.grab.side_effect = lambda active: (io.check(active), self.reading)[1]
        self.reading = reading(0, 22, 12)
        self.pointer = Mock(strokes=0)
        for module, kwargs in [
            ("pc.gui.GetForegroundWindow", dict(return_value=42)),
            ("arkdot.assist.controller.Pointer", dict(return_value=self.pointer)),
            ("arkdot.assist.controller.read_hud", dict(side_effect=lambda im: im)),
            ("arkdot.battle.replay.read_hud", dict(side_effect=lambda im: im)),
        ]:
            p = patch(module, **kwargs)
            p.start()
            self.addCleanup(p.stop)
        s = Assistant(
            io,
            doc,
            compile_replay(doc),
            self.log.append,
            dict(index=start, policy=policy, formation=ticket),
            controls,
            self.shots.append,
            self.checkpoints.append,
            self.engine,
        )
        return s

    def test_max_takeover_and_long_wait_are_explicit(self):
        from dataclasses import replace

        s = self.session(opening(), start=2)
        s.use_native = True
        self.reading = replace(reading(0, 99, 0, Mode(1, True)), pixels=None, native=None, capped=True)
        s.enter()
        self.addCleanup(s.native.close)
        self.assertEqual(s.cursor.current.when, {"dp": 99, "tick": 0})
        self.assertIn("已满", self.shots[-1].status)
        s.native.status = "等待原棋子触发 · 24 秒"
        s.last_draw = 0
        s.observe(self.reading)
        self.assertEqual(self.shots[-1].status, s.native.status)
        self.pointer.stroke.assert_not_called()
        s.hand_back("请核对格位")
        self.assertFalse(self.shots[-1].auto)
        self.assertNotIn("等待原棋子", self.shots[-1].status)
        self.assertEqual(s.cursor.index, 2)

    def test_live_running_paused_and_double_speed_no_formation(self):
        for speed, paused in [(1, False), (2, False), (1, True), (2, True)]:
            with self.subTest(speed=speed, paused=paused):
                doc = dict(wait_plan(10), pause_end=False)
                s = self.session(doc)
                self.reading = reading(0, 22, 12, Mode(speed, paused))

                def toggle(r):
                    self.reading = reading(0, 22, 12, Mode(speed, False))

                s.toggle = Mock(side_effect=toggle)
                with patch("arkdot.assist.controller.Trial") as trial:
                    self.assertTrue(s.run())
                    trial.assert_not_called()
                self.assertEqual(self.checkpoints, [0, 1])
                self.assertEqual(s.toggle.call_count, int(paused))
                self.assertTrue(any(h.adjusted for h in self.shots))
                self.pointer.stroke.assert_not_called()

    def test_refuse_stale_entry_and_unready_panel_without_any_click(self):
        for mode, policy in [(Mode(1, True), "exact"), (Mode(0.2, None, True), "late")]:
            with self.subTest(mode=mode):
                s = self.session(policy=policy)
                self.reading = reading(0, 22, 12, mode)
                with self.assertRaises((ValueError, RuntimeError)):
                    s.enter()
                self.assertFalse(s.armed)
                self.pointer.stroke.assert_not_called()

    def test_manual_is_read_only_and_cursor_never_follows_money(self):
        s = self.session(opening(), auto=False, write=False, start=1)
        for dp in (9, 3, 22, 0, 33):
            self.reading = reading(0, dp, 0)
            s.manual_frame(True)
        self.assertEqual(s.cursor.index, 1)
        s.controls.send("next")
        s.manual_frame(True)
        self.assertEqual(s.cursor.index, 2)
        s.controls.send("back")
        s.manual_frame(True)
        self.assertEqual(s.cursor.index, 1)
        s.controls.send("toggle")
        s.manual_frame(True)
        self.assertFalse(s.controls.automatic)
        self.assertTrue(all(c.args == (False,) for c in s.io.grab.call_args_list))
        s.io.grab.reset_mock()
        s.manual_frame(False)
        s.finish()
        s.io.grab.assert_not_called()
        self.pointer.stroke.assert_not_called()

    def test_f8_yield_during_action_keeps_cursor_and_does_not_pause(self):
        s = self.session(dict(opening(), pause_end=False), start=2)
        visited = []

        def perform(target):
            visited.append(s.cursor.index)
            if len(visited) == 1:
                self.pointer.strokes += 1
                s.controls.send("toggle")
                s.io.check(True)

        def manual(active):
            self.assertTrue(active)
            self.assertIn("动作中断", s.note)
            self.assertFalse(s.armed)
            self.assertEqual(s.cursor.index, 2)
            s.controls.send("toggle")
            Assistant.manual_frame(s, active)

        s.manual_frame = manual
        s.perform = perform
        s.pause = Mock()
        self.assertTrue(s.run())
        self.assertEqual(visited, [2, 2, 3])
        self.assertEqual(self.checkpoints, [2, 3, 4])
        s.pause.assert_not_called()

    def test_f8_yield_while_waiting_and_resume_after_manual_step(self):
        s = self.session(dict(opening(), pause_end=False), start=2)
        visited = []

        def perform(target):
            visited.append(s.cursor.index)
            if s.cursor.index == 2:
                s.controls.send("toggle")
                s.io.check(True)

        def manual(active):
            if s.cursor.index == 2:
                s.controls.send("next")
            else:
                s.controls.send("toggle")
            Assistant.manual_frame(s, active)

        s.manual_frame = manual
        s.perform = perform
        self.assertTrue(s.run())
        self.assertEqual(visited, [2, 3])
        self.assertEqual(self.checkpoints, [2, 3, 4])

    def test_f10_cancels_before_action_and_manual_exit_sends_nothing(self):
        s = self.session(auto=False)
        s.controls.send("stop")
        self.assertFalse(s.run())
        s.finish()
        s.io.grab.assert_not_called()
        self.pointer.stroke.assert_not_called()

    def test_double_toggle_before_next_capture_and_focus_loss(self):
        s = self.session(auto=False)
        s.controls.send("toggle")
        s.controls.send("toggle")
        s.manual_frame(True)
        self.assertFalse(s.controls.automatic)
        s.controls.send("toggle")
        s.manual_frame(False)
        s.manual_frame(True)
        self.assertFalse(s.controls.automatic)
        s.controls.send("toggle")
        s.manual_frame(True)
        self.assertTrue(s.controls.automatic)
        s.controls.send("toggle")
        self.assertTrue(s.controls.cancelled())
        self.pointer.stroke.assert_not_called()

    def test_paused_draft_timing_cannot_trigger_a_gesture(self):
        doc = wait_plan()
        doc["actions"][0]["at"] = 1500
        t = prompts(self.engine, doc)[0]
        self.assertIn("F1500", time_label(t))
        self.assertIn("50.00 秒", time_label(t))
        self.assertIn("手动跟轴", progress_label(t, sample(18)))
        with self.assertRaises(ValueError):
            compile_replay(doc)

    def test_doubtful_recording_yields_before_any_click(self):
        doc = opening()
        record = {"evidence": "扣费  13 → 1"}
        doc["actions"] = [
            dict(op="deploy", name="风笛", face="L", tile=[7, 4], at=dict(dp=13, tick=22), _record=record),
            dict(
                op="retreat",
                name="风笛",
                tile=[7, 3],
                at=dict(dp=6, tick=28),
                _record={"evidence": "返费  6 → 18"},
            ),
        ]
        s = self.session(doc)
        self.assertEqual(s.issues[0].tile, (7, 3))
        with self.assertRaisesRegex(RuntimeError, "F8 确认执行"):
            s.enter()
        s.check_issue()
        self.assertFalse(s.armed)
        self.assertEqual(doc["actions"][0]["tile"], [7, 4])
        self.pointer.stroke.assert_not_called()

    def test_f10_when_automating_only_attempts_emergency_pause(self):
        s = self.session()
        s.pause = Mock()

        def stop_now(target):
            s.controls.send("stop")
            s.io.check(True)

        s.perform = stop_now
        self.assertFalse(s.run())
        s.finish()
        s.pause.assert_called_once()
        self.assertEqual(self.checkpoints, [0])

    def test_listener_edges_foreground_only(self):
        game = SimpleNamespace(h=42)
        keys = Controls(False)
        fake = Mock()
        calls = iter(
            [
                (42, {0x77}),
                (42, set()),
                (42, {0x76}),
                (42, {0x76}),
                (87, {0x77}),
                (42, {0x77}),
                (42, set()),
                (42, {0x77}),
                (42, set()),
                (42, {0x79}),
            ]
        )

        def get():
            fg, held = next(calls)
            fake.key.side_effect = lambda code: code in held
            return fg

        fake.gui.GetForegroundWindow.side_effect = get
        keys.listen(game, fake)
        self.assertTrue(keys.closed.is_set())
        self.assertEqual([keys.manual.get_nowait(), keys.manual.get_nowait()], ["next", "toggle"])
        self.assertTrue(keys.manual.empty())

    def test_yield_during_mouse_down_releases_once(self):
        import pc
        import win32con

        io = Mock(h=42, write=True)
        io.check.return_value = (1920, 1080)
        with (
            patch("win32gui.ClientToScreen", return_value=(0, 0)),
            patch("win32gui.WindowFromPoint", return_value=42),
            patch("win32api.GetCursorPos", return_value=(100, 100)),
            patch("win32api.mouse_event") as event,
            patch("pc.key", return_value=False),
        ):
            p = Pointer(io)
            p.move = Mock(return_value=(100, 100))
            p.delay = Mock(side_effect=[None, pc.EmergencyStop()])
            with self.assertRaises(pc.EmergencyStop):
                p.stroke((0.1, 0.1), (0.4, 0.4))
            self.assertEqual(
                [c.args[0] for c in event.call_args_list],
                [win32con.MOUSEEVENTF_LEFTDOWN, win32con.MOUSEEVENTF_LEFTUP],
            )

    def test_formation_only_with_ticket_and_no_afa(self):
        ticket = dict(kind="行动编队", window=42, pid=17, members=["可露希尔"])
        s = self.session(dict(wait_plan(11), pause_end=False), ticket=ticket)
        with patch("arkdot.assist.controller.Trial") as trial, patch("runner.prepare_battle") as legacy:
            self.assertTrue(s.run())
            trial.return_value.start.assert_called_once()
            legacy.assert_not_called()
        self.assertIsNone(s.formation)

    def test_inspect_formation_must_be_from_head(self):
        engine = Mock()
        engine.pc.game.return_value = 42
        engine.pc.Client.return_value = Mock(h=42, pid=17)
        ticket = dict(kind="行动编队", window=42, pid=17, members=["可露希尔"])
        with (
            patch("win32process.GetWindowThreadProcessId", return_value=(123, 17)),
            patch("arkdot.battle.clock.read_hud", return_value=None),
            patch("arkdot.battle.screen.squad_layout", return_value=True),
            patch("arkdot.assist.panel.current_ticket", return_value=ticket) as get,
        ):
            self.assertNotIn("formation", inspect_entry(engine, False))
            get.assert_not_called()
            self.assertEqual(inspect_entry(engine, True)["formation"], ticket)
            self.assertEqual(engine.pc.Client.return_value.release.call_count, 2)
            engine.pc.Client.return_value.grab.side_effect = RuntimeError("窗口已改变")
            with self.assertRaisesRegex(RuntimeError, "窗口已改变"):
                inspect_entry(engine, False)
            self.assertEqual(engine.pc.Client.return_value.release.call_count, 3)


class AssistUI(unittest.TestCase):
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
        folder = tempfile.TemporaryDirectory(dir=appdata.ROOT / ".venv")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for module, key, name in [(axis_live, "RUNS", "runs"), (appdata, "PREFS", "prefs.json")]:
            p = patch.object(module, key, self.root / name)
            p.start()
            self.addCleanup(p.stop)
        self.win = AxisWindow(self.ball, self.engine, (opening(), None, ""))
        self.win.show()
        APP.processEvents()
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.hide)
        self.addCleanup(self.win.shutdown)

    def test_recorder_route_and_selection(self):
        w = self.win
        w.list.setCurrentRow(2)
        with patch.object(w, "assist") as assist, patch.object(w, "live") as legacy:
            for b in [w.cost_btn, w.resume_btn, w.run_btn]:
                b.click()
            self.assertEqual([c.args[0] for c in assist.call_args_list], ["guide", "take", "start"])
            legacy.assert_not_called()
        entry = dict(status="暂停  ·  22 费", window=42, pid=17)
        for mode in ["guide", "take", "start", "step"]:
            dlg = AssistDialog(w, entry, mode)
            dlg.submit.click()
            self.assertEqual(dlg.options["index"], 0 if mode == "start" else 2)
            self.assertFalse(dlg.options["automatic"])
            self.assertTrue(dlg.options["stepwise"])
            self.assertTrue(dlg.options["follow"])
            dlg.deleteLater()

    def test_overlap_hint_names_prior_device_without_blocking_or_moving_it(self):
        from arkdot.plan.audit import audit, deployment_warnings
        from arkdot.editor.preview import steps_for

        w = self.win
        w.plan["actions"][1]["tile"] = [6, 4]
        w.plan["actions"].append(
            dict(op="deploy", name="德克萨斯", at=dict(dp=25, tick=15), tile=[6, 4], face="D")
        )
        saved = deepcopy(w.plan)
        w.refresh()
        message = "第 2 步的指挥中心同格 (6, 4)"
        self.assertIn(message, w.list.item(4).toolTip())
        self.assertIn(message, steps_for(w.engine, w.plan)[4].note)
        self.assertNotIn(4, audit(w.engine, w.plan))
        entry = dict(status="暂停 · 17 费", window=42, pid=17)
        dlg = AssistDialog(w, entry, "start")
        self.assertFalse(hasattr(dlg, "check"))
        dlg.start.setCurrentIndex(4)
        self.assertIn(message, deployment_warnings(w.plan, w.steps)[4])
        self.assertIn("25 费", dlg.timing.text())
        dlg.deleteLater()
        self.assertEqual(w.plan, saved)
        w.plan["actions"][-1]["tile"] = [6, 3]
        w.refresh()
        self.assertNotIn("同格", w.list.item(4).toolTip())

        # Identical summon cards can be placed repeatedly. A recorded retreat
        # frees just the specified location and resumed numbering is retained.
        def row(kind, name, tile=(6, 4)):
            return SimpleNamespace(kind=kind, name=name, tile=tile)

        op = row("deploy", "德克萨斯")
        device = row("deploy", "指挥中心")
        retreat = row("retreat", "指挥中心")
        self.assertEqual(deployment_warnings({}, [device, retreat, op]), {})
        self.assertEqual(deployment_warnings({}, [device, device]), {})
        self.assertIn("第 12 步", deployment_warnings({"_resume": {"first": 12}}, [device, op])[1])
        self.assertIn("开局的指挥中心", deployment_warnings({"on_field": {"指挥中心": [6, 4]}}, [op])[0])

    def test_saved_examples_load_selected_copy_only(self):
        from PySide6.QtWidgets import QMenu

        names = [
            "OF-7-原生键位-35步.json",
            "OF-7-原生键位-补防39步.json",
            "OF-7-205839-38步原稿.json",
            "OF-7-223853-原始38步.json",
            "OF-7-223853-负费38步.json",
            "OF-7-223853-同格修正35步.json",
        ]
        for name in names:
            appdata.save_json(self.root / name, opening())
        parent = QMenu(self.win)
        with (
            patch("arkdot.editor.window.PLANS", self.root),
            patch.object(self.win, "load_plan") as load,
            patch.object(self.win, "execute") as run,
        ):
            self.win.saved_copies(parent)
            menu = next(a.menu() for a in parent.actions() if a.text() == "OF-7 录制副本")
            self.assertEqual(len(menu.actions()), len(names))
            for action in menu.actions():
                action.trigger()
            self.assertEqual([c.args[0].name for c in load.call_args_list], names)
            run.assert_not_called()

    def test_compact_entry_and_pulse_show_only_the_selected_time(self):
        from PySide6.QtWidgets import QLabel, QComboBox, QCheckBox

        w = self.win
        entry = dict(status="暂停 · 12 费", window=42, pid=17)
        w.plan["actions"].append({"op": "pulse"})
        dlg = AssistDialog(w, entry, "start")
        self.assertEqual(dlg.findChildren(QCheckBox), [])
        self.assertEqual(dlg.findChildren(QComboBox), [dlg.start])
        self.assertEqual(
            {v.text() for v in dlg.findChildren(QLabel)},
            {dlg.header.text(), "下一步", "时机", dlg.timing.text()},
        )
        self.assertIn("12 费", dlg.header.text())
        dlg.start.setCurrentIndex(4)
        self.assertIn("双键", dlg.timing.text())
        dlg.submit.click()
        self.assertEqual(dlg.options["index"], 4)
        self.assertTrue(dlg.options["native"])
        self.assertFalse(dlg.options["automatic"])
        dlg.deleteLater()

    def test_dock_timing_and_button_events(self):
        job = SimpleNamespace(payload=self.win.plan, options=dict(writable=True), controls=Controls())
        strip = AssistStrip(self.win, job)
        strip.show()
        self.addCleanup(strip.deleteLater)
        self.addCleanup(strip.close)
        strip.display(Guide(2, False, "可露希尔 开 S2  (8, 2)", "3 费 · 刻度 12", "常速 · 现 3 费 · 现在"))
        APP.processEvents()
        self.assertTrue(strip.windowFlags() & Qt.WindowDoesNotAcceptFocus)
        self.assertEqual(strip.geometry().right() + strip.GAP + 1, self.ball.x())
        self.assertIn("03/04", strip.count.text())
        self.assertIn("S2", strip.title.text())
        self.assertIn("刻度 12", strip.timing.text())
        strip.advance.click()
        strip.back.click()
        strip.toggle.click()
        self.assertEqual([job.controls.manual.get_nowait() for _ in range(3)], ["next", "back", "toggle"])
        strip.display(Guide(2, True, "可露希尔 开 S2", "3 费 · 刻度 12", "接管中"))
        self.assertFalse(strip.advance.isEnabled())
        self.assertIn("交还", strip.toggle.text())

    def test_read_only_job_loop_and_reopen_checkpoint(self):
        w = self.win
        saved = deepcopy(w.plan)
        io = Mock(h=42, pid=17, write=False)
        with (
            patch("win32event.CreateMutex"),
            patch("win32api.GetLastError", return_value=0),
            patch.object(self.engine.pc, "Client", return_value=io),
            patch("pc.gui.IsWindow", return_value=False),
            patch("pc.gui.GetForegroundWindow", return_value=42),
            patch("pc.key", return_value=False),
            patch("arkdot.assist.controller.read_hud", return_value=reading(0, 22, 12)),
            patch("arkdot.assist.controller.Pointer") as pointer,
        ):
            w.begin_assist(dict(index=1, window=42, pid=17, policy="late", automatic=False, writable=False))
            try:
                wait_for(lambda: "指挥中心" in w.strip.title.text())
                w.strip.advance.click()
                wait_for(lambda: "S2" in w.strip.title.text())
                self.assertEqual(last_cursor(w.plan), 2)
                self.assertEqual(last_cursor(dict(w.plan, stage="0-2")), 0)
                w.strip.finish.click()
                wait_for(lambda: w.job is None)
            finally:
                if w.job:
                    w.stop()
                    wait_for(lambda: w.job is None)
            pointer.assert_not_called()
            io.release.assert_called_once()
            self.assertEqual(w.index, 2)
            self.assertEqual(w.plan, saved)
            self.assertFalse(w.assisting)
            self.assertTrue(w.isVisible())
            self.assertTrue(self.ball.isVisible())

    def test_recover_plan_snapshot_and_progress_is_undoable(self):
        from arkdot.editor.dialogs import Logs

        doc = opening()
        saved = deepcopy(doc)
        doc["actions"][0]["at"]["dp"] = 21
        job = axis_live.LiveJob(doc, MAA, {})
        axis_live.Journal(job.path)("停止 · 仍在运行")
        appdata.save_json(job.path / "progress.json", {"next": 2})
        with patch("arkdot.editor.dialogs.RUNS", axis_live.RUNS):
            dialog = Logs(self.win)
            self.assertTrue(dialog.restore.isEnabled())
            dialog.restore.click()
            self.assertEqual(self.win.index, 2)
            self.assertEqual(self.win.plan, doc)
            self.assertTrue(self.win.dirty)
            self.win.undo()
            self.assertEqual(self.win.plan, saved)
            self.assertEqual(appdata.read_json(job.path / "plan.json"), doc)
            dialog.deleteLater()


if __name__ == "__main__":
    unittest.main(verbosity=2)
