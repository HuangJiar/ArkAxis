"""Shared typography, vector controls and graphite surfaces."""

import ctypes
import sys
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QThread
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPalette,
    QPixmap,
    QPolygonF,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
)

PAPER = "#14171D"
PANE = "#1B1F26"
WELL = "#101319"
PLATE = "#262C35"
LINE = "#343B45"
TEXT = "#F1F4F7"
MUTED = "#A5B0BE"
DIM = "#84909E"
MINT = "#9FE0D1"
INK = "#112722"
WARN = "#F4CA84"
DANGER = "#FF9E9F"
STARS = {3: "#A5D2FF", 4: "#FFACC9", 5: "#FFDB85", 6: "#FFAB77"}

STROKES = {
    "record": "M12 3A9 9 0 1 1 11.99 3ZM12 9A3 3 0 1 1 11.99 9ZM12 10V14M11 12H13",
    "book": "M12 6Q8 3 3 5V19Q8 17 12 20Q16 17 21 19V5Q16 3 12 6V20M6 9H9M15 9H18",
    "scan": "M3 8V5Q3 3 5 3H8M16 3H19Q21 3 21 5V8M21 16V19Q21 21 19 21H16M8 21H5Q3 21 3 19V16M3 12H21M8 8H15M8 16H13",
    "axis": "M4 5H12M4 12H7M13 12H20M4 19H14M16 2L19 5L16 8L13 5Z M10 9L13 12L10 15L7 12Z M17 16L20 19L17 22L14 19Z",
    "game": "M5 4H19Q21 4 21 6V15Q21 17 19 17H5Q3 17 3 15V6Q3 4 5 4Z M9 21H15M12 17V21M8 10.5H16M12 7V14",
    "close": "M6 6L18 18M6 18L18 6",
    "down": "M6 9L12 15L18 9",
    "up": "M6 15L12 9L18 15",
    "left": "M15 5L8 12L15 19",
    "right": "M9 5L16 12L9 19",
    "back": "M20 12H4L11 5M4 12L11 19",
    "undo": "M9 4L4 9L9 14M4 9H14A6 6 0 0 1 14 21H10",
    "redo": "M15 4L20 9L15 14M20 9H10A6 6 0 0 0 10 21H14",
    "min": "M5 12H19",
    "max": "M5 5H19V19H5Z",
    "fold": "M4 11L12 19L20 11M4 5L12 13L20 5",
    "refresh": "M20 10A8 8 0 1 0 19 16M20 4V10H14",
    "settings": "M4 7H13M17 7H20 M4 17H7M11 17H20 M17 7A2 2 0 1 1 13 7A2 2 0 1 1 17 7M11 17A2 2 0 1 1 7 17A2 2 0 1 1 11 17",
    "power": "M12 3V11M6.5 5.5A8.5 8.5 0 1 0 17.5 5.5",
    "plus": "M5 12H19M12 5V19",
    "file": "M5 4Q5 3 6 3H14L19 8V20Q19 21 18 21H6Q5 21 5 20Z M14 3V8H19M9 14H15M12 11V17",
    "open": "M3 18V6Q3 4 5 4H10L12 7H18Q20 7 20 9V10M3 19L6 11H22L19 20H4Z",
    "save": "M4 4H16L20 8V20H4Z M8 4V10H15V4M8 20V14H16V20",
    "cards": "M7 7H21V20H7Z M17 4H4V16 M11 15L14 12L17 15",
    "link": "M10 13A4 4 0 0 0 16 13L20 9A4 4 0 0 0 14 3L11 6 M14 11A4 4 0 0 0 8 11L4 15A4 4 0 0 0 10 21L13 18",
    "play": "M6.5 4L19 12L6.5 20Z",
    "next": "M4 5L15 12L4 19ZM19 5V19",
    "stop": "M5 5H19V19H5Z",
    "clock": "M12 4A8.5 8.5 0 1 0 12.1 4M12 8V13L15 15M9 1.5H15",
    "image": "M3 5H21V19H3Z M3 16L9 11L14 16L17 13L21 17M17 9A1.5 1.5 0 1 0 14 9A1.5 1.5 0 1 0 17 9",
    "grid": "M4 4H20V20H4ZM4 12H20M12 4V20",
    "edit": "M4 20L5 15L16 4Q17 3 18 4L20 6Q21 7 20 8L9 19Z M14 6L18 10",
    "delete": "M3 6H21M6 6L7 21H17L18 6M9 6V3H15V6M10 10V17M14 10V17",
    "lab": "M9 3H15M10 3V10L4 19Q3 21 6 21H18Q21 21 20 19L14 10V3M8 14H16",
    "logs": "M5 3H19V21H5ZM9 8H15M9 12H15M9 16H12",
    "more": "M5 11.5V12.5M12 11.5V12.5M19 11.5V12.5",
    "help": "M12 3A9 9 0 1 0 12.1 3M9 9A3 3 0 1 1 13 12L12 13V14M12 17V17.2",
    "export": "M4 13V20H20V13M12 16V3L6 9M12 3L18 9",
    "check": "M4 12L10 18L20 6",
}


def font(size=13, bold=False, mono=False):
    face = QFont()
    face.setFamilies(
        (["Consolas"] if mono else []) + ["Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", "微软雅黑"]
    )
    face.setPixelSize(size)
    face.setWeight(QFont.DemiBold if bold else QFont.Normal)
    face.setHintingPreference(QFont.PreferNoHinting)
    face.setStyleStrategy(QFont.PreferAntialias | QFont.NoSubpixelAntialias)
    return face


def mark(p, bounds, color=TEXT, accent=MINT):
    """The floating icon is a folded paper arrow built from three joined planes."""
    p.save()
    p.translate(bounds.center())
    p.scale(bounds.width() / 24, bounds.height() / 24)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    for fill, points in [
        (color, [(0, -10.4), (10, 7.4), (2.3, 4.1), (-1.25, -2.5), (-5.55, 5.5), (-10, 7.4)]),
        (accent, [(-0.1, 0.6), (2.1, 5.6), (8.5, 8.3), (-0.2, 6.9), (-6.7, 9.1)]),
    ]:
        p.setBrush(QColor(fill))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
    p.restore()


@lru_cache(maxsize=180)
def vector(name, color):
    xml = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
        f'<path fill="none" stroke="{color}" stroke-width="{2.7 if name == "more" else 1.7}" '
        f'stroke-linecap="round" stroke-linejoin="round" d="{STROKES[name]}"/></svg>'
    )
    return QSvgRenderer(xml.encode("utf-8"))


@lru_cache(maxsize=180)
def icon(name, color=MUTED):
    if name == "mark":
        pix = QPixmap(128, 128)
        pix.fill(Qt.transparent)
        with QPainter(pix) as p:
            p.setBrush(QColor(PAPER))
            p.setPen(Qt.NoPen)
            p.setRenderHint(QPainter.Antialiasing)
            p.drawRoundedRect(pix.rect(), 36, 36)
            mark(p, QRectF(17, 17, 94, 94))
        return QIcon(pix)
    renderer = vector(name, color)
    pix = QPixmap(72, 72)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        renderer.render(p)
    return QIcon(pix)


def label(text, size=13, color=TEXT, bold=False, mono=False, wrap=False):
    w = QLabel(str(text))
    w.setTextFormat(Qt.PlainText)
    w.setFont(font(size, bold, mono))
    w.setStyleSheet(f"color: {color}; background: transparent;")
    w.setWordWrap(wrap)
    return w


def row(spacing=8, margins=(0, 0, 0, 0)):
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    layout.setContentsMargins(*margins)
    return layout


def column(parent=None, spacing=8, margins=(0, 0, 0, 0)):
    layout = QVBoxLayout(parent)
    layout.setSpacing(spacing)
    layout.setContentsMargins(*margins)
    return layout


def line():
    w = QFrame()
    w.setFixedHeight(1)
    w.setStyleSheet(f"background: {LINE};")
    return w


class IconAction(QToolButton):
    def __init__(self, name, color, glyph):
        super().__init__()
        self.name, self.color, self.glyph = name, color, glyph

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            if not self.isEnabled():
                p.setOpacity(0.35)
            color = MINT if self.isChecked() else TEXT if self.underMouse() else self.color
            x, y = (self.width() - self.glyph) / 2, (self.height() - self.glyph) / 2
            vector(self.name, color).render(p, QRectF(x, y, self.glyph, self.glyph))


def action(name, text, callback, size=29, glyph=17, color=MUTED):
    b = IconAction(name, color, glyph)
    b.setFixedSize(size, size)
    b.setIconSize(QSize(glyph, glyph))
    b.setToolTip(text)
    b.setAccessibleName(text)
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(lambda: callback())
    return b


def button(text, callback, glyph=None, kind="plain"):
    b = QPushButton(text)
    b.setObjectName(kind)
    b.setFont(font(13, kind == "primary"))
    b.setCursor(Qt.PointingHandCursor)
    if glyph:
        b.setIcon(icon(glyph, INK if kind == "primary" else MINT if kind == "accent" else MUTED))
        b.setIconSize(QSize(16, 16))
    b.clicked.connect(lambda: callback())
    b.setAutoDefault(False)
    return b


def entry(value="", placeholder=""):
    field = QLineEdit()
    field.setText(str(value))
    field.setPlaceholderText(placeholder)
    field.setClearButtonEnabled(len(str(value)) > 12)
    return field


class DropDown(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            vector("down", MUTED).render(p, QRectF(self.width() - 24, (self.height() - 15) / 2, 15, 15))


class CheckBox(QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.isChecked():
            with QPainter(self) as p:
                vector("check", INK).render(p, QRectF(1, (self.height() - 16) / 2, 16, 16))


def combo(values, selected=None, editable=False):
    field = DropDown()
    if isinstance(values, dict):
        for key, title in values.items():
            field.addItem(title, key)
    else:
        for item in values:
            field.addItem(item, item)
    field.setEditable(editable)
    if selected is not None:
        field.setCurrentIndex(field.findData(selected))
        if editable:
            field.setEditText(str(selected))
    field.setMaxVisibleItems(12)
    return field


def notice(parent, message, title="请检查", confirm=False, accept="确认"):
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setTextFormat(Qt.PlainText)
    box.setText(str(message))
    ok = box.addButton(accept if confirm else "知道了", QMessageBox.AcceptRole)
    if confirm:
        cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
    box.exec()
    return box.clickedButton() == ok


def scroll(widget):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setWidget(widget)
    return area


def dark_caption(w):
    if sys.platform == "win32" and QApplication.platformName() == "windows":
        enabled = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(int(w.winId())), 20, ctypes.byref(enabled), ctypes.sizeof(enabled)
        )


def guarded(parent, fn):
    def call(*args):
        try:
            return fn(*args)
        except Exception as exc:
            notice(parent, str(exc) or type(exc).__name__)

    return call


class Dialog(QDialog):
    def __init__(self, parent, title, width=432):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setMinimumWidth(min(width, self.screen().availableGeometry().width() - 28))
        self.content = column(self, 12, (21, 18, 21, 18))
        dark_caption(self)

    def exec(self):
        try:
            return super().exec()
        finally:
            self.deleteLater()

    def finish(self, callback, title="确定", extra=None):
        self.content.addSpacing(3)
        foot = row()
        if extra:
            foot.addWidget(extra)
        foot.addStretch()
        foot.addWidget(button("取消", self.reject))
        self.submit = button(title, guarded(self, callback), kind="primary")
        self.submit.setMinimumWidth(82)
        self.submit.setDefault(True)
        foot.addWidget(self.submit)
        self.content.addLayout(foot)


class Task(QThread):
    """Deliver a single background result to the GUI thread."""

    def __init__(self, parent, fn, success, failure, done=None):
        super().__init__(parent)
        self.fn, self.success, self.failure, self.done = fn, success, failure, done
        self.error = None
        self.result = None
        self.finished.connect(self.deliver)
        self.start()

    def run(self):
        try:
            self.result = self.fn()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__

    def deliver(self):
        try:
            if self.done:
                self.done()
            if self.error is not None:
                self.failure(self.error)
            else:
                self.success(self.result)
        finally:
            self.deleteLater()


def apply_theme(app):
    app.setStyle("Fusion")
    app.setFont(font())
    app.setWindowIcon(icon("mark"))
    pal = QPalette()
    for role, color in (
        (QPalette.Window, PAPER),
        (QPalette.WindowText, TEXT),
        (QPalette.Base, WELL),
        (QPalette.AlternateBase, PANE),
        (QPalette.Text, TEXT),
        (QPalette.Button, PLATE),
        (QPalette.ButtonText, TEXT),
        (QPalette.Highlight, MINT),
        (QPalette.HighlightedText, INK),
        (QPalette.ToolTipBase, PLATE),
        (QPalette.ToolTipText, TEXT),
        (QPalette.PlaceholderText, DIM),
        (QPalette.Link, MINT),
    ):
        pal.setColor(role, QColor(color))
    pal.setColor(QPalette.Disabled, QPalette.Text, DIM)
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, DIM)
    app.setPalette(pal)
    app.setStyleSheet("""
    QDialog, QMessageBox, QWidget#station { background: #14171D; color: #F1F4F7; }
    QWidget#sheet { background: #1B1F26; border-radius: 11px; border: 1px solid #30363F; }
    QPushButton, QToolButton { color: #E6EBEE; background: #262C35; border: 1px solid transparent;
        padding: 0 10px; border-radius: 7px; min-height: 30px; }
    QPushButton:hover, QToolButton:hover { background: #333B46; }
    QPushButton:pressed, QToolButton:pressed { background: #3C4551; }
    QToolButton, QPushButton#flat { background: transparent; padding: 0 5px; min-height: 0; }
    QToolButton { padding: 0; }
    QPushButton#timing { padding: 0 2px; min-height: 24px; border-radius: 6px; }
    QPushButton#feeChange { padding: 0 6px; min-height: 24px; border-radius: 6px; }
    QToolButton:hover, QPushButton#flat:hover { background: #303740; }
    QToolButton:checked, QPushButton:checked { background: #2B4845; border-color: #53776E; }
    QPushButton#primary { background: #9FE0D1; color: #112722; }
    QPushButton#primary:hover { background: #B9EEE1; }
    QPushButton#primary:pressed { background: #87C9BB; }
    QPushButton#accent { color: #9FE0D1; background: #203835; }
    QPushButton#accent:hover { background: #2A4745; }
    QPushButton#danger { color: #FFB1B1; background: #492E36; }
    QPushButton#danger:hover { background: #64333A; }
    QPushButton:disabled, QPushButton#primary:disabled { color: #727F8C; background: #1F232A; }
    QPushButton:focus, QToolButton:focus { border: 1px solid #7DBBAF; }
    QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QListWidget, QTextEdit {
        padding: 5px 8px; background: #101319; color: #F1F4F7; border: 1px solid #343B45;
        border-radius: 6px; min-height: 20px; selection-color:#10221F; selection-background-color:#9FE0D1; }
    QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus { border-color:#7DBBAF; }
    QLineEdit:disabled, QComboBox:disabled {color:#84909E; background:#1B1F26; }
    QComboBox QLineEdit {padding:0; border:none; min-height:18px;}
    QComboBox QAbstractItemView { outline: none; background: #232932; color: #F1F4F7;
        selection-background-color: #34534D; selection-color: #F1F4F7; border:1px solid #3A424C; }
    QComboBox::drop-down { border: 0; width: 22px; }
    QTabWidget::pane { border:none; background:transparent; }
    QTabBar::tab { background:transparent; color:#A5B0BE; padding:7px 14px;
        border-bottom:2px solid #313A42; }
    QTabBar::tab:selected { color:#9FE0D1; border-bottom:2px solid #9FE0D1; }
    QTabBar::tab:hover { background:#262C35; }
    QSlider::groove:horizontal { background:#343B45; border-radius:2px; height:4px; }
    QSlider::sub-page:horizontal { background:#9FE0D1; border-radius:2px; }
    QSlider::handle:horizontal { width:14px; margin:-5px 0; border-radius:7px; background:#C5F4E9; }
    QCheckBox { color:#DEE4E9; spacing:7px; padding:4px 0; }
    QCheckBox:disabled { color:#7D8791; }
    QCheckBox::indicator { width:16px; height:16px; }
    QCheckBox::indicator:unchecked { border: 1px solid #535E69; border-radius:4px; background:#13161B; }
    QCheckBox::indicator:checked { border: 1px solid #9FE0D1; border-radius:4px; background:#82C8B8; }
    QMenu { color: #F1F4F7; background:#1C2128; padding:5px; border:1px solid #3C444E; }
    QMenu::item { padding:7px 21px 7px 15px; border-radius:5px; }
    QMenu::item:selected, QListWidget::item:selected { background:#334943; color:#E4FFFA; }
    QMenu::item:disabled { color:#78838E; }
    QMenu::separator { height:1px; margin:4px 8px; background:#343B45; }
    QToolTip { color:#F1F4F7; background:#242B33; border:1px solid #3A424B; padding:4px; }
    QScrollArea, QScrollArea > QWidget > QWidget { background:transparent; border:none; }
    QScrollBar:vertical {width:6px; background:transparent; margin:0; }
    QScrollBar:horizontal {height:6px; background:transparent; margin:0; }
    QScrollBar::handle { background:#46515D; border-radius:3px; min-height:28px; min-width:28px; }
    QScrollBar::handle:hover { background:#728391; }
    QScrollBar::add-line, QScrollBar::sub-line { height:0px; width:0px; }
    QScrollBar::add-page, QScrollBar::sub-page { background:transparent; }
    QSplitter::handle { background:transparent; }
    QSplitter::handle:hover { background:#43515A; }
    QListWidget {padding:3px;}
    QListWidget::item {padding:6px; border-radius:5px;}
    QListWidget::item:hover {background:#242C34;}
    """)
