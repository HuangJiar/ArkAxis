"""Editable ArkAxis plan attributes and per-action timing, positioning and behavior."""

from copy import deepcopy

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCompleter,
    QFormLayout,
    QTabWidget,
    QWidget,
)

from arkdot.engine.adapter import FACES, OPS
from arkdot.plan.timing import adjust, compile_editor, describe
from arkdot.plan.fees import fee_delta, parse_delta, shift_rows, with_delta, with_time
from arkdot.editor.fee_strip import FeeStrip, timing_button, update_arrows
from arkdot.operators.catalog import cost_hint, lookup, roster
from arkdot.desktop.theme import (
    MUTED,
    CheckBox,
    Dialog,
    action,
    column,
    combo,
    entry,
    label,
    row,
)

CLOCKS = {"bar": "费用尺", "time": "估时"}
MODES = {"opening": "从开局费用推算", "relative": "相对暂停点", "anchor": "已知绝对帧"}
AFTER = {"normal": "恢复常速", "slow_after": "保持子弹时间", "step_after": "逐帧过时间"}


def complete(field, names):
    autocomplete = QCompleter(sorted(set(names)), field)
    autocomplete.setCaseSensitivity(Qt.CaseInsensitive)
    autocomplete.setFilterMode(Qt.MatchContains)
    autocomplete.setCompletionMode(QCompleter.PopupCompletion)
    autocomplete.setMaxVisibleItems(8)
    field.setCompleter(autocomplete)


def checked(text, value):
    b = CheckBox(text)
    b.setChecked(bool(value))
    return b


def form(parent=None):
    f = QFormLayout(parent)
    f.setContentsMargins(0, 0, 0, 0)
    f.setHorizontalSpacing(20)
    f.setVerticalSpacing(11)
    f.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    f.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    return f


def field_row(f, name, field):
    f.addRow(label(name, 13, MUTED), field)
    return field


def number(field, title, low=0, high=10000000, default=None):
    value = field.text().strip()
    if not value and default is not None:
        return default
    if not value.isascii() or not value.isdecimal() or not low <= int(value) <= high:
        field.setFocus()
        raise ValueError(f"{title}应为 {low}～{high} 的整数。")
    return int(value)


class AxisSettings(Dialog):
    def __init__(self, window, new=False):
        super().__init__(window, "新建操作轴" if new else "轴设置", 475)
        self.engine = window.engine
        self.data = {"actions": []} if new else deepcopy(window.plan)
        p = self.data
        stage = row()
        stage.addWidget(label("关卡", 14, bold=True))
        self.stage = entry(p.get("stage", "0-2"), "编号或 stageId")
        complete(self.stage, self.engine.plan.codes().keys())
        stage.addWidget(self.stage, 1)
        self.stage_name = label("", 13, MUTED)
        self.stage_name.setMaximumWidth(155)
        self.stage_name.setMinimumWidth(65)
        stage.addWidget(self.stage_name)
        self.content.addLayout(stage)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.update_stage)
        self.stage.textChanged.connect(lambda: self.timer.start(180))
        self.update_stage()

        tabs = QTabWidget()
        self.content.addWidget(tabs)
        basic, advanced = QWidget(), QWidget()
        tabs.addTab(basic, "计时与同步")
        tabs.addTab(advanced, "执行细节")
        basic_layout = column(basic, 10, (4, 16, 4, 0))
        f = form()
        basic_layout.addLayout(f)
        self.clock = field_row(f, "计时方式", combo(CLOCKS, p.get("clock", "bar")))
        self.external = checked("接入外部费用尺（0 起算）", p.get("external_ruler"))
        f.addRow("", self.external)
        self.period = field_row(f, "每费回复帧数", entry(p.get("cycle", ""), "自动读取 · 2～180"))
        self.mode = field_row(f, "同步方式", combo(MODES, p.get("sync", "opening")))
        self.start = field_row(f, "标定帧 / 相对起点", entry(p.get("start_frame", 0)))
        self.base = field_row(f, "关卡初始费用", entry(p.get("stage_initial_dp", ""), "纯费用轴免填"))
        self.natural = field_row(f, "已自然回复费用", entry(p.get("natural_at_start", ""), "可留空"))
        self.initial = field_row(f, "检查起点费用", entry(p.get("initial_dp", ""), "可留空"))
        basic_layout.addStretch()
        self.tip = label("", 12, MUTED, wrap=True)
        basic_layout.addWidget(self.tip)
        self.external.toggled.connect(self.mode_changed)
        self.clock.currentIndexChanged.connect(self.mode_changed)
        self.mode_changed()

        details = column(advanced, 12, (4, 16, 4, 0))
        f = form()
        details.addLayout(f)
        self.early = field_row(f, "提前暂停帧数", entry(p.get("deploy_lead", 5), "1～10"))
        self.late = field_row(f, "允许迟到帧数", entry(p.get("late", 0), "0～10"))
        self.timeout = field_row(f, "单步超时（秒）", entry(p.get("timeout", 240), "1～7200"))
        self.team = field_row(
            f, "ArkLab 外部规则", combo(["114", "3"], str(p.get("team", "114")), editable=True)
        )
        self.team.setToolTip("仅在导出到外部 ArkLab 时传递，按对方支持的规则填写。")
        details.addWidget(
            label("本地操作轴支持全部星级。外部规则不影响录制、选人或实机操作。", 12, MUTED, wrap=True)
        )
        self.pause = checked("结束后暂停", p.get("pause_end", True))
        self.allow = checked("允许费用条同显时确认", p.get("allow_ambiguous", False))
        self.ready = checked("释放技能前检查就绪状态", p.get("check_ready", True))
        for b in (self.pause, self.allow, self.ready):
            details.addWidget(b)
        details.addWidget(
            label(
                "同显表示多个逻辑帧的费用条读数一致。允许同显时，实际生效帧可能存在偏差。",
                12,
                MUTED,
                wrap=True,
            )
        )
        details.addStretch()
        self.finish(self.apply, "创建" if new else "应用")

    def mode_changed(self):
        fee = self.clock.currentData() == "bar"
        self.external.setEnabled(fee)
        external = fee and self.external.isChecked()
        self.period.setEnabled(fee and not external)
        if external:
            self.tip.setText("选用同一窗口并核对校准档。循环帧由外部费用尺提供，支持 13s28 时机。")
        elif fee:
            self.tip.setText("从游戏画面读取费用和刻度。可填写 12-17磨难 或 tough_12-15 等关卡。")
        else:
            self.tip.setText("估时无法验证实际生效帧。子弹时间、逐帧和再部署计时需切换到费用尺。")

    def update_stage(self):
        try:
            m = self.engine.plan.level(self.stage.text().strip())
            name = m["name"]
        except (ValueError, OSError, KeyError):
            name = "请核对编号"
        self.stage_name.setText(self.stage_name.fontMetrics().elidedText(name, Qt.ElideRight, 150))

    def apply(self):
        p = deepcopy(self.data)
        stage = self.stage.text().strip()
        self.engine.plan.level(stage)
        clock = self.clock.currentData()
        p.update(
            stage=stage,
            clock=clock,
            sync=self.mode.currentData(),
            external_ruler=clock == "bar" and self.external.isChecked(),
            start_frame=number(self.start, "标定帧", default=0),
            deploy_lead=number(self.early, "提前暂停帧数", 1, 10),
            late=number(self.late, "迟到帧数", 0, 10),
            timeout=number(self.timeout, "超时秒数", 1, 7200),
            team=self.team.currentText().strip() or "114",
            pause_end=self.pause.isChecked(),
            allow_ambiguous=self.allow.isChecked(),
            check_ready=self.ready.isChecked(),
        )
        for field, name, low, high, title in (
            (self.period, "cycle", 2, 180, "回复帧数"),
            (self.base, "stage_initial_dp", 0, 99, "初始费用"),
            (self.natural, "natural_at_start", 0, 10000000, "自然回复费用"),
            (self.initial, "initial_dp", 0, 99, "起点费用"),
        ):
            if field.text().strip() and field.isEnabled():
                p[name] = number(field, title, low, high)
            else:
                p.pop(name, None)
        self.data = p
        self.accept()


class FeeChange(QWidget):
    """One explicit adjustment, with an instant preview before committing."""

    def __init__(self, window, original=None):
        super().__init__()
        self.engine, self.plan = window.engine, window.plan
        rows = self.plan["actions"]
        index = window.list.currentRow()
        if original is not None:
            index = next((i for i, raw in enumerate(rows) if raw is original), index)
        self.start = min(len(rows), max(0, index + 1))
        value = fee_delta(original)
        self.old = value
        if hasattr(window, "take") and index >= 0 and not window.take.rows[index].keep:
            self.old = 0
        layout = row(8)
        self.setLayout(layout)
        self.input = entry(f"{value:+d}" if value else "", "0")
        self.input.setAccessibleName("操作后费用变化")
        self.input.setToolTip(
            "扣费填负数，回费填正数。只平移后续费用时机，跨 0 费按相同条长换算刻度。清空等于 0。"
        )
        self.input.setFixedWidth(64)
        layout.addWidget(self.input)
        self.info = label("", 12, MUTED, wrap=True)
        layout.addWidget(self.info, 1)
        self.input.textChanged.connect(self.preview)
        self.preview()

    def check(self, value):
        return shift_rows(self.engine, self.plan, self.start, value - self.old)

    def preview(self):
        try:
            value = parse_delta(self.input.text())
            changed = self.check(value)
            if changed:
                i = next(iter(changed))
                before = self.engine.plan.unpack_action(self.plan["actions"][i])["at"]
                after = self.engine.plan.unpack_action(changed[i])["at"]
                pretty = self.engine.studio.pretty
                hint = (
                    f"后续 {len(changed)} 步 {value - self.old:+d} 费  ·  {pretty(before)} → {pretty(after)}"
                )
            elif value != self.old:
                hint = "后面没有按费用计时的步骤"
            elif self.old:
                hint = f"已应用 {self.old:+d} 费，修改只补差额"
            else:
                hint = "扣费填 -12，回费填 +5，只平移后续"
        except (ValueError, TypeError, KeyError) as error:
            hint = str(error)
        self.info.setText(hint)
        self.info.setToolTip(hint)

    def value(self, enabled=True):
        value = parse_delta(self.input.text()) if enabled else 0
        self.check(value)
        return value


class ChangeAfter(Dialog):
    def __init__(self, window):
        super().__init__(window, "操作后费用变化", 390)
        self.original = window.plan["actions"][window.index]
        self.action = window.engine.plan.unpack_action(self.original)
        op = window.engine.studio.expand(self.original)["op"]
        name = self.action.get("name", "")
        self.content.addWidget(label(f"第 {window.index + 1} 步    {OPS[op]}   {name}", 15))
        self.change = FeeChange(window, self.original)
        self.content.addWidget(self.change)
        self.content.addWidget(
            label(
                "当前步不动，跨 0 费按条长换算刻度。帧、CD 和原始录制读数保留。可用 Ctrl+Z 撤销。",
                12,
                MUTED,
                wrap=True,
            )
        )
        self.finish(self.apply, "应用")
        self.change.input.selectAll()
        self.change.input.setFocus()

    def apply(self):
        value = self.change.value()
        self.item = self.original if value == fee_delta(self.original) else with_delta(self.action, value)
        self.accept()


class EditAction(Dialog):
    def __init__(self, window, original=None, kind="deploy", tile=None, name="", binding=False):
        super().__init__(window, "编辑操作" if original else "添加操作", 438)
        self.engine = window.engine
        self.plan = window.plan
        self.new = original is None
        self.original = self.engine.studio.expand(original) if original else {}
        self.item = None
        a = self.original
        f = self.fields = form()
        f.setVerticalSpacing(7)
        self.content.addLayout(f)
        self.op = field_row(f, "动作", combo(OPS, a.get("op", kind)))
        if binding:
            self.op.setEnabled(False)
        when = (
            self.engine.studio.pretty(a["at"])
            if a.get("at") is not None
            else ""
            if "at" in a
            else window.suggest_time()
        )
        self.time_row = f.rowCount()
        timing = row(4)
        self.at = entry(when, "16+6 / F1500 / CD59.1")
        timing.addWidget(self.at, 1)
        self.earlier = timing_button(-1, self.shift)
        self.later = timing_button(1, self.shift)
        timing.addWidget(self.earlier)
        timing.addWidget(self.later)
        field_row(f, "生效时机", timing)
        self.clock_hint = label("", 12, MUTED, wrap=True)
        f.addRow("", self.clock_hint)
        self.fee = FeeStrip(self.earlier, self.later)
        self.fee.changed.connect(lambda val: self.at.setText(self.engine.studio.pretty(val)))
        f.addRow("", self.fee)
        self.at.textChanged.connect(self.explain)
        self.change = field_row(f, "操作后费用变化", FeeChange(window, original))
        self.name_row = f.rowCount()
        names_line = row(4)
        self.name = entry(a.get("name", name), "可输入名字或卡片代号")
        names_line.addWidget(self.name, 1)
        names_line.addWidget(action("book", "查询干员资料", self.reference))
        field_row(f, "干员或卡片", names_line)
        names = (
            list(self.engine.portraits.catalog()) + self.engine.manager.names(self.plan) + list(roster()[0])
        )
        names += [self.engine.studio.expand(action)["name"] for action in self.plan["actions"]]
        complete(self.name, filter(None, names))
        self.name.textChanged.connect(self.update_cost_tip)
        self.skill_choice = field_row(f, "携带技能", combo([]))
        self.skill_choice.setToolTip(
            "为本地步骤预览标注技能。进入关卡时请在游戏中选好技能，助手不会更改编队。"
        )
        self.skill_unit = None
        coords = row()
        x, y = a.get("tile", tile or ("", ""))
        self.x, self.y = entry(x, "列 x"), entry(y, "行 y")
        coords.addWidget(self.x)
        coords.addWidget(self.y)
        self.tile_row = f.rowCount()
        field_row(f, "格位", coords)
        self.face = field_row(f, "部署朝向", combo(FACES, a.get("face", "R")))
        self.cost = field_row(f, "部署费用", entry(a.get("cost", ""), "可留空"))
        self.lead = field_row(
            f, "选人提前帧数", entry(a.get("lead", self.plan.get("lead", 0)), "0 自动，或 9～60")
        )
        self.after = field_row(f, "完成后", combo(AFTER, next((k for k in AFTER if a.get(k)), "normal")))
        self.locate = field_row(
            f,
            "部署定位",
            combo(
                {"auto": "按头像或固定坐标", "slot": "指定卡号（从右数）"},
                "slot" if a.get("slot") else "auto",
            ),
        )
        if binding:
            self.locate.setEnabled(False)
        slots = row()
        self.slot = entry(a.get("slot", 1), "卡号")
        self.count = entry(a.get("count", 10), "卡片总数")
        slots.addWidget(self.slot)
        slots.addWidget(label("共", 12, MUTED))
        slots.addWidget(self.count)
        self.slot_row = f.rowCount()
        field_row(f, "卡号 / 总数", slots)
        self.skip = checked("跳过部署确认（未扣费也继续）", a.get("skip_deploy_check"))
        f.addRow(self.skip)
        self.hint = label("", 12, MUTED, wrap=True)
        self.content.addWidget(self.hint)
        self.finish(self.apply, "插入" if self.new else "应用")
        self.op.currentIndexChanged.connect(self.changed)
        self.locate.currentIndexChanged.connect(self.changed)
        self.x.textChanged.connect(self.update_submit)
        self.y.textChanged.connect(self.update_submit)
        self.changed()
        self.explain()
        self.update_cost_tip()

    def reference(self):
        from arkdot.editor.reference import Reference

        dialog = Reference(self, self.name.text(), pick=True)
        if dialog.exec() and dialog.chosen:
            self.name.setText(dialog.chosen)

    def update_cost_tip(self):
        text = cost_hint(self.name.text().strip())
        self.cost.setPlaceholderText(text.split("  ·  ")[0] + "  ·  可留空" if text else "可留空")
        self.cost.setToolTip(text + "\n实际费用会受潜能、模组及关卡等影响。")
        unit = lookup(self.name.text().strip())
        if unit is self.skill_unit:
            return
        self.skill_unit = unit
        self.skill_choice.clear()
        if unit and unit["skills"]:
            self.skill_choice.addItem("跟随游戏 · 不指定", 0)
            for i, skill in enumerate(unit["skills"], 1):
                self.skill_choice.addItem(f"S{i}   {skill['name']}   /   {skill['trigger']}", i)
            if unit is lookup(self.original.get("name", "")):
                self.skill_choice.setCurrentIndex(
                    max(0, self.skill_choice.findData(self.original.get("_skill", 0)))
                )
        self.fields.setRowVisible(
            self.skill_choice, self.op.currentData() == "deploy" and self.skill_choice.count() > 1
        )
        QTimer.singleShot(0, self.adjustSize)

    def explain(self):
        try:
            when = self.engine.studio.parse(self.at.text())
            self.clock_hint.setText(describe(when, self.plan))
        except (ValueError, TypeError, KeyError, OverflowError):
            when = None
            self.clock_hint.setText("请补填时机，如 16+6 或 F1500")
        self.fee.bind(self.engine, self.plan, when, self.original.get("_record"))
        self.fields.setRowVisible(
            self.fee, self.fee.when is not None and self.op.currentData() not in ("pulse", "slow_point")
        )
        update_arrows(self.earlier, self.later, when)

    def shift(self, amount):
        try:
            when = self.engine.studio.parse(self.at.text())
            item = adjust(self.engine, self.plan, {"op": "wait", "at": when}, amount)
            self.at.setText(self.engine.studio.pretty(item["at"]))
        except (ValueError, TypeError) as exc:
            self.clock_hint.setText(str(exc))

    def update_submit(self):
        self.submit.setText(
            "地图选格"
            if self.op.currentData() == "deploy" and not (self.x.text().strip() or self.y.text().strip())
            else "插入"
            if self.new
            else "应用"
        )

    def changed(self):
        k = self.op.currentData()
        timed = k not in ("pulse", "slow_point")
        deployment = k == "deploy"
        for field in (self.time_row, self.clock_hint, self.change, self.lead, self.after):
            self.fields.setRowVisible(field, timed)
        self.fields.setRowVisible(self.name_row, k in ("deploy", "skill", "retreat"))
        self.fields.setRowVisible(self.skill_choice, deployment and self.skill_choice.count() > 1)
        self.fields.setRowVisible(self.fee, timed and self.fee.when is not None)
        self.fields.setRowVisible(self.tile_row, k not in ("pulse", "wait"))
        for field in (self.face, self.cost, self.skip, self.locate):
            self.fields.setRowVisible(field, deployment)
        self.fields.setRowVisible(self.slot_row, deployment and self.locate.currentData() == "slot")
        self.hint.setText(
            {
                "deploy": "列、行从 0 起算。格位留空可在地图上点选。干员名留空将创建临时卡片。",
                "skill": "填已部署的名字，或用格位指定目标。填入格位时以格位为准。",
                "retreat": "填已部署的名字，或用格位指定目标。填入格位时以格位为准。",
                "wait": "空操作只等待指定读数，支持费用、逻辑帧、全局秒数和倒计时。",
                "slow_point": "从下一步起点击场上格位进入子弹时间。格位留空恢复为底栏最右头像。",
                "pulse": "原生接管仅常速，空格和 Esc 间隔短按一次，按费用尺核对。原版 AFA 使用 T。",
            }[k]
            + ("\n时机示例    16+6    16+20%    F120    13s28    CD59.1" if timed else "")
        )
        self.update_submit()
        QTimer.singleShot(0, self.adjustSize)

    def apply(self):
        kind = self.op.currentData()
        old = self.original
        same = kind == old.get("op")
        a = deepcopy(old) if same else {}
        if "_record" in old:
            a["_record"] = deepcopy(old["_record"])
        a["op"] = kind
        if kind in ("slow_point", "pulse", "wait"):
            a.pop("name", None)
        if kind != "deploy":
            a.pop("face", None)
        if kind not in ("slow_point", "pulse"):
            try:
                a = with_time(a, self.engine.studio.parse(self.at.text()))
            except (ValueError, TypeError):
                raise ValueError("请填写有效时机，例如 16+6、16+20%、F120、13s28 或 CD59.1。") from None
            a["lead"] = number(self.lead, "选人提前帧数", 0, 60, default=0)
            if 0 < a["lead"] < 9:
                raise ValueError("选人提前帧数应为 0 或 9～60。")
            for key in ("slow_after", "step_after"):
                a.pop(key, None)
            if self.after.currentData() != "normal":
                a[self.after.currentData()] = True
        if kind not in ("wait", "pulse"):
            a.pop("tile", None)
            if self.x.text().strip() or self.y.text().strip():
                tile = [number(self.x, "列号"), number(self.y, "行号")]
                self.engine.plan.project(self.engine.plan.level(self.plan["stage"]), *tile, False)
                a["tile"] = tile
            if a.get("tile") != old.get("tile"):
                a.pop("drop", None)
                a.pop("select", None)
        if kind in ("deploy", "skill", "retreat"):
            name = self.name.text().strip()
            if not name and kind == "deploy":
                used = set(self.engine.manager.names(self.plan))
                used.update(self.engine.studio.expand(item)["name"] for item in self.plan["actions"])
                name = next(f"@卡片{i}" for i in range(1, len(used) + 2) if f"@卡片{i}" not in used)
            if name != old.get("name", "") and kind != "deploy":
                a.pop("_skill", None)
            if name:
                a["name"] = name
            else:
                a.pop("name", None)
                if "tile" not in a:
                    raise ValueError("请填写目标名称或格位。")
        if kind == "deploy":
            a["face"] = self.face.currentData()
            if self.skill_choice.currentData():
                a["_skill"] = self.skill_choice.currentData()
            else:
                a.pop("_skill", None)
            if self.cost.text().strip():
                a["cost"] = number(self.cost, "部署费用", 0, 99)
            else:
                a.pop("cost", None)
            if self.skip.isChecked():
                a["skip_deploy_check"] = True
            else:
                a.pop("skip_deploy_check", None)
            if self.locate.currentData() == "slot":
                a["slot"] = number(self.slot, "卡号", 1, 13)
                a["count"] = number(self.count, "卡片数", 1, 13)
                if a["slot"] > a["count"]:
                    raise ValueError("卡号不能超过卡片总数。")
                a.pop("card", None)
            else:
                for key in ("slot", "count"):
                    a.pop(key, None)
                if a["name"] != old.get("name"):
                    a.pop("card", None)
        a = with_delta(a, self.change.value(kind not in ("slow_point", "pulse")))
        # Check this row independently so incomplete drafts can still be repaired.
        if kind != "deploy" or "tile" in a:
            test = deepcopy(a)
            if kind in ("skill", "retreat") and "tile" not in test:
                test["op"] = "wait"
                test.pop("name", None)
            compile_editor(self.engine, dict(self.plan, actions=[test]))
        self.item = a
        self.accept()
