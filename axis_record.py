"""Recording setup, status and an editable review before any plan changes."""

from copy import deepcopy

from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QListWidget,
    QListWidgetItem,
    QSizePolicy,
    QWidget,
)
from shiboken6 import isValid

from arkdot.appdata import remember
from arkdot.engine.adapter import FACES, OPS
from arkdot.editor.forms import EditAction, checked, complete, field_row, form, number
from arkdot.plan.timing import adjust, compile_editor, describe, pretty
from arkdot.plan.fees import fee_delta, shift_rows, with_time
from arkdot.editor.fee_strip import FeeStrip, timing_button, update_arrows
from arkdot.desktop.overlay import OVERLAY
from arkdot.recording.gestures import Options
from arkdot.desktop.theme import (
    DANGER,
    MINT,
    MUTED,
    TEXT,
    WARN,
    Dialog,
    Task,
    button,
    column,
    combo,
    entry,
    font,
    guarded,
    label,
    line,
    notice,
    row,
)


class Setup(Dialog):
    def __init__(self, window):
        super().__init__(window, "录制手动操作", 484)
        self.win = window
        self.options = None
        self.content.addWidget(label("选择游戏中的关卡", 16, TEXT, True))
        top = row()
        self.stage = entry(window.recognized_stage or window.plan["stage"], "编号或 stageId")
        complete(self.stage, window.engine.plan.codes())
        self.name = label("", 13, MINT)
        self.name.setMaximumWidth(192)
        top.addWidget(self.stage, 1)
        top.addWidget(self.name)
        self.detect = button("识别关卡", self.read_stage, "game")
        self.detect.setToolTip("从游戏的关卡选择页读取编号和名称，不点击开始行动")
        top.addWidget(self.detect)
        self.content.addLayout(top)
        f = self.fields = form()
        self.content.addLayout(f)
        self.rate = field_row(
            f, "基础回费", combo({"auto": "自动判断", "custom": "指定基础周期", "none": "无自然回费"})
        )
        self.auto_none = False
        self.rate.activated.connect(self.rate_selected)
        values = row()
        self.base = entry("", "如 30、37.5、60")
        values.addWidget(self.base)
        values.addWidget(label("逻辑帧 / 费", 12, MUTED))
        self.base_row = f.rowCount()
        field_row(f, "关卡周期", values)
        self.cap = field_row(f, "费用上限", entry(99))
        self.variable = checked("局中变速，按条长百分比记录", False)
        f.addRow("", self.variable)
        self.capture = field_row(
            f, "窗口采集", combo({"local": "局部采集 · 低延迟", "FramePool": "兼容模式 · FramePool"})
        )
        self.desc = label("", 12, MUTED, wrap=True)
        self.content.addWidget(self.desc)
        self.content.addWidget(line())
        from arkdot.session import recording_permission

        try:
            permission = recording_permission(window.engine.pc.game())
        except (RuntimeError, OSError):
            # The game may not have been launched yet. Check again at start.
            permission = ""
        self.content.addWidget(
            label(
                "切回游戏，等悬浮标左侧出现费用。拖动悬浮标或状态条可移位。F7 打点，F9 结束。支持拖动部署、选方向、技能和撤退，选中后也支持 E / Q。",
                13,
                TEXT,
                wrap=True,
            )
        )
        self.content.addWidget(
            label(
                permission + "授权一次后将重开助手，恢复草稿并自动录制。仅在游戏前台读取输入。"
                if permission
                else "只在游戏前台读取画面、鼠标和上述按键。录完先复核，可撤销导入。",
                12,
                WARN if permission else MUTED,
                wrap=True,
            )
        )
        self.finish(self.apply, "授权并开始录制" if permission else "开始录制")
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.update_stage)
        self.stage.textChanged.connect(lambda: self.timer.start(140))
        self.rate.currentIndexChanged.connect(self.update_options)
        self.update_stage()

    def read_stage(self, auto=False):
        if not self.detect.isEnabled():
            return
        self.detect.setText("读取中")
        self.detect.setEnabled(False)
        self.submit.setEnabled(False)
        initial = self.stage.text()

        def finish():
            if isValid(self):
                self.detect.setEnabled(True)
                self.detect.setText("识别关卡")
                self.submit.setEnabled(True)

        def error(text):
            if isValid(self) and not auto:
                self.desc.setText(text)

        def deliver(page):
            if (
                not isValid(self)
                or not self.isVisible()
                or self.stage.text() != initial
                or (auto and self.stage.isModified())
            ):
                return
            if page and page.code:
                self.stage.setText(page.code)
                self.update_stage()
                self.desc.setText("已从游戏识别 " + page.code + "。" + self.desc.text())
            else:
                error("请在能看到「开始行动」和关卡编号的选关页识别。已进入编队或战斗时可直接填写。")

        # The dialog can be dismissed before Windows has delivered the first frame.
        Task(self.win, self.win.engine.detect_stage, deliver, error, finish)

    def update_stage(self):
        self.timer.stop()
        code = self.stage.text().strip()
        if self.auto_none:
            self.auto_none = False
            self.rate.setCurrentIndex(self.rate.findData("auto"))
        try:
            m = self.win.engine.plan.level(code)
            initial, cycle, cap = self.win.engine.ruler.economy(code)
        except (OSError, ValueError, KeyError, TypeError):
            self.name.setText("请核对编号")
            self.auto = None
        else:
            self.name.setText(m["name"])
            if not self.cap.isModified():
                # This reader can identify two digits. Maps with 999 as their
                # cap normally also disable natural income.
                self.cap.setText(str(min(99, cap)))
            value = self.win.plan.get("cycle") if code == self.win.plan["stage"] else None
            self.auto = value or (cycle if initial is not None and 2 <= cycle <= 180 else None)
            if self.rate.currentData() != "custom" or not self.base.text().strip():
                self.base.setText(str(self.auto or ""))
            if initial is not None and (cycle == 0 or cycle > 30000) and self.rate.currentData() == "auto":
                self.auto_none = True
                self.rate.setCurrentIndex(self.rate.findData("none"))
        self.update_options()

    def rate_selected(self):
        self.auto_none = False

    def update_options(self):
        key = self.rate.currentData()
        self.fields.setRowVisible(self.base_row, key == "custom")
        self.variable.setEnabled(key != "none")
        if key == "none":
            info = "保留操作，时机标为待补。可在复核时改用再部署倒计时。"
        elif key == "custom":
            info = "按正费用下的关卡基础周期填写。负费用自动按半速处理。"
        else:
            info = f"参考周期 {self.auto:g} 帧/费。" if self.auto else "按条长变化估算周期。"
            info += "负费半速，周期未知时保留条长。"
        self.desc.setText(info)
        QTimer.singleShot(0, self.adjustSize)

    def apply(self):
        if self.timer.isActive():
            self.timer.stop()
            self.update_stage()
        code = self.stage.text().strip()
        self.win.engine.plan.level(code)
        key = self.rate.currentData()
        base = self.auto
        if key == "custom":
            try:
                base = float(self.base.text().strip())
            except ValueError:
                base = 0
        if key == "none":
            base = None
        if base is not None and not 2 <= base <= 180:
            raise ValueError("关卡周期应在 2～180 帧之间，也可选无自然回费。")
        self.options = Options(
            code,
            base,
            number(self.cap, "费用上限", 1, 99),
            self.capture.currentData(),
            key != "none" and self.variable.isChecked(),
            key == "none",
        )
        self.accept()


class DockStrip(QWidget):
    """A persistent battle readout pinned to the left of the draggable ball."""

    GAP = 2
    ALPHA = 148

    HEIGHT, COMPACT = 34, 54

    def __init__(self, owner, title):
        super().__init__(owner.ball, OVERLAY)
        self.ball = owner.ball
        self.setWindowTitle("方舟助手 · " + title)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setCursor(Qt.OpenHandCursor)
        self._placing = False
        self._press = None
        self._dragging = False
        self._home = self.ball.pos()
        self._ball_tip = self.ball.toolTip()

    def attach(self, *handles):
        self.handles = (self.ball, self, *handles)
        for handle in self.handles:
            handle.installEventFilter(self)
        self.dock()

    def dock(self, target=None):
        # Qt already positions both windows in logical desktop coordinates.
        # Use the target monitor even before Windows posts a DPI change.
        if self._placing:
            return
        self._placing = True
        try:
            ball = self.ball
            pos = ball.pos() if target is None else target
            screen = QApplication.screenAt(pos + ball.rect().center()) or ball.screen()
            area = screen.availableGeometry()
            available = max(1, area.width() - ball.width() - self.GAP)
            compact = available < self._width
            size = QSize(min(self._width, available), self.COMPACT if compact else self.HEIGHT)
            if self.size() != size:
                self.bar.setDirection(QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight)
                self.bar.setSpacing(0 if compact else 8)
                self.setFixedSize(size)
            x = max(area.left() + self.width() + self.GAP, min(pos.x(), area.right() + 1 - ball.width()))
            dy = ball.rect().center().y() - self.rect().center().y()
            y = max(
                area.top() - min(dy, 0),
                min(pos.y(), area.bottom() + 1 - max(ball.height(), self.height() + dy)),
            )
            if (x, y) != (ball.x(), ball.y()):
                ball.move(x, y)
            left = x - self.width() - self.GAP
            if (left, y + dy) != (self.x(), self.y()):
                self.move(left, y + dy)
        finally:
            self._placing = False

    def eventFilter(self, widget, event):
        kind = event.type()
        if widget is self.ball and kind in (
            QEvent.Move,
            QEvent.Resize,
            QEvent.Show,
            QEvent.DevicePixelRatioChange,
        ):
            self.dock()
        # Either surface is a drag handle. A click must not open the normal
        # launcher over the status, stop the take or take focus from the game.
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            if event.button() == Qt.LeftButton:
                self._press = event.globalPosition().toPoint() - self.ball.pos()
                self._dragging = False
            return True
        if kind == QEvent.MouseMove and self._press is not None:
            target = event.globalPosition().toPoint() - self._press
            if self._dragging or (target - self.ball.pos()).manhattanLength() >= 5:
                self._dragging = True
                self.dock(target)
            return True
        if kind == QEvent.MouseButtonRelease:
            if event.button() == Qt.LeftButton and self._press is not None:
                self._press = None
                if self._dragging:
                    self._home = self.ball.pos()
                    self.ball.options["position"] = [self._home.x(), self._home.y()]
                    remember(position=self.ball.options["position"])
            return True
        return False

    def closeEvent(self, event):
        for handle in self.handles:
            handle.removeEventFilter(self)
        self.ball.setToolTip(self._ball_tip)
        if any(
            s.availableGeometry().contains(self.ball.rect().translated(self._home))
            for s in QApplication.screens()
        ):
            self.ball.move(self._home)
        super().closeEvent(event)


class RecordStrip(DockStrip):
    def __init__(self, owner):
        super().__init__(owner, "手动录制")
        self._width = 366
        self.bar = row(8, (21, 3, 5, 3))
        self.readout = label("切回游戏后开始", 12, "#FFFFFF")
        self.readout.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.bar.addWidget(self.readout, 1)
        self.total = label("输入 0  ·  0 步", 12, WARN, True)
        self.total.setToolTip(
            "输入统计游戏内的左键按下、F7 和选中后的 E / Q。选向中的部署暂计 1 步，取消后移除。"
        )
        controls = row(8)
        controls.addWidget(self.total)
        self.finish = button("F9 结束", owner.stop, kind="flat")
        self.finish.setFocusPolicy(Qt.NoFocus)
        self.finish.setFixedSize(59, 26)
        self.finish.setFont(font(12))
        self.finish.setToolTip("结束录制并复核  ·  F7 手动打点")
        self.finish.setStyleSheet(
            "QPushButton#flat { color: white; background: rgba(255,255,255,22); "
            "border: 0; border-radius: 12px; padding: 0; min-height: 26px; }"
            "QPushButton#flat:hover { background: rgba(255,255,255,54); }"
            "QPushButton#flat:pressed { background: rgba(0,0,0,58); }"
        )
        controls.addWidget(self.finish)
        self.bar.addLayout(controls)
        self.setLayout(self.bar)
        self._has_input = False
        self.ball.setToolTip("录制中 · 拖动移位 · F9 结束")
        self.attach(self.readout, self.total)

    def set_status(self, text, count, inputs=0):
        self.total.setText(f"输入 {inputs}  ·  {count} 步")
        if bool(inputs) != self._has_input:
            self._has_input = bool(inputs)
            self.total.setStyleSheet(f"background: transparent; color: {MINT if inputs else WARN};")
        self.readout.setText(text)
        # Grow towards the left for long messages. Shorter updates and the
        # mouse leaving the window must never shrink the expanded readout.
        width = self.readout.fontMetrics().horizontalAdvance(text) + self.total.sizeHint().width()
        self._width = max(self._width, width + self.finish.width() + 46)
        self.dock()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setBrush(QColor(13, 18, 24, self.ALPHA))
            p.setPen(QPen(QColor(255, 255, 255, 46), 1))
            p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 16, 16)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(DANGER))
            p.drawEllipse(10, self.readout.y() + (self.readout.height() - 6) // 2, 6, 6)


class Review(Dialog):
    def __init__(self, window, take):
        super().__init__(window, "复核录制", 736)
        self.win, self.engine = window, window.engine
        self.take = take
        self.imported = None
        self.plan = take.plan(False)
        self.resize(796, min(531, self.screen().availableGeometry().height() - 44))
        bar = row()
        bar.addWidget(label(f"{take.options.stage}    手动录制", 16, TEXT, True))
        bar.addStretch()
        cycles = "、".join(f"{x.period():.2f}".rstrip("0").rstrip(".") for x in take.rates[:4])
        periods = cycles or (f"{take.base:g}" if take.base else "")
        hint = f"约 {periods} 帧/费" if periods else "未标定周期"
        bar.addWidget(label(f"{len(take.rows)} 步    /    {hint}", 12, MUTED))
        self.content.addLayout(bar)
        if take.warning:
            self.content.addWidget(label(take.warning, 12, WARN, wrap=True))
        self.content.addWidget(line())
        main = row(16)
        self.list = QListWidget()
        self.list.setMinimumWidth(325)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.currentRowChanged.connect(self.select)
        self.list.itemDoubleClicked.connect(self.edit)
        self.list.itemChanged.connect(self.checked)
        main.addWidget(self.list, 11)
        info = column(None, 10)
        head = row()
        self.thumb = label("")
        self.thumb.setFixedSize(48, 60)
        head.addWidget(self.thumb)
        labels = column(None, 4)
        self.name = label("", 16, TEXT, True)
        self.place = label("", 12, MUTED)
        for widget in (self.name, self.place):
            widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            labels.addWidget(widget)
        head.addLayout(labels, 1)
        info.addLayout(head)
        self.candidates = combo([])
        self.candidates.activated.connect(self.choose_candidate)
        info.addWidget(self.candidates)
        timeline = row(3)
        self.time = label("", 22, MINT, True, True)
        timeline.addWidget(self.time, 1)
        self.prev = timing_button(-1, self.shift)
        self.next = timing_button(1, self.shift)
        timeline.addWidget(self.prev)
        timeline.addWidget(self.next)
        info.addLayout(timeline)
        self.fee = FeeStrip(self.list, self.prev, self.next)
        self.fee.changed.connect(self.set_strip_time)
        info.addWidget(self.fee)
        self.description = label("", 12, MUTED, wrap=True)
        info.addWidget(self.description)
        info.addWidget(line())
        self.detail = label("", 13, TEXT, wrap=True)
        self.notice = label("", 12, WARN, wrap=True)
        info.addWidget(self.detail)
        info.addWidget(self.notice)
        info.addStretch()
        info.addWidget(button("编辑这一步", self.edit, "edit", "accent"))
        main.addLayout(info, 10)
        self.content.addLayout(main, 1)
        self.content.addWidget(line())
        foot = row()
        self.summary = label("", 12, MUTED)
        foot.addWidget(self.summary, 1)
        self.mode = combo({"replace": "替换整条轴", "append": "追加到末尾"})
        if not self.can_append():
            self.mode.model().item(1).setEnabled(False)
            self.mode.setToolTip("追加需要同关卡、相同回费周期，且当前轴使用画面计时。")
        foot.addWidget(self.mode)
        foot.addWidget(button("稍后处理", self.reject))
        self.submit = button("导入草稿", guarded(self, self.apply), kind="primary")
        foot.addWidget(self.submit)
        self.content.addLayout(foot)
        self.populate()

    def can_append(self):
        plan = self.win.plan
        return bool(
            plan["stage"] == self.plan["stage"]
            and plan.get("clock", "bar") == "bar"
            and not plan.get("external_ruler")
            and not self.engine.plan.uses_cd(plan)
            and self.engine.ruler.plan_cycle(plan) == self.engine.ruler.plan_cycle(self.plan)
        )

    def suggest_time(self):
        return self.win.suggest_time()

    def row_label(self, i):
        a = self.take.rows[i].action
        t = pretty(self.engine, a.get("at")) if "at" in a else "立即"
        who = a.get("name") or (", ".join(map(str, a["tile"])) if a.get("tile") else "")
        delta = fee_delta(a)
        return f"{i + 1:02}    {OPS[a['op']]}   {who}    ·    {t}" + (
            f"    ·    费变 {delta:+d}" if delta else ""
        )

    def populate(self, index=0):
        self.list.blockSignals(True)
        self.list.clear()
        for i, r in enumerate(self.take.rows):
            li = QListWidgetItem(self.row_label(i))
            li.setFlags(li.flags() | Qt.ItemIsUserCheckable)
            li.setCheckState(Qt.Checked if r.keep else Qt.Unchecked)
            li.setToolTip("，".join(r.notes) or r.source)
            li.setFont(font(13))
            if r.notes:
                li.setForeground(QColor(WARN))
            li.setSizeHint(QSize(220, 46))
            self.list.addItem(li)
        self.list.blockSignals(False)
        self.list.setCurrentRow(index)
        self.update_summary()

    def apply_change(self, i, value):
        r = self.take.rows[i]
        diff = value - (fee_delta(r.action) if r.keep else 0)
        changes = shift_rows(self.engine, self.plan, i + 1, diff)
        for j, item in changes.items():
            self.take.rows[j].action = item
        return changes

    def checked(self, li):
        i = self.list.row(li)
        r = self.take.rows[i]
        keep = li.checkState() == Qt.Checked
        self.list.blockSignals(True)
        try:
            changes = self.apply_change(i, fee_delta(r.action) if keep else 0)
            r.keep = keep
            self.plan = self.take.plan(False)
            for j in changes:
                self.list.item(j).setText(self.row_label(j))
            if self.list.currentRow() in changes:
                self.select(self.list.currentRow())
        except ValueError as error:
            li.setCheckState(Qt.Checked if r.keep else Qt.Unchecked)
            self.notice.setText(str(error))
        finally:
            self.list.blockSignals(False)
        self.update_summary()

    def update_summary(self):
        n = sum(r.keep for r in self.take.rows)
        self.submit.setEnabled(n > 0)
        self.summary.setText(f"选中 {n} 步   ·   导入后可用 Ctrl+Z 撤销")

    def select(self, i):
        if i < 0:
            return
        r = self.take.rows[i]
        a = r.action
        self.name.setText(f"{OPS[a['op']]}    {a.get('name', '')}")
        self.candidates.setVisible(bool(r.choices and a["op"] == "deploy"))
        self.candidates.clear()
        if r.choices:
            self.candidates.addItem("请确认头像对应的干员")
            self.candidates.addItems(r.choices)
            self.candidates.setCurrentIndex(max(0, self.candidates.findText(a.get("name", ""))))
        desc = []
        if a.get("tile"):
            desc.append("格位 " + ", ".join(map(str, a["tile"])))
        if a["op"] == "deploy":
            desc.append("朝向 " + FACES[a["face"]])
        self.place.setText("    ·    ".join(desc) or "手动标记")
        self.thumb.setVisible(r.card is not None and a["op"] == "deploy")
        if r.card is not None:
            h, w = r.card.shape[:2]
            img = QImage(r.card.data, w, h, r.card.strides[0], QImage.Format_BGR888)
            self.thumb.setPixmap(
                QPixmap.fromImage(img).scaled(self.thumb.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            )
        when = a.get("at")
        self.time.setText(
            pretty(self.engine, when) if when is not None else "待补时机" if "at" in a else "立即"
        )
        self.description.setText(describe(when, self.plan) if "at" in a else "顺序生效")
        self.fee.bind(self.engine, self.plan, when, a.get("_record"))
        update_arrows(self.prev, self.next, when)
        self.detail.setText(r.source)
        self.notice.setText("，".join(r.notes))

    def choose_candidate(self, index):
        i = self.list.currentRow()
        if i < 0 or index < 1:
            return
        r = self.take.rows[i]
        if index > len(r.choices) or r.action["op"] != "deploy":
            return
        r.action["name"] = r.choices[index - 1]
        r.notes = [s for s in r.notes if "待确认干员" not in s]
        r.keep = True
        self.plan = self.take.plan(False)
        self.populate(i)

    def set_strip_time(self, when):
        i = self.list.currentRow()
        self.take.rows[i].action = with_time(self.take.rows[i].action, when)
        self.plan = self.take.plan(False)
        self.populate(i)

    def shift(self, delta):
        i = self.list.currentRow()
        r = self.take.rows[i]
        try:
            r.action = adjust(self.engine, self.plan, r.action, delta)
        except ValueError as exc:
            self.notice.setText(str(exc))
            return
        self.plan = self.take.plan(False)
        self.populate(i)

    def edit(self):
        i = self.list.currentRow()
        r = self.take.rows[i]
        dlg = EditAction(self, r.action)
        if not dlg.exec():
            return
        if dlg.item["op"] == "deploy" and "tile" not in dlg.item:
            notice(self, "复核时请直接填写格位。导入后也可以在地图上点选。")
            return
        try:
            self.apply_change(i, fee_delta(dlg.item))
        except ValueError as error:
            self.notice.setText(str(error))
            return
        r.action = dlg.item
        r.keep = True
        r.notes = [n for n in r.notes if "时机" not in n and "待确认干员" not in n and "负费半速" not in n]
        self.plan = self.take.plan(False)
        self.populate(i)

    def apply(self):
        part = self.take.plan()
        if not part["actions"]:
            raise ValueError("请勾选至少一步操作。")
        self.offset = 0
        if self.mode.currentData() == "append":
            if not self.can_append():
                raise ValueError("当前轴的关卡或计时方式与录制不同。")
            new = deepcopy(self.win.plan)
            self.offset = len(new["actions"])
            new["actions"].extend(part["actions"])
            for k in ("cards", "portraits"):
                for name, value in part.get(k, {}).items():
                    if name.startswith("@卡片") and name in new.get(k, {}):
                        raise ValueError(f"已有同名临时头像 {name}，请先双击改名。")
                    new.setdefault(k, {}).setdefault(name, value)
        else:
            new = part
        compile_editor(self.engine, new)
        self.imported = deepcopy(new)
        self.accept()
