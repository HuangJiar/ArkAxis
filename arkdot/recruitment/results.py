"""Compact recruitment results with positional tag indicators and all tied choices."""

from itertools import groupby

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from arkdot.desktop.overlay import Overlay
from arkdot.recruitment.pool import Recommendation, Recruitment
from arkdot.desktop.theme import MUTED, STARS, action, label


class ChoiceRow(QAbstractButton):
    """The mini grid mirrors the game's two rows, including the empty sixth slot."""

    def __init__(self, pool: Recruitment, tags: tuple[str, ...], result: Recommendation, width: int):
        super().__init__()
        self.accent = QColor(STARS[result.stars])
        self.slots = [tag in result.tags for tag in tags]
        title = " + ".join(pool.names[tag] for tag in result.tags) or "不选词条"
        self.setAccessibleName(title)
        self.setFixedWidth(width)
        self.groups = [
            (stars, [op.name for op in group])
            for stars, group in groupby(result.operators, key=lambda op: op.stars)
        ]
        self.count = len(result.operators)
        self.collapsible = self.count > 4
        self.setCheckable(self.collapsible)
        if self.collapsible:
            self.setCursor(Qt.PointingHandCursor)
            self.toggled.connect(self.update_names)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(49, 9, 10, 9)
        layout.setSpacing(3)
        heading = QHBoxLayout()
        heading.setSpacing(4)
        name = label(title, 14, bold=True)
        name.setWordWrap(True)
        heading.addWidget(name, 1)
        if self.collapsible:
            heading.addWidget(label(f"{self.count} 人", 12, MUTED))
            heading.addSpacing(17)
        layout.addLayout(heading)
        self.names = label("", 12, MUTED)
        self.names.setWordWrap(True)
        layout.addWidget(self.names)
        self.update_names()

    def update_names(self):
        lines = []
        if self.collapsible and not self.isChecked():
            # With three rarities the counts fit on one line more reliably than names.
            limit = 3 if len(self.groups) == 1 else 2
            for stars, names in self.groups:
                preview = "、".join(names[:limit]) + ("…" if len(names) > limit else "")
                lines.append(f"{stars}★ {preview}")
            text = "    ".join(lines)
            if self.names.fontMetrics().horizontalAdvance(text) > self.width() - 61:
                text = "    ".join(f"{stars}★ {len(names)} 人" for stars, names in self.groups)
        else:
            lines = [f"{stars}★  {'、'.join(names)}" for stars, names in self.groups]
            text = "    ".join(lines)
            if self.names.fontMetrics().horizontalAdvance(text) > self.width() - 61:
                text = self.wrapped_names()
        self.names.setText(text)
        self.setAccessibleDescription(text)
        self.layout().invalidate()
        self.setFixedHeight(self.layout().heightForWidth(self.width()))
        self.update()

    def wrapped_names(self):
        """Wrap between operators so a Chinese name never straddles two lines."""
        lines = []
        metrics = self.names.fontMetrics()
        for stars, names in self.groups:
            line = f"{stars}★  {names[0]}"
            for name in names[1:]:
                extended = f"{line}、{name}"
                if metrics.horizontalAdvance(extended) > self.width() - 62:
                    lines.append(line)
                    line = name
                else:
                    line = extended
            lines.append(line)
        return "\n".join(lines)

    def enterEvent(self, event):
        self.update()

    def leaveEvent(self, event):
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#303840" if self.collapsible and self.underMouse() else "#20262E"))
            p.drawRoundedRect(self.rect(), 8, 8)
            for i, selected in enumerate(self.slots):
                p.setBrush(self.accent if selected else QColor("#46515E"))
                p.drawRoundedRect(QRectF(12 + i % 3 * 10, 14 + i // 3 * 8, 8, 5.5), 1.4, 1.4)
            if self.collapsible:
                p.translate(self.width() - 18, 20)
                if self.isChecked():
                    p.rotate(180)
                p.setPen(QPen(QColor(MUTED), 1.5, Qt.SolidLine, Qt.RoundCap))
                p.drawPolyline(QPolygonF([QPointF(-4, -2), QPointF(0, 2), QPointF(4, -2)]))


class ResultPanel(Overlay):
    rescan = Signal()

    def __init__(self, ball, pool=None, panels=None, message=None, avoid=()):
        super().__init__(ball, avoid)
        self.setWindowTitle("公招推荐")
        area = ball.screen().availableGeometry()
        self.max_height = min(540, area.height() - 12)
        self.setFixedWidth(min(375, area.width() - 12))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(17, 15, 17, 15)
        outer.setSpacing(8)
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(5, 0, 1, 0)
        toolbar.setSpacing(4)
        toolbar.addWidget(action("back", "返回工具", ball.launcher, 26, 17))
        groups = [(tags, pool.best(tags)) for tags in panels or ()]
        if len(groups) == 1 and groups[0][1]:
            self.add_rank(toolbar, groups[0][1])
        else:
            toolbar.addWidget(label("公招推荐" if panels else "公招识别", 16, bold=True))
        toolbar.addStretch()
        toolbar.addWidget(action("refresh", "重新识别", self.rescan.emit))
        toolbar.addWidget(action("close", "收起", self.dismissed.emit))
        outer.addLayout(toolbar)
        if message:
            detail = label(message, 13, MUTED)
            detail.setWordWrap(True)
            detail.setFixedWidth(self.width() - 44)
            outer.addWidget(detail, alignment=Qt.AlignHCenter)
            self.setFixedHeight(max(outer.heightForWidth(self.width()), outer.sizeHint().height()) + 7)
            return

        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        self.rows = QVBoxLayout(body)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(6)
        body.setFixedWidth(self.width() - 40)
        self.scroll.setWidget(body)
        outer.addWidget(self.scroll)
        for tags, results in groups:
            if not results:
                self.rows.addWidget(label("招募库里没有符合条件的干员。", color=MUTED))
                continue
            if len(groups) > 1:
                rank = QHBoxLayout()
                rank.setContentsMargins(5, 6, 0, 0)
                self.add_rank(rank, results)
                rank.addStretch()
                self.rows.addLayout(rank)
            tags_line = label("  ·  ".join(pool.names[tag] for tag in tags), 12, MUTED)
            tags_line.setWordWrap(True)
            tags_line.setContentsMargins(5, 0, 0, 5)
            tags_line.setFixedWidth(body.width())
            self.rows.addWidget(tags_line)
            for result in results:
                row = ChoiceRow(pool, tags, result, body.width())
                row.toggled.connect(self.resize_list)
                self.rows.addWidget(row)
        footer = label("9 小时 · 按所选词条全部保留计算", 12, MUTED)
        footer.setContentsMargins(5, 0, 0, 1)
        outer.addWidget(footer)
        self.fixed_height = (
            outer.contentsMargins().top()
            + toolbar.sizeHint().height()
            + 2 * outer.spacing()
            + footer.sizeHint().height()
            + outer.contentsMargins().bottom()
        )
        self.resize_list()

    def add_rank(self, layout, results):
        stars = results[0].stars
        self.accent = STARS[stars]
        layout.addWidget(label(f"保底 {stars}★", 18, self.accent, True))
        layout.addWidget(label("  /  ", 12, MUTED))
        layout.addWidget(label(f"{len(results)} 组推荐", 13, MUTED))

    def resize_list(self):
        self.rows.invalidate()
        height = self.rows.sizeHint().height()
        self.scroll.widget().setFixedHeight(height)
        self.setFixedHeight(min(self.max_height, height + self.fixed_height))
        self.place()
