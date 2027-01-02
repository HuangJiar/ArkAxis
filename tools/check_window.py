"""Optional Windows integration check, confined to a synthetic, non-activating window.

Start directly via python tools/check_window.py. No real input is sampled or sent.
"""

import os
import sys
import time
from pathlib import Path

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    import cv2 as cv
    import numpy as np
    import win32gui as gui
    import win32process
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QImage, QPixmap
    from PySide6.QtWidgets import QApplication, QLabel

    app = QApplication([])
    # Construct a native QApplication before importing the offline fixture helpers.
    from arkdot.recording.session import Game, RecordJob
    from tests.test_recording import MAA, Axis, HudReader, Options, panel

    view = QLabel(
        None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput
    )
    view.setAttribute(Qt.WA_ShowWithoutActivating)
    view.setWindowTitle("方舟助手 · 录制通道自检")
    view.setFixedSize(960, 540)
    view.setScaledContents(True)
    view.engine = engine = Axis(MAA, {})
    reader = HudReader(engine)
    options = Options("0-2", 30)
    sprites = {}
    names, _, chips = engine.portraits.extracted()
    avatar = chips[names.index("桃金娘")]
    for dp, slow, tick in (
        (17, False, 2),
        (17, True, 5),
        (17, True, 6),
        (-2, False, 12),
        (-2, True, 20),
        (-2, False, 21),
        (-2, True, 30),
        (5, False, 16),
    ):
        mat = panel(reader, dp=dp, bar=tick / (59 if dp < 0 else 29), size=960, slow=slow, paused=False)
        cv.putText(
            mat,
            "ARKDOT    /    CAPTURE TEST",
            (65, 264),
            cv.FONT_HERSHEY_SIMPLEX,
            0.7,
            (208, 221, 221),
            1,
            cv.LINE_AA,
        )
        height, width = avatar.shape
        mat[502 - height // 2 : 502 - height // 2 + height, 800 - width // 2 : 800 - width // 2 + width] = (
            avatar[:, :, None]
        )
        sprites[dp, slow, tick] = QPixmap.fromImage(
            QImage(mat.data, 960, 540, mat.strides[0], QImage.Format_BGR888).copy()
        )
    view.setPixmap(sprites[17, False, 2])
    view.show()
    app.processEvents()
    latencies = []

    class Fixture(Game):
        def __init__(self):
            self.h = int(view.winId())
            self.engine = engine
            self.options = options
            self.size = self.check_size()
            self.client = None
            self.capture = options.capture
            self.black_frames = 0
            self.fallback = self.read_panel = False
            self.state = (False, False, False, False)
            self.pos = (0.5, 0.5)

        def active(self):
            return gui.IsWindow(self.h) and win32process.GetWindowThreadProcessId(self.h)[1] == os.getpid()

        def location(self):
            return (0, 0)

        def buttons(self):
            return self.state

        def panel_keys(self):
            return False, False

        def position(self):
            return self.pos

        def grab(self):
            t = time.perf_counter()
            if self.fallback or getattr(self.client, "visible", False):
                raise RuntimeError("自检窗口无法通过本地通道读取，已停止本窗口测试。")
            frame = super().grab()
            latencies.append((time.perf_counter() - t) * 1000)
            return frame

    game = Fixture()
    job = RecordJob(view, options, game)
    level = engine.plan.level("0-2")
    drop = engine.plan.project(level, 2, 3, True)
    tile = engine.plan.project(level, 2, 3, False)
    face = (drop[0] + 0.17, drop[1])
    skill = job.take.geometry.buttons["skill"]
    retreat = job.take.geometry.buttons["retreat"]
    seq = iter(
        [
            ((17, False, 2), "", None),
            (None, "press", (800 / 960, 0.928)),
            ((17, True, 5), "", None),
            (None, "release", drop),
            ((17, True, 6), "press", drop),
            (None, "release", face),
            ((-2, False, 12), "", None),
            (None, "", None),
            (None, "press", tile),
            (None, "release", tile),
            ((-2, True, 20), "", None),
            (None, "press", skill),
            (None, "release", skill),
            ((-2, False, 21), "", None),
            (None, "press", tile),
            (None, "release", tile),
            ((-2, True, 30), "", None),
            (None, "press", retreat),
            (None, "release", retreat),
            ((5, False, 16), "", None),
            (None, "", None),
            (None, "mark", None),
            (None, "finish", None),
        ]
    )
    timer = QTimer()

    def tick():
        try:
            picture, edge, pos = next(seq)
        except StopIteration:
            timer.stop()
            return
        if picture:
            view.setPixmap(sprites[picture])
            view.repaint()
        if pos:
            game.pos = pos
        if edge:
            game.state = (edge == "press", False, edge == "mark", edge == "finish")

    timer.timeout.connect(tick)
    timer.start(88)
    job.finished.connect(app.quit)
    QTimer.singleShot(5000, job.stop)
    job.start()
    app.exec()
    job.stop()
    job.wait()
    view.close()
    if job.error:
        raise RuntimeError(job.error)
    print(
        "capture",
        game.size,
        len(latencies),
        "reads",
        job.result.reads,
        "grab p50/p95 ms",
        np.round(np.percentile(latencies, [50, 95]), 2),
    )
    rows = job.result.rows
    print([(r.action["op"], r.action.get("name", ""), r.action["at"], r.source) for r in rows])
    assert [r.action["op"] for r in rows] == ["deploy", "skill", "retreat", "wait"]
    assert all(r.action["at"] is not None for r in rows), [r.notes for r in rows]
    assert [r.action["at"]["dp"] for r in rows] == [17, -2, -2, 5]
    assert rows[0].action["tile"] == [2, 3] and rows[0].action["face"] == "R"
    assert rows[0].action["name"] == "桃金娘"
    assert all(r.keep for r in rows)
    print("OK")


if __name__ == "__main__":
    main()
