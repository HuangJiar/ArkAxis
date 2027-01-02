"""Repeat the manual follow and token checks on stored OF-7 images, without game input."""

import sys
import unittest
from pathlib import Path

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from unittest.mock import Mock, patch

import cv2 as cv

from arkdot import appdata
from arkdot.assist.controller import Assistant, Controls
from arkdot.battle.clock import Mode, Reading
from arkdot.battle.replay import compile_replay
from arkdot.assist.manual_follow import Follower
from tests.test_battle import FIRST, LAST, frame
from tests.test_recording import MAA, Axis


def followclip(e, folder, images, targets, payload, index):
    fake = Mock()
    with patch("arkdot.assist.manual_follow.ManualGame", return_value=fake):
        controls = Controls()
        io = Mock(write=True)
        assistant = Assistant(
            io,
            payload,
            targets,
            Mock(),
            dict(index=index, stepwise=True, follow=True),
            controls,
            Mock(),
            Mock(),
            engine=e,
        )
    # Exercise the real handoff path before feeding the stored foreground frames.
    controls.send("toggle")
    assistant.step_request(True)
    assert controls.automatic
    controls.send("toggle")
    assert controls.yielding.is_set()
    assistant.hand_back()
    f = assistant.follower
    assert isinstance(f, Follower)
    fake.active.return_value = True
    fake.buttons.return_value = (0, 0, 0, 0)
    f.sampler.poll(0)
    events = appdata.read_json(folder / "samples.json")
    timeline = [(t, 0, (k, p)) for t, k, p in events["mouse"]]
    timeline += [(t, 1, o) for t, *o in events["observations"]]
    imgs = [(t, cv.resize(frame(folder, key), (1912, 1076))) for t, key in images]
    accepted = []
    for t, kind, data in sorted(timeline):
        if not kind:
            k, p = data
            fake.buttons.return_value = (k == "down", False, False, False)
            fake.position.return_value = tuple(p)
            f.sampler.poll(t)
        else:
            dp, px, speed, paused, aim, native = data
            r = Reading(t, dp, px, 0.9, native, Mode(speed, paused, aim), ui_scale=0.9)
            image = next(im for start, im in imgs[::-1] if t >= start)
            io.grab.return_value = image
            previous = assistant.cursor.index
            with (
                patch("arkdot.assist.manual_follow.time.monotonic", return_value=t),
                patch("arkdot.assist.controller.read_hud", return_value=r),
            ):
                assistant.manual_frame(True)
            assert not controls.automatic
            assert assistant.cursor.index == controls.step_index
            if assistant.cursor.index != previous:
                assert assistant.cursor.index == previous + 1
                step = targets[previous].step
                accepted.append((round(t, 2), step.kind, step.name))
    return accepted


class ImageRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Axis(MAA, {})

    def test_top_row_hatch_separates_green_tile_from_snapped_unit(self):
        import numpy as np
        from arkdot.battle.replay import placement_seen

        folder = appdata.DATA / "verification/OF-7/整费与部署/225442"
        images = {
            "225442-8-0-1-0-hold": False,
            "225442-8-2-1-2-hold": False,
            "225442-1-0-1-0-hold": True,
            "225442-16-0-1-0-hold": True,
            "225442-22-0-1-0-hold": True,
            "commit-inner-adjusted": True,
            "commit-inner-release": False,
        }
        if not all((folder / (name + ".jpg")).is_file() for name in images):
            self.skipTest("无本地高台部署实测图")
        m = self.engine.plan.level("OF-7")
        point = self.engine.plan.project(m, 7, 1, True)
        for name, expect in images.items():
            source = cv.imdecode(np.fromfile(str(folder / (name + ".jpg")), np.uint8), 1)
            for w in (960, 1280, 1912, 2560):
                im = cv.resize(source, (w, round(w * 9 / 16)), interpolation=cv.INTER_AREA)
                self.assertEqual(placement_seen(im, point), expect, (name, w))

    def test_pc_signed_pause_and_occupied_device_from_same_run(self):
        import numpy as np

        from arkdot.plan.audit import deployment_warnings
        from arkdot.battle.clock import read_hud

        folder = appdata.DATA / "verification/OF-7/整费与部署/231106"
        frames = ["023-ok-1-1.jpg", "024-ok-1-2.jpg", "025-ok-1-3.jpg", "026-ok-1-5.jpg"]
        if not all((folder / name).exists() for name in [*frames, "signed-test.json", "adjacent1.json"]):
            self.skipTest("无本地负费暂停和同格冲突实测图")
        original = appdata.read_json(folder / "signed-test.json")
        fixed = appdata.read_json(folder / "adjacent1.json")
        targets = compile_replay(original, native=True)
        changed = compile_replay(fixed, native=True)
        self.assertEqual([t.when for t in targets], [t.when for t in changed])
        warnings = deployment_warnings(original, (t.step for t in targets))
        self.assertEqual(set(warnings), {10})
        self.assertIn("第 3 步的指挥中心", warnings[10])
        self.assertFalse(deployment_warnings(fixed, (t.step for t in changed)))
        self.assertEqual([changed[i].step.tile for i in (10, 11, 12)], [(6, 3)] * 3)
        readings = [read_hud(cv.imdecode(np.fromfile(str(folder / f), np.uint8), 1)) for f in frames]
        self.assertTrue(all(r and r.mode.paused for r in readings))
        self.assertEqual([r.dp for r in readings], [-1, -1, 0, 4])
        self.assertEqual([r.tick(60) for r in readings[:2]], [34, 48])
        self.assertEqual([targets[1].distance(r) for r in readings[:3]], [14, 0, -40])

    def test_stored_negative_fee_trace_reaches_minus_one_tick_48(self):
        import csv

        path = appdata.DATA / "verification/OF-7/费用条采样.csv"
        if not path.exists():
            self.skipTest("无本地负费采样")
        plan = dict(stage="OF-7", cycle=30, actions=[dict(op="wait", at=dict(dp=-1, tick=48))])
        target = compile_replay(plan, native=True)[0]
        found = []
        with path.open(encoding="utf-8-sig") as f:
            for section, t, n, px, native, speed, paused, aim, valid in list(csv.reader(f))[1:]:
                if (
                    section == "部署"
                    and n
                    and px
                    and native
                    and 6.1 < float(t) < 8.4
                    and (speed, paused, valid) == ("1", "0", "1")
                ):
                    r = Reading(float(t), int(n), int(px), 0.9, int(native), Mode(1, False), ui_scale=0.9)
                    found.append((r.at, r.dp, target.distance(r)))
        start = next(t for t, n, d in found if n == -1)
        hit = next(t for t, n, d in found if d == 0)
        zero = next(t for t, n, d in found if n == 0)
        self.assertAlmostEqual(zero - start, 2, delta=0.04)
        self.assertAlmostEqual(zero - hit, 0.4, delta=0.04)
        self.assertTrue(all(x[2] >= y[2] for x, y in zip(found, found[1:])))

    @unittest.skipUnless(
        (FIRST / "start.png").is_file() and (LAST / "start.png").is_file(), "无本地 OF-7 留存画面"
    )
    def test_same_manual_deploy_skill_retreat_path_as_user(self):
        e = self.engine
        first = appdata.read_json(FIRST / "recorded.json")
        last = appdata.read_json(LAST / "recorded.json")
        first["actions"][1]["name"] = "可露希尔"
        first["actions"] += last["actions"]
        for key in ("cards", "portraits"):
            first[key]["可露希尔"] = first[key].pop("@卡片2")
        for row, k in zip(first["actions"], (1, 2, 2, 2), strict=True):
            row["_skill"] = k
        ts = compile_replay(first)
        accepted = followclip(
            e,
            FIRST,
            [
                (0, "start"),
                (0.75, "resume"),
                (1.84, "维什戴尔-drag"),
                (2.4, "维什戴尔-direction"),
                (3.23, "维什戴尔-deployed"),
                (4.76, "可露希尔-drag"),
                (5.23, "可露希尔-direction"),
                (6.07, "可露希尔-deployed"),
            ],
            ts,
            first,
            0,
        ) + followclip(
            e,
            LAST,
            [
                (0, "start"),
                (0.77, "resume"),
                (2.78, "可露希尔-skill-menu"),
                (3.65, "可露希尔-skill-after"),
                (6.51, "可露希尔-retreat-menu"),
                (7.38, "可露希尔-retreat-after"),
            ],
            ts,
            first,
            2,
        )
        self.assertEqual(
            [r[1:] for r in accepted],
            [("deploy", "维什戴尔"), ("deploy", "可露希尔"), ("skill", "可露希尔"), ("retreat", "可露希尔")],
        )

    @unittest.skipUnless(
        (FIRST / "start.png").is_file() and (LAST / "complete.png").is_file(), "无本地 OF-7 留存画面"
    )
    def test_zero_price_summon_needs_readable_changed_card_strip(self):
        import arkdot.battle.replay as cost_replay
        from arkdot.battle.replay import Replay
        from tests.test_assist import opening
        from tests.test_battle import sample

        doc = opening()
        targets = compile_replay(doc)
        step = targets[1].step
        s = sample(3)
        replay = Replay(Mock(), doc, targets, Mock(), Mock())
        replay.field = Mock(return_value=(frame(LAST, "complete"), s))
        replay.verify(step, s)
        replay.field.return_value = (frame(LAST, "start"), s)
        with patch.object(cost_replay.time, "sleep"), self.assertRaisesRegex(RuntimeError, "未确认指挥中心"):
            replay.verify(step, s)

    @unittest.skipUnless((LAST / "可露希尔-skill-menu.png").is_file(), "无本地 OF-7 面板")
    def test_selected_panel_resume_only_clicks_the_requested_button(self):
        from arkdot.assist.controller import Assistant, Controls

        for kind in ("skill", "retreat"):
            with self.subTest(kind=kind):
                doc = dict(
                    stage="OF-7",
                    cycle=30,
                    pause_end=False,
                    actions=[dict(op=kind, at=dict(dp=3, tick=12), name="可露希尔", tile=[8, 2], _skill=2)],
                )
                targets = compile_replay(doc)
                io = Mock(h=42, pid=17, write=True)
                panel = frame(LAST, "可露希尔-" + kind + "-menu")
                after = frame(LAST, "可露希尔-" + kind + "-after")
                io.grab.return_value = panel
                pointer = Mock(strokes=0)

                def complete(button):
                    self.assertEqual(button, targets[0].step.path[1])
                    io.grab.return_value = after

                pointer.stroke.side_effect = complete
                session = Assistant(
                    io,
                    doc,
                    targets,
                    Mock(),
                    dict(index=0, policy="now"),
                    Controls(True),
                    Mock(),
                    Mock(),
                    self.engine,
                )
                with patch("arkdot.assist.controller.Pointer", return_value=pointer):
                    session.execute()
                pointer.stroke.assert_called_once()
                self.assertTrue(session.cursor.done)
                pointer.reset_mock()
                io.grab.return_value = panel
                doc["actions"][0]["name"] = "德克萨斯"
                session = Assistant(
                    io,
                    doc,
                    compile_replay(doc),
                    Mock(),
                    dict(index=0, policy="now"),
                    Controls(True),
                    Mock(),
                    Mock(),
                    self.engine,
                )
                with (
                    patch("arkdot.assist.controller.Pointer", return_value=pointer),
                    self.assertRaisesRegex(RuntimeError, "实际选中"),
                ):
                    session.execute()
                pointer.stroke.assert_not_called()
