"""Local regression suite. No keyboard or mouse is sent to the game."""

import os
import sys
import tempfile
import time
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QPA_FONTDIR"] = "C:/Windows/Fonts"
os.environ["QT_SCALE_FACTOR"] = "1"

import cv2
import numpy as np
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QInputDialog

from arkdot import appdata
import arkdot.engine.live as axis_live
from arkdot.engine.adapter import OPS, SAMPLE, Axis
from arkdot.editor.forms import AxisSettings, EditAction
from arkdot.engine.install import verify
from arkdot.editor.dialogs import Cards, Simulation, TimerReference
from arkdot.editor.window import AxisWindow
from arkdot.desktop.ball import FloatingBall
from arkdot.desktop.overlay import Launcher
from arkdot.desktop.preferences import Preferences
from arkdot.recruitment.recognition import Scanner
from arkdot.recruitment.results import ChoiceRow, ResultPanel
from arkdot.desktop.theme import apply_theme, font

MAA = appdata.maa_root(appdata.maa_path())
TAGS = ("远程位", "费用回复", "输出", "生存", "削弱")
APP = QApplication.instance() or QApplication([])
APP.setQuitOnLastWindowClosed(False)
apply_theme(APP)


def wait_for(predicate, seconds=12):
    due = time.monotonic() + seconds
    while not predicate():
        APP.processEvents()
        if time.monotonic() > due:
            raise TimeoutError("后台任务超时")
        time.sleep(0.005)
    APP.processEvents()


def push(parent, name):
    btn = next(
        c for c in parent.findChildren(QAbstractButton) if c.accessibleName() == name or c.text() == name
    )
    QTest.mouseClick(btn, Qt.LeftButton)
    APP.processEvents()


def recruit_sample(tags=TAGS, selected=-1, dx=4, dy=75):
    canvas = QImage(1280, 720, QImage.Format_ARGB32)
    canvas.fill(QColor("#dddddd"))
    with QPainter(canvas) as p:
        for i, n in enumerate(tags):
            r = QRect(235 + (i % 3) * 199 + (i // 3) * dx, 310 + (i // 3) * dy, 162, 52)
            p.fillRect(r, QColor("#097dbf" if i == selected else "#2e3031"))
            p.setFont(font(min(28, 150 // len(n)), True))
            p.setPen(QColor("#ffffff"))
            p.drawText(r, Qt.AlignCenter, n)
    return np.frombuffer(canvas.bits(), dtype=np.uint8).reshape(720, 1280, 4).copy()


def portrait_sample():
    image = np.zeros((540, 960, 3), np.uint8)
    patch_ = np.random.default_rng(42).integers(0, 255, (18, 24, 1), dtype=np.uint8)
    image[481:517, 776:824] = patch_.repeat(2, 0).repeat(2, 1)
    return image


class TestRecruit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scanner = Scanner(MAA)
        cls.pool = cls.scanner.load_pool()

    def test_ocr_scale_and_offset(self):
        for scale in (0.5, 0.75, 1.0, 1.5, 2.0):
            with self.subTest(scale=scale):
                img = cv2.resize(recruit_sample(), None, fx=scale, fy=scale)
                h, w = img.shape[:2]
                desktop = np.zeros((h + 80, w + 400, 4), np.uint8)
                desktop[41 : h + 41, 197 : w + 197] = img
                pool, result = self.scanner.read_desktop((desktop, {"left": -400, "top": 0}, (-203, 41, w, h)))
                self.assertEqual([r.tags for r in result], [TAGS])
                self.assertLess(abs(result[0].bounds[0] - (-203 + 235 * scale)), 3)
                self.assertTrue(all(r.stars == 4 for r in pool.best(TAGS)))

    def test_multiple_windows_and_bad_frame(self):
        template = recruit_sample()
        frame = np.hstack([template, template])
        self.assertEqual(len(self.scanner.locate(frame, self.pool)), 2)
        template[385:438, 438:602] = 230
        self.assertEqual(self.scanner.recognize(template, self.pool), [])

    def test_every_cn_tag_with_a_selected_button(self):
        words = sorted(self.pool.names)
        for scale in (0.5, 0.75, 1, 1.5, 2):
            for offset in range(0, len(words), 5):
                expected = tuple((words * 2)[offset : offset + 5])
                image = recruit_sample(expected, selected=1, dx=7, dy=71)
                sample = cv2.resize(image, None, fx=scale, fy=scale)
                with self.subTest(scale=scale, tags=expected):
                    self.assertEqual(self.scanner.recognize(sample, self.pool), [expected])

    def test_fresh_grid_and_only_changed_crops_reach_ocr(self):
        scanner = self.scanner
        scanner.warm_up()
        scanner._words.clear()
        other = ("近战位", *TAGS[1:])
        with patch.object(scanner, "session", wraps=scanner.session) as session:
            for dx, expected in [(0, TAGS), (98, TAGS), (94, other), (23, other), (90, TAGS)]:
                canvas = np.zeros((720, 1400, 4), np.uint8)
                canvas[:, dx : dx + 1280] = recruit_sample(expected)
                panels = scanner.locate(canvas, self.pool)
                self.assertEqual([p.tags for p in panels], [expected])
                self.assertLess(abs(panels[0].bounds[0] - dx - 235), 3)
            self.assertEqual(
                [c.args[1][scanner.input_name].shape[0] for c in session.run.call_args_list], [5, 1]
            )

    def test_cache_is_invalidated_when_the_pool_changes(self):
        with tempfile.TemporaryDirectory(dir=appdata.ROOT / ".venv") as folder:
            scanner = Scanner(Path(folder))
            scanner.resources.mkdir()
            path = scanner.resources / "recruitment.json"
            original = (MAA / "resource/recruitment.json").read_bytes()
            path.write_bytes(original)
            old = scanner.load_pool()
            self.assertIs(old, scanner.load_pool())
            scanner._words[b"probe"] = "旧词条"
            path.write_bytes(original + b"\n")
            self.assertIsNot(old, scanner.load_pool())
            self.assertFalse(scanner._words)

    def test_all_ties(self):
        best = self.pool.best(TAGS)
        self.assertGreater(len(best), 1)
        self.assertIn(("削弱",), [r.tags for r in best])
        self.assertIn(("远程位", "生存"), [r.tags for r in best])
        high = self.pool.best(("特种干员", "高级资深干员", "爆发", "费用回复", "召唤"))
        self.assertTrue(all(r.stars == 6 and "高级资深干员" in r.tags for r in high))
        with self.assertRaises(ValueError):
            self.pool.best(TAGS[:-1])

    def test_floating_entry_and_result(self):
        ball = FloatingBall(MAA)
        ball.show()
        self.addCleanup(ball.shutdown)
        self.addCleanup(ball.hide)
        self.assertIsNone(ball.panel)
        QTest.mouseClick(ball, Qt.LeftButton)
        self.assertIsInstance(ball.panel, Launcher)
        self.assertLessEqual(ball.width(), 50)
        with patch(
            "arkdot.recruitment.recognition.capture_screen",
            return_value=(recruit_sample(), {"left": 0, "top": 0}, None),
        ):
            push(ball.panel, "公招识别")
            wait_for(lambda: not ball.busy)
            self.assertIsInstance(ball.panel, ResultPanel)
            choices = ball.panel.findChildren(ChoiceRow)
            self.assertEqual(len(choices), len(self.pool.best(TAGS)))
            row = next(r for r in choices if r.collapsible)
            original = row.height()
            row.click()
            APP.processEvents()
            self.assertGreater(row.height(), original)
            push(ball.panel, "返回工具")
            self.assertIsInstance(ball.panel, Launcher)
            QTest.mouseClick(ball, Qt.LeftButton)
            self.assertIsNone(ball.panel)
            QTest.mouseClick(ball, Qt.MiddleButton)
            wait_for(lambda: not ball.busy)
            self.assertIsInstance(ball.panel, ResultPanel)
            push(ball.panel, "收起")
            self.assertIsNone(ball.panel)

    def test_ball_to_editor_and_back(self):
        with patch("arkdot.desktop.ball.preferences", return_value={}):
            ball = FloatingBall(MAA)
        self.addCleanup(ball.shutdown)
        self.addCleanup(ball.hide)
        ball.show()
        ball.toggle()
        push(ball.panel, "操作轴")
        wait_for(lambda: ball.studio is not None and ball.studio.isVisible())
        studio = ball.studio
        self.addCleanup(studio.hide)
        studio.pulse()
        self.assertTrue(studio.dirty)
        push(studio, "收回浮窗，保留当前编辑")
        self.assertFalse(studio.isVisible())
        ball.toggle()
        push(ball.panel, "操作轴")
        self.assertIs(ball.studio, studio)
        self.assertEqual(studio.plan["actions"][1]["op"], "pulse")
        studio.undo()
        self.assertFalse(studio.dirty)

    def test_retry_and_fresh_capture_after_window_move(self):
        ball = FloatingBall(MAA)
        self.addCleanup(ball.shutdown)
        self.addCleanup(ball.hide)
        ball.show()
        good = recruit_sample()
        rect = {"left": 0, "top": 0}
        bad = (np.zeros_like(good), rect, (0, 0, 1280, 720))
        with (
            patch(
                "arkdot.recruitment.recognition.capture_screen", side_effect=[bad, (good, rect, None)]
            ) as full,
            patch(
                "arkdot.recruitment.recognition.capture_client",
                side_effect=[(good, rect, None), (good, {"left": -1280, "top": 0}, None), None],
            ) as client,
        ):
            for position in (235, -1045, 235):
                ball.scan()
                wait_for(lambda: not ball.busy)
                self.assertEqual(ball.panel.avoid[0][0], position)
            self.assertEqual(full.call_count, 2)
            self.assertEqual(client.call_count, 3)


class TestWorkbench(unittest.TestCase):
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
        self.addCleanup(self.engine.portraits.catalog.cache_clear)
        for obj, key, new in [
            (appdata, "PREFS", self.root / "settings.json"),
            (axis_live, "RUNS", self.root / "runs"),
            (self.engine.portraits, "BOOK", self.root / "portraits.json"),
        ]:
            context = patch.object(obj, key, new)
            context.start()
            self.addCleanup(context.stop)
        self.engine.portraits.catalog.cache_clear()
        self.win = AxisWindow(self.ball, self.engine, self.engine.startup({}))
        self.win.show()
        APP.processEvents()
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.hide)
        self.addCleanup(self.win.shutdown)

    def test_integrity_and_sample(self):
        verify()
        self.assertGreaterEqual(len(self.engine.portraits.extracted()[0]), 2160)
        self.assertEqual([s.kind for s in self.win.steps], ["deploy", "skill", "retreat"])
        self.assertEqual(self.win.map.focus_tile, (2, 3))
        self.assertEqual(self.engine.plan.level("12-17磨难")["stageId"], "tough_12-15")
        self.assertTrue(self.engine.portraits.known("桃金娘"))
        self.assertGreater(self.win.list.count(), 0)

    def test_map_positions(self):
        for stage in ("0-2", "H7-1", "12-17磨难"):
            self.win.map.set_level(self.engine.plan.level(stage))
            for width, height in ((780, 485), (1080, 640), (1536, 910)):
                self.win.resize(width, height)
                APP.processEvents()
                for cell, tile, center, _ in self.win.map.tiles:
                    if not tile["buildableType"] or not all(0 < x < 1 for x in center):
                        continue
                    point = self.win.map.point(center)
                    self.assertEqual(self.win.map.hit(point), ("tile", cell), (stage, cell, width))

    def test_click_change_target_reorders_and_undo(self):
        point = self.win.map.point(self.engine.plan.project(self.win.map.stage, 4, 3, False))
        QTest.mouseClick(self.win.map, Qt.LeftButton, Qt.NoModifier, point.toPoint())
        self.assertEqual(self.win.steps[1].tile, (4, 3))
        self.win.list.setCurrentRow(2)
        self.win.move_action(-1)
        self.assertIn("不能倒退", self.win.status_label.text())
        self.assertFalse(self.win.run_btn.isEnabled())
        self.win.undo()
        self.assertTrue(self.win.run_btn.isEnabled())
        self.win.undo()
        self.assertFalse(self.win.dirty)
        self.win.redo()
        self.assertTrue(self.win.dirty)
        self.win.duplicate()
        self.assertEqual(len(self.win.plan["actions"]), 4)
        self.win.remove()
        self.assertEqual(len(self.win.plan["actions"]), 3)

    def test_settings_roundtrip(self):
        dialog = AxisSettings(self.win)
        dialog.stage.setText("H7-1")
        dialog.external.setChecked(True)
        dialog.apply()
        self.win.reset_plan(dialog.data, None)
        path = self.root / "新建轴.json"
        self.win.save_to(path)
        saved = self.engine.load(path)
        self.assertTrue(saved["external_ruler"])
        self.assertEqual(saved["stage"], "H7-1")
        self.assertEqual(self.engine.startup(appdata.preferences())[0], saved)
        self.assertFalse(self.win.dirty)
        with self.assertRaises(ValueError):
            self.win.save_to(SAMPLE)
        with self.assertRaises(ValueError):
            dialog.stage.setText("不存在的关卡")
            dialog.apply()

    def test_forms(self):
        for kind in OPS:
            dialog = EditAction(self.win, kind=kind, tile=(2, 3), name="月见夜")
            dialog.show()
            APP.processEvents()
            dialog.apply()
            self.assertEqual(dialog.item["op"], kind)
            self.assertEqual("tile" in dialog.item, kind not in ("wait", "pulse"))
            self.assertEqual("at" in dialog.item, kind not in ("slow_point", "pulse"))
        bad = EditAction(self.win, kind="wait")
        bad.at.setText("13s28")
        with self.assertRaisesRegex(ValueError, "接入费用尺"):
            bad.apply()
        bad.at.setText("16+6")
        bad.lead.setText("4")
        with self.assertRaises(ValueError):
            bad.apply()

    def test_per_action_settings(self):
        dialog = EditAction(self.win, kind="deploy", name="测试", tile=(2, 3))
        dialog.at.setText("16+20%")
        dialog.after.setCurrentIndex(dialog.after.findData("step_after"))
        dialog.cost.setText("0")
        dialog.skip.setChecked(True)
        dialog.locate.setCurrentIndex(dialog.locate.findData("slot"))
        dialog.slot.setText("2")
        dialog.count.setText("9")
        dialog.apply()
        a = dialog.item
        self.assertEqual((a["slot"], a["count"], a["cost"]), (2, 9, 0))
        self.assertTrue(a["step_after"] and a["skip_deploy_check"])
        self.assertEqual(a["at"], {"dp": 16, "pct": 20.0})

    def test_saved_draft_and_settings_validation(self):
        path = self.root / "保存.json"
        for x in (1, 2):
            appdata.save_json(path, {"值": x})
            self.assertEqual(appdata.read_json(path), {"值": x})
        self.assertEqual(appdata.validate_paths({"maa": str(MAA / "resource")})["maa"], str(MAA))
        with self.assertRaises(ValueError):
            appdata.validate_paths({"maa": str(MAA), "arklab": str(self.root)})
        opacity = self.ball.opacity
        preferences = Preferences(self.ball)
        preferences.slider.setValue(52)
        original_size, original_pos = self.ball.size(), self.ball.pos()
        preferences.diameter.setValue(30)
        self.assertLess(self.ball.width(), original_size.width())
        self.assertEqual(self.ball.opacity, 52)
        preferences.reject()
        self.assertEqual(self.ball.opacity, opacity)
        self.assertEqual(self.ball.size(), original_size)
        self.assertEqual(self.ball.pos(), original_pos)

    def test_preflight_and_resume(self):
        plan = {
            "stage": "0-2",
            "external_ruler": True,
            "actions": [
                [{"dp": 10, "tick": 5}, "deploy", "桃金娘", 2, 3, "R"],
                {"op": "slow_point", "tile": [2, 3]},
                [{"seconds": 13, "tick": 28}, "skill", "桃金娘"],
                [{"dp": 25, "tick": 4}, "retreat", "桃金娘"],
                [1400, "wait"],
            ],
        }
        original = deepcopy(plan)
        resumed, info = self.engine.preflight(plan, 2)
        self.assertEqual(len(resumed["actions"]), 2)
        self.assertEqual(resumed["on_field"]["桃金娘"], [2, 3])
        self.assertEqual(resumed["_resume"]["slow_tile"], [2, 3])
        self.assertIn("13s28", info)
        self.assertIn("停止", info)
        self.assertEqual(plan, original)
        cd = {"stage": "0-2", "actions": [[{"cd": 591}, "wait"], [{"cd": 585}, "wait"]]}
        self.assertIn("冷却卡", self.engine.preflight(cd)[1])
        with self.assertRaisesRegex(ValueError, "不能倒退"):
            self.engine.preflight({"stage": "0-2", "actions": [[99, "wait"], [98, "wait"]]})

    def test_arklab_and_report(self):
        sim = Simulation(self.win)
        payload = sim.payload
        self.assertEqual(payload["stage"], "main_00-02")
        report = {k: v for k, v in payload.items() if k != "actions"}
        report["rows"] = [
            {
                "wins": 1,
                "trials": 1,
                "end": 1520,
                "leaks": 0,
                "actions": payload["actions"],
                "errors": [],
                "inputs": [[126, 0, 16, 6], [1400, 1, 45, 8], [1500, 2, 48, 18]],
            }
        ]
        sim.show_report((self.root, report))
        sim.apply()
        self.assertEqual(self.win.plan["actions"][0][0], 126)
        self.assertIn("月见夜", self.win.plan["portraits"])
        path = self.root / "report.json"
        appdata.save_json(path, report)
        self.assertEqual(self.engine.load(path)["actions"][0][0], 126)
        sim.close()

    def test_local_portraits_and_card_dialog(self):
        self.win.image = portrait_sample()
        self.win.map.set_picture(self.win.image)
        point = [800 / 960, 499 / 540]
        dlg = Cards(self.win)
        with patch.object(QInputDialog, "getText", return_value=("测试卡片", True)):
            dlg.pick(point)
        self.assertEqual(dlg.current(), "测试卡片")
        chip = self.win.plan["portraits"]["测试卡片"]
        api = self.engine.portraits
        self.assertTrue(api.remember("测试卡片", chip))
        self.assertFalse(api.remember("测试卡片", chip))
        matched, score = api.resolve(self.win.image, "测试卡片")
        self.assertAlmostEqual(matched[0], point[0], places=2)
        self.assertGreater(score, 0.86)
        api.forget("测试卡片", chip)
        self.assertFalse(api.known("测试卡片"))
        with patch.object(QInputDialog, "getText", return_value=("改名", True)):
            dlg.rename()
        self.assertIn("改名", self.win.plan["cards"])
        dlg.remove()
        self.assertNotIn("改名", self.win.plan["cards"])
        with self.assertRaisesRegex(ValueError, "仍在使用"):
            self.engine.manager.remove(self.win.plan, "月见夜")
        dlg.close()

    def test_picture_load_and_timer_reset(self):
        picture = self.root / "画面.png"
        cv2.imencode(".png", portrait_sample())[1].tofile(str(picture))
        self.win.read_picture(picture)
        wait_for(lambda: not self.win.reading)
        self.assertEqual(self.win.image.shape, (540, 960, 3))
        self.assertFalse(self.win.map.image.isNull())
        ref = TimerReference(self.win)
        self.assertEqual(ref.seen, [])
        ref.reset()
        self.win.clear_picture()
        self.assertTrue(self.win.map.image.isNull())

    def test_no_live_input_on_missing_window_or_cancel(self):
        with (
            patch("arkdot.editor.window.notice", return_value=False),
            patch.object(self.engine.pc, "game", side_effect=[RuntimeError("未找到游戏"), 1]),
            patch.object(axis_live.LiveJob, "launch") as launch,
        ):
            self.win.live(False)
            self.win.live(False)
            launch.assert_not_called()
        self.assertIsNone(self.win.job)

    def test_execution_snapshot_check_only(self):
        job = axis_live.LiveJob(self.win.plan, MAA, {})
        with patch("runner.run") as real, patch.object(self.engine.pc, "Client") as client:
            self.assertEqual(axis_live.run_job(job.path, check=True), 0)
            self.assertIn("校验通过", job.status())
            job.stop()
            self.assertEqual(axis_live.run_job(job.path), 1)
            client.assert_not_called()
            real.assert_not_called()

    def test_mocked_run_progress_and_restore(self):
        with (
            patch("arkdot.editor.window.notice", return_value=True),
            patch.object(self.engine.pc, "game", return_value=42),
            patch.object(axis_live.LiveJob, "launch") as launch,
            patch.object(axis_live.LiveJob, "poll", side_effect=[None, None, 1]),
        ):
            self.win.live()
            launch.assert_called_once()
            self.assertTrue(self.ball.isHidden())
            job = self.win.job
            log = axis_live.Journal(job.path)
            log("切回游戏按 F8 开始")
            self.win.poll_job()
            self.assertIn("F8", self.win.strip.message)
            log("输入 Seize 屏幕 1920×1080 客户区 1280×720")
            log("#2 准备 月见夜")
            self.win.poll_job()
            self.assertIn("2/3  技能 月见夜", self.win.strip.message)
            self.win.stop()
            self.assertTrue((job.path / "stop").exists())
            self.win.poll_job()
            self.assertIsNone(self.win.job)
            self.assertTrue(self.ball.isVisible())
            self.assertTrue(self.win.isVisible())

    def test_second_automated_session_never_opens_client(self):
        with (
            patch("win32event.CreateMutex") as mutex,
            patch("win32api.GetLastError", return_value=183),
            patch.object(self.engine.pc, "Client") as client,
        ):
            self.assertFalse(axis_live.run_authorized(self.win.plan, lambda _: None, {"window": 42}))
            client.assert_not_called()
            mutex.return_value.Close.assert_called_once()

    def test_live_wrapper_with_fake_game_and_f8(self):
        job = axis_live.LiveJob(self.win.plan, MAA, {})
        io = Mock(h=42)
        keys = iter([False, True])
        with (
            patch.object(self.engine.pc, "Client", return_value=io),
            patch.object(self.engine.pc, "key", side_effect=lambda k: next(keys) if k == 0x77 else False),
            patch.object(self.engine.pc.gui, "GetForegroundWindow", return_value=42),
            patch.object(self.engine.pc.gui, "GetWindowRect", return_value=(0, 0, 1920, 1080)),
            patch.object(self.engine.pc.gui, "GetCursorPos", return_value=(0, 0)),
            patch("win32event.CreateMutex"),
            patch("win32api.GetLastError", return_value=0),
            patch("runner.prepare_battle", return_value=self.win.plan),
            patch("runner.execute") as execute,
        ):
            self.assertEqual(axis_live.run_job(job.path), 0)
            execute.assert_called_once()
            io.release.assert_called_once()
            self.assertIn("执行完成", job.status())

    def test_quit_protects_draft(self):
        self.ball.studio = self.win
        self.addCleanup(setattr, self.ball, "studio", None)
        self.win.pulse()
        with (
            patch("arkdot.editor.window.notice", side_effect=[False, True]),
            patch.object(QApplication, "exit") as exit_app,
        ):
            self.ball.quit_tool()
            exit_app.assert_not_called()
            self.ball.quit_tool()
            exit_app.assert_called_once_with(0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
