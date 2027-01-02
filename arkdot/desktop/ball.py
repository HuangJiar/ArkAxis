"""Compact desktop tool with lazy axis editor and a dedicated warm OCR thread."""

import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QApplication, QMenu, QToolTip, QWidget

from arkdot.appdata import maa_root, preferences, remember
from arkdot.desktop.overlay import OVERLAY, Launcher
from arkdot.recruitment.results import ResultPanel
from arkdot.desktop.theme import MINT, TEXT, Task, apply_theme, guarded, icon, mark, notice

TITLE = "方舟助手 · 浮窗"
WAKE_APP = 0x8000 + 59
WDA_EXCLUDEFROMCAPTURE = 0x11
WM_HOTKEY = 0x0312
SCAN_HOTKEY = 1
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000


class ScanWorker(QObject):
    ready = Signal()
    captured = Signal()
    finished = Signal(object, object)
    failed = Signal(str)

    def __init__(self, maa_dir: Path):
        super().__init__()
        self.maa_dir = maa_dir
        self.scanner = None
        self.client_first = False

    @Slot(object)
    def configure(self, maa_dir):
        self.maa_dir = maa_dir
        self.scanner = None
        self.prepare()

    @Slot()
    def prepare(self):
        # Import the native vision libraries here so the shortcut appears immediately.
        try:
            from arkdot.recruitment.recognition import Scanner

            self.scanner = Scanner(self.maa_dir)
            self.scanner.warm_up()
        except Exception:
            self.scanner = None
        finally:
            self.ready.emit()

    @Slot()
    def scan(self):
        try:
            from arkdot.recruitment.recognition import capture_client, capture_screen

            if self.scanner is None:
                from arkdot.recruitment.recognition import Scanner

                self.scanner = Scanner(self.maa_dir)
            # Always start with the desktop. When only the client surface worked,
            # try that first next time. Never cache a frame or a window rectangle.
            pool, matches, issue = None, [], None
            for client in (self.client_first, not self.client_first):
                try:
                    if client:
                        snapshot = capture_client()
                    else:
                        ctypes.windll.dwmapi.DwmFlush()
                        snapshot = capture_screen()
                except Exception as error:
                    issue = error
                    continue
                if snapshot is None:
                    continue
                pool, matches = self.scanner.read_desktop(snapshot)
                if matches:
                    self.client_first = client
                    break
                if not client and snapshot[2] is None:
                    break
            if pool is None:
                raise RuntimeError(f"截图失败。\n{issue or '请检查游戏窗口。'}")
        except Exception as error:
            self.captured.emit()
            self.failed.emit(str(error))
        else:
            self.captured.emit()
            self.finished.emit(pool, matches)


class FloatingBall(QWidget):
    request_scan = Signal()
    change_maa = Signal(object)

    def __init__(self, maa_dir: Path):
        super().__init__(None, OVERLAY)
        self.maa_dir = maa_dir
        self.options = preferences()
        self.setWindowTitle(TITLE)
        self.setAccessibleName("方舟助手")
        self.setToolTip("左键展开 · 中键公招 · 拖动移位")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        diameter = self.options.get("diameter", 40)
        self.diameter = max(30, min(52, diameter)) if type(diameter) is int else 40
        edge = round(self.diameter * 1.25)
        self.setFixedSize(edge, edge)
        self.setCursor(Qt.PointingHandCursor)
        self.panel = self.studio = self.engine = None
        self.press = None
        self.dragging = self.busy = self.excluded = False
        self.preparing = True
        self.angle = 0
        self.accent = MINT
        opacity = self.options.get("opacity", 78)
        self.opacity = max(30, min(100, opacity)) if type(opacity) is int else 78
        self.animation = QTimer(self)
        self.animation.setInterval(32)
        self.animation.timeout.connect(self.tick)
        self.menu = QMenu(self)
        self.menu.addAction("公招识别    中键", self.scan)
        self.menu.addAction("操作轴", lambda: self.axis())
        self.menu.addAction("录制操作", lambda: self.axis("record"))
        self.menu.addSeparator()
        self.hotkey = self.menu.addAction("全屏快捷键  Ctrl+Alt+R")
        self.hotkey.setCheckable(True)
        self.hotkey.triggered.connect(self.toggle_hotkey)
        self.menu.addAction("设置", self.settings)
        self.menu.addSeparator()
        self.menu.addAction("退出方舟助手", self.quit_tool)

        self.scan_thread = QThread(self)
        self.worker = ScanWorker(maa_dir)
        self.worker.moveToThread(self.scan_thread)
        self.scan_thread.started.connect(self.worker.prepare)
        self.request_scan.connect(self.worker.scan)
        self.change_maa.connect(self.worker.configure)
        self.worker.ready.connect(self.prepared)
        self.worker.captured.connect(self.restore_ball)
        self.worker.finished.connect(self.show_results)
        self.worker.failed.connect(self.show_error)
        self.scan_thread.finished.connect(self.worker.deleteLater)
        QApplication.instance().aboutToQuit.connect(self.shutdown)
        self.scan_thread.start()
        area = self.screen().availableGeometry()
        pos = self.options.get("position")
        if (
            isinstance(pos, list)
            and len(pos) == 2
            and all(isinstance(n, int) for n in pos)
            and any(
                s.availableGeometry().contains(self.rect().translated(*pos)) for s in QApplication.screens()
            )
        ):
            self.move(*pos)
        else:
            self.move(area.right() - self.width() - 12, area.center().y() - self.height() // 2)

    @Slot()
    def prepared(self):
        self.preparing = False
        if self.busy == "scan":
            self.take_snapshot()

    @Slot()
    def shutdown(self):
        if self.hotkey.isChecked():
            self.toggle_hotkey(False)
        if self.studio:
            self.studio.shutdown()
        self.scan_thread.quit()
        self.scan_thread.wait()
        for task in self.findChildren(Task):
            task.wait()

    def quit_tool(self):
        if self.studio and not self.studio.allow_quit():
            return
        # The editor intercepts normal window closes to keep drafts alive. Only
        # this explicit, already-confirmed exit should terminate the event loop.
        QApplication.exit(0)

    def closeEvent(self, event):
        event.ignore()
        self.quit_tool()

    @Slot(bool)
    def toggle_hotkey(self, enabled):
        hwnd = wintypes.HWND(int(self.winId()))
        if not enabled:
            ctypes.windll.user32.UnregisterHotKey(hwnd, SCAN_HOTKEY)
            return
        modifiers = MOD_ALT | MOD_CONTROL | MOD_NOREPEAT
        if not ctypes.windll.user32.RegisterHotKey(hwnd, SCAN_HOTKEY, modifiers, ord("R")):
            self.hotkey.setChecked(False)
            QToolTip.showText(self.geometry().bottomLeft(), "Ctrl+Alt+R 暂不可用，请点击悬浮球识别。", self)

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            event = wintypes.MSG.from_address(int(message))
            if event.message == WAKE_APP:
                if not self.busy and not (self.studio and self.studio.job):
                    if not any(
                        s.availableGeometry().contains(self.geometry().center()) for s in QApplication.screens()
                    ):
                        area = QApplication.primaryScreen().availableGeometry()
                        self.move(area.right() - self.width() - 12, area.center().y() - self.height() // 2)
                    self.launcher()
                return True, 0
            if event.message == WM_HOTKEY and event.wParam == SCAN_HOTKEY and self.hotkey.isChecked():
                self.scan()
                return True, 0
        return super().nativeEvent(event_type, message)

    def tick(self):
        self.angle = (self.angle + 16) % 360
        self.update()

    def enterEvent(self, event):
        self.update()

    def leaveEvent(self, event):
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.press = event.globalPosition().toPoint() - self.pos()
            self.dragging = False
            self.update()
        elif event.button() == Qt.MiddleButton:
            self.scan()
        elif event.button() == Qt.RightButton:
            self.close_panel()
            self.menu.popup(event.globalPosition().toPoint())

    def mouseMoveEvent(self, event):
        if self.press is None:
            return
        target = event.globalPosition().toPoint() - self.press
        if self.dragging or (target - self.pos()).manhattanLength() >= 5:
            self.dragging = True
            self.close_panel()
            self.move(target)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or self.press is None:
            return
        self.press = None
        if self.dragging:
            area = self.screen().availableGeometry()
            self.move(
                min(max(self.x(), area.left()), area.right() + 1 - self.width()),
                min(max(self.y(), area.top()), area.bottom() + 1 - self.height()),
            )
            self.options["position"] = [self.x(), self.y()]
            remember(position=self.options["position"])
        else:
            self.toggle()
        self.update()

    def close_panel(self):
        if self.panel is not None:
            self.panel.hide()
            self.panel.deleteLater()
            self.panel = None
            self.accent = MINT
            self.update()

    def toggle(self):
        if self.busy:
            return
        if self.panel:
            self.close_panel()
        else:
            self.launcher()

    def launcher(self):
        if not self.busy:
            self.present(Launcher(self))

    def settings(self):
        if self.busy:
            return
        self.close_panel()
        from arkdot.desktop.preferences import Preferences

        Preferences(self).exec()

    def apply_options(self, values):
        remember(**values)
        self.options.update(values)
        self.opacity = values["opacity"]
        path = maa_root(values["maa"])
        if path != self.maa_dir:
            self.maa_dir = path
            self.preparing = True
            self.change_maa.emit(path)
        if self.engine:
            from arkdot.engine.adapter import configure_modules

            configure_modules(self.maa_dir, self.options, write_config=True)
            if self.studio:
                self.studio.refresh()
        self.update()

    def resize_ball(self, diameter):
        self.diameter = diameter
        area = self.screen().availableGeometry()
        edge = round(diameter * 1.25)
        center = self.geometry().center()
        self.setFixedSize(edge, edge)
        target = center - self.rect().center()
        self.move(
            max(area.left(), min(target.x(), area.right() + 1 - edge)),
            max(area.top(), min(target.y(), area.bottom() + 1 - edge)),
        )
        self.update()

    def begin(self, mode):
        self.menu.close()
        QToolTip.hideText()
        self.close_panel()
        self.busy = mode
        self.animation.start()
        self.update()

    def axis(self, mode="edit", *, handoff=None):
        if self.busy:
            return
        self.menu.close()
        self.close_panel()
        if self.studio:
            self.studio.reveal(mode)
            return
        from arkdot.engine.install import RUNTIME, install
        from arkdot.distribution import DIST

        missing = not (RUNTIME / "plan.py").exists()
        if missing and DIST.packaged:
            notice(self, "请重新解压便携包或运行安装程序修复，个人数据可保留。", "操作轴文件缺失")
            return
        if missing and not notice(
            self,
            "首次使用需要从 GitHub 下载已固定版本的 ArkAxis 引擎和头像索引。",
            "安装操作轴",
            True,
            "下载并打开",
        ):
            return
        self.begin("axis")

        def load():
            if missing:
                install()
            from arkdot.engine.adapter import Axis

            engine = Axis(self.maa_dir, self.options)
            return engine, engine.startup(self.options)

        def ready(result):
            self.busy = False
            self.animation.stop()
            self.update()
            try:
                from arkdot.editor.window import AxisWindow

                self.engine, initial = result
                self.studio = AxisWindow(self, self.engine, initial)
                options = None
                if handoff:
                    from arkdot.session import restore_editor

                    options = restore_editor(self.studio, handoff)
                self.studio.reveal(mode)
                if isinstance(options, dict):
                    guarded(self.studio, self.studio.assist)(options["mode"], options)
                elif options:
                    guarded(self.studio, self.studio.begin_record)(options)
            except Exception as exc:
                fail(str(exc))

        def fail(message):
            self.animation.stop()
            self.busy = False
            self.update()
            notice(self, message, "无法打开操作轴")

        Task(self, load, ready, fail)

    @Slot()
    def scan(self):
        if self.busy or QApplication.activeModalWidget() is not None or (self.studio and self.studio.job):
            return
        if self.studio and self.studio.isVisible():
            self.studio.hide()
        self.begin("scan")
        if not self.preparing:
            self.take_snapshot()

    def take_snapshot(self):
        # Older Windows builds draw a black rectangle for WDA_EXCLUDEFROMCAPTURE.
        if sys.getwindowsversion().build >= 19041:
            self.excluded = ctypes.windll.user32.SetWindowDisplayAffinity(
                ctypes.c_void_p(int(self.winId())), WDA_EXCLUDEFROMCAPTURE
            )
        if not self.excluded:
            self.hide()
        self.request_scan.emit()

    @Slot()
    def restore_ball(self):
        if self.excluded:
            ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(self.winId())), 0)
            self.excluded = False
        else:
            self.show()

    @Slot(object, object)
    def show_results(self, pool, matches):
        if not matches:
            self.show_error("未识别到全部 5 个词条。\n请让公招词条完整显示，重新识别。")
            return
        panels = list(dict.fromkeys(match.tags for match in matches))
        self.present(ResultPanel(self, pool, panels, avoid=[match.bounds for match in matches]))

    @Slot(str)
    def show_error(self, message):
        self.present(ResultPanel(self, message=message))

    def present(self, panel):
        self.busy = False
        self.animation.stop()
        self.show()
        self.raise_()
        self.close_panel()
        self.panel = panel
        self.accent = panel.accent
        if isinstance(panel, ResultPanel):
            panel.rescan.connect(self.scan)
        panel.dismissed.connect(self.close_panel)
        panel.place()
        panel.show()
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.scale(self.width() / 50, self.height() / 50)
            p.setPen(Qt.NoPen)
            shadow = QRadialGradient(25, 26.5, 24.5)
            shadow.setColorAt(0.7, QColor(0, 0, 0, 120))
            shadow.setColorAt(1, Qt.transparent)
            p.setBrush(shadow)
            p.drawEllipse(QRectF(0.5, 1, 49, 49))
            p.translate(25, 25)
            hover = self.underMouse()
            scale = 0.92 if self.press is not None else 1.05 if hover else 1
            p.scale(scale, scale)
            alpha = 240 if hover or self.panel else round(self.opacity * 2.55)
            p.setBrush(QColor(17, 21, 27, alpha))
            p.setPen(QPen(QColor(255, 255, 255, 87 if hover else 52), 1))
            p.drawEllipse(QRectF(-19.5, -19.5, 39, 39))
            if self.panel and not self.busy:
                icon("close", self.accent).paint(p, -11, -11, 22, 22)
            else:
                mark(p, QRectF(-12.5, -13, 25, 25), TEXT, self.accent)
            if self.busy:
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(MINT), 1.8, Qt.SolidLine, Qt.RoundCap))
                p.drawArc(QRectF(-19, -19, 38, 38), -self.angle * 16, 106 * 16)


def run(maa_dir: Path, *, open_studio=False, handoff=None) -> int:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ArkDot.Desktop")
    app = QApplication([])
    app.setApplicationName("方舟助手")
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = wintypes.HWND
    previous = user32.FindWindowW(None, TITLE)
    if previous:
        user32.PostMessageW(wintypes.HWND(previous), WAKE_APP, 0, 0)
        return 0
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app)
    ball = FloatingBall(maa_dir)
    ball.show()
    if open_studio:
        QTimer.singleShot(50, lambda: ball.axis(handoff=handoff))
    return app.exec()
