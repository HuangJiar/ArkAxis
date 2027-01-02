"""Native, non-activating battle hints and explicit takeover choices."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import QSizePolicy

from arkdot.session import authorized
from arkdot.assist.cursor import describe_action, time_label
from arkdot.editor.forms import field_row, form
from axis_record import DockStrip
from arkdot.battle.trial import current_ticket
from arkdot.battle.replay import compile_replay
from arkdot.assist.timing import parse_time
from arkdot.desktop.theme import (
    MINT,
    MUTED,
    TEXT,
    WARN,
    Dialog,
    button,
    column,
    combo,
    entry,
    font,
    label,
    row,
)


def inspect_entry(engine, allow_formation):
    import time

    import win32process

    from arkdot.battle.clock import read_hud
    from arkdot.battle.screen import squad_layout

    hwnd = engine.pc.game()
    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    info = dict(window=hwnd, pid=pid)
    # Only "from the beginning" may offer a single start click. If the page
    # changes between this read and confirmation, the trial code rejects it.
    client = engine.pc.Client("FramePool", write=False)
    try:
        if (client.h, client.pid) != (hwnd, pid):
            raise RuntimeError("游戏窗口已改变，请重新读取。")
        # The first capture can still be black after focus changes. Never infer a
        # formation just from a loading screen or assume an unknown HUD is paused.
        formation = False
        until = time.monotonic() + 2.5
        for _ in range(24):
            im = client.grab(False)
            reading = read_hud(im)
            if reading or not allow_formation:
                break
            formation = squad_layout(engine.paths.RESOURCE, im)
            if formation or time.monotonic() >= until:
                break
            time.sleep(0.09)
        if reading:
            info["status"] = f"{reading.mode.text}  ·  {reading.dp} 费"
            if reading.capped:
                info["status"] += "  ·  已满"
            elif reading.percent is not None:
                info["status"] += f"  ·  条长 {reading.percent:g}%"
        elif formation:
            ticket = current_ticket(engine, client)
            if (ticket["window"], ticket["pid"]) != (hwnd, pid):
                raise RuntimeError("游戏窗口已改变。")
            info["formation"] = ticket
            info["status"] = f"{ticket['kind']}  ·  {len(ticket['members'])} 名干员"
        else:
            info["status"] = "等待战斗画面，请在关内启动"
        return info
    finally:
        client.release()


class AssistDialog(Dialog):
    """Choose a row only. Entering the overlay never authorizes a game gesture."""

    def __init__(self, window, entry, mode):
        super().__init__(window, "跟轴", 420)
        self.entry = entry
        self.formation = entry.get("formation") if mode == "start" else None
        self.options = None
        self.targets = compile_replay(window.plan, native=True, stepwise=True)
        first = window.engine.plan.first_step(window.plan)
        self.header = label(f"{window.plan['stage']}    ·    {entry['status']}", 15, TEXT, True)
        self.content.addWidget(self.header)
        f = form()
        choices = {i: f"{i + first:02}   {describe_action(t)}" for i, t in enumerate(self.targets)}
        self.start = field_row(f, "下一步", combo(choices, 0 if mode == "start" else window.index))
        self.timing = field_row(f, "时机", label("", 13, MINT, True))
        self.content.addLayout(f)
        self.finish(self.apply, "进入" if authorized() else "授权并进入")
        self.start.currentIndexChanged.connect(self.preview)
        self.preview()

    def preview(self):
        index = self.start.currentData()
        self.timing.setText(time_label(self.targets[index]))
        if self.formation:
            self.submit.setToolTip("进入后等待 F2 开始行动" if index == 0 else "请自行进入战斗，再按 F2 接管")

    def apply(self):
        index = self.start.currentData()
        self.options = dict(
            window=self.entry["window"],
            pid=self.entry["pid"],
            index=index,
            policy="exact",
            automatic=False,
            writable=True,
            follow=True,
            native=True,
            stepwise=True,
        )
        if self.formation and index == 0:
            self.options["formation"] = self.formation
        self.accept()


def control(title, callback, tip, width, color="#F2F5FA"):
    item = button(title, callback, kind="flat")
    item.setFocusPolicy(Qt.NoFocus)
    item.setFixedSize(width, 22)
    item.setFont(font(11, True))
    item.setToolTip(tip)
    item.setStyleSheet(
        "QPushButton#flat { background: rgba(255,255,255,22); color: " + color + "; "
        "border: none; border-radius: 6px; padding: 0; min-height: 22px; }"
        "QPushButton#flat:hover { background: rgba(255,255,255,54); }"
        "QPushButton#flat:pressed { background: rgba(0,0,0,60); }"
        "QPushButton#flat:disabled { color: rgba(225,230,234,105); background: rgba(255,255,255,8); }"
    )
    return item


class StepEdit(Dialog):
    """The strip never takes focus. Only this explicitly opened input can receive keys."""

    def __init__(self, strip):
        super().__init__(strip, "修改下一步时机", 330)
        self.setWindowFlags(Qt.Tool | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName("stepEdit")
        self.setStyleSheet("QDialog#stepEdit { background: transparent; }")
        self.index = strip.index
        self.from_game = strip.job.engine.pc.gui.GetForegroundWindow() == strip.job.options["window"]
        self.base = strip.job.engine.ruler.plan_cycle(strip.job.payload)
        self.content.setContentsMargins(15, 12, 15, 12)
        self.content.setSpacing(7)
        self.content.addWidget(
            label(f"第 {strip.first + self.index} 步    {strip.title.text()}", 13, TEXT, True)
        )
        self.field = entry(strip.time_input, "费用+刻度 或 费用+条长%")
        self.field.setAccessibleName("下一步时机")
        self.field.setFont(font(17, True))
        self.field.setMaxLength(24)
        self.content.addWidget(self.field)
        self.example = "例如 18+17、-1+48 或 16+25%  ·  只改本步"
        self.hint = label(self.example, 12, MUTED, wrap=True)
        self.content.addWidget(self.hint)
        self.finish(self.accept, "应用时机")
        self.field.textChanged.connect(self.validate)
        self.validate()
        QShortcut(QKeySequence("F10"), self, activated=strip.job.stop)
        QShortcut(QKeySequence("F4"), self, activated=lambda: strip.send("quit"))

    def validate(self):
        try:
            parse_time(self.field.text(), self.base)
        except ValueError as exc:
            self.hint.setText(str(exc))
            self.hint.setStyleSheet(f"color:{WARN}")
            self.submit.setEnabled(False)
        else:
            self.hint.setText(self.example)
            self.hint.setStyleSheet(f"color:{MUTED}")
            self.submit.setEnabled(True)

    def present(self, strip):
        self.adjustSize()
        area = strip.screen().availableGeometry()
        x = max(area.left(), min(strip.geometry().right() - self.width(), area.right() + 1 - self.width()))
        y = strip.geometry().bottom() + 6
        if y + self.height() > area.bottom() + 1:
            y = max(area.top(), strip.y() - self.height() - 6)
        self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()
        self.field.setFocus()
        self.field.selectAll()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setBrush(QColor(18, 24, 31, 247))
            p.setPen(QPen(QColor(112, 151, 149, 180), 1))
            p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 12, 12)


class AssistStrip(DockStrip):
    HEIGHT, COMPACT = 56, 104

    def __init__(self, owner, job):
        self.stepwise = bool(job.options.get("stepwise"))
        super().__init__(owner, "局中跟轴" if self.stepwise else "跟轴提示")
        self.job = job
        self.index = self.editor = self.time_input = None
        self.first = owner.engine.plan.first_step(job.payload)
        self.end = self.first + len(job.payload["actions"]) - 1
        self._width = 508 if self.stepwise else 447
        self.auto = False
        self.bar = row(8, (14, 4, 6, 4))
        body = column(spacing=1)
        head = row(7)
        self.count = label("手动", 12, MINT, True)
        self.title = label("正在读取战斗", 13, "#FFFFFF", True)
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        head.addWidget(self.count)
        head.addWidget(self.title, 1)
        body.addLayout(head)
        detail = row(9)
        self.timing = label("", 12, WARN, True)
        self.status = label("", 12, "#F4F6F8")
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        detail.addWidget(self.timing)
        detail.addWidget(self.status, 1)
        body.addLayout(detail)
        self.warning = label("", 12, WARN)
        self.warning.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.warning.hide()
        body.addWidget(self.warning)
        self.bar.addLayout(body, 1)

        panel = column(spacing=3)
        first, second = row(4), row(4)
        send = self.send
        self.toggle = control("准备中", lambda: send("toggle"), "切换接管与手动跟随", 56, MINT)
        self.finish = control(
            "返回" if self.stepwise else "F10 ×",
            owner.stop,
            "F10 结束跟轴，返回编辑器",
            35 if self.stepwise else 49,
        )
        self.back = control("F6 上步", lambda: send("back"), "回到上一步", 49 if self.stepwise else 54)
        self.advance = control(
            "F7 完成", lambda: send("next"), "确认已手动完成，提示下一步", 50 if self.stepwise else 57
        )
        if self.stepwise:
            self.mode = control(
                "F1 逐步", lambda: send("mode"), "当前逐步。点击切换为连续，接管状态不变。", 56, MINT
            )
            self.capture = control(
                "F3 取时", lambda: send("sample"), "把游戏当前时机写入下一步，其他行不变", 56
            )
            self.quit = control("F4 退出", lambda: send("quit"), "退出方舟助手并保留草稿，不关闭游戏", 56)
            self.nudge = control("F5 过帧", lambda: send("nudge"), "常速暂停下尝试一次过帧，不写入时机", 48)
            self.edit = control("改时机", self.edit_time, "输入费用与刻度或条长，回车应用", 38, MINT)
            for item in (self.mode, self.capture, self.nudge, self.edit):
                item.setEnabled(False)
            for item in (self.mode, self.toggle, self.capture, self.quit):
                first.addWidget(item)
            for item in (self.edit, self.nudge, self.back, self.advance, self.finish):
                second.addWidget(item)
        else:
            first.addWidget(self.toggle)
            first.addWidget(self.finish)
            second.addWidget(self.back)
            second.addWidget(self.advance)
        panel.addLayout(first)
        panel.addLayout(second)
        self.bar.addLayout(panel)
        self.setLayout(self.bar)
        for item in (self.toggle, self.advance, self.back):
            item.setEnabled(False)
        self.ball.setToolTip(
            "F1 逐步 / 连续 · F2 接管 / 交还 · F3 取时 · F4 退出助手 · F10 返回"
            if self.stepwise
            else "拖动移位  ·  F7 完成  ·  F10 返回"
        )
        self.attach(self.count, self.title, self.timing, self.status, self.warning)

    def send(self, action):
        if self.stepwise:
            self.job.controls.send(action, self.index)
        else:
            self.job.controls.send(action)

    def edit_time(self):
        if self.editor:
            self.editor.raise_()
            self.editor.activateWindow()
            return
        if self.time_input is None or not self.job.controls.send("edit", self.index):
            return
        self.editor = StepEdit(self)
        self.display(self.info)
        self.editor.finished.connect(self.finish_edit)
        self.editor.present(self)

    def finish_edit(self, result):
        editor, self.editor = self.editor, None
        self.display(self.info)
        text = editor.field.text() if result == Dialog.DialogCode.Accepted else None
        editor.deleteLater()
        if not self.job.controls.finish_edit(editor.index, text) or not editor.from_game:
            return
        # Return focus only to the same game, never take it from a different application.
        try:
            import pywintypes
            import win32con
            import win32process

            gui = self.job.engine.pc.gui
            hwnd = self.job.options["window"]
            if (
                gui.GetForegroundWindow()
                in (0, int(editor.winId()), int(self.winId()), int(self.ball.winId()))
                and gui.IsWindow(hwnd)
                and gui.GetWindowText(hwnd) == "明日方舟"
                and win32process.GetWindowThreadProcessId(hwnd)[1] == self.job.options["pid"]
            ):
                if gui.IsIconic(hwnd):
                    gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                gui.SetForegroundWindow(hwnd)
        except (pywintypes.error, OSError, RuntimeError):
            pass

    def closeEvent(self, event):
        if self.editor:
            self.editor.reject()
        super().closeEvent(event)

    def display(self, info):
        self.info = info
        self.index, self.time_input, self.auto = info.index, info.time_input, info.auto
        finished = info.index + self.first > self.end
        number = min(self.end, info.index + self.first)
        state = "接管" if info.auto else "手动"
        self.count.setText(f"{state}  {number:02}/{self.end:02}")
        self.title.setText(info.title)
        self.title.setToolTip(info.title)
        timing = info.timing
        if self.stepwise and self.time_input:
            prefix = (
                "已取 "
                if timing.startswith("已取时")
                else "已改 "
                if timing.startswith("已改为")
                else "目标 "
            )
            timing = prefix + self.time_input
        self.timing.setText(("对齐 " if info.adjusted else "") + timing)
        self.timing.setToolTip(info.timing)
        self.status.setText(info.status)
        self.status.setToolTip(info.status)
        self.warning.setText(self.warning.fontMetrics().elidedText(info.warning, Qt.ElideRight, 360))
        self.warning.setToolTip(info.warning)
        self.warning.setVisible(bool(info.warning))
        self.HEIGHT, self.COMPACT = (75, 123) if info.warning else (56, 104)
        manual = not info.auto and not self.editor and not info.formation
        self.back.setEnabled(manual and info.index > 0)
        self.advance.setEnabled(manual and not finished)
        review = info.warning.startswith(("F2 确认执行", "F8 确认执行"))
        self.advance.setText("F7 跳过" if review else "F7 完成")
        if self.stepwise:
            self.mode.setText("F1 连续" if info.continuous else "F1 逐步")
            self.mode.setToolTip(
                "当前连续，点击切换到逐步" if info.continuous else "当前逐步，点击切换到连续"
            )
            self.mode.setEnabled(not self.editor and not finished)
            can_pick = (manual or info.capture_ready) and not finished and self.time_input is not None
            self.capture.setEnabled(can_pick)
            self.edit.setEnabled(manual and not finished and self.time_input is not None)
            self.nudge.setEnabled(manual and not finished)
            self.toggle.setText(
                "F2 停止"
                if info.auto
                else "F2 开始"
                if info.formation
                else "F2 确认"
                if review
                else "F2 接管"
            )
            self.toggle.setEnabled(not self.editor and not finished and (info.auto or self.time_input != ""))
            self.toggle.setToolTip(
                "停止接管，继续识别手动操作"
                if info.auto
                else "点击开始行动，可能消耗理智"
                if info.formation
                else "连续执行后续步骤"
                if info.continuous
                else "只执行当前一步，完成后暂停"
            )
        else:
            writable = self.job.options["writable"]
            self.toggle.setEnabled(writable and not finished)
            self.toggle.setText(("F8 交还" if info.auto else "F8 接管") if writable else "仅提示")
        sizes = [
            sum(w.fontMetrics().horizontalAdvance(w.text()) for w in pair)
            for pair in ((self.count, self.title), (self.timing, self.status), (self.warning,))
        ]
        extra = 121 if self.stepwise else 0
        self._width = max(self._width, min(616, max(sizes) + 158 + extra))
        self.dock()
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setBrush(QColor(13, 18, 24, self.ALPHA))
            p.setPen(QPen(QColor(255, 255, 255, 46), 1))
            p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 13, 13)
            p.setPen(QPen(QColor(MINT if self.auto else "#CDDAE8"), 2))
            p.drawLine(7, 17, 7, self.height() - 17)
