"""Local, roster-independent action review. Nothing is sent to a client or simulator."""

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QSizePolicy

from arkdot.plan.audit import deployment_warnings
from arkdot.engine.adapter import FACES, OPS
from arkdot.editor.map_view import BattleMap
from arkdot.plan.timing import compile_editor, describe, local_reason, pretty
from arkdot.plan.fees import fee_delta
from arkdot.operators.catalog import cost_hint, lookup, roster
from arkdot.desktop.theme import (
    MINT,
    MUTED,
    TEXT,
    WARN,
    Dialog,
    button,
    column,
    font,
    label,
    line,
    row,
)


@dataclass(frozen=True)
class Placement:
    name: str
    tile: tuple
    face: str
    index: int
    skill: int | None = None

    @property
    def marker(self):
        return f"{self.index + 1:02}" if self.index >= 0 else "初"


@dataclass(frozen=True)
class Moment:
    op: str
    when: object
    target: str
    tile: tuple
    units: tuple[Placement, ...]
    summary: str
    note: str
    skill: int | None


def steps_for(engine, plan):
    """Review declared deployments. Never infer deaths, refunds or SP from elapsed wall time."""
    if not plan.get("actions"):
        raise ValueError("添加或录制操作后即可预览。")
    stage = engine.plan.level(plan["stage"])
    active = {name: Placement(name, tuple(tile), "N", -1) for name, tile in plan.get("on_field", {}).items()}
    states = []
    steps = compile_editor(engine, plan)
    overlaps = deployment_warnings(plan, steps)
    for i, (step, raw) in enumerate(zip(steps, plan["actions"], strict=True)):
        action = engine.studio.expand(raw)
        op, cell = step.kind, tuple(step.tile or ())
        name = step.name or ""
        occupants = [p for p in active.values() if p.tile == cell] if cell else []
        if not name and len(occupants) == 1 and op in ("skill", "retreat"):
            name = occupants[0].name
        who = active.get(name)
        warning = []
        skill = who.skill if who else None
        if op in ("retreat", "skill") and type(action.get("_skill")) is int:
            if skill and skill != action["_skill"]:
                warning.append("操作面板与部署技能不同，请核对")
            skill = action["_skill"]
        if op == "deploy":
            if occupants:
                warning.append(overlaps.get(i, "该格已有部署记录，请核对叠放、撤退或退场"))
            if who and who.tile != cell:
                warning.append("同名单位已有记录，请核对再部署或召唤物")
            skill = action.get("_skill")
            if type(skill) is not int:
                skill = None
            active[name] = Placement(name, cell, step.face, i, skill)
        elif op in ("retreat", "skill"):
            if not who or who.tile != cell:
                warning.append("缺少对应的在场记录，请核对目标格位")
            if op == "retreat":
                if who and who.tile == cell:
                    active.pop(name)
                elif not name and len(occupants) > 1:
                    warning.append("同格有多个目标，请指定撤退名称")
        details = []
        if cell:
            x, y = cell
            details.append(f"格位 {x}, {y}")
            if op == "deploy":
                terrain = stage["tiles"][y][x].get("buildableType")
                details.append({1: "地面", 2: "高台", 3: "地面和高台"}.get(terrain, "特殊地形"))
                details.append("朝向 " + FACES.get(step.face, "无"))
                if step.cost is not None:
                    details.append(f"指定 {step.cost} 费")
        unit = lookup(name) if name else None
        if unit:
            details.append(f"{unit['stars']}★ {unit['profession']} · {unit['branch']}")
            skills = unit["skills"]
            if skill and 1 <= skill <= len(skills):
                selected = skills[skill - 1]
                details.append(f"S{skill} {selected['name']}  {selected['trigger']}")
                if op == "skill" and selected["trigger"] != "手动触发":
                    warning.append("标注的技能无需手动释放，请核对游戏内所带技能")
            elif op == "skill" and not any(s["trigger"] == "手动触发" for s in skills):
                warning.append("资料中没有手动触发技能，请核对此步")
        elif name.startswith("@卡片"):
            warning.append("未确认干员名称")
        if delta := fee_delta(action):
            details.append(f"操作后 {delta:+d} 费")
        when = action.get("at")
        if "at" in action and (reason := local_reason(when)):
            warning.append(reason)
        states.append(
            Moment(
                op, when, name, cell, tuple(active.values()), "  ·  ".join(details), "。".join(warning), skill
            )
        )
    return states


class PreviewMap(BattleMap):
    moment = None

    def mouseMoveEvent(self, event):
        kind, tile = self.hit(event.position())
        targets = [u for u in self.moment.units if u.tile == tile] if self.moment else []
        hint = "\n".join(
            f"{p.name}    ·    " + (f"点击定位到第 {p.index + 1} 步" if p.index >= 0 else "开局已在场")
            for p in targets
        )
        if self.toolTip() != hint:
            self.setToolTip(hint)
        self.setCursor(Qt.PointingHandCursor if any(p.index >= 0 for p in targets) else Qt.ArrowCursor)
        hover = tile if kind == "tile" else None
        if self.hover != hover:
            self.hover = hover
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.moment:
            return
        frame = self.moment
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            w = max(21, min(32, self.box().width() / (self.stage["width"] + 2) * 0.76))
            p.setFont(font(11, True))
            for placed in frame.units:
                selected = placed.tile == frame.tile
                color = QColor(MINT if selected else "#C4D1E4")
                xy = self.point(self.engine.plan.project(self.stage, *placed.tile, False))
                rect = QRectF(xy.x() - w / 2, xy.y() - 10, w, 20)
                p.setPen(QPen(color, 1))
                p.setBrush(QColor("#153E39" if selected else "#17202C"))
                p.drawRoundedRect(rect, 5, 5)
                p.setPen(color)
                p.drawText(rect, Qt.AlignCenter, placed.marker)
                if placed.face in ("R", "L", "U", "D"):
                    p.save()
                    p.translate(xy)
                    p.rotate({"R": 0, "L": 180, "U": -90, "D": 90}[placed.face])
                    d = w / 2 + 1 if placed.face in ("R", "L") else 11
                    p.setPen(QPen(color, 2, Qt.SolidLine, Qt.RoundCap))
                    p.drawLine(QPointF(d, -3.5), QPointF(d + 3.5, 0))
                    p.drawLine(QPointF(d, 3.5), QPointF(d + 3.5, 0))
                    p.restore()


class LocalPreview(Dialog):
    def __init__(self, window):
        self.engine, self.plan = window.engine, window.plan
        self.states = steps_for(self.engine, self.plan)
        super().__init__(window, "操作预览", 740)
        self.win = window
        self.resize(
            min(944, self.screen().availableGeometry().width() - 24),
            min(546, self.screen().availableGeometry().height() - 48),
        )
        stage = self.engine.plan.level(self.plan["stage"])
        head = row()
        head.addWidget(label(f"{stage['code']}   {stage['name']}", 17, TEXT, True), 1)
        head.addWidget(label(f"本地预览    /    全部 {len(roster()[0])} 条干员资料", 12, MINT))
        self.content.addLayout(head)
        body = row(14)
        board = column(None, 8)
        self.field = PreviewMap(self.engine)
        self.field.set_level(stage)
        self.field.grid = False
        self.field.picked.connect(self.pick)
        board.addWidget(self.field, 1)
        self.footprint = label("", 12, MUTED)
        self.footprint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        board.addWidget(self.footprint)
        body.addLayout(board, 6)
        self.list = QListWidget()
        self.list.setMinimumWidth(243)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for i, state in enumerate(self.states):
            stamp = pretty(self.engine, state.when) if state.op not in ("slow_point", "pulse") else "立即"
            li = QListWidgetItem(f"{i + 1:02}   {OPS[state.op]}   {state.target}    {stamp}")
            li.setFont(font(13))
            li.setSizeHint(QSize(230, 39))
            li.setToolTip(li.text() + "\n" + state.note)
            if state.note:
                li.setForeground(QColor(WARN))
            self.list.addItem(li)
        body.addWidget(self.list, 3)
        self.content.addLayout(body, 1)
        self.content.addWidget(line())
        self.title = label("", 15, TEXT, True, wrap=True)
        self.hint = label("", 12, MUTED, wrap=True)
        self.notice = label("", 12, WARN, wrap=True)
        self.content.addWidget(self.title)
        self.content.addWidget(self.hint)
        self.content.addWidget(self.notice)
        actions = row(7)
        self.prev = button("上一步", lambda: self.move_by(-1), "left")
        self.next = button("下一步", lambda: self.move_by(1), "right")
        actions.addWidget(self.prev)
        actions.addWidget(self.next)
        self.counter = label("", 12, MUTED)
        actions.addWidget(self.counter)
        actions.addStretch()
        self.book = button("干员资料", self.show_unit, "book")
        actions.addWidget(self.book)
        actions.addWidget(button("外部 ArkLab", self.open_lab, "lab"))
        actions.addWidget(button("定位到此步", self.locate, kind="primary"))
        self.content.addLayout(actions)
        self.list.currentRowChanged.connect(self.select)
        self.list.itemDoubleClicked.connect(self.locate)
        self.list.setCurrentRow(min(window.index, len(self.states) - 1))
        for key, direction in (("Left", -1), ("Right", 1)):
            QShortcut(QKeySequence(key), self, lambda d=direction: self.move_by(d))

    def select(self, i):
        if i < 0:
            return
        s = self.states[i]
        self.field.moment = s
        self.field.select(() if s.op == "retreat" else s.tile)
        msg = describe(s.when, self.plan) if s.op not in ("pulse", "slow_point") else "按顺序生效"
        self.title.setText(f"{OPS[s.op]}    {s.target}    /    {msg}")
        self.hint.setText("    ·    ".join(filter(None, [s.summary, cost_hint(s.target)])))
        self.notice.setText(s.note or "按步骤显示上场与撤退，不计算伤害、死亡或敌人路径。")
        self.notice.setStyleSheet(f"color:{WARN if s.note else MUTED}")
        self.names = "    ·    ".join(f"{p.marker} {p.name}" for p in s.units)
        self.footprint.setText(f"在场 {len(s.units)}    /    {self.names}" if s.units else "暂无在场记录")
        self.footprint.setToolTip(self.names)
        self.counter.setText(f"{i + 1} / {len(self.states)}")
        self.prev.setEnabled(i > 0)
        self.next.setEnabled(i + 1 < len(self.states))
        self.book.setEnabled(bool(lookup(s.target)))
        self.field.update()

    def pick(self, tile, right):
        for unit in self.states[self.list.currentRow()].units:
            if unit.tile == tile and unit.index >= 0:
                self.list.setCurrentRow(unit.index)
                break

    def move_by(self, d):
        target = self.list.currentRow() + d
        if 0 <= target < len(self.states):
            self.list.setCurrentRow(target)

    def locate(self):
        self.win.list.setCurrentRow(self.list.currentRow())
        self.accept()

    def open_lab(self):
        self.accept()
        self.win.simulate()

    def show_unit(self):
        from arkdot.editor.reference import Reference

        Reference(self, self.states[self.list.currentRow()].target).exec()
