"""Qt workbench for the original ArkAxis runtime. Editing never sends game inputs."""

import os
import re
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QInputDialog,
    QMenu,
    QSizeGrip,
    QSizePolicy,
    QSplitter,
    QWidget,
)

from arkdot.appdata import PLANS, read_json, remember, save_json
from arkdot.assist.job import AssistJob, last_cursor
from arkdot.engine.adapter import OPS, SAMPLE
from arkdot.editor.forms import AxisSettings, ChangeAfter, EditAction
from arkdot.engine.live import LiveJob
from arkdot.editor.map_view import BattleMap
from arkdot.engine.install import RUNTIME
from arkdot.plan.timing import adjust, compile_editor, describe, has_negative, local_reason
from arkdot.plan.fees import edit_rows, fee_delta, move_rows, shift_rows, with_time
from arkdot.editor.fee_strip import FeeStrip, TimingLabel, timing_button, update_arrows
from arkdot.operators.cards import match_cards
from arkdot.desktop.theme import (
    MINT,
    MUTED,
    PAPER,
    TEXT,
    WARN,
    Task,
    action,
    button,
    column,
    font,
    guarded,
    label,
    line,
    mark,
    notice,
    row,
)
from arkdot.editor.timeline import Timeline


class TopBar(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window_ref = window
        self.setFixedHeight(54)
        top = row(6, (48, 0, 11, 0))
        self.setLayout(top)
        top.addWidget(label("操作轴", 16, TEXT, True))
        top.addSpacing(6)
        self.name = label("", 13, MUTED)
        self.name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        top.addWidget(self.name, 1)
        top.addWidget(button("新建", lambda: window.settings(True), "file"))
        top.addWidget(button("打开", window.open_plan, "open"))
        top.addWidget(button("保存副本", window.save_copy, "save"))
        top.addWidget(button("轴设置", window.settings, "settings"))
        top.addWidget(action("more", "更多工具", window.more_menu, 30, 19))
        top.addSpacing(8)
        top.addWidget(action("min", "最小化", window.showMinimized, 28, 16))
        top.addWidget(action("max", "最大化 / 还原", window.maximize, 28, 16))
        top.addWidget(action("close", "收回浮窗，保留当前编辑", window.hide, 28, 17))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.window_ref.windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.window_ref.maximize()

    def paintEvent(self, event):
        with QPainter(self) as p:
            mark(p, QRectF(17, 15, 24, 24))


class LiveStrip(QWidget):
    """A click-through indicator, so a floating control cannot intercept a deployment."""

    def __init__(self, ball):
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(220, 34)
        area = ball.screen().availableGeometry()
        self.move(area.center().x() - 110, area.top() + 8)
        self.message = "准备中"

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setBrush(QColor(18, 22, 28, 217))
            p.setPen(QPen(QColor("#52625F"), 1))
            p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 16, 16)
            p.setPen(QColor(MINT))
            p.setFont(font(12, True))
            text = p.fontMetrics().elidedText(self.message, Qt.ElideRight, 123)
            p.drawText(self.rect(), Qt.AlignCenter, text + "    ·    F10 急停")


class AxisWindow(QWidget):
    def __init__(self, ball, engine, initial):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint)
        self.setObjectName("station")
        self.setWindowTitle("方舟助手 · 操作轴")
        self.ball, self.engine = ball, engine
        self.plan, self.path, initial_message = initial
        self.saved = deepcopy(self.plan)
        self.index = last_cursor(self.plan)
        self.undo_stack, self.redo_stack = [], []
        self.image = self.job = self.pending = None
        self.recording = False
        self.assisting = False
        self.auto_start = bool(self.ball.options.get("auto_start", True))
        self.last_take = None
        self.reading = False
        self.read_id = 0
        self.recognized_stage = ""
        self.squad_names = ()
        self.default_desc = "左键调整目标，右键选格添加操作"
        self.monitor = QTimer(self)
        self.monitor.setInterval(300)
        self.monitor.timeout.connect(self.poll_job)
        self.setMinimumSize(780, 485)
        area = ball.screen().availableGeometry()
        self.resize(min(1080, area.width() - 30), min(640, area.height() - 40))
        self.move(area.center() - self.rect().center())
        self.build()
        self.shortcuts()
        self.refresh()
        self.list.setFocus()
        if initial_message:
            self.status(initial_message, WARN)

    def build(self):
        root = column(self, 0, (1, 1, 1, 1))
        self.top = TopBar(self)
        root.addWidget(self.top)
        root.addWidget(line())
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(10)
        self.splitter.setContentsMargins(16, 14, 16, 12)
        root.addWidget(self.splitter, 1)
        left, right = QWidget(), QWidget()
        self.splitter.addWidget(left)
        self.splitter.addWidget(right)
        a = column(left, 10, (2, 2, 5, 4))
        heading = row(6)
        self.stage = label("", 19, TEXT, True)
        self.stage.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        heading.addWidget(self.stage, 1)
        self.record_btn = button("录制操作", self.record, "record", "accent")
        self.record_btn.setToolTip("手动操作后生成草稿  ·  Ctrl+R")
        heading.addWidget(self.record_btn)
        self.capture_btn = button("读取游戏", self.capture, "game")
        heading.addWidget(self.capture_btn)
        heading.addWidget(action("image", "打开 16∶9 截图", self.open_picture, 30, 18))
        self.grid = action("grid", "显示或隐藏格位", self.show_grid, 30, 17)
        self.grid.setCheckable(True)
        self.grid.setChecked(True)
        heading.addWidget(self.grid)
        a.addLayout(heading)

        self.map = BattleMap(self.engine)
        self.map.picked.connect(guarded(self, self.pick_tile))
        self.map.card.connect(guarded(self, self.pick_card))
        a.addWidget(self.map, 1)
        self.readout = label(self.default_desc, 12, MUTED)
        self.readout.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        scene_bar = row(5)
        scene_bar.addWidget(self.readout, 1)
        self.use_stage = button("新建此关", self.new_from_screen, kind="accent")
        self.use_stage.hide()
        scene_bar.addWidget(self.use_stage)
        self.open_squad = button("查看编队", self.show_squad, kind="accent")
        self.open_squad.hide()
        scene_bar.addWidget(self.open_squad)
        self.try_squad = button("开局测试", self.trial, kind="accent")
        self.try_squad.hide()
        scene_bar.addWidget(self.try_squad)
        a.addLayout(scene_bar)
        a.addWidget(line())
        tools = row(6)
        tools.addWidget(button("卡片管理", self.cards, "cards"))
        tools.addWidget(button("按名绑定", self.auto_bind, "link"))
        tools.addWidget(button("再部署参照", self.cooldown, "clock"))
        tools.addStretch()
        tools.addWidget(action("book", "干员资料 · PRTS 离线库", self.reference))
        self.modes = action("more", "头像定位与画面", self.binding_menu)
        tools.addWidget(self.modes)
        self.auto_portrait = True
        a.addLayout(tools)

        right.setObjectName("sheet")
        b = column(right, 8, (12, 11, 12, 9))
        header = row(6, (5, 0, 2, 0))
        header.addWidget(label("操作序列", 15, TEXT, True))
        self.count = label("", 13, MUTED)
        header.addWidget(self.count)
        header.addStretch()
        self.undo_btn = action("undo", "撤销  Ctrl+Z", self.undo)
        self.redo_btn = action("redo", "重做  Ctrl+Y", self.redo)
        header.addWidget(self.undo_btn)
        header.addWidget(self.redo_btn)
        header.addWidget(button("添加", self.edit_new, "plus", "accent"))
        b.addLayout(header)
        b.addWidget(line())
        self.list = Timeline()
        self.list.currentRowChanged.connect(self.select)
        self.list.itemDoubleClicked.connect(lambda _: self.edit())
        self.list.customContextMenuRequested.connect(self.context_menu)
        b.addWidget(self.list, 1)
        timing = row(3, (4, 0, 0, 0))
        self.time_info = TimingLabel()
        timing.addWidget(self.time_info, 1)
        self.change_btn = button("费变 0", self.change_after, kind="feeChange")
        self.change_btn.setFixedHeight(26)
        self.change_btn.setAccessibleName("操作后费用变化")
        timing.addWidget(self.change_btn)
        self.earlier = timing_button(-1, self.shift_time)
        self.later = timing_button(1, self.shift_time)
        timing.addWidget(self.earlier)
        timing.addWidget(self.later)
        b.addLayout(timing)
        self.fee = FeeStrip(self.list, self.earlier, self.later, self.change_btn)
        self.fee.changed.connect(self.set_strip_time)
        b.addWidget(self.fee)
        self.detail = label("", 12, MUTED, wrap=True)
        self.detail.setMinimumWidth(0)
        self.detail.setMaximumHeight(46)
        self.detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.detail.setContentsMargins(4, 0, 4, 0)
        b.addWidget(self.detail)
        b.addWidget(line())
        edit = row(3)
        self.edit_btn = button("编辑", self.edit, "edit")
        self.up_btn = action("up", "上移  Alt+↑", lambda: self.move_action(-1))
        self.down_btn = action("down", "下移  Alt+↓", lambda: self.move_action(1))
        self.remove_btn = action("delete", "删除  Delete", self.remove)
        for control in (self.edit_btn, self.up_btn, self.down_btn, self.remove_btn):
            edit.addWidget(control)
        edit.addStretch()
        edit.addWidget(button("等待", lambda: self.edit_new("wait")))
        edit.addWidget(button("过 1 帧", self.pulse))
        b.addLayout(edit)
        self.splitter.setSizes([620, 385])
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        root.addWidget(line())
        bottom = row(8, (17, 12, 11, 12))
        self.status_label = label("", 12, MUTED)
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status_label.setCursor(Qt.PointingHandCursor)
        self.status_label.mousePressEvent = lambda _: notice(self, self.status_label.text(), "操作轴状态")
        bottom.addWidget(self.status_label, 1)
        self.logs_btn = action("logs", "运行记录", self.logs)
        self.sim_btn = button("步骤预览", self.preview_actions, "lab")
        self.sim_btn.setToolTip("按步骤看在场干员、技能目标与撤退，支持所有星级。也可进入外部 ArkLab。")
        self.cost_btn = button("跟轴提示", lambda: self.assist("guide"), "next")
        self.step_btn = button("逐步进行", lambda: self.assist("step"), "next", "accent")
        self.resume_btn = button("局中接管", lambda: self.execute(True), "play", "primary")
        self.run_btn = button("从头执行", lambda: self.execute(False), "play", "accent")
        self.stop_btn = button("停止执行", self.stop, kind="danger")
        self.stop_btn.hide()
        self.launch_buttons = (self.sim_btn, self.cost_btn, self.step_btn, self.resume_btn, self.run_btn)
        for button_ in (self.logs_btn, *self.launch_buttons, self.stop_btn):
            bottom.addWidget(button_)
        root.addLayout(bottom)
        self.grip = QSizeGrip(self)
        self.grip.setFixedSize(13, 13)

    def shortcuts(self):
        for key, fn in (
            ("Ctrl+N", lambda: self.settings(True)),
            ("Ctrl+O", self.open_plan),
            ("Ctrl+S", self.save_copy),
            ("Ctrl+Z", self.undo),
            ("Ctrl+Y", self.redo),
            ("Delete", self.remove),
            ("Return", self.edit),
            ("Insert", self.edit_new),
            ("Alt+Up", lambda: self.move_action(-1)),
            ("Alt+Down", lambda: self.move_action(1)),
            ("Ctrl+D", self.duplicate),
            ("Ctrl+R", self.record),
            ("Ctrl+Left", lambda: self.shift_time(-1)),
            ("Ctrl+Right", lambda: self.shift_time(1)),
            ("Escape", self.escape),
            ("F5", self.capture),
        ):
            QShortcut(QKeySequence(key), self, activated=lambda f=fn: self.hot_action(f))

    def hot_action(self, fn):
        if self.job is None:
            fn()

    def escape(self):
        if self.pending:
            self.pending = None
            self.refresh()
        else:
            self.hide()

    def maximize(self):
        self.showNormal() if self.isMaximized() else self.showMaximized()

    def resizeEvent(self, event):
        self.grip.move(self.width() - 13, self.height() - 13)
        super().resizeEvent(event)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.fillRect(self.rect(), QColor(PAPER))
            p.setPen(QColor("#3B424B"))
            p.drawRect(self.rect().adjusted(0, 0, -1, -1))

    def reveal(self, mode="edit"):
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()
        if mode == "capture":
            self.capture()
        elif mode == "open":
            self.open_plan()
        elif mode == "record":
            self.record()

    def closeEvent(self, event):
        event.ignore()
        self.hide()

    def status(self, text, color=MUTED):
        self.status_label.setText(str(text).replace("\n", "  ·  "))
        self.status_label.setStyleSheet(f"color:{color}; background:transparent;")
        self.status_label.setToolTip(str(text))

    @property
    def dirty(self):
        return self.plan != self.saved

    def discard(self):
        return not self.dirty or notice(
            self, "当前方案有未保存的修改，确定放弃吗？", "未保存的操作轴", True, "放弃修改"
        )

    def allow_quit(self):
        if self.recording:
            notice(self, "正在录制。请点击提示条的「结束」或在游戏内按 F9。")
            return False
        if self.job:
            notice(self, "操作轴仍在运行。请先按 F10 停止并核对游戏状态。")
            return False
        return self.discard()

    def shutdown(self):
        if self.job:
            self.job.stop()
            if self.recording or self.assisting:
                self.job.wait()
        for task in self.findChildren(Task):
            task.wait()

    def ensure_ready(self):
        if self.pending:
            self.status("先在地图上选取部署格，或按 Esc 取消。", WARN)
            return False
        return not self.job

    def refresh(self):
        self.steps = []
        self.index = max(0, min(self.index, len(self.plan["actions"]) - 1))
        sample = self.path == SAMPLE
        text = "示例轴" if sample else self.path.name if self.path else "未命名方案"
        if self.dirty and self.saved and self.plan.get("stage") != self.saved.get("stage"):
            text = "未命名方案"
        if self.dirty and any("_record" in row for row in self.plan["actions"] if isinstance(row, dict)):
            text = "录制草稿"
        self.top.name.setText(("* " if self.dirty else "") + text)
        self.top.name.setToolTip(str(self.path or "请保存副本"))
        self.count.setText(f"{len(self.plan['actions'])} 步")
        self.undo_btn.setEnabled(bool(self.undo_stack))
        self.redo_btn.setEnabled(bool(self.redo_stack))
        self.cost_btn.setEnabled(False)
        self.step_btn.setEnabled(False)
        self.step_btn.setToolTip("选中下一步，在战斗内逐步执行和调时。仅支持画面费用计时。")
        self.flexible = False
        self.signed = has_negative(self.plan)
        self.resume_btn.setText("选中续打")
        self.resume_btn.setToolTip("使用 ArkAxis 原版执行续打，需关内暂停。")
        self.run_btn.setToolTip("使用 ArkAxis 原版执行与 AFA 支持的计时方式")
        self.run_btn.setEnabled(False)
        self.resume_btn.setEnabled(bool(self.plan["actions"]))
        stage = self.plan["stage"]
        self.stage.setText(stage)
        m = None
        try:
            m = self.engine.plan.level(stage)
            self.map.set_level(m)
            self.stage.setText(f"{stage}   {m['name']}")
            self.stage.setToolTip(f"{m['code']}   {m['name']}  ·  {m['stageId']}")
            if self.plan["actions"]:
                self.steps = compile_editor(self.engine, self.plan)
                pending = self.engine.pending(self.plan)
                unknown = [name for name in pending if not self.engine.portraits.known(name)]
                local = next(
                    (
                        f"第 {i} 步" + local_reason(a["at"])
                        for i, raw in enumerate(self.plan["actions"], 1)
                        if "at" in (a := self.engine.studio.expand(raw)) and local_reason(a["at"])
                    ),
                    "",
                )
                self.run_btn.setEnabled(not local and not self.signed)
                from arkdot.battle.replay import compile_replay

                try:
                    targets = compile_replay(self.plan, native=True, stepwise=True)
                    self.step_btn.setEnabled(True)
                    self.step_btn.setToolTip("从选中行手动跟轴。F1 切换逐步或连续，F2 接管，F3 取时。")
                    if any(t.when is None and t.step.kind != "pulse" for t in targets):
                        raise ValueError(local or "请先补填时机，可使用「逐步进行」。")
                except (RuntimeError, TypeError, KeyError, ValueError) as exc:
                    if not self.step_btn.isEnabled():
                        self.step_btn.setToolTip(str(exc))
                    if self.signed:
                        local = local or str(exc)
                        self.run_btn.setToolTip(local)
                        self.resume_btn.setToolTip(local)
                    timed = all(
                        a["op"] in ("slow_point", "pulse") or a.get("at") is not None
                        for a in map(self.engine.studio.expand, self.plan["actions"])
                    )
                    self.cost_btn.setEnabled(timed)
                    self.cost_btn.setToolTip(
                        ("可查看原时机与动作，手动切换步骤。\n" if timed else "") + str(exc)
                    )
                else:
                    self.flexible = True
                    self.cost_btn.setEnabled(True)
                    self.run_btn.setEnabled(True)
                    self.cost_btn.setToolTip("进入后先手动操作。识别到对应动作会自动提示下一步。")
                    self.resume_btn.setText("局中接管")
                    self.resume_btn.setToolTip("从选中步骤进入，等待 F2 接管。可随时用 F1 切换逐步和连续。")
                    self.run_btn.setToolTip(
                        "默认选第 1 步，进入后等待 F2。支持战斗中或已确认的编队。"
                        + ("负费半速，回到 0 费恢复。" if self.signed else "")
                    )
                if local and not self.flexible:
                    self.status(local, WARN)
                elif unknown:
                    self.status("待绑定头像    " + "、".join(unknown), WARN)
                else:
                    mode = (
                        "再部署计时"
                        if self.engine.plan.uses_cd(self.plan)
                        else (
                            "估时"
                            if self.plan.get("clock") == "time"
                            else "外部费用尺"
                            if self.plan.get("external_ruler")
                            else f"画面计时  ·  {self.engine.ruler.plan_cycle(self.plan)} 帧/费"
                        )
                    )
                    self.status(
                        f"{mode}    /    "
                        + ("按名定位  " + "、".join(pending) if pending else "编辑中，未发送游戏输入")
                    )
            else:
                self.status("右键地图选格，或点「添加」插入第一步。")
        except Exception as exc:
            if m is None:
                self.map.set_level(None)
            self.status(str(exc), WARN)
        self.list.populate(self.engine, self.plan, self.steps, self.index)
        self.select(self.list.currentRow())
        if self.pending:
            self.status("点选目标格完成部署    /    Esc 取消", MINT)

    def select(self, index):
        present = index >= 0
        self.index = max(index, 0)
        self.edit_btn.setEnabled(present)
        self.change_btn.setVisible(present)
        self.up_btn.setEnabled(index > 0)
        self.down_btn.setEnabled(present and index < len(self.plan["actions"]) - 1)
        self.remove_btn.setEnabled(present)
        self.resume_btn.setEnabled(present and not self.job and (self.flexible or not self.signed))
        if not present:
            self.detail.clear()
            self.time_info.bind(None, "")
            self.fee.hide()
            self.earlier.setEnabled(False)
            self.later.setEnabled(False)
            self.map.select()
            return
        a = self.engine.studio.expand(self.plan["actions"][index])
        delta = fee_delta(a)
        self.change_btn.setVisible(a["op"] not in ("pulse", "slow_point"))
        self.change_btn.setText(f"费变 {delta:+d}" if delta else "费变 0")
        self.change_btn.setToolTip(f"操作后费用变化 {delta:+d} 费 · 点击编辑并平移后续时间")
        tip = describe(a["at"], self.plan) if "at" in a else "按顺序生效"
        when = a.get("at")
        self.time_info.bind(when, tip)
        record = a.get("_record") or {}
        if isinstance(record, dict) and "dp" in record:
            tip += f"\n录制时  {record.get('mode', '')}  ·  {record['dp']} 费"
            if isinstance(record.get("percent"), (int, float)):
                tip += f"  ·  条长 {record['percent']:g}%"
            if type(record.get("delta")) is int:
                tip += f"\n距上一条原始记录约 {record['delta']} 帧"
            if record.get("evidence"):
                tip += "  ·  " + str(record["evidence"])
        self.time_info.setToolTip(tip)
        self.fee.bind(self.engine, self.plan, a.get("at"), record)
        update_arrows(self.earlier, self.later, a.get("at"), shortcuts=True)
        step = self.steps[index] if self.steps else None
        binding = None
        details = []
        if step:
            try:
                binding, note = self.engine.binding(self.plan, step, self.image, self.map.matches)
            except Exception as exc:
                note = str(exc)
            if note:
                details.append(note)
            if step.kind in ("deploy", "skill", "retreat"):
                details.append(f"提前 {step.slow_lead} 帧选人")
            if self.plan.get("clock") != "time":
                details.append(("逐帧" if step.step_before else "减速") + "选点 · " + step.slow_label)
            if step.kind == "slow_point":
                binding = step.slow_point if not step.tile else None
            warning = self.list.item(index).data(Qt.UserRole)[3]
            if warning:
                details.insert(0, warning)
        self.detail.setText("    /    ".join(details))
        self.detail.setToolTip(self.detail.text())
        self.map.select(
            step.tile if step else a.get("tile", ()),
            a.get("face", "N") if a["op"] == "deploy" else "N",
            binding,
        )

    def clear_picture(self):
        self.read_id += 1
        self.recognized_stage = ""
        self.use_stage.hide()
        self.squad_names = ()
        self.open_squad.hide()
        self.try_squad.hide()
        self.image = None
        self.readout.setText(self.default_desc)
        self.readout.setToolTip("")
        self.map.set_picture(None)
        self.select(self.list.currentRow())

    def commit(self, plan, index=None):
        if self.job:
            return
        if self.plan != plan:
            self.undo_stack.append((self.plan, self.index))
            self.undo_stack = self.undo_stack[-50:]
            self.redo_stack.clear()
        self.replace(plan, self.index if index is None else index)

    def replace(self, plan, index):
        self.pending = None
        if self.plan.get("stage") != plan.get("stage"):
            self.clear_picture()
        self.plan, self.index = plan, index
        self.refresh()

    def undo(self):
        if self.pending:
            self.pending = None
            self.refresh()
        elif self.undo_stack:
            self.redo_stack.append((self.plan, self.index))
            self.replace(*self.undo_stack.pop())

    def redo(self):
        if self.redo_stack:
            self.undo_stack.append((self.plan, self.index))
            self.replace(*self.redo_stack.pop())

    def reset_plan(self, plan, path):
        self.clear_picture()
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.path = path
        self.saved = deepcopy(plan) if path else None
        self.replace(plan, last_cursor(plan))

    def remember_plan(self, path, rank=0, saving=False):
        options = {
            "last": str(path),
            "rank": rank,
            "stage": self.plan["stage"],
            "save_dir" if saving else "open_dir": str(path.parent),
        }
        self.ball.options.update(options)
        remember(**options)

    def folder(self, key):
        folder = Path(self.ball.options.get(key) or PLANS)
        return folder if folder.is_dir() else PLANS

    def settings(self, new=False):
        if not self.ensure_ready() or (new and not self.discard()):
            return
        dialog = AxisSettings(self, new)
        if dialog.exec():
            if new:
                self.reset_plan(dialog.data, None)
            else:
                self.commit(dialog.data)
                self.update_readout()

    def open_plan(self):
        if not self.ensure_ready():
            return
        file, _ = QFileDialog.getOpenFileName(
            self, "打开操作轴或 ArkLab 报告", str(self.folder("open_dir")), "方案 (*.json)"
        )
        if file:
            guarded(self, self.load_plan)(Path(file))

    def load_plan(self, path):
        data = read_json(path)
        rank = 0
        if not isinstance(data, dict):
            raise ValueError("请选择 ArkAxis 操作轴或 ArkLab 方案、报告。")
        if "rows" in data and len(data["rows"]) > 1:
            value, ok = QInputDialog.getInt(self, "导入 ArkLab 结果", "选择方案排名", 1, 1, len(data["rows"]))
            if not ok:
                return
            rank = value - 1
        plan = self.engine.load(path, rank, self.plan, data)
        if self.discard():
            self.reset_plan(plan, path)
            self.remember_plan(path, rank)

    def save_copy(self):
        if not self.ensure_ready():
            return
        name = self.path.stem if self.path and self.path != SAMPLE else self.plan["stage"]
        file, _ = QFileDialog.getSaveFileName(
            self, "保存操作轴副本", str(self.folder("save_dir") / f"{name}-副本.json"), "方案 (*.json)"
        )
        if file:
            guarded(self, self.save_to)(Path(file))

    def save_to(self, path):
        if path.resolve().is_relative_to(RUNTIME):
            raise ValueError("请选择操作轴引擎目录以外的位置，避免覆盖内置文件。")
        save_json(path, self.plan)
        self.path, self.saved = path, deepcopy(self.plan)
        self.remember_plan(path, saving=True)
        self.refresh()
        self.status(f"已保存    {path}", MINT)

    def suggest_time(self):
        if self.plan["actions"]:
            for i in range(self.index, -1, -1):
                item = self.engine.studio.expand(self.plan["actions"][i])
                if item.get("at") is not None:
                    when = item["at"]
                    if (delta := fee_delta(item)) and isinstance(when, dict) and "dp" in when:
                        try:
                            estimate = shift_rows(self.engine, dict(self.plan, actions=[item]), 0, delta)
                            when = estimate[0]["at"]
                        except ValueError:
                            # No reliable estimate when the action would hit a DP cap.
                            return ""
                    return self.engine.studio.pretty(when)
        return "16+6" if self.plan.get("clock") != "time" else "F120"

    def edit_new(self, kind="deploy", tile=None, name="", binding=None):
        self.open_edit(None, kind, tile, name, binding)

    def edit(self):
        if self.plan["actions"]:
            self.open_edit(self.plan["actions"][self.index])

    def open_edit(self, original, kind="deploy", tile=None, name="", binding=None):
        if not self.ensure_ready():
            return
        dialog = EditAction(self, original, kind, tile, name, bool(binding))
        if not dialog.exec():
            return
        item = dialog.item
        index = self.index if original else min(self.index + 1, len(self.plan["actions"]))
        if item["op"] == "deploy" and "tile" not in item:
            self.pending = item, index, bool(original), binding
            self.refresh()
            return
        guarded(self, self.apply_action)(item, index, bool(original), binding)

    def apply_action(self, item, index, replacing=False, binding=None):
        new = deepcopy(self.plan)
        if item["op"] == "deploy":
            name = item["name"]
            compile_editor(self.engine, dict(self.plan, actions=[item]))
            if replacing:
                old = self.engine.studio.expand(new["actions"][index])["name"]
                if old.startswith("@卡片") and old != name and name not in self.engine.manager.names(new):
                    self.engine.manager.rename(new, old, name)
            if binding and (
                name not in self.engine.manager.names(new)
                or notice(
                    self, f"更新「{name}」所有同名部署的头像？取消将沿用原卡片。", "更新头像", True, "更新"
                )
            ):
                new.setdefault("cards", {})[name], new.setdefault("portraits", {})[name] = binding
        diff, count = edit_rows(self.engine, new, index, item, replacing=replacing)
        self.commit(new, index)
        if diff and count:
            self.status(
                f"第 {index + 1} 步之后的 {count} 个费用时机已平移 {diff:+d} 费    ·    Ctrl+Z 撤销", MINT
            )

    def change_after(self):
        if not self.plan["actions"] or not self.ensure_ready():
            return
        dialog = ChangeAfter(self)
        if dialog.exec() and dialog.item != self.plan["actions"][self.index]:
            guarded(self, self.apply_action)(dialog.item, self.index, True)

    def pulse(self):
        if self.ensure_ready():
            self.apply_action({"op": "pulse"}, min(self.index + 1, len(self.plan["actions"])))

    def set_strip_time(self, when):
        if self.plan["actions"] and self.ensure_ready():
            new = deepcopy(self.plan)
            a = self.engine.studio.expand(new["actions"][self.index])
            new["actions"][self.index] = with_time(a, when)
            self.commit(new)

    def shift_time(self, change):
        if not self.ensure_ready() or not self.plan["actions"]:
            return
        new = deepcopy(self.plan)
        try:
            new["actions"][self.index] = adjust(self.engine, new, new["actions"][self.index], change)
            if self.steps:
                compile_editor(self.engine, new)
        except (TypeError, ValueError) as exc:
            self.status(str(exc), WARN)
            return
        self.commit(new)

    def move_action(self, delta):
        pos = self.index + delta
        if 0 <= pos < len(self.plan["actions"]) and self.ensure_ready():
            new = deepcopy(self.plan)
            try:
                move_rows(self.engine, new, self.index, pos)
            except ValueError as error:
                self.status(str(error), WARN)
                return
            self.commit(new, pos)

    def duplicate(self):
        if self.plan["actions"] and self.ensure_ready():
            new = deepcopy(self.plan)
            try:
                edit_rows(self.engine, new, self.index + 1, deepcopy(new["actions"][self.index]))
            except ValueError as error:
                self.status(str(error), WARN)
                return
            self.commit(new, self.index + 1)

    def remove(self):
        if self.plan["actions"] and self.ensure_ready():
            new = deepcopy(self.plan)
            try:
                edit_rows(self.engine, new, self.index, None, replacing=True)
            except ValueError as error:
                self.status(str(error), WARN)
                return
            self.commit(new)

    def context_menu(self, pos):
        li = self.list.itemAt(pos)
        menu = QMenu(self)
        if li:
            self.list.setCurrentItem(li)
            menu.addAction("编辑操作", self.edit)
            if not self.change_btn.isHidden():
                menu.addAction("操作后费用变化", self.change_after)
            menu.addAction("复制到下一行", self.duplicate)
            menu.addAction("删除", self.remove)
            menu.addSeparator()
        for key, value in OPS.items():
            menu.addAction("插入" + value, lambda checked=False, k=key: self.edit_new(k))
        menu.exec(self.list.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def show_grid(self):
        self.map.grid = self.grid.isChecked()
        self.map.update()

    def insert_point(self, tile=None):
        if self.ensure_ready():
            item = {"op": "slow_point"}
            if tile is not None:
                item["tile"] = list(tile)
            self.apply_action(item, min(self.index + 1, len(self.plan["actions"])))

    def pick_tile(self, tile, right):
        if self.pending:
            item, index, replacing, binding = self.pending
            self.apply_action(dict(item, tile=list(tile)), index, replacing, binding)
            return
        if right and QApplication.keyboardModifiers() & Qt.ShiftModifier:
            self.insert_point(tile)
            return
        if right or not self.plan["actions"]:
            menu = QMenu(self)
            for k in ("deploy", "skill", "retreat"):
                menu.addAction(
                    OPS[k] + f"    ({tile[0]}, {tile[1]})",
                    lambda checked=False, op=k: self.edit_new(op, tile),
                )
            menu.addSeparator()
            menu.addAction("设为子弹时间选点", lambda: self.insert_point(tile))
            menu.exec(QCursor.pos())
            menu.deleteLater()
            return
        a = self.engine.studio.expand(self.plan["actions"][self.index])
        if a["op"] in ("wait", "pulse"):
            self.status("这一步无需格位。右键格子可以插入部署、技能或撤退。")
            return
        a["tile"] = list(tile)
        a.pop("drop", None)
        if a["op"] != "deploy":
            a.pop("name", None)
            a.pop("select", None)
            a.pop("face", None)
        self.apply_action(a, self.index, True)

    def pick_card(self, point, right):
        if not self.ensure_ready():
            return
        if right and QApplication.keyboardModifiers() & Qt.ShiftModifier:
            self.insert_point()
            return
        if right:
            image = self.image

            def bind(hits):
                chosen = hits[0] if hits else None
                target = chosen.point if chosen else point
                chip = self.engine.portraits.signature(image, target)
                name = chosen.name if chosen else ""
                if chosen and not chosen.name:
                    name, ok = QInputDialog.getItem(
                        self, "核对干员", "头像相近，请选择对应干员", list(chosen.choices), 0, False
                    )
                    if not ok:
                        return
                self.edit_new(name=name, binding=(target, chip))

            hit = self.map.card_at(point)
            if hit:
                bind([hit])
            else:
                self.background(
                    "正在匹配卡片名称…", lambda: match_cards(self.engine.portraits, image, point), bind
                )
            return
        if not self.plan["actions"]:
            self.cards()
            return
        a = self.engine.studio.expand(self.plan["actions"][self.index])
        if a["op"] == "slow_point":
            self.apply_action({"op": "slow_point"}, self.index, True)
            return
        if a["op"] != "deploy":
            self.status("先选中部署步骤，或右键头像新建部署。")
            return
        new = deepcopy(self.plan)
        name = a["name"]
        for key in ("card", "slot", "count"):
            a.pop(key, None)
        if self.auto_portrait:
            self.engine.manager.collect(new, name, self.image, point, replace=True)
        else:
            new.get("portraits", {}).pop(name, None)
            a["card"] = point
        new["actions"][self.index] = a
        self.commit(new)

    def binding_menu(self):
        menu = QMenu(self)
        toggle = menu.addAction("点击头像时记住外观")
        toggle.setCheckable(True)
        toggle.setChecked(self.auto_portrait)
        toggle.toggled.connect(lambda state: setattr(self, "auto_portrait", state))
        menu.addAction("选择子弹时间目标", lambda: self.edit_new("slow_point"))
        menu.addAction("恢复底栏最右选点", lambda: self.insert_point())
        menu.addSeparator()
        menu.addAction("清除截图", self.clear_picture).setEnabled(self.image is not None)
        menu.exec(self.modes.mapToGlobal(QPoint(0, self.modes.height())))
        menu.deleteLater()

    def authorize_session(self, options=None):
        from arkdot.session import authorized, restart_editor

        if authorized() or self.reading or not self.ensure_ready():
            return
        if restart_editor(self, options):
            QApplication.exit(0)
        else:
            self.status(
                "已取消授权，未开始录制。当前草稿已保留。" if options else "已取消系统授权，仍在普通模式。",
                WARN,
            )

    def saved_copies(self, menu):
        copies = (
            ("原生键位 · 35 步", "OF-7-原生键位-35步.json"),
            ("原生键位 · 补防 39 步", "OF-7-原生键位-补防39步.json"),
            ("录制原稿 · 38 步", "OF-7-205839-38步原稿.json"),
            ("22:38 运行快照 · 38 步", "OF-7-223853-原始38步.json"),
            ("第 5 步 −1+48 · 38 步", "OF-7-223853-负费38步.json"),
            ("22:38 同格修正 · 35 步", "OF-7-223853-同格修正35步.json"),
        )
        available = [(title, PLANS / file) for title, file in copies if (PLANS / file).is_file()]
        if available:
            samples = menu.addMenu("OF-7 录制副本")
            for title, path in available:
                samples.addAction(title, lambda checked=False, p=path: guarded(self, self.load_plan)(p))

    def more_menu(self):
        from arkdot.session import authorized

        menu = QMenu(self)
        elevated = authorized()
        grant = menu.addAction(
            "本次会话已授权" if elevated else "本次会话授权 · 重新启动",
            guarded(self, lambda checked=False: self.authorize_session()),
        )
        grant.setEnabled(not elevated and not self.job and not self.reading)
        grant.setToolTip("使用 Windows 管理员权限重新打开助手，退出助手后失效。")
        automatic = menu.addAction("原版执行授权后自动开始")
        automatic.setCheckable(True)
        automatic.setChecked(self.auto_start)
        automatic.toggled.connect(self.set_auto_start)
        menu.addSeparator()
        menu.addAction("录制手动操作    Ctrl+R", self.record)
        menu.addAction("开局测试 · 采样并暂停", self.trial)
        menu.addAction("复核上次录制", self.review).setEnabled(self.last_take is not None)
        play = menu.addMenu("按费用回放 · 无需 AFA")
        play.setEnabled(bool(self.plan["actions"]) and not self.job)
        play.addAction("从头回放", lambda: self.live(cost=True))
        play.addAction("从选中步骤回放", lambda: self.live(True, cost=True))
        original = menu.addMenu("原生执行 · 负费半速" if self.signed else "ArkAxis 原版执行 · AFA")
        original.setEnabled(bool(self.plan["actions"]) and not self.job)
        original.addAction("从头执行", lambda: self.live(False))
        original.addAction("从选中步骤续打", lambda: self.live(True))
        menu.addAction("干员资料 · PRTS 离线库", self.reference)
        menu.addAction("外部 ArkLab 预演", self.simulate)
        menu.addSeparator()
        self.saved_copies(menu)
        actual = PLANS / "OF-7-实测.json"
        if actual.is_file():
            menu.addAction("打开 OF-7 实测轴", lambda: guarded(self, self.load_plan)(actual))
        menu.addAction("打开示例轴", lambda: guarded(self, self.load_plan)(SAMPLE))
        menu.addAction("使用说明", self.help)
        menu.addAction("资源与浮窗设置", self.ball.settings)
        menu.addSeparator()
        menu.addAction("方案目录", lambda: os.startfile(str(PLANS)))
        menu.addAction("运行记录", self.logs)
        menu.exec(QCursor.pos())
        menu.deleteLater()

    def help(self):
        from axis_tools import Help

        Help(self).exec()

    def reference(self):
        from arkdot.editor.reference import Reference

        name = self.steps[self.index].name if self.steps else ""
        Reference(self, name).exec()

    def logs(self):
        from axis_tools import Logs

        Logs(self).exec()

    def cards(self):
        if self.ensure_ready():
            from axis_tools import Cards

            Cards(self).exec()

    def cooldown(self):
        if self.ensure_ready():
            from axis_tools import TimerReference

            TimerReference(self).exec()

    def preview_actions(self):
        if self.ensure_ready():
            from arkdot.editor.preview import LocalPreview

            guarded(self, lambda: LocalPreview(self).exec())()

    def simulate(self):
        if self.ensure_ready():
            from axis_tools import Simulation

            guarded(self, lambda: Simulation(self).exec())()

    def auto_bind(self):
        if not self.ensure_ready():
            return
        names = self.engine.pending(self.plan)
        if not names:
            self.status("没有需要绑定的部署。要更新已有头像，请使用卡片管理。")
            return
        if self.image is None:
            self.status("先读取游戏或打开底栏可见的截图。", WARN)
            return
        picture = self.image

        def apply(hits):
            if not hits:
                self.status("未找到可靠匹配，请点底栏头像手动绑定。", WARN)
                return
            lines = [f"{n}    横坐标 {p[0]:.1%}    匹配 {score:.0%}" for n, (p, _, score) in hits.items()]
            missing = [n for n in names if n not in hits]
            if missing:
                lines.append("还需手动绑定  " + "、".join(missing))
            if notice(self, "\n".join(lines), "核对头像", True, "绑定"):
                new = deepcopy(self.plan)
                for n, (point, chip, _) in hits.items():
                    new.setdefault("cards", {})[n] = point
                    new.setdefault("portraits", {})[n] = chip
                self.commit(new)

        self.background("正在按名查找底栏头像…", lambda: self.engine.portraits.suggest(picture, names), apply)

    def background(self, message, work, success):
        if self.reading:
            self.status("正在读取上一项，请稍候。")
            return
        self.status(message, MINT)
        self.reading = True
        self.capture_btn.setEnabled(False)
        source, picture = self.plan, self.read_id

        def done():
            self.reading = False
            self.capture_btn.setEnabled(True)

        def deliver(result):
            if source is not self.plan or picture != self.read_id or self.job:
                self.status("方案或画面已改变，请重新读取。", WARN)
                return
            self.status("读取完成", MINT)
            guarded(self, success)(result)

        Task(self, work, deliver, lambda msg: self.status(msg, WARN), done)

    def capture(self):
        self.read_picture()

    def open_picture(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "打开 16∶9 战斗截图", "", "截图 (*.png *.jpg *.jpeg *.bmp)"
        )
        if path:
            self.read_picture(Path(path))

    def read_picture(self, path=None):
        if not self.ensure_ready():
            return
        plan = self.plan

        def present(result):
            image, text, page, matches = result
            if page:
                previous = self.recognized_stage
                self.clear_picture()
                self.set_readout(text)
                self.recognized_stage = page.code
                if "编队" in page.kind:
                    if not path:
                        self.recognized_stage = previous
                    self.squad_names = page.members
                    if page.members:
                        self.open_squad.setText(f"查看编队 · {len(page.members)}")
                        self.open_squad.setToolTip("、".join(page.members))
                        self.open_squad.show()
                        self.try_squad.setVisible(not path)
                        self.status("、".join(page.members), MINT)
                    else:
                        self.status("已识别编队页，姓名不够清晰，请等待画面稳定后再读。", WARN)
                    return
                if (
                    page.code
                    and self.engine.plan.level(plan["stage"])["stageId"]
                    != self.engine.plan.level(page.code)["stageId"]
                ):
                    self.use_stage.setText(f"新建 {page.code}")
                    self.use_stage.show()
                self.status(
                    "录制时将预填此关卡。当前操作轴未更改。"
                    if page.code
                    else "编队或选关界面，请在录制前核对关卡。",
                    MINT,
                )
                return
            self.image = image
            self.use_stage.hide()
            self.open_squad.hide()
            self.try_squad.hide()
            self.map.set_picture(self.image, matches)
            self.read_id += 1
            self.set_readout(text)
            self.select(self.list.currentRow())
            total = sum(bool(m.name) for m in matches)
            note = f"识别 {total} 张底栏卡" if matches else "已载入 " + (path.name if path else "游戏画面")
            if total < len(matches):
                note += f"，另有 {len(matches) - total} 张待确认"
            self.status(note + "    ·    左键绑定头像，右键新增部署", MINT)

        self.background("正在读取画面…", lambda: self.engine.read_picture(plan, path, details=True), present)

    def show_squad(self):
        from arkdot.editor.reference import Reference

        if self.squad_names:
            Reference(self, squad=self.squad_names).exec()

    def trial(self):
        if not self.ensure_ready() or self.reading:
            return
        from axis_trial import TrialDialog
        from arkdot.battle.trial import current_ticket

        def present(request):
            dialog = TrialDialog(self, self.engine, request)
            dialog.exec()
            if dialog.result:
                QTimer.singleShot(0, self.capture)

        self.background("核对当前编队…", lambda: current_ticket(self.engine), present)

    def new_from_screen(self):
        if not self.recognized_stage or not self.ensure_ready() or self.reading:
            return
        stage = self.recognized_stage
        self.commit({"stage": stage, "clock": "bar", "sync": "opening", "pause_end": True, "actions": []}, 0)
        self.status(f"已新建 {stage} 空白轴    ·    Ctrl+Z 恢复原方案", MINT)

    def set_readout(self, text):
        self.readout.setText(text)
        self.readout.setToolTip(text)

    def update_readout(self):
        if self.image is not None:
            try:
                self.set_readout(self.engine.describe(self.plan, self.image))
            except Exception as error:
                self.set_readout(str(error))

    def record(self):
        if not self.ensure_ready() or self.reading:
            if self.reading:
                self.status("请等待画面读取完成。", WARN)
            return
        from arkdot.recording.panel import Setup

        dialog = Setup(self)
        if not self.recognized_stage:
            dialog.read_stage(auto=True)
        if dialog.exec():
            guarded(self, self.begin_record)(dialog.options)

    def begin_record(self, options, game=None):
        from arkdot.recording.panel import RecordStrip
        from arkdot.recording.session import Game, RecordJob

        if not self.ensure_ready() or self.reading:
            return
        if game is None:
            from arkdot.session import recording_permission

            game = Game(self.engine, options)
            if recording_permission(game.h):
                self.authorize_session(options)
                return
        job = RecordJob(self, options, game)
        self.ball.close_panel()
        self.ball.show()
        self.strip = RecordStrip(self)
        self.job = job
        self.recording = True
        job.update_status.connect(self.record_status)
        job.finished.connect(self.end_record)
        self.showMinimized()
        self.top.setDisabled(True)
        self.splitter.setDisabled(True)
        for b in (self.logs_btn, *self.launch_buttons):
            b.hide()
        self.stop_btn.setText("结束录制")
        self.stop_btn.show()
        self.strip.show()
        job.start()

    def record_status(self, text, count):
        if self.recording:
            inputs = self.job.sampler.inputs
            self.strip.set_status(text, count, inputs)
            self.status(f"{text}   ·   输入 {inputs}   ·   {count} 步    /    F7 打点    F9 结束")

    def end_record(self):
        job, self.job = self.job, None
        self.recording = False
        self.strip.close()
        self.strip.deleteLater()
        self.ball.show()
        self.top.setEnabled(True)
        self.splitter.setEnabled(True)
        for b in (self.logs_btn, *self.launch_buttons):
            b.show()
        self.stop_btn.hide()
        self.stop_btn.setText("停止执行")
        self.reveal()
        job.deleteLater()
        take = job.result
        if take and take.rows:
            self.last_take = take
            self.review()
        elif job.error:
            self.status("录制已停止    " + job.error, WARN)
            notice(self, job.error, "录制已停止")
        else:
            self.status(job.sampler.empty_reason(job.take) + " 当前草稿已保留。", WARN)

    def review(self):
        if not self.last_take or not self.ensure_ready():
            return
        from arkdot.recording.panel import Review

        dialogue = Review(self, self.last_take)
        if dialogue.exec():
            self.commit(dialogue.imported, dialogue.offset)
            size = len(dialogue.imported["actions"]) - dialogue.offset
            if self.run_btn.isEnabled():
                self.status(f"已导入 {size} 步    ·    左右键调费用，拖动调刻度，Ctrl+Z 撤销导入", MINT)
        else:
            self.status("当前草稿未改。可在更多菜单中复核上次录制，退出或下次成功录制后清除。")

    def set_auto_start(self, state):
        self.auto_start = bool(state)
        self.ball.options["auto_start"] = self.auto_start
        remember(auto_start=self.auto_start)
        self.status(
            "仅原版执行自动开始，局中跟轴始终等待 F2。"
            if self.auto_start
            else "原版执行按 F8 开始，局中跟轴按 F2 接管。"
        )

    def execute(self, selected):
        if self.flexible:
            self.assist("take" if selected else "start")
        elif has_negative(self.plan) or any(
            isinstance(a, dict) and a.get("_record") for a in self.plan["actions"]
        ):
            from arkdot.battle.replay import compile_replay

            try:
                compile_replay(self.plan, native=True)
            except (ValueError, TypeError, RuntimeError, KeyError) as exc:
                notice(self, str(exc) + "\n请先校正这一步，再使用原生接管。", "原生接管检查")
                return
            self.flexible = True
            self.assist("take" if selected else "start")
        else:
            self.live(selected)

    def assist(self, mode, previous=None):
        if not self.ensure_ready() or self.reading:
            return
        from arkdot.session import authorized, restart_editor
        from arkdot.assist.panel import AssistDialog, inspect_entry

        def present(entry):
            if mode != "step" and not self.flexible:
                if mode == "guide" and notice(
                    self,
                    "当前轴只能显示原时机和操作。按 F7 完成，F6 返回，F10 结束。不会自动执行游戏操作。",
                    "手动跟轴",
                    True,
                    "打开提示",
                ):
                    self.begin_assist(
                        dict(
                            window=entry["window"],
                            pid=entry["pid"],
                            index=self.index,
                            policy="exact",
                            automatic=False,
                            writable=False,
                            prompts_only=True,
                        )
                    )
                return
            dialog = AssistDialog(self, entry, mode)
            if previous:
                dialog.start.setCurrentIndex(dialog.start.findData(self.index))
            if not dialog.exec():
                return
            options = dialog.options
            if options["writable"] and not authorized():
                self.list.setCurrentRow(options["index"])
                again = dict(mode=mode)
                # Restore the editor and re-check the live window after Windows
                # switches desktops. Handoff data alone cannot authorize input.
                if restart_editor(self, assist=again):
                    QApplication.exit(0)
                else:
                    self.status("已取消授权，未开始跟轴。", WARN)
                return
            self.begin_assist(options)

        self.background("正在核对当前战斗…", lambda: inspect_entry(self.engine, mode == "start"), present)

    def begin_assist(self, options):
        from arkdot.assist.panel import AssistStrip

        if not self.ensure_ready() or self.reading:
            return
        job = AssistJob(self, options)
        self.ball.close_panel()
        self.ball.show()
        self.strip = AssistStrip(self, job)
        self.job, self.assisting = job, True
        job.changed.connect(self.assist_status)
        job.finished.connect(self.end_assist)
        self.top.setEnabled(False)
        self.splitter.setEnabled(False)
        for b in (self.logs_btn, *self.launch_buttons):
            b.hide()
        self.stop_btn.setText("结束跟轴")
        self.stop_btn.show()
        self.showMinimized()
        self.strip.show()
        self.status("等待切回游戏…")
        try:
            gui = self.engine.pc.gui
            hwnd = options["window"]
            if gui.IsWindow(hwnd) and gui.GetWindowText(hwnd) == "明日方舟":
                gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        job.start()

    def assist_status(self, info):
        if self.assisting and self.sender() is self.job:
            self.strip.display(info)
            self.status(
                "    ·    ".join(filter(None, [info.timing, info.title, info.warning or info.status]))
            )

    def end_assist(self):
        job, self.job = self.job, None
        self.assisting = False
        self.strip.close()
        self.strip.deleteLater()
        self.ball.show()
        self.top.setEnabled(True)
        self.splitter.setEnabled(True)
        for b in (self.logs_btn, *self.launch_buttons):
            b.show()
        self.stop_btn.hide()
        self.stop_btn.setText("停止执行")
        selected = min(job.index, len(self.plan["actions"]) - 1)
        changed = job.options.get("stepwise") and job.payload != self.plan
        if changed:
            self.commit(job.payload, selected)
        else:
            self.list.setCurrentRow(selected)
        if job.error:
            result = "跟轴停止    ·    " + job.error
        elif job.completed or job.index >= len(self.plan["actions"]):
            result = "跟轴完成，详细记录可在运行记录中查看。"
        else:
            n = self.engine.plan.first_step(self.plan) + job.index
            result = f"已结束跟轴    ·    下次从第 {n} 步继续，请核对现场"
        if changed:
            result = f"已更新草稿 · Ctrl+S 保存副本 · Ctrl+Z 撤销  /  {result}"
        self.status(result, WARN if job.error else MINT)
        job.deleteLater()
        if job.controls.quit_requested:
            self.quit_after_assist(job.path)
        else:
            self.reveal()

    def quit_after_assist(self, folder):
        """F4 exits this assistant only. Never discard an unsaved or retimed plan."""
        if self.dirty or not self.path or not self.path.is_file():
            try:
                path = PLANS / f"跟轴草稿-{folder.name}.json"
                if path.exists():
                    raise FileExistsError("已有同名草稿，请另存副本。")
                self.save_to(path)
            except (OSError, TypeError, ValueError) as exc:
                self.status(f"草稿未保存，已取消退出 · {exc}", WARN)
                self.reveal()
                return
        self.ball.quit_tool()

    def live(self, resume=False, *, cost=False):
        if not cost and has_negative(self.plan):
            self.execute(resume)
            return
        if not self.ensure_ready() or self.reading:
            return
        try:
            if cost:
                from arkdot.battle.replay import preflight

                plan = self.engine.plan.resume_plan(self.plan, self.index) if resume else deepcopy(self.plan)
                details = preflight(plan)
            else:
                plan, details = self.engine.preflight(self.plan, self.index if resume else None)
            hwnd = self.engine.pc.game()
        except Exception as exc:
            notice(self, str(exc), "执行前检查")
            return
        from arkdot.session import authorized

        text = details
        if not cost:
            text += (
                "\n\n请先核对关卡和编队，停止其他自动操作。请使用 16∶9 窗口、1 倍速，保持底栏和暂停键无遮挡。建议先在演习中测试。\n\n"
                "保持 AFA 开启。W 绑定暂停选中，T / R 绑定 165 / 30 毫秒过帧，空格暂停。从编队页开始时还需启用开局暂停。"
            )
        text += "\n\n" + ("已获本次会话权限。" if authorized() else "本次操作将申请 Windows 管理员权限。")
        text += "切回游戏前台后自动开始。" if self.auto_start else "切回游戏后按 F8 启动。"
        text += "F10 急停，停止后请检查游戏是否暂停。"
        if not notice(
            self,
            text,
            "核对按费用回放" if cost else "核对执行计划",
            True,
            ("开始执行" if authorized() else "授权并自动执行") if self.auto_start else "准备执行",
        ):
            return
        try:
            request = None
            if self.auto_start or cost:
                import win32process

                request = {"window": hwnd, "mode": "afa"}
                if cost:
                    request.update(mode="cost", manual=not self.auto_start)
                if self.engine.pc.gui.IsWindow(hwnd):
                    request["pid"] = win32process.GetWindowThreadProcessId(hwnd)[1]
            job = LiveJob(plan, self.ball.maa_dir, self.ball.options, automatic=request)
            job.launch(self.winId())
        except Exception as exc:
            notice(self, str(exc), "无法启动执行")
            return
        self.job = job
        self.running = False
        start = self.engine.plan.first_step(plan)
        self.live_steps = {}
        for i, raw in enumerate(plan["actions"], start):
            a = self.engine.studio.expand(raw)
            self.live_steps[i] = (
                f"{i}/{start + len(plan['actions']) - 1}  {OPS[a['op']]} {a['name']}".rstrip()
            )
        self.strip = LiveStrip(self.ball)
        self.strip.show()
        self.ball.close_panel()
        self.ball.hide()
        self.showMinimized()
        if self.auto_start:
            try:
                gui = self.engine.pc.gui
                if gui.IsWindow(hwnd) and gui.GetWindowText(hwnd) == "明日方舟":
                    gui.SetForegroundWindow(hwnd)
            except Exception:
                pass
        self.top.setEnabled(False)
        self.splitter.setEnabled(False)
        for b in self.launch_buttons:
            b.hide()
        self.stop_btn.show()
        self.status("等待执行器就绪…")
        self.monitor.start()

    def stop(self):
        if self.job:
            self.job.stop()
            if self.assisting:
                self.strip.setEnabled(False)
                self.status("正在结束跟轴…")
                return
            if self.recording:
                self.record_status("正在整理操作", len(self.job.take.events))
                self.strip.finish.setDisabled(True)
                return
            self.strip.message = "正在停止"
            self.strip.update()

    def poll_job(self):
        code = self.job.poll()
        logs = self.job.status().strip().splitlines()
        last = logs[-1] if logs else "等待执行器就绪…"
        if code is None:
            if any("输入 " in text and "客户区" in text for text in logs):
                self.running = True
            if not (self.job.path / "stop").exists():
                if self.running:
                    current = next(
                        (int(m[1]) for s in reversed(logs) if (m := re.search(r" s\s+#(\d+)\s", s))), None
                    )
                    self.strip.message = self.live_steps.get(current, "正在确认开局")
                elif any("F8" in text for text in logs):
                    self.strip.message = "切回游戏 · F8 开始"
                elif "等待游戏前台" in last:
                    self.strip.message = "等待切回游戏"
                self.strip.update()
            self.status(last)
            return
        self.monitor.stop()
        self.job = None
        self.strip.close()
        self.strip.deleteLater()
        self.ball.show()
        self.top.setEnabled(True)
        self.splitter.setEnabled(True)
        for b in self.launch_buttons:
            b.show()
        self.stop_btn.hide()
        if code:
            self.status((last if logs else "执行器意外退出") + "    ·    请核对暂停状态", WARN)
        else:
            self.status("执行完成，详细记录可在运行记录中查看。", MINT)
        self.reveal()
