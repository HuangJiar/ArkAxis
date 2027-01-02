"""The two small, non-activating views attached to the desktop shortcut."""

from PySide6.QtCore import QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QWidget

from arkdot.desktop.theme import (
    MINT,
    MUTED,
    PAPER,
    TEXT,
    action,
    column,
    font,
    label,
    line,
    mark,
    row,
    vector,
)

OVERLAY = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus


class Overlay(QWidget):
    dismissed = Signal()

    def __init__(self, ball, avoid=()):
        super().__init__(ball, OVERLAY)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.ball = ball
        self.avoid = avoid
        self.accent = MINT

    def showEvent(self, event):
        for button in self.findChildren(QAbstractButton):
            button.setFocusPolicy(Qt.NoFocus)
        super().showEvent(event)

    def place(self):
        screen = self.ball.screen()
        area = screen.availableGeometry()
        ball = self.ball.geometry()
        # MSS reports desktop pixels. Qt on Windows scales each screen about its own origin.
        origin = screen.geometry().topLeft()
        scale = screen.devicePixelRatio()
        obstacles = [
            QRectF(
                origin.x() + (x - origin.x()) / scale,
                origin.y() + (y - origin.y()) / scale,
                w / scale,
                h / scale,
            )
            .toAlignedRect()
            .adjusted(-5, -5, 5, 5)
            for x, y, w, h in self.avoid
        ]
        width, height = self.width(), self.height()
        positions = [
            (ball.left() - width, ball.top()),
            (ball.right() + 1, ball.top()),
            (ball.center().x() - width // 2, ball.top() - height),
            (ball.center().x() - width // 2, ball.bottom() + 1),
        ]
        for rect in obstacles:
            positions.extend(
                [
                    (rect.left() - width, ball.top()),
                    (rect.right() + 1, ball.top()),
                    (ball.center().x() - width // 2, rect.bottom() + 1),
                    (ball.center().x() - width // 2, rect.top() - height),
                ]
            )
        best = None
        for x, y in positions:
            x = max(area.left(), min(x, area.right() + 1 - width))
            y = max(area.top(), min(y, area.bottom() + 1 - height))
            box = QRect(x, y, width, height)
            covered = [box.intersected(rect) for rect in obstacles if box.intersects(rect)]
            score = (box.intersects(ball), sum(rect.width() * rect.height() for rect in covered))
            if best is None or score < best[0]:
                best = (score, box.topLeft())
                if score == (False, 0):
                    break
        self.move(best[1])

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            for inset in range(1, 6):
                p.setBrush(QColor(0, 0, 0, 6 * inset))
                p.drawRoundedRect(self.rect().adjusted(inset, inset + 2, -inset, -inset), 18, 18)
            bg = QColor(PAPER)
            bg.setAlpha(237)
            p.setBrush(bg)
            p.setPen(QPen(QColor(255, 255, 255, 38), 1))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(6.5, 5.5, -6.5, -7.5), 16, 16)


class QuickItem(QAbstractButton):
    def __init__(self, glyph, title, secondary, callback, shortcut=False):
        super().__init__()
        self.setFixedHeight(47)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(title)
        self.setToolTip("鼠标中键也能直接识别公招" if shortcut else "编排、校验和执行作战操作轴")
        self.setFocusPolicy(Qt.NoFocus)
        self.glyph, self.title, self.secondary = glyph, title, secondary
        self.shortcut = shortcut
        self.clicked.connect(lambda: callback())

    def enterEvent(self, event):
        self.update()

    def leaveEvent(self, event):
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            hovered = self.underMouse()
            if hovered:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 25 if self.isDown() else 15))
                p.drawRoundedRect(self.rect(), 8, 8)
            vector(self.glyph, MINT if hovered or self.shortcut else TEXT).render(p, QRectF(11, 13, 21, 21))
            p.setPen(QColor(TEXT))
            p.setFont(font(15, True))
            p.drawText(QRect(45, 0, 86, 47), Qt.AlignVCenter, self.title)
            if self.secondary:
                p.setPen(QColor(MUTED))
                p.setFont(font(12))
                p.drawText(
                    QRect(108, 0, self.width() - 139, 47),
                    Qt.AlignRight | Qt.AlignVCenter,
                    p.fontMetrics().elidedText(self.secondary, Qt.ElideRight, self.width() - 139),
                )
            vector("right", MUTED).render(p, QRectF(self.width() - 24, 16, 14, 14))


class SmallItem(QAbstractButton):
    def __init__(self, glyph, title, callback):
        super().__init__()
        self.setFixedHeight(34)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(title)
        self.glyph = glyph
        self.setToolTip(
            {
                "game": "读取当前战斗画面",
                "record": "录制手动操作，结束后复核",
                "open": "打开操作轴或 ArkLab 报告",
            }[glyph]
        )
        self.clicked.connect(lambda: callback())

    def enterEvent(self, event):
        self.update()

    def leaveEvent(self, event):
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            color = TEXT if self.underMouse() else MUTED
            if self.underMouse():
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 16))
                p.drawRoundedRect(self.rect(), 7, 7)
            p.setFont(font(12))
            size = p.fontMetrics().horizontalAdvance(self.accessibleName())
            x = (self.width() - size - 19) // 2
            vector(self.glyph, color).render(p, QRectF(x, 10, 14, 14))
            p.setPen(QColor(color))
            p.drawText(QRect(x + 19, 0, size + 2, 34), Qt.AlignVCenter, self.accessibleName())


class Launcher(Overlay):
    def __init__(self, ball):
        super().__init__(ball)
        self.setWindowTitle("方舟助手 · 工具")
        self.setFixedSize(262, 209)
        layout = column(self, 3, (15, 13, 15, 15))
        header = row(3, (10, 0, 2, 0))
        header.addSpacing(25)
        header.addWidget(label("方舟助手", 13, MUTED, True))
        header.addStretch()
        header.addWidget(action("settings", "设置", ball.settings, 28))
        header.addWidget(action("power", "退出方舟助手", ball.quit_tool, 28, 16))
        layout.addLayout(header)
        layout.addSpacing(2)
        layout.addWidget(
            QuickItem("scan", "公招识别", "Ctrl+Alt+R" if ball.hotkey.isChecked() else "中键", ball.scan, True)
        )
        last = ball.studio.plan["stage"] if ball.studio else ball.options.get("stage", "")
        layout.addWidget(QuickItem("axis", "操作轴", last or "ArkAxis", ball.axis))
        layout.addSpacing(1)
        layout.addWidget(line())
        layout.addSpacing(2)
        foot = row(3)
        foot.addWidget(SmallItem("record", "录制操作", lambda: ball.axis("record")), 1)
        foot.addWidget(SmallItem("game", "读取游戏", lambda: ball.axis("capture")), 1)
        foot.addWidget(SmallItem("open", "打开方案", lambda: ball.axis("open")), 1)
        layout.addLayout(foot)

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            mark(p, QRectF(24, 18, 18, 18), MUTED)
