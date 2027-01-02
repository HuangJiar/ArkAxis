"""Offline regression for all-operator identity, PC pre-battle reading and local preview."""

import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2 as cv
import numpy as np

from arkdot import appdata
from arkdot.editor.preview import LocalPreview, steps_for
from arkdot.battle.screen import (
    PreBattle,
    confirm_squad,
    level_from_text,
    prebattle,
    squad_name,
)
from arkdot.operators.cards import match_cards, source_id
from tools.operator_check import strip_fixture, verify_roster
from arkdot.operators.catalog import by_id, canonical, lookup, roster, search
from tests.test_recording import (
    APP,
    MAA,
    Axis,
    AxisWindow,
    BattleTake,
    EditAction,
    FloatingBall,
    Options,
    Reference,
    Review,
    Setup,
    panel,
    reading,
    wait_for,
)


def demo():
    return {
        "stage": "OF-7",
        "clock": "bar",
        "actions": [
            {
                "op": "deploy",
                "at": {"dp": 17, "tick": 8},
                "name": "可露希尔",
                "tile": [8, 2],
                "face": "D",
                "_skill": 3,
            },
            {
                "op": "deploy",
                "at": {"dp": 13, "tick": 6},
                "name": "忍冬",
                "tile": [7, 3],
                "face": "R",
                "_skill": 2,
            },
            {
                "op": "deploy",
                "at": {"dp": 11, "tick": 18},
                "name": "阿米娅(医疗)",
                "tile": [7, 4],
                "face": "R",
                "_skill": 1,
            },
            {"op": "skill", "at": {"dp": -3, "tick": 25}, "tile": [7, 3]},
            {"op": "deploy", "at": None, "tile": [9, 4], "name": "12F", "face": "L"},
            {"op": "retreat", "at": {"dp": 8, "tick": 1}, "tile": [7, 3]},
        ],
    }


def first(p, name):
    return next(i for i in p.catalog()[name] if isinstance(i, int))


def formation(engine):
    root = engine.paths.RESOURCE
    image = np.zeros((720, 1280, 3), np.uint8)
    f = root / "template" / "Battle" / "StartButton" / "BattleStartNormal.png"
    icon = cv.imdecode(np.fromfile(str(f), np.uint8), cv.IMREAD_COLOR)
    btn = cv.resize(icon, None, fx=0.90, fy=0.90, interpolation=cv.INTER_AREA)
    image[369 : 369 + btn.shape[0], 999 : 999 + btn.shape[1]] = btn
    return image


class CoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Axis(MAA, {})

    def test_every_id_and_skill(self):
        samples = verify_roster(self.engine)
        self.assertGreaterEqual(len(samples), 1425)
        self.assertGreaterEqual(len(by_id()), 473)
        self.assertGreaterEqual(sum(len(u["skills"]) for u in roster()[0].values()), 1035)
        self.assertEqual({u["stars"] for u in roster()[0].values()}, set(range(1, 7)))
        self.assertEqual(len({u["profession"] for u in roster()[0].values()}), 8)

    def test_forms_filters_and_user_defined_names(self):
        p = self.engine.portraits
        for alias, name in [
            ("阿米娅（医疗）", "阿米娅(医疗)"),
            (" 阿米娅（术师）", "阿米娅"),
            ("char_1001_amiya2", "阿米娅(近卫)"),
            ("mechanist", "Mechanist(卫戍协议)"),
            ("mon3tr", "Mon3tr"),
        ]:
            self.assertEqual(canonical(alias), name)
            self.assertEqual(p.lookup(alias), name)
            self.assertIs(lookup(alias), roster()[0][name])
        self.assertEqual(list(search("阿米娅", profession="医疗", stars=5)), ["阿米娅(医疗)"])
        self.assertIn("阿米娅(医疗)", list(search("char_1037_amiya3")))
        self.assertEqual(canonical("@卡片3"), "@卡片3")
        ids = p.extracted()[1]
        self.assertTrue(
            all(source_id(i, ids) in (None, "token_10002_kalts_mon3tr") for i in p.catalog()["Mon3tr(召唤物)"])
        )
        self.assertNotEqual(p.catalog()["Mon3tr"], p.catalog()["Mon3tr(召唤物)"])

    def test_bright_dim_and_small_cards(self):
        p = self.engine.portraits
        names = (
            "阿米娅",
            "阿米娅(近卫)",
            "阿米娅(医疗)",
            "鸿雪",
            "薇薇安娜",
            "忍冬",
            "可露希尔",
            "Mon3tr",
            "Mon3tr(召唤物)",
        )
        group = [(name, first(p, name)) for name in names]
        for width in (640, 960, 1920):
            image = strip_fixture(p.extracted()[2], group, width=width)
            cards = match_cards(p, image)
            self.assertEqual([m.name for m in cards], list(names))
            for hit in cards:
                self.assertIn(hit.name, match_cards(p, image, hit.point)[0].choices)
        self.assertFalse(match_cards(p, np.zeros((540, 960, 3), np.uint8)))
        self.assertFalse(match_cards(p, np.random.default_rng(7).integers(0, 255, (540, 960, 3), np.uint8)))

    def test_visible_card_binding_reuses_screen_results(self):
        from types import SimpleNamespace

        from arkdot.operators.cards import CardMatch

        e = self.engine
        step = SimpleNamespace(name="可露希尔", kind="deploy", path=[None])
        picture = np.zeros((540, 960, 3), np.uint8)
        hit = CardMatch((0.43, 0.92), 0.94, ("可露希尔",))
        ambiguous = CardMatch((0.43, 0.92), 0.92, ("可露希尔", "候选"))
        with patch.object(e.portraits, "resolve") as resolve:
            self.assertEqual(e.binding({}, step, picture, [hit])[0], hit.point)
            self.assertIsNone(e.binding({}, step, picture, [ambiguous])[0])
            resolve.assert_not_called()

    def test_tied_art_keeps_all_candidates(self):
        p = self.engine.portraits
        name = "暮落(集成战略)"
        im = strip_fixture(p.extracted()[2], [(name, first(p, name))])
        hit = match_cards(p, im)[0]
        self.assertEqual(hit.name, "")
        self.assertEqual(set(hit.choices), {name, "暮落"})

    def test_selection_validation_and_formation(self):
        e = self.engine
        p = level_from_text(e, ["OPERATIONOF-7"], ["一锤定音"])
        self.assertEqual(p, PreBattle("关卡选择", "OF-7", "一锤定音"))
        self.assertIsNone(level_from_text(e, ["OF-7"], [""]))
        self.assertIsNone(level_from_text(e, ["OF-7", "OF-7"], ["错误标题"]))
        self.assertIsNone(level_from_text(e, ["ZZZ-888"], [""]))
        self.assertEqual(level_from_text(e, ["OF-7", "OF-7"], ["", ""]), p)
        im = np.zeros((1080, 1920, 3), np.uint8)
        im[957:1020, 1595:1866] = (190, 130, 0)
        with patch(
            "arkdot.battle.screen._lines",
            return_value=["OPERATIONOF-7", "OF-7", "一锤定音", "一锤定音", "开始行动"],
        ):
            self.assertEqual(prebattle(e, im), p)
        self.assertIsNone(prebattle(e, im[:720]))
        with patch("arkdot.battle.screen._lines", return_value=["可露希尔"] * 3 + [""] * 33):
            s = prebattle(e, formation(e))
            self.assertEqual(s, PreBattle("行动编队", members=("可露希尔",)))
            self.assertEqual(confirm_squad(s, PreBattle("行动编队", members=("忍冬",))).members, ())
            self.assertEqual(confirm_squad(s, None).members, ())

    def test_operator_reading_consensus(self):
        self.assertEqual(squad_name(["阿米娅"] * 3, "医疗"), "阿米娅(医疗)")
        self.assertEqual(squad_name(["阿米娅"] * 3, ""), "")
        self.assertEqual(squad_name(["遥", "遥", ""], "重装"), "遥")
        self.assertEqual(squad_name(["望", "", ""], "特种"), "")
        self.assertEqual(squad_name(["暮落"] * 3, "重装"), "")
        self.assertEqual(squad_name(["逻各斯", "逻各斯", "逻各斯王"], "术师"), "逻各斯")

    def test_local_time_warnings_and_occupancy(self):
        doc = demo()
        before = deepcopy(doc)
        states = steps_for(self.engine, doc)
        self.assertEqual(doc, before)
        self.assertEqual([len(s.units) for s in states], [1, 2, 3, 3, 4, 3])
        self.assertIn("Q.E.D.", states[0].summary)
        self.assertEqual(states[3].target, "忍冬")
        self.assertEqual(states[3].skill, 2)
        self.assertNotIn("负费", states[3].note)
        self.assertLess(states[3].when["dp"], 0)
        self.assertIn("补填", states[4].note)
        self.assertFalse(any(u.name == "忍冬" for u in states[-1].units))
        with self.assertRaises(ValueError):
            steps_for(self.engine, {"stage": "OF-7", "actions": []})


class OperatorUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Axis(MAA, {})
        cls.ball = FloatingBall(MAA)
        cls.ball.engine = cls.engine
        wait_for(lambda: not cls.ball.preparing)

    @classmethod
    def tearDownClass(cls):
        cls.ball.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=appdata.ROOT / ".venv")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        original = patch.object(appdata, "PREFS", self.root / "prefs.json")
        original.start()
        self.addCleanup(original.stop)
        self.win = AxisWindow(self.ball, self.engine, self.engine.startup({}))
        self.win.show()
        APP.processEvents()
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.hide)
        self.addCleanup(self.win.shutdown)

    def test_game_read_without_plan_changes_and_undo(self):
        win = self.win
        old = deepcopy(win.plan)
        stage = PreBattle("关卡选择", "OF-7", "一锤定音")
        with patch.object(self.engine, "read_picture", return_value=(None, stage.description, stage, [])):
            win.read_picture()
            wait_for(lambda: not win.reading)
        self.assertEqual(win.plan, old)
        self.assertTrue(win.use_stage.isVisible())
        self.assertEqual(Setup(win).stage.text(), "OF-7")
        win.use_stage.click()
        self.assertEqual(win.plan["stage"], "OF-7")
        self.assertEqual(win.plan["actions"], [])
        self.assertNotIn("示例", win.top.name.text())
        win.undo()
        self.assertEqual(win.plan, old)
        dialog = Setup(win)
        dialog.show()
        with patch.object(self.engine, "detect_stage", return_value=stage):
            dialog.read_stage()
            wait_for(lambda: dialog.detect.isEnabled())
        self.assertEqual(dialog.stage.text(), "OF-7")
        dialog.reject()

    def test_two_frame_squad_filter_never_limits_full_roster(self):
        page = PreBattle("行动编队", members=("风笛", "可露希尔", "遥"))
        partial = PreBattle("行动编队", members=("风笛", "望", "遥"))
        win = self.win
        old = deepcopy(win.plan)
        with (
            patch.object(self.engine.pc, "Client") as client,
            patch("arkdot.engine.adapter.prebattle", side_effect=(page, partial)),
        ):
            client.return_value.grab.return_value = formation(self.engine)
            win.read_picture()
            wait_for(lambda: not win.reading)
            self.assertEqual(client.return_value.grab.call_count, 2)
        self.assertEqual(win.squad_names, ("风笛", "遥"))
        self.assertTrue(win.open_squad.isVisible())
        self.assertEqual(win.plan, old)
        ref = Reference(win, squad=win.squad_names)
        self.assertEqual(ref.list.count(), 2)
        ref.current_team.setChecked(False)
        self.assertEqual(ref.list.count(), len(roster()[0]))
        ref.profession.setCurrentIndex(ref.profession.findData("医疗"))
        ref.stars.setCurrentIndex(ref.stars.findData(5))
        ref.find.setText("阿米娅")
        self.assertEqual(ref.list.count(), 1)
        self.assertEqual(ref.list.item(0).text(), "阿米娅(医疗)")

    def test_preview_rewinds_and_skill_roundtrip(self):
        win = self.win
        win.commit(demo())
        win.list.setCurrentRow(3)
        preview = LocalPreview(win)
        preview.show()
        APP.processEvents()
        self.assertIn("负费半速", preview.title.text())
        self.assertNotIn("不支持", preview.notice.text())
        preview.move_by(-1)
        self.assertEqual(preview.list.currentRow(), 2)
        preview.pick((8, 2), False)
        self.assertEqual(preview.list.currentRow(), 0)
        preview.locate()
        self.assertEqual(win.list.currentRow(), 0)
        form = EditAction(win, win.plan["actions"][0])
        self.assertEqual(form.skill_choice.currentData(), 3)
        form.name.setText("阿米娅（医疗）")
        self.assertEqual(form.skill_choice.count(), 3)
        form.skill_choice.setCurrentIndex(2)
        form.apply()
        self.assertEqual(form.item["_skill"], 2)
        path = self.root / "all.json"
        win.save_to(path)
        self.assertEqual(self.engine.load(path)["actions"][0]["_skill"], 3)

    def test_cost_replay_review_never_launches_without_confirmation(self):
        from arkdot.engine.live import LiveJob

        win = self.win
        plan = demo()
        plan["actions"] = plan["actions"][:4]
        win.commit(plan)
        self.assertTrue(win.cost_btn.isEnabled())
        # Signed times must use the native runner, even from the legacy menu.
        self.assertTrue(win.run_btn.isEnabled())
        self.assertTrue(win.flexible)
        snapshot, message = self.engine.preflight(plan)
        self.assertEqual(snapshot, plan)
        self.assertIn("负费半速", message)
        with patch.object(win, "assist") as take:
            win.live()
            win.live(True)
            self.assertEqual([call.args[0] for call in take.call_args_list], ["start", "take"])
        from arkdot.plan.timing import check_playable

        with self.assertRaisesRegex(ValueError, "外部预演"):
            check_playable(self.engine, plan, external=True)
        from PySide6.QtCore import Qt

        self.assertIn("S3", win.list.item(0).data(Qt.UserRole)[2])
        with (
            patch.object(self.engine.pc, "game", return_value=42),
            patch("arkdot.editor.window.notice", return_value=False) as ask,
            patch.object(LiveJob, "launch") as launch,
        ):
            win.live(cost=True)
            self.assertIn("无需 AFA", ask.call_args.args[1])
            launch.assert_not_called()
        with (
            patch.object(win, "background", side_effect=lambda message, work, show: show(dict(status="暂停"))),
            patch("arkdot.assist.panel.AssistDialog.exec", return_value=0) as prompt,
            patch.object(win, "begin_assist") as begin,
        ):
            for control in (win.cost_btn, win.resume_btn, win.run_btn):
                control.click()
            self.assertEqual(prompt.call_count, 3)
            begin.assert_not_called()
        win.commit(demo())
        self.assertFalse(win.cost_btn.isEnabled())

    def test_review_of_identical_portraits(self):
        p = self.engine.portraits
        take = BattleTake(self.engine, Options("OF-7", 30))
        image = panel(take.reader, 20, size=960)
        image[480:524, 550 - 27 : 550 + 28] = p.extracted()[2][first(p, "暮落(集成战略)")][:, :, None]
        take.feed(reading(0, 20), image)
        drop = self.engine.plan.project(self.engine.plan.level("OF-7"), 1, 1, True)
        take.input("down", (550 / 960, 0.924), 0.01)
        take.input("up", drop, 0.035)
        take.input("down", drop, 0.06)
        take.input("up", (drop[0] + 0.2, drop[1]), 0.08)
        take.feed(reading(0.105, 2))
        take.feed(reading(0.12, 2))
        result = take.finish()
        row = result.rows[0]
        self.assertEqual(set(row.choices), {"暮落", "暮落(集成战略)"})
        self.assertTrue(row.action["name"].startswith("@卡片"))
        dialog = Review(self.win, result)
        dialog.show()
        APP.processEvents()
        self.assertTrue(dialog.candidates.isVisible())
        self.assertEqual(dialog.candidates.count(), 3)
        dialog.choose_candidate(1)
        dialog.apply()
        self.assertIn(dialog.imported["actions"][0]["name"], row.choices)


if __name__ == "__main__":
    unittest.main()
