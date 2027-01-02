"""Card and cooldown collection tools for the timeline, including the shared local library."""

import os
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QTabWidget,
    QWidget,
)
from shiboken6 import isValid

from arkdot.appdata import DATA, PLANS, read_json, save_json
from arkdot.engine.adapter import OPS
from arkdot.editor.forms import complete
from arkdot.engine.live import RUNS
from arkdot.editor.map_view import CardStrip, qt_image
from arkdot.engine.install import RUNTIME
from arkdot.desktop.theme import (
    MINT,
    MUTED,
    WARN,
    Dialog,
    Task,
    button,
    column,
    entry,
    guarded,
    label,
    notice,
    row,
)


def chip_icon(engine, chip):
    try:
        image = qt_image(engine.portraits.template(chip))
        return QIcon(QPixmap.fromImage(image))
    except (ValueError, TypeError):
        return QIcon()


def listing():
    w = QListWidget()
    w.setIconSize(QSize(40, 30))
    w.setMinimumHeight(154)
    w.setAlternatingRowColors(False)
    return w


class PictureDialog(Dialog):
    def __init__(self, window, title):
        super().__init__(window, title, 734)
        self.win, self.engine = window, window.engine
        self.reading = False
        bar = row()
        self.prompt = label("", 13, MINT, wrap=True)
        bar.addWidget(self.prompt, 1)
        self.read_btn = button("读取游戏", self.read, "game")
        self.open_btn = button("打开截图", self.browse, "image")
        bar.addWidget(self.read_btn)
        bar.addWidget(self.open_btn)
        self.content.addLayout(bar)
        self.band = CardStrip()
        self.content.addWidget(self.band)
        self.band.clicked.connect(guarded(self, self.pick))

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "打开 16∶9 战斗截图", "", "截图 (*.png *.jpg *.jpeg *.bmp)"
        )
        if path:
            self.read(Path(path))

    def read(self, path=None):
        if self.reading:
            return
        self.reading = True
        self.prompt.setText("正在读取画面…")
        self.read_btn.setEnabled(False)
        self.open_btn.setEnabled(False)

        def done():
            self.reading = False
            self.read_btn.setEnabled(True)
            self.open_btn.setEnabled(True)

        def present(result):
            self.win.image, text = result
            self.win.set_readout(text)
            self.win.read_id += 1
            self.win.map.set_picture(self.win.image)
            self.win.select(self.win.index)
            self.preview()

        Task(
            self,
            lambda: self.engine.read_picture(self.win.plan, path),
            guarded(self, present),
            lambda msg: self.prompt.setText(msg),
            done,
        )

    def reject(self):
        if not self.reading:
            super().reject()

    def accept(self):
        if not self.reading:
            super().accept()


class Cards(PictureDialog):
    def __init__(self, window):
        super().__init__(window, "卡片管理")
        self.target = None
        self.list = listing()
        self.list.currentItemChanged.connect(lambda *_: self.preview())
        self.list.itemDoubleClicked.connect(lambda _: self.deploy())
        self.content.addWidget(self.list, 1)
        self.note = label("", 12, MUTED, wrap=True)
        self.content.addWidget(self.note)
        buttons = row(6)
        for name, callback in (
            ("重新采集", self.retake),
            ("重命名", self.rename),
            ("删除", self.remove),
            ("本机头像库", self.library),
        ):
            buttons.addWidget(button(name, guarded(self, callback)))
        buttons.addStretch()
        buttons.addWidget(button("添加部署", self.deploy, "plus", "accent"))
        buttons.addWidget(button("完成", self.accept, kind="primary"))
        self.content.addLayout(buttons)
        self.reload()

    def current(self):
        return self.list.currentItem().data(Qt.UserRole) if self.list.currentItem() else None

    def reload(self, focus=None):
        self.target = None
        self.list.blockSignals(True)
        self.list.clear()
        p = self.win.plan
        names = self.engine.manager.names(p)
        for name in names:
            refs = "、".join(str(i + 1) for i in self.engine.manager.references(p, name))
            chip = p.get("portraits", {}).get(name)
            kind = "头像匹配" if chip else "固定卡位"
            row = QListWidgetItem(
                f"  {name}      ·      {kind}      ·      " + (f"第 {refs} 步" if refs else "未使用")
            )
            row.setData(Qt.UserRole, name)
            if chip:
                row.setIcon(chip_icon(self.engine, chip))
            self.list.addItem(row)
        self.list.setCurrentRow(names.index(focus) if focus in names else 0)
        self.list.blockSignals(False)
        self.preview()

    def preview(self):
        p, image = self.win.plan, self.win.image
        name = self.current()
        self.prompt.setText(
            f"点击「{self.target}」的新头像，Esc 取消" if self.target else "点击底栏头像中心，采集新卡片"
        )
        info = "卡片随操作轴保存。双击卡片添加部署，也可收录到本机头像库跨方案使用。"
        boxes = []
        if image is not None and name:
            chip = p.get("portraits", {}).get(name)
            if chip:
                try:
                    (x, _), score = self.engine.cards.locate(image, chip)
                    boxes.append((x, MINT))
                    info = f"「{name}」匹配 {score:.0%}，部署时会重新定位。"
                except (RuntimeError, TypeError, ValueError):
                    info = "本图没有唯一匹配。可在卡片出现后重新采集。"
            else:
                point = p.get("cards", {}).get(name)
                if point:
                    boxes.append((point[0], WARN))
                info = "固定卡位不会跟随底栏移动，重新采集可改为头像匹配。"
        self.band.show_band(image, boxes)
        self.note.setText(info)

    def pick(self, point):
        if self.reading:
            return
        name = self.target
        if not name:
            name, ok = QInputDialog.getText(self, "采集头像", "干员、召唤物或装置名称")
            if not ok:
                return
        name = name.strip()
        new = deepcopy(self.win.plan)
        self.engine.manager.collect(new, name, self.win.image, point, replace=bool(self.target))
        self.win.commit(new)
        self.reload(name)

    def retake(self):
        if self.current():
            self.target = self.current()
            self.preview()

    def rename(self):
        old = self.current()
        if not old:
            return
        name, ok = QInputDialog.getText(self, "重命名", "同时更新同名动作和干员配置", text=old)
        if ok:
            new = deepcopy(self.win.plan)
            self.engine.manager.rename(new, old, name)
            self.win.commit(new)
            self.reload(name.strip())

    def remove(self):
        name = self.current()
        if name:
            new = deepcopy(self.win.plan)
            self.engine.manager.remove(new, name)
            self.win.commit(new)
            self.reload()

    def library(self):
        Gallery(self, self.current()).exec()
        self.win.refresh()

    def deploy(self):
        name = self.current()
        if name and not self.reading:
            self.accept()
            QTimer.singleShot(0, lambda: self.win.edit_new(name=name))

    def reject(self):
        if self.target:
            self.target = None
            self.preview()
        else:
            super().reject()


class Gallery(Dialog):
    def __init__(self, cards, current):
        super().__init__(cards, "本机头像库", 516)
        self.cards, self.name = cards, current
        self.chip = cards.win.plan.get("portraits", {}).get(current)
        self.api = cards.engine.portraits
        self.list = listing()
        self.content.addWidget(
            label(f"内置索引 {len(self.api.extracted()[0]):,} 张  ·  下方为本机额外收录的外观", 13, MUTED)
        )
        self.content.addWidget(self.list, 1)
        self.content.addWidget(
            label(
                "同名单位可以收录多个外观。此处的修改会立即保存在本机，供所有操作轴匹配。",
                12,
                MUTED,
                wrap=True,
            )
        )
        buttons = row()
        buttons.addWidget(button("收录当前卡片", guarded(self, self.add), "plus", "accent"))
        buttons.addWidget(button("移除选中外观", guarded(self, self.remove), "delete"))
        buttons.addStretch()
        buttons.addWidget(button("完成", self.accept, kind="primary"))
        self.content.addLayout(buttons)
        self.reload()

    def reload(self):
        self.list.clear()
        for name, chips in self.api.library().items():
            for i, chip in enumerate(chips, 1):
                item = QListWidgetItem(chip_icon(self.cards.engine, chip), f"  {name}   ·   外观 {i}")
                item.setData(Qt.UserRole, (name, chip))
                self.list.addItem(item)
        self.list.setCurrentRow(0)

    def add(self):
        if not self.chip:
            raise ValueError("请先在卡片管理中采集并选中带头像的卡片。")
        name, ok = QInputDialog.getText(
            self, "收录外观", "操作轴使用的名称", text="" if self.name.startswith("@卡片") else self.name
        )
        if ok:
            if not self.api.remember(name, self.chip):
                notice(self, "此名称下已有相同外观。", "本机头像库")
            self.reload()

    def remove(self):
        current = self.list.currentItem()
        if current:
            name, chip = current.data(Qt.UserRole)
            if notice(self, f"从本机头像库中移除「{name}」的选中外观？", "移除外观", True, "移除"):
                self.api.forget(name, chip)
                self.reload()


class TimerReference(PictureDialog):
    def __init__(self, window):
        super().__init__(window, "再部署计时参照")
        self.timer = self.engine.cooldown
        self.ref = self.win.plan.get("cd_reference")
        self.choice = None
        self.seen = []
        self.name = entry(self.ref["name"] if self.ref else "", "可选标注，执行时按冷却卡外观识别")
        complete(self.name, self.engine.manager.names(self.win.plan))
        self.content.addWidget(self.name)
        self.content.addWidget(
            label("点击带框的红色倒计时数字。未指定时跟踪最右侧可识别的冷却卡。", 12, MUTED)
        )
        self.finish(self.apply, "确认参照", button("恢复最右侧", self.reset))
        self.preview()

    def preview(self):
        image = self.win.image
        self.seen = self.timer.timers(image) if image is not None else []
        self.choice = self.timer.identify(image, self.seen, self.ref) if self.ref and self.seen else None
        self.highlight()

    def highlight(self):
        if self.choice:
            text = f"已选择 CD{self.choice[1] / 10:.1f}"
        else:
            text = "请选择一张冷却卡" if self.seen else "请读取有红色冷却卡的画面"
        self.prompt.setText(text)
        self.band.show_band(
            self.win.image,
            [(self.timer.center(*c) / 1920, MINT if c == self.choice else WARN) for c in self.seen],
        )

    def pick(self, point):
        hits = [c for c in self.seen if abs(self.timer.center(*c) - point[0] * 1920) <= 62]
        if len(hits) != 1 or point[1] < 0.83:
            self.prompt.setText("请点击一张冷却卡的数字中心")
            return
        if hits[0] != self.choice:
            self.name.clear()
        self.choice = hits[0]
        self.highlight()

    def reset(self):
        if not self.reading:
            new = deepcopy(self.win.plan)
            new.pop("cd_reference", None)
            self.win.commit(new)
            self.win.update_readout()
            self.accept()

    def apply(self):
        if self.reading:
            return
        if not self.choice:
            raise ValueError("请先选择冷却卡。")
        data = self.timer.reference(self.win.image, self.choice, self.name.text())
        if self.timer.identify(self.win.image, self.seen, data) != self.choice:
            raise ValueError("本图无法唯一识别所选卡片，请换一张截图。")
        self.win.commit(dict(self.win.plan, cd_reference=data))
        self.win.update_readout()
        self.accept()


class Simulation(Dialog):
    def __init__(self, window):
        from arkdot.plan.timing import check_playable

        check_playable(window.engine, window.plan, external=True)
        super().__init__(window, "ArkLab · 离线预演", 654)
        self.win = window
        self.engine = window.engine
        self.plan = deepcopy(window.plan)
        self.payload = self.engine.bridge.export_plan(self.plan)
        self.result = None
        self.content.addWidget(
            label(
                f"{self.plan['stage']}    /    队伍规则 {self.payload['team']}    /    开局模拟",
                15,
                bold=True,
            )
        )
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setMinimumHeight(238)
        self.content.addWidget(self.output)
        steps = [
            f"{i:02}    {self.engine.studio.pretty(a[0]):<10}     {OPS[a[1]]}    {a[2]}"
            for i, a in enumerate(self.payload["actions"], 1)
        ]
        self.output.setPlainText("\n".join(steps))
        ready = self.engine.paths.lab_ready(self.engine.bridge.LAB)
        self.tip = label(
            "此预演只在本机运行。首次编译可能需要一些时间。"
            if ready
            else "可直接导出 ArkLab 方案。要在本机预演，请先在设置中指定 ArkLab 目录。",
            12,
            MUTED,
            wrap=True,
        )
        self.content.addWidget(self.tip)
        actions = row()
        actions.addWidget(button("导出方案", guarded(self, self.export), "export"))
        self.replay = button("打开回放", guarded(self, self.open_replay))
        self.folder = button("结果目录", lambda: os.startfile(str(self.result[0])))
        self.fill = button("回填生效帧", guarded(self, self.apply), kind="accent")
        for w in (self.replay, self.folder, self.fill):
            actions.addWidget(w)
            w.hide()
        actions.addStretch()
        actions.addWidget(button("关闭", self.reject))
        self.start = button("本机预演", self.run, "lab", "primary")
        self.start.setEnabled(ready)
        actions.addWidget(self.start)
        self.content.addLayout(actions)

    def export(self):
        folder = self.engine.bridge.plans_dir()
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出 ArkLab 方案",
            str((folder if folder.is_dir() else PLANS) / f"{self.plan['stage']}-ArkLab.json"),
            "方案 (*.json)",
        )
        if path:
            save_json(path, self.payload)
            self.tip.setText("已保存    " + path)

    def run(self):
        self.start.setEnabled(False)
        self.output.setPlainText("正在本机运行 ArkLab…")
        for w in (self.replay, self.folder, self.fill):
            w.hide()
        engine, plan, win = self.engine, self.plan, self.win

        def finish(result):
            if isValid(self):
                guarded(self, self.show_report)(result)
            elif isValid(win):
                win.status("预演完成，结果已保存到 " + str(result[0]), MINT)

        def failed(error):
            if isValid(self):
                self.start.setEnabled(True)
                self.output.setPlainText(str(error))
            elif isValid(win):
                win.status(str(error), WARN)

        Task(win, lambda: engine.bridge.preview(plan), finish, failed)

    def show_report(self, result):
        self.start.setEnabled(True)
        self.result = result
        path, report = result
        best = report["rows"][0]
        lines = [
            f"无漏怪胜利 {best['wins']}/{best['trials']}    漏怪 {best['leaks']}    结算 F{best['end']}",
            "",
        ]
        if best.get("errors"):
            lines.append("未能全部执行    " + str(best["errors"]))
        indices = [
            i
            for i, a in enumerate(self.plan["actions"], 1)
            if self.engine.studio.expand(a)["op"] != "slow_point"
        ]
        for frame, i, dp, tick in best.get("inputs", []):
            _, kind, name, *_ = self.payload["actions"][i]
            time = f"{dp} + {tick}" if tick >= 0 else "费用不可读"
            if tick == 0:
                r = self.engine.ruler
                frames = r.matches(frame, r.plan_cycle(self.plan))
                if len(frames) > 1:
                    time += "   同显 " + r.label(frames)
            lines.append(f"{indices[i]:02}    {OPS[kind]} {name}    F{frame}    {time}")
        lines += ["", *report.get("warnings", [])]
        self.output.setPlainText("\n".join(map(str, lines)))
        self.tip.setText(str(path))
        self.replay.setVisible((path / "replay.html").is_file())
        self.folder.show()
        self.fill.setVisible(bool(best.get("inputs")) and not best.get("errors"))

    def open_replay(self):
        os.startfile(str(self.result[0] / "replay.html"))

    def apply(self):
        self.win.commit(self.engine.bridge.resolved(self.win.plan, self.result[1]))
        self.accept()


class Logs(Dialog):
    def __init__(self, window):
        super().__init__(window, "运行记录", 700)
        self.content.addWidget(label("运行记录", 16, bold=True))
        self.folders = sorted(
            [*RUNS.glob("*/run.log"), *(DATA / "local").glob("sim-*/report.json")],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        self.items = QListWidget()
        self.items.setFixedHeight(121)
        for f in self.folders:
            self.items.addItem(("实机    " if f.name == "run.log" else "预演    ") + f.parent.name)
        self.content.addWidget(self.items)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(196)
        self.content.addWidget(self.log)
        self.window_ref = window
        self.restore = button("恢复这份轴", guarded(self, self.restore_plan), "file", "accent")
        self.restore.setEnabled(False)
        self.draft = button(
            "恢复调时草稿", guarded(self, lambda: self.restore_plan(draft=True)), "file", "accent"
        )
        self.draft.hide()
        self.items.currentRowChanged.connect(self.display)
        self.items.setCurrentRow(0)
        if not self.folders:
            self.log.setPlainText("还没有运行记录。编辑和读取画面不会创建实机记录。")
        r = row()
        r.addWidget(label("记录可能包含游戏截图，分享前请核对。", 12, MUTED))
        r.addStretch()
        r.addWidget(self.draft)
        r.addWidget(self.restore)
        r.addWidget(button("打开目录", self.open_folder, "open"))
        r.addWidget(button("关闭", self.accept, kind="primary"))
        self.content.addLayout(r)

    def display(self, index):
        has_draft = index >= 0 and (self.folders[index].parent / "step-plan.json").is_file()
        self.draft.setVisible(has_draft)
        self.draft.setEnabled(not self.window_ref.job)
        self.restore.setText("恢复原轴" if has_draft else "恢复这份轴")
        self.restore.setEnabled(
            index >= 0 and not self.window_ref.job and (self.folders[index].parent / "plan.json").is_file()
        )
        if index >= 0:
            try:
                self.log.setPlainText(
                    self.folders[index].read_text(encoding="utf-8", errors="replace")[-60000:]
                )
                self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
            except OSError as exc:
                self.log.setPlainText(str(exc))

    def restore_plan(self, *, draft=False):
        window = self.window_ref
        index = self.items.currentRow()
        if index < 0 or not window.ensure_ready():
            return
        folder = self.folders[index].parent
        plan = window.engine.load(folder / ("step-plan.json" if draft else "plan.json"))
        progress = folder / "progress.json"
        cursor = read_json(progress).get("next", 0) if progress.is_file() else 0
        if type(cursor) is not int or not 0 <= cursor < len(plan["actions"]):
            cursor = 0
        window.commit(plan, cursor)
        source = "调时草稿" if draft else "执行快照"
        window.status(f"已恢复{source}，Ctrl+S 保存副本，Ctrl+Z 撤销恢复。")
        self.accept()

    def open_folder(self):
        index = self.items.currentRow()
        folder = self.folders[index].parent if index >= 0 else DATA
        os.startfile(str(folder if folder.is_dir() else DATA))


class Help(Dialog):
    def __init__(self, window):
        super().__init__(window, "操作轴 · 使用说明", 616)
        tabs = QTabWidget()
        self.content.addWidget(tabs)
        for title, text in [
            (
                "编排",
                "右键地图格子添加部署、技能或撤退，左键调整当前目标。列和行从 0 起算。选择部署步骤后点击底栏头像绑定卡片，右键头像可以添加部署。\n\n"
                "「添加」会插入到选中行之后。双击操作编辑，Ctrl+D 复制，Alt+↑ / ↓ 调序，Delete 删除，Ctrl+Z 撤销，Ctrl+Y 重做。\n\n"
                "在添加或编辑里填「操作后费用变化」，也可选中行点「费变」。扣费填负数，返费填正数，0 保持不变。只平移后面的费用时机，修改只补差额，删除会还原。跨 0 费时按相同条长换算。\n\n"
                "Ctrl+N 新建，Ctrl+O 打开操作轴或 ArkLab 报告，Ctrl+S 保存副本。F5 读取游戏。Esc 取消选点或收回浮窗。",
            ),
            (
                "手打录制",
                "按 Ctrl+R 核对关卡、基础周期和费用上限。若出现「授权并开始录制」，确认一次后会自动重开并恢复草稿。录制无需 AFA。\n\n"
                "切回 16∶9 游戏窗口，等提示条出现费用。按 F7 自检会新增一条空操作。若鼠标按下后输入数仍是 0，请检查会话授权。若有输入却没生成步骤，请核对关卡与落点。\n\n"
                "拖底栏头像到格位，再拖方向。点场上干员后点技能或撤退，也可在选中后用 E 或 Q。F7 标记其他操作，F9 结束。切到别的窗口自动挂起，不会发出游戏输入。\n\n"
                "结束后检查各步的扣费、返费、干员与时机，取消勾选多余操作。双击修正，再导入草稿。Ctrl+Z 撤销导入。更多菜单可复核本次运行中的最近一段录制。\n\n"
                "仅在点击开始后记录。满费或无回费时需补时机。负费可从头执行、局中接管或按费回放，自动按所在关卡的一半速度回费。ArkLab 外部预演不支持负费。",
            ),
            (
                "时机",
                "F1500 表示逻辑帧 1500。从开局算为游戏时间 50 秒。暂停不推进，子弹时间通常为 0.2 倍。16+6 表示当前 16 费且条内刻度为 6，常规图刻度从 0 到 29。选中行后按 ← / → 或点「−1 费」「+1 费」，每次只调整当前步骤的整费。鼠标拖动调整条内刻度。\n\n"
                "普通关卡约 30 帧回 1 费。负费时自然回费速度再减半，回到 0 后恢复。局中变速可按条长记录，如 16+20%。13s28 仅用于外部费用尺。CD59.1 表示再部署剩余 59.1 秒。\n\n"
                "原生接管用空格和 Esc 微调和选人，E 开技能，Q 撤退。「过 1 帧」限常速，双键只发一次并核对费用尺，不能保证精确推进 1 帧。\n\n"
                "原版 AFA 的逐帧操作使用 T 键。Shift+右键点格子设置子弹时间选点，点底栏恢复最右头像。\n\n"
                "费用轴允许在战斗运行或暂停时接管。原版 AFA 续打需关内暂停，遇到逻辑帧步骤会停止。",
            ),
            (
                "局中接管",
                "选择下一步，核对时机后点「进入」。每次都从手动、逐步开始。你可以先手打，助手会核对部署、技能和撤退，匹配成功才提示下一步。\n\n"
                "F1 切换逐步或连续，F2 接管或交还。逐步时每次完成一个动作就暂停交还，连续时会接着执行。等待期间用空格或 Esc 暂停，恢复游戏后接着等。想自己操作可先按 F2 交还。\n\n"
                "F3 把当前费用和刻度或条长写入下一步，也可点「改时机」输入 18+17、-1+48 或 16+25%。只改下一行。逐步模式错过目标会停下，连续接管会按费用差对齐后续目标。\n\n"
                "F4 退出助手，有修改时另存草稿。F10 只返回编辑器，可撤销或保存副本。F5 尝试过帧，F6 回到上一步，F7 确认已完成。动作中断后请先核对是否生效。\n\n"
                "在编队页用「从头执行」选择第 1 步，进入后按 F2 才会开始行动。正式战斗可能消耗理智。请先关闭其他自动操作。",
            ),
            (
                "执行",
                "仅支持国服 PC 单个 16∶9 窗口。更多 → 按费用回放可从暂停的战斗开始，支持负费，无需 AFA，结束后自动暂停。\n\n"
                "原生部署会移开遮挡卡片的光标。上排选向前检查落点，未确认选向时先核对费用和卡片，再决定是否同格重试一次。严格时机不重试。\n\n"
                "原版逐帧执行建议 100% 界面和 1 倍速。启动 AFA，W 绑定暂停选中，T / R 分别设置 165 / 30 毫秒过帧，空格暂停。编队页开始时还需要启用开局暂停。\n\n"
                "更多 → 本次会话授权可在重启助手后沿用权限到退出。原版执行默认切回前台后开始，关闭自动开始时再按 F8。F10 急停。请先演习，编队页可能开始正式战斗。",
            ),
        ]:
            body = QWidget()
            layout = column(body, 10, (4, 15, 4, 8))
            layout.addWidget(label(text, 13, MUTED, wrap=True))
            layout.addStretch()
            tabs.addTab(body, title)
        more = row()
        more.addWidget(
            button("ArkAxis 原版说明", lambda: os.startfile(str(RUNTIME / "使用说明.txt")), "open")
        )
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        for title, url in (
            ("下载 AFA", "CloudTracey/arknights-frame-assistant/releases/latest"),
            ("外部费用尺", "ZeroAd-06/ArknightsCostBarRuler/releases/tag/v2.3.2"),
        ):
            more.addWidget(
                button(title, lambda u=url: QDesktopServices.openUrl(QUrl("https://github.com/" + u)))
            )
        more.addStretch()
        more.addWidget(button("关闭", self.accept, kind="primary"))
        self.content.addLayout(more)
