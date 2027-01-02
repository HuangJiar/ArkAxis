"""Small draggable timing control. Keep the recorded width visible while editing."""

from copy import deepcopy

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QLabel, QSizePolicy, QToolTip, QWidget

from arkdot.plan.timing import MAX_DP, MIN_DP, describe, shift_fee, step_unit
from arkdot.desktop.theme import MINT, MUTED, WARN, button, font


def timing_button(change, shift):
    """Use a visible unit so a DP step cannot be mistaken for a tick."""
    control = button("", lambda: shift(change), kind="timing")
    control.setFont(font(12, True))
    control.setFixedSize(43, 26)
    control.setEnabled(False)
    return control


def update_arrows(left, right, when, *, shortcuts=False):
    """Keep timing actions consistent across the timeline, review and edit form."""
    unit = step_unit(when)
    for control, delta, key in ((left, -1, "←"), (right, 1, "→")):
        sign = "−" if delta < 0 else "+"
        control.setText(f"{sign}1 {unit}" if unit in ("费", "帧", "格") else key)
        if unit == "费":
            enabled = MIN_DP <= when["dp"] + delta <= MAX_DP
            text = "减少 1 费" if delta < 0 else "增加 1 费"
        else:
            enabled = bool(unit)
            text = "提前" if delta < 0 else "推迟"
            if unit:
                text += " 0.1 秒" if unit == "0.1 秒" else " 1 " + unit
        control.setEnabled(enabled)
        control.setAccessibleName(text)
        tooltip = text + ("  Ctrl+" + key if shortcuts else "")
        if unit == "费":
            tooltip += "\n只调整这一步的整费。拖动下方费用条调整刻度。"
        control.setToolTip(tooltip)


class TimingLabel(QLabel):
    """On a narrow split, keep the value visible next to both adjustment buttons."""

    def __init__(self):
        super().__init__()
        self.options = ()
        self.setFont(font(12))
        self.setTextFormat(Qt.PlainText)
        self.setStyleSheet(f"color: {MINT}; background: transparent;")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def bind(self, when, text):
        self.options = (text,)
        if step_unit(when) == "费":
            dp = when["dp"]
            unit = f"{when['pct']:g}%" if "pct" in when else str(when.get("tick", 0))
            phase = unit if "pct" in when else f"刻度 {unit}"
            if dp < 0:
                self.options = (f"{dp} 费 · {phase} · 负费半速", f"{dp}+{unit} · 负费半速")
            else:
                self.options = (text, f"{dp} 费 · {phase}", f"{dp}+{unit}")
        self.fit()

    def fit(self):
        width, fm = self.contentsRect().width(), self.fontMetrics()
        for text in self.options:
            if text == self.options[-1] or fm.horizontalAdvance(text) + 2 <= width:
                if self.text() != text:
                    self.setText(text)
                break

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


class FeeStrip(QWidget):
    changed = Signal(object)

    def __init__(self, *arrow_sources):
        super().__init__()
        self.arrow_sources = arrow_sources
        for control in arrow_sources:
            control.installEventFilter(self)
        self.setFixedHeight(18)
        self.setMinimumWidth(100)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("调整费用条位置")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.when = None
        self.trial = None
        self.hide()

    def bind(self, engine, plan, when, record=None):
        self.trial = None
        self.when = None
        self.original = None
        if not isinstance(when, dict) or type(when.get("dp")) is not int:
            self.hide()
            return
        if isinstance(record, dict) and isinstance(record.get("percent"), (float, int)):
            self.original = min(1, max(0, record["percent"] / 100))
        try:
            period = engine.ruler.plan_cycle(plan) * (2 if when["dp"] < 0 else 1)
            self.maximum = period - 1
            self.percent = "pct" in when
            if self.maximum <= 0 or self.maximum > 360 or plan.get("external_ruler"):
                self.hide()
                return
            value = when.get("pct", when.get("tick", 0))
            if not 0 <= value <= (99.99 if self.percent else self.maximum):
                self.hide()
                return
        except (OSError, KeyError, ValueError, TypeError):
            self.hide()
            return
        self.when = deepcopy(when)
        self.engine = engine
        self.plan = plan
        self.setAccessibleDescription(describe(self.when, plan))
        self.help = "← / → 减少或增加 1 费  ·  点击或拖动调整本费内的条长"
        if self.original is not None:
            self.help += f"  ·  白线为录制条长 {self.original * 100:.2f}%"
        self.setToolTip(self.help)
        self.show()
        self.update()

    def value_at(self, x):
        fraction = min(1, max(0, (x - 6) / max(1, self.width() - 12)))
        if self.percent:
            return {"dp": self.when["dp"], "pct": min(99.99, round(fraction * 100, 1))}
        return {"dp": self.when["dp"], "tick": round(fraction * self.maximum)}

    def mousePressEvent(self, event):
        if self.when and event.button() == Qt.LeftButton:
            self.trial = self.value_at(event.position().x())
            self.update()

    def mouseMoveEvent(self, event):
        if not self.when:
            return
        proposed = self.value_at(event.position().x())
        if self.trial is not None:
            self.trial = proposed
            self.update()
        QToolTip.showText(
            event.globalPosition().toPoint(), describe(proposed, self.plan) + "\n" + self.help, self
        )

    def mouseReleaseEvent(self, event):
        if self.when and event.button() == Qt.LeftButton and self.trial is not None:
            after = self.value_at(event.position().x())
            self.trial = None
            QToolTip.hideText()
            if after != self.when:
                self.changed.emit(after)
            self.update()

    def handle_arrow(self, event):
        if self.when is None or event.key() not in (Qt.Key_Left, Qt.Key_Right):
            return False
        change = -1 if event.key() == Qt.Key_Left else 1
        if self.trial is None and MIN_DP <= self.when["dp"] + change <= MAX_DP:
            QToolTip.hideText()
            self.changed.emit(shift_fee(self.engine, self.plan, self.when, change))
        return True

    def eventFilter(self, watched, event):
        if (
            watched in self.arrow_sources
            and event.type() == QEvent.KeyPress
            and event.modifiers() == Qt.NoModifier
            and self.isVisible()
            and self.handle_arrow(event)
        ):
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if not self.handle_arrow(event):
            super().keyPressEvent(event)

    def paintEvent(self, event):
        if not self.when:
            return
        value = self.trial or self.when
        fraction = value["pct"] / 100 if self.percent else value.get("tick", 0) / self.maximum
        x, y = 6, self.height() / 2
        w = self.width() - 2 * x
        right = x + fraction * w
        color = QColor(WARN if self.when["dp"] < 0 else MINT)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#39434D"))
            p.drawRoundedRect(QRectF(x, y - 2.5, w, 5), 2.5, 2.5)
            p.setBrush(color)
            p.drawRoundedRect(QRectF(x, y - 2.5, w * fraction, 5), 2.5, 2.5)
            if not self.percent and w / self.maximum >= 6:
                p.setPen(QPen(QColor(19, 23, 29, 155), 1))
                for j in range(1, self.maximum):
                    xx = x + w * j / self.maximum
                    p.drawLine(QPointF(xx, y - 2.5), QPointF(xx, y + 2.5))
            if self.original is not None:
                old = x + w * self.original
                p.setPen(QPen(QColor("#F1F4F7"), 1.4))
                p.drawLine(QPointF(old, y - 7), QPointF(old, y + 7))
            p.setPen(QPen(QColor("#14171D"), 1.1))
            p.drawEllipse(QPointF(right, y), 5.5, 5.5)
            if self.hasFocus() or self.underMouse():
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(MUTED), 1))
                p.drawEllipse(QPointF(right, y), 7, 7)
