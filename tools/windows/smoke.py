"""Exercise the release from its own embedded interpreter without input or network access."""

import os
import sys
from pathlib import Path


def check():
    root = Path(sys.executable).resolve().parents[1]
    app_dir = root / "app"
    if not (root / "ArkDot.exe").is_file() or not sys.flags.isolated or not sys.dont_write_bytecode:
        raise RuntimeError("必须在打包后的隔离解释器中运行")
    if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        raise RuntimeError("请使用构建工具的离屏测试入口")
    sys.path.insert(0, str(app_dir))
    for directory in sys.path:
        if not Path(directory).resolve().is_relative_to(root):
            raise RuntimeError(f"检测到外部导入路径 · {directory}")

    from arkdot.appdata import DATA, maa_path, validate_paths
    from arkdot.distribution import DIST
    from arkdot.engine.install import RUNTIME, verify

    expected = Path(sys.argv[2]).resolve()
    if DATA.resolve() != expected or DIST.edition != sys.argv[1]:
        raise RuntimeError("用户目录与发行类型不一致")
    if (DATA / "settings.json").exists() or (DATA / "plans").exists():
        raise RuntimeError("请在不含现有用户数据的测试目录中运行")
    verify()
    maa = maa_path()
    assert maa == app_dir / "resources/MAA"
    validate_paths({"maa": str(maa)})
    assert RUNTIME.is_relative_to(app_dir)
    import numpy as np
    import win32security
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtWidgets import QApplication
    from win32com.shell import shell
    from arkdot.desktop.ball import FloatingBall
    from arkdot.desktop.theme import apply_theme, font
    from arkdot.engine.adapter import Axis
    from arkdot.editor.window import AxisWindow
    from arkdot.recruitment.recognition import Scanner
    from arkdot.operators.catalog import roster
    from arkdot.engine.live import RUNS
    from arkdot.assist.controller import Assistant
    from arkdot.recording.session import RecordJob

    assert shell.ShellExecuteEx and win32security.OpenProcessToken and Assistant and RecordJob
    assert RUNS == DATA / "runs"
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app)
    tags = ("远程位", "费用回复", "输出", "生存", "削弱")
    screen = QImage(1280, 720, QImage.Format_ARGB32)
    screen.fill(QColor("#dddddd"))
    with QPainter(screen) as p:
        for i, text in enumerate(tags):
            box = QRect(235 + i % 3 * 199 + i // 3 * 4, 310 + i // 3 * 75, 162, 52)
            p.fillRect(box, QColor("#2e3031"))
            p.setPen(Qt.white)
            p.setFont(font(28, True))
            p.drawText(box, Qt.AlignCenter, text)
    pixels = np.frombuffer(screen.bits(), dtype=np.uint8).reshape(720, 1280, 4)
    pool, results = Scanner(maa).read_desktop((pixels, {"left": 0, "top": 0}, (0, 0, 1280, 720)))
    assert [match.tags for match in results] == [tags]
    candidates = pool.best(tags)
    assert len(candidates) > 1
    engine = Axis(maa, {})
    initial = engine.startup({})
    assert initial[0]["actions"] and engine.plan.level("OF-7")
    assert engine.pc.ROOT.is_relative_to(DATA) and engine.paths.CONFIG.is_relative_to(DATA)
    assert engine.portraits.catalog()
    count = len(roster()[0])
    assert count > 450
    ball = FloatingBall(maa)
    try:
        ball.show()
        app.processEvents()
        assert ball.isVisible()
        ball.engine = engine
        studio = AxisWindow(ball, engine, initial)
        studio.show()
        app.processEvents()
        assert studio.plan["actions"]
        studio.hide()
    finally:
        ball.hide()
        ball.shutdown()
    print(
        f"{DIST.edition} {DIST.version} · 5 词条 · {len(candidates)} 组并列 · {count} 名干员及形态 · OF-7 · 浮窗与编辑器通过"
    )


if __name__ == "__main__":
    check()
