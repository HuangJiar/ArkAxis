"""PC HUD and local execution invariants. No Windows input or game capture."""

import json
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cv2 as cv
import numpy as np

from arkdot import appdata
import arkdot.engine.live as axis_live
from arkdot.engine.live import signed_cost_guard
from arkdot.editor.preview import steps_for
from arkdot.battle.clock import HudReader, Mode, Reading, obscured_scale, read_hud
from arkdot.battle.screen import panel_identity, panel_patches
from arkdot.battle.trial import Trial
from arkdot.battle.replay import Replay, compile_replay, preflight
from arkdot.operators.cards import match_cards
from arkdot.recording.session import InputSampler
from arkdot.recording.gestures import BattleTake, Options
from tests.test_recording import MAA, Axis, panel

FIRST = appdata.ROOT / ".venv" / "of7-session"
LAST = appdata.ROOT / ".venv" / "of7-test-controls"


def scaled(reader, dp, scale=0.9, paused=False, slow=False, bar=0.24):
    canvas = np.zeros((1080, 1920, 3), np.uint8)
    hud = panel(reader, dp, bar, size=round(1920 * scale), paused=paused, slow=slow)
    canvas[:160, -450:] = hud[:160, -450:]
    canvas[-360:, -350:] = hud[-360:, -350:]
    return canvas


def wait_plan(dp=1, tick=2, base=30):
    return {"stage": "OF-7", "cycle": base, "actions": [{"op": "wait", "at": {"dp": dp, "tick": tick}}]}


def sample(dp=1, bar=80, speed=1, paused=False, aim=False, at=0):
    return Reading(at, dp, bar, 0.9, round(29 * bar / 162), Mode(speed, paused, aim), ui_scale=0.9)


class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Axis(MAA, {})
        cls.reader = HudReader(cls.engine)

    def test_scale_pause_negative_and_running(self):
        import runner

        trial = Trial(Mock(), {}, self.engine, Mock())
        with signed_cost_guard():
            for dp in (13, 34, -2, -1, 0, 1, 3, 9, 33, 99):
                for paused in (True, False):
                    with self.subTest(dp=dp, paused=paused):
                        image = scaled(self.reader, dp, paused=paused)
                        r = read_hud(image)
                        self.assertEqual((r.dp, r.ui_scale, r.mode), (dp, 0.9, Mode(1, paused)))
                        self.assertEqual(r.native, 7)
                        if dp < 0:
                            with self.assertRaisesRegex(RuntimeError, "负费"):
                                runner.Reader(30).read(image)
                        else:
                            self.assertEqual(runner.Reader(30).read(image).dp, dp)
        self.assertIsNone(trial.observe(scaled(self.reader, 12, slow=True))[0])
        self.assertIsNone(read_hud(np.zeros((720, 1280, 3), np.uint8)))
        self.assertEqual(read_hud(scaled(self.reader, 18, scale=1)).ui_scale, 1)

    def test_signed_trigger_and_wrap(self):
        target = compile_replay(wait_plan(0, 0))[0]
        earlier = target.distance(sample(-1, 36))
        later = target.distance(sample(-1, 114))
        self.assertTrue(60 >= earlier > later > 0)
        self.assertEqual(target.distance(sample(0, 0)), 0)
        self.assertLess(target.distance(sample(0, 48)), 0)
        self.assertIsNone(target.distance(None))
        self.assertIn("负费", preflight(wait_plan(-1, 58)))
        with self.assertRaises(ValueError):
            compile_replay(wait_plan(-1, 60))
        slower = compile_replay(wait_plan(-2, 119, 60))[0]
        self.assertEqual(slower.distance(sample(-2, 0)), 119)
        pct = wait_plan()
        pct["actions"][0]["at"] = {"dp": -1, "pct": 50}
        self.assertAlmostEqual(compile_replay(pct)[0].distance(sample(-1, 81)), 0)
        self.assertAlmostEqual(compile_replay(pct)[0].distance(sample(-1, 0)), 30)

    def test_incompatible_times_and_auto_skill(self):
        for t in (None, 12, {"cd": 360}):
            doc = wait_plan()
            doc["actions"][0]["at"] = t
            with self.assertRaises(ValueError):
                compile_replay(doc)
        doc = wait_plan()
        doc["actions"][0].update(op="skill", tile=[7, 4], name="维什戴尔", _skill=1)
        with self.assertRaisesRegex(ValueError, "自动"):
            compile_replay(doc)
        with self.assertRaises(ValueError):
            compile_replay(dict(wait_plan(), external_ruler=True))

    def test_already_passed_no_click(self):
        io, pointer = Mock(), Mock()
        doc = wait_plan(10)
        io.grab.return_value = scaled(self.reader, 12, paused=True)
        playback = Replay(io, doc, compile_replay(doc), Mock(), pointer)
        with self.assertRaisesRegex(RuntimeError, "超过第一步"):
            playback.run()
        playback.stop()
        pointer.stroke.assert_not_called()

    def test_wait_and_verified_pause(self):
        log = []
        io, pointer = Mock(), Mock()
        doc = wait_plan(2, 4)
        begin = scaled(self.reader, -1, paused=True)
        end = scaled(self.reader, 2, paused=True, bar=0.5)
        io.grab.side_effect = [
            begin,
            begin,
            scaled(self.reader, -1),
            scaled(self.reader, 0),
            scaled(self.reader, 1),
            scaled(self.reader, 2),
            scaled(self.reader, 2),
            end,
            end,
        ]
        playback = Replay(io, doc, compile_replay(doc), log.append, pointer)
        playback.run()
        playback.stop()
        self.assertEqual(pointer.stroke.call_count, 2)
        self.assertIn("确认暂停", log[-1])

    def test_key_edges_require_visible_selected_panel(self):
        game = Mock()
        game.active.return_value = True
        game.buttons.return_value = (False, False, False, False)
        inp = InputSampler(game, Event())
        inp.poll(0)
        inp.poll(0.01)
        game.panel_keys.assert_not_called()
        game.panel_keys.side_effect = [
            (False, False),
            (True, False),
            (True, False),
            (False, False),
            (False, True),
        ]
        inp.listen_panel = True
        for i in range(5):
            inp.poll(0.02 + i * 0.01)
        game.active.return_value = False
        inp.poll(0.08)
        capture = Mock()
        inp.drain(capture)
        self.assertEqual([c.args[0] for c in capture.input.call_args_list], ["skill", "retreat", "gap"])
        take = BattleTake(self.engine, Options("OF-7", 30))
        take.feed(sample())
        take.input("skill", None, 0.03)
        self.assertFalse(take.events)
        take.field = (8, 2)
        take.feed(sample(10, 55, 0.2, at=0.1))
        take.input("skill", None, 0.13)
        take.feed(sample(10, 56, at=0.18))
        take.feed(sample(20, 70, at=0.25))
        take.feed(sample(20, 72, at=0.27))
        self.assertIn("10 → 20", take.finish().rows[0].source)

    def test_automatic_live_path_no_f8_and_exclusive(self):
        import pc
        import runner

        hwnd = 239
        io = Mock(h=hwnd, pid=103)
        doc = wait_plan()
        log = Mock()
        with (
            patch.object(pc, "Client", return_value=io) as client,
            patch("arkdot.battle.trial.wait_ready") as ready,
            patch.object(runner, "watch_stop"),
            patch.object(runner, "run") as original,
            patch.object(runner, "prepare_battle", return_value=doc),
            patch.object(runner, "execute") as execute,
            patch("win32event.CreateMutex"),
            patch("win32api.GetLastError", return_value=0) as last,
        ):
            self.assertTrue(axis_live.run_authorized(doc, log, dict(window=hwnd, pid=103)))
            original.assert_not_called()
            ready.assert_called_once()
            execute.assert_called_once_with(io, doc, log)
            with self.assertRaisesRegex(RuntimeError, "窗口"):
                axis_live.run_authorized(doc, log, dict(window=hwnd, pid=102))
            last.return_value = 183
            client.reset_mock()
            self.assertFalse(axis_live.run_authorized(doc, log, dict(window=hwnd)))
            client.assert_not_called()

    def test_interactive_session_requests_runas_only_when_needed(self):
        from win32com.shell import shell

        import arkdot.session as app_session

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(axis_live, "RUNS", Path(tmp)),
            patch.object(shell, "ShellExecuteEx", return_value={"hProcess": Mock()}) as start,
        ):
            doc = wait_plan()
            for elevated, verb in ((True, "open"), (False, "runas")):
                with patch.object(app_session.ctypes.windll.shell32, "IsUserAnAdmin", return_value=elevated):
                    job = axis_live.LiveJob(doc, MAA, {}, automatic={"window": 17, "mode": "cost"})
                    job.launch()
                    self.assertEqual(start.call_args.kwargs["lpVerb"], verb)
                    self.assertIn("--automatic", start.call_args.kwargs["lpParameters"])
            self.assertTrue(app_session.launch(MAA, previous=17))
            self.assertEqual(start.call_args.kwargs["lpVerb"], "runas")
            self.assertIn("--previous 17", start.call_args.kwargs["lpParameters"])

    def test_replay_rejects_changed_window_state(self):
        plan = wait_plan(45, 20)
        pointer, io = Mock(), Mock()
        io.grab.return_value = scaled(self.reader, 18, paused=True)
        runner = Replay(io, plan, compile_replay(plan), Mock(), pointer)
        runner.expected = [33, 160]
        with self.assertRaisesRegex(RuntimeError, "现场"):
            runner.run()
        pointer.stroke.assert_not_called()
        self.assertFalse(runner.armed)

    def test_check_only_and_preexisting_stop(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(axis_live, "RUNS", Path(tmp)),
            patch.object(axis_live, "run_authorized") as start,
        ):
            job = axis_live.LiveJob(wait_plan(-1, 5), MAA, {}, automatic={"window": 31, "mode": "cost"})
            self.assertEqual(axis_live.run_job(job.path, automatic=True, check=True), 0)
            job.stop()
            self.assertEqual(axis_live.run_job(job.path, automatic=True), 1)
            start.assert_not_called()


def frame(folder, name):
    return cv.imdecode(np.fromfile(str(folder / (name + ".png")), np.uint8), cv.IMREAD_COLOR)


def replay_recording(e, folder, screens):
    """Join saved PC gesture edges and HUD samples in their original order."""
    raw = appdata.read_json(folder / "samples.json")
    g = Mock()
    g.active.return_value = True
    g.buttons.return_value = (0, 0, 0, 0)
    sampler = InputSampler(g, Event())
    sampler.poll(0)
    take = BattleTake(e, Options("OF-7", 30, variable=True))
    imgs = [(t, cv.resize(frame(folder, key), (1912, 1076))) for t, key in screens]
    events = [(t, 0, (kind, point)) for t, kind, point in raw["mouse"]]
    events += [(t, 1, r) for t, *r in raw["observations"]]
    for at, index, row in sorted(events):
        if not index:
            which, point = row
            g.buttons.return_value = (which == "down", False, False, False)
            g.position.return_value = tuple(point)
            sampler.poll(at)
            sampler.drain(take)
        else:
            dp, px, speed, paused, aim, native = row
            r = Reading(at, dp, px, 0.9, native, Mode(speed, paused, aim), ui_scale=0.9)
            image = next(im for t, im in imgs[::-1] if at >= t)
            take.feed(r, image)
    return take.finish()


@unittest.skipUnless(
    (FIRST / "start.png").is_file() and (LAST / "complete.png").is_file(), "无本机 OF-7 私有实战帧"
)
class OF7Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Axis(MAA, {})
        cls.names = (
            "望 琴柳 遥 风笛 歌蕾蒂娅 凛御银灰 可露希尔 纯烬艾雅法拉 逻各斯 乌尔比安 克莱门莎 维什戴尔".split()
        )
        cls.paused = frame(LAST, "complete")

    def test_squad_to_pause_with_the_real_stills_and_mock_input(self):
        import pc

        from arkdot.battle.screen import prebattle
        from arkdot.battle.trial import current_ticket

        folder = appdata.ROOT / ".venv"
        required = ("of7-ready", "of7-check", "of7-actual", "of7-finalstate")
        if not all((folder / (key + ".png")).is_file() for key in required):
            self.skipTest("本机未保留开局帧")
        stage, squad, active, paused = (frame(folder, key) for key in required)
        self.assertEqual(prebattle(self.engine, stage).code, "OF-7")
        io = Mock(h=557, pid=658)
        io.grab.return_value = squad

        def enter(*_args):
            io.grab.return_value = active

        def pause(*_args):
            io.grab.return_value = paused

        io.press.side_effect = pause
        with (
            patch.object(pc, "Client", return_value=io),
            patch("arkdot.battle.trial.click_start", side_effect=enter) as start,
            patch("arkdot.battle.trial.wait_ready"),
        ):
            ticket = current_ticket(self.engine)
            self.assertCountEqual(ticket["members"], self.names)
            trial = Trial(io, ticket, self.engine, Mock())
            trial.start()
            trial.measure()
            result = trial.result()
            start.assert_called_once()
            io.press.assert_called_once_with(32, 0.065)
        self.assertTrue(result["paused"])
        self.assertEqual((result["dp"], result["pixels"]), (34, 101))
        self.assertTrue(result["samples"])
        self.assertEqual([c["candidates"] for c in result["cards"]], [(n,) for n in self.names])

    def test_real_fees_speed_and_aim(self):
        t = Trial(Mock(), {}, self.engine, Mock())
        for name, dp, mode in [
            ("start", 34, Mode(1, True)),
            ("维什戴尔-drag", 35, Mode(0.2, False)),
            ("可露希尔-direction", 12, Mode(0.2, None, True)),
            ("可露希尔-deployed", -1, Mode(1, False)),
            ("stopped", 2, Mode(2, False)),
            ("stopped-paused", 3, Mode(2, True)),
        ]:
            image = frame(FIRST, name)
            r = read_hud(image)
            self.assertEqual((r.dp, r.mode, r.ui_scale), (dp, mode, 0.9))
            state, _ = t.observe(image)
            self.assertEqual(state, None if mode.speed == 0.2 else mode.paused)

    def test_covered_digit_never_accepted(self):
        if not (LAST / "live-fee.png").exists():
            self.skipTest("缺少局部遮挡样本")
        image = self.paused.copy()
        image[720:875, 1600:] = frame(LAST, "live-fee")
        self.assertIsNone(read_hud(image))
        self.assertEqual(obscured_scale(image), 0.9)
        self.assertIn("遮挡", self.engine.describe(wait_plan(), image))
        import runner

        with signed_cost_guard():
            self.assertIsNone(runner.Reader().read(image))

    def test_card_badges_and_summon(self):
        p = self.engine.portraits
        remaining = [n for n in self.names if n not in ("可露希尔", "维什戴尔")]
        for folder, name, expect in [
            (FIRST, "start", self.names),
            (FIRST, "维什戴尔-deployed", self.names[:-1]),
            (LAST, "start", ["指挥中心", *remaining]),
            (LAST, "complete", remaining),
        ]:
            self.assertEqual([m.name for m in match_cards(p, frame(folder, name))], expect)

    def test_scaled_cooldown_and_labels(self):
        cd = self.engine.cooldown
        seen = cd.timers(self.paused)
        self.assertEqual([sec for _, sec in seen], [684])
        ref = cd.reference(self.paused, seen[0], "可露希尔")
        for w in (960, 1280, 1600, 1920, 2560):
            image = cv.resize(self.paused, (w, round(w * 9 / 16)), interpolation=cv.INTER_AREA)
            r = read_hud(image)
            self.assertEqual((r.dp, r.mode, r.ui_scale), (33, Mode(1, True), 0.9))
            self.assertEqual(cd.identify(image, cd.timers(image), ref)[1], 684)
        for folder, key, name, skill in [
            (FIRST, "维什戴尔-drag", "维什戴尔", 1),
            (FIRST, "可露希尔-drag", "可露希尔", 2),
            (LAST, "可露希尔-skill-menu", "可露希尔", 2),
            (LAST, "可露希尔-retreat-menu", "可露希尔", 2),
        ]:
            self.assertEqual(
                panel_identity(self.engine.paths.RESOURCE.parent, panel_patches(frame(folder, key), 0.9)),
                (name, skill),
            )

    def test_two_cooldowns_stay_distinct(self):
        if not (LAST / "final-replay.png").is_file():
            self.skipTest("缺少双冷却样本")
        final = frame(LAST, "final-replay")
        reading = read_hud(final)
        self.assertEqual((reading.dp, reading.mode, reading.pixels), (29, Mode(1, True), 20))
        cd = self.engine.cooldown
        seen = cd.timers(final)
        self.assertEqual([v for _, v in seen], [633, 696])
        first = cd.reference(self.paused, cd.timers(self.paused)[0], "可露希尔")
        self.assertEqual(cd.identify(final, seen, first), seen[0])
        second = cd.reference(final, seen[1], "逻各斯")
        self.assertEqual(cd.identify(final, seen, second), seen[1])
        self.assertIn("63.3 / 69.6", self.engine.describe(wait_plan(), final))

    def test_recorded_timing_evidence(self):
        obs = json.loads((FIRST / "samples.json").read_bytes())["observations"]
        crossing = {
            dp: next(s[0] for s in obs if s[0] >= 6.2 and s[1] == dp and s[2] is not None and s[2] <= 12)
            for dp in (-1, 0, 1, 2, 3)
        }
        for dp, period in [(-1, 2), (0, 1), (1, 0.5), (2, 0.5)]:
            self.assertAlmostEqual(crossing[dp + 1] - crossing[dp], period, delta=0.04)
        self.assertTrue(any(r[1] == -2 for r in obs))

    def test_record_real_gestures_in_variable_windowed_mode(self):
        # Use the same client size and percentage setting as the reported
        # zero-step recording. These two captures are independent sessions.
        first = replay_recording(
            self.engine,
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
        )
        last = replay_recording(
            self.engine,
            LAST,
            [
                (0, "start"),
                (0.77, "resume"),
                (2.78, "可露希尔-skill-menu"),
                (3.65, "可露希尔-skill-after"),
                (6.51, "可露希尔-retreat-menu"),
                (7.38, "可露希尔-retreat-after"),
            ],
        )
        rows = first.plan()["actions"] + last.plan()["actions"]
        expected = [
            ("deploy", "维什戴尔", 1, [7, 4], "L", 36, 7.41),
            ("deploy", "可露希尔", 2, [8, 2], "L", 12, 87.04),
            ("skill", "可露希尔", 2, [8, 2], None, 11, 40.12),
            ("retreat", "可露希尔", 2, [8, 2], None, 25, 40.12),
        ]
        self.assertEqual(
            [
                (r["op"], r["name"], r.get("_skill"), r["tile"], r.get("face"), r["at"]["dp"], r["at"]["pct"])
                for r in rows
            ],
            expected,
        )
        self.assertTrue(all(r["_record"]["evidence"] for r in rows))
        self.assertEqual(len(compile_replay(dict(first.plan(), actions=rows))), 4)

    def test_whole_cost_sequence_on_local_frames(self):
        # Capture frames and the corresponding HUD samples were recorded at
        # different rates. Never interpolate the gap between the two clips.
        doc = appdata.read_json(FIRST / "recorded.json")
        doc["actions"][1]["name"] = "可露希尔"
        doc["actions"] += appdata.read_json(LAST / "recorded.json")["actions"]
        for key in ("cards", "portraits"):
            doc[key]["可露希尔"] = doc[key].pop("@卡片2")
        for row, k in zip(doc["actions"], (1, 2, 2, 2), strict=True):
            row["_skill"] = k
        saved = deepcopy(doc)
        targets = compile_replay(doc)
        self.assertEqual(doc, saved)
        self.assertFalse(any(s.note for s in steps_for(self.engine, doc)))
        shots = []

        def add(folder, key, r=None, count=1):
            img = frame(folder, key)
            shots.extend([(img, r or read_hud(img))] * count)

        add(FIRST, "start", count=2)
        add(FIRST, "resume")
        add(FIRST, "start", sample(35, 125), 2)
        add(FIRST, "维什戴尔-direction", sample(36, 12, 0.2, None, True), 2)
        add(FIRST, "维什戴尔-deployed", sample(11, 26))
        add(FIRST, "维什戴尔-deployed", sample(12, 90), 2)
        add(FIRST, "可露希尔-direction", sample(12, 141, 0.2, None, True), 2)
        add(FIRST, "可露希尔-deployed", sample(-2, 157))
        add(FIRST, "after-2s", sample(-1, 72))
        add(LAST, "skill-ready", sample(11, 10))
        add(LAST, "可露希尔-skill-menu", sample(11, 65, 0.2), 2)
        add(LAST, "可露希尔-skill-after")
        add(LAST, "skill-active", sample(25, 13))
        add(LAST, "可露希尔-retreat-menu", sample(25, 65, 0.2), 2)
        add(LAST, "可露希尔-retreat-after", count=2)
        add(LAST, "complete", count=2)
        pointer = Mock()
        io = Mock()
        io.grab.side_effect = [i for i, _ in shots]
        log = []
        run = Replay(io, doc, targets, log.append, pointer)
        with patch("arkdot.battle.replay.read_hud", side_effect=[r for _, r in shots]):
            run.run()
        self.assertEqual(pointer.stroke.call_count, 10)
        self.assertEqual(io.grab.call_count, len(shots))
        self.assertIn("确认暂停", log[-1])
        self.assertTrue(any("可露希尔 S2" in line for line in log))


if __name__ == "__main__":
    unittest.main(verbosity=2)
