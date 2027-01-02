"""Keyboard-accessible operation list. Rows keep timing and target aligned."""

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
)

from arkdot.plan.audit import audit, deployment_warnings
from arkdot.engine.adapter import FACES, OPS
from arkdot.plan.timing import describe, is_negative, local_reason, pretty
from arkdot.plan.fees import fee_delta
from arkdot.operators.catalog import lookup
from arkdot.desktop.theme import DIM, MINT, MUTED, TEXT, WARN, font


class RowPainter(QStyledItemDelegate):
    def paint(self, painter, option, index):
        painter.save()
        p = painter
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(option.rect).adjusted(0, 2, -1, -2)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        timing, title, detail, warning = index.data(Qt.UserRole)
        p.setPen(Qt.NoPen)
        if selected or hovered:
            p.setBrush(QColor("#243937" if selected else "#242A32"))
            p.drawRoundedRect(r, 8, 8)
        p.translate(r.topLeft())
        cy = r.height() / 2
        x = 22
        p.setPen(QPen(QColor("#415059"), 1.3))
        if index.row():
            p.drawLine(QPointF(x, -2), QPointF(x, cy - 9))
        if index.row() != index.model().rowCount() - 1:
            p.drawLine(QPointF(x, cy + 9), QPointF(x, r.height() + 2))
        p.setPen(QColor(MINT if selected else MUTED))
        p.setFont(font(14, True, True))
        p.drawText(QRectF(0, 0, 44, r.height()), Qt.AlignCenter, str(index.row() + 1).zfill(2))
        p.setFont(font(14, True))
        p.setPen(QColor(TEXT))
        avail = int(r.width()) - 144
        p.drawText(
            QRectF(45, 6, avail, 22), Qt.AlignVCenter, p.fontMetrics().elidedText(title, Qt.ElideRight, avail)
        )
        p.setPen(QColor(WARN if warning else MINT if selected else MUTED))
        p.setFont(font(15, True, True) if timing.isascii() else font(12, True))
        p.drawText(QRectF(r.width() - 110, 6, 96, 22), Qt.AlignVCenter | Qt.AlignRight, timing)
        p.setFont(font(12))
        p.setPen(QColor("#B7CFCB" if selected else DIM))
        p.drawText(
            QRectF(45, 29, r.width() - 57, 20),
            Qt.AlignVCenter,
            p.fontMetrics().elidedText(detail, Qt.ElideRight, int(r.width() - 57)),
        )
        p.restore()

    def sizeHint(self, option, index):
        return QSize(220, 60)


class Timeline(QListWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumWidth(282)
        self.setAccessibleName("操作序列")
        self.setItemDelegate(RowPainter(self))
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setUniformItemSizes(True)
        self.setStyleSheet("QListWidget {background:transparent; border:none; padding:0; outline:none;}")
        self.setContextMenuPolicy(Qt.CustomContextMenu)

    def populate(self, engine, plan, steps, index):
        self.blockSignals(True)
        self.clear()
        try:
            issues = audit(engine, plan) if steps else {}
            overlaps = deployment_warnings(plan, steps) if steps else {}
            for i, raw in enumerate(plan["actions"]):
                item = engine.studio.expand(raw)
                kind = item["op"]
                step = steps[i] if steps else None
                tile = step.tile if step else item.get("tile")
                name = step.name if step else item["name"]
                timing = (
                    "下步起"
                    if kind == "slow_point"
                    else "立即"
                    if kind == "pulse"
                    else pretty(engine, item["at"])
                )
                title = OPS[kind] + ("   " + name if name else "")
                detail = []
                if delta := fee_delta(item):
                    detail.append(f"操作后 {delta:+d} 费")
                if tile:
                    detail.append(f"格位 {tile[0]}, {tile[1]}")
                if kind == "deploy":
                    face = FACES.get(item.get("face"), "无")
                    detail.append("向" + face if face != "无" else "无朝向")
                    cost = step.cost if step else item.get("cost")
                    if cost is not None:
                        detail.append(f"{cost} 费")
                    if item.get("skip_deploy_check"):
                        detail.append("跳过确认")
                elif kind == "slow_point":
                    detail.append("场上干员" if tile else "底栏最右头像")
                elif kind == "pulse":
                    detail.append("空格 → Esc 核对费用尺 · 原版 AFA 用 T")
                elif kind == "wait":
                    detail.append("等待指定读数")
                elif not tile:
                    detail.append("跟随部署位置")
                selected = item.get("_skill")
                unit = lookup(name) if name and type(selected) is int else None
                if unit and 1 <= selected <= len(unit["skills"]) and kind in ("deploy", "skill"):
                    detail.append(f"S{selected} {unit['skills'][selected - 1]['name']}")
                if item.get("step_after") or item.get("slow_after"):
                    detail.append("后逐帧" if item.get("step_after") else "后减速")
                warning = ""
                if "at" in item:
                    warning = local_reason(item["at"])
                if i in issues:
                    warning = issues[i].message
                    detail.insert(0, "待核对")
                elif i in overlaps:
                    warning = overlaps[i]
                    detail.insert(0, "同格")
                if is_negative(item.get("at")):
                    detail.append("负费半速")
                elif not warning and step and kind != "slow_point":
                    try:
                        warning = engine.ruler.hint(plan, step)
                    except (ValueError, TypeError) as exc:
                        warning = str(exc)
                description = "    ·    ".join(detail)
                li = QListWidgetItem()
                li.setData(Qt.UserRole, (timing, title, description, warning))
                li.setData(Qt.AccessibleTextRole, f"{i + 1} {timing} {title} {description}")
                info = describe(item["at"], plan) if "at" in item else timing
                record = item.get("_record")
                if isinstance(record, dict) and record.get("evidence"):
                    info += f"\n录制时  {record['evidence']}"
                li.setToolTip(
                    "\n".join(filter(None, [info, warning, f"{title}  ·  {description}", "双击编辑"]))
                )
                self.addItem(li)
        finally:
            self.setCurrentRow(index if self.count() else -1)
            self.blockSignals(False)
        if self.currentItem():
            self.scrollToItem(self.currentItem())
        self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.count():
            with QPainter(self.viewport()) as p:
                p.setPen(QColor(MUTED))
                p.setFont(font(13))
                p.drawText(
                    self.viewport().rect(), Qt.AlignCenter, "还没有操作\n\n点「添加」或右键选格开始编排"
                )
