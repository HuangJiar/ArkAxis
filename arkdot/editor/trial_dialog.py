"""Interactive start and pause test. The editor stays at ordinary user permissions."""

import sys
from pathlib import Path

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QWidget

from arkdot.appdata import maa_path, maa_root, preferences, read_json
from arkdot.engine.live import LiveJob
from arkdot.desktop.theme import (
    MINT,
    MUTED,
    TEXT,
    WARN,
    Dialog,
    apply_theme,
    button,
    guarded,
    label,
    line,
    row,
)


class TrialDialog(Dialog):
    def __init__(self, owner, engine, request):
        super().__init__(None, "方舟助手 · 开局测试", 456)
        self.owner = owner
        self.engine = engine
        self.request = request
        self.job = None
        self.result = None
        self.content.addWidget(label("开局采样并暂停", 18, TEXT, True))
        self.content.addWidget(
            label(f"{request['kind']}    /    已识别 {len(request['members'])} 名干员", 13, MINT, True)
        )
        self.team = label("、".join(request["members"]), 13, TEXT, wrap=True)
        self.content.addWidget(self.team)
        self.content.addWidget(line())
        self.content.addWidget(
            label(
                "使用游戏中的当前编队开始一次。检测到战斗后采样约一秒，自动暂停并核对底栏。不会部署、改编队或执行编辑器里的操作轴。",
                13,
                TEXT,
                wrap=True,
            )
        )
        self.warning = label(
            "编队页没有关卡编号，请确认当前关卡。行动按游戏规则消耗理智。"
            if request["kind"] == "行动编队"
            else "编队页没有关卡编号，请确认当前关卡。演习可能消耗演习券。",
            12,
            WARN,
            wrap=True,
        )
        self.content.addWidget(self.warning)
        from arkdot.session import authorized

        permission = "本次会话已授权。" if authorized() else "一次 Windows 授权覆盖这一轮。"
        self.detail = label(permission + "保持游戏前台，F10 可急停。", 12, MUTED, wrap=True)
        self.content.addWidget(self.detail)
        self.foot = row()
        self.foot.addStretch()
        self.cancel = button("取消", self.reject)
        self.go = button(
            "开始测试" if authorized() else "授权并开始", guarded(self, self.launch), "play", "primary"
        )
        self.foot.addWidget(self.cancel)
        self.foot.addWidget(self.go)
        self.content.addLayout(self.foot)
        self.timer = QTimer(self)
        self.timer.setInterval(240)
        self.timer.timeout.connect(self.poll)
        self.overlay = QWidget(
            None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus | Qt.Tool
        )
        self.overlay.setAttribute(Qt.WA_ShowWithoutActivating)
        self.overlay.setObjectName("trialStatus")
        self.overlay.setStyleSheet("QWidget#trialStatus{background:#14171d;border:1px solid #3b424b;}")
        bar = row(12, (14, 5, 8, 5))
        self.overlay.setLayout(bar)
        self.info = label("检查游戏窗口", 12, MINT)
        self.info.setFixedWidth(228)
        bar.addWidget(self.info)
        self.stop = button("停止 · F10", self.stop_job, kind="danger")
        bar.addWidget(self.stop)

    def launch(self):
        import win32gui as gui
        import win32process

        hwnd = self.engine.pc.game()
        if (
            hwnd != self.request["window"]
            or win32process.GetWindowThreadProcessId(hwnd)[1] != self.request["pid"]
        ):
            raise RuntimeError("游戏窗口已变化，请重新读取。")
        job = LiveJob({}, self.engine.paths.RESOURCE.parent, preferences(), trial=self.request)
        self.go.setEnabled(False)
        try:
            job.launch(self.winId())
        except Exception:
            self.go.setEnabled(True)
            raise
        self.job = job
        self.showMinimized()
        if self.owner:
            self.owner.hide()
        try:
            gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        area = self.screen().availableGeometry()
        self.overlay.adjustSize()
        self.overlay.move(area.center().x() - self.overlay.width() // 2, area.top() + 6)
        self.overlay.show()
        self.timer.start()

    def stop_job(self):
        if self.job:
            self.job.stop()
            self.stop.setEnabled(False)
            self.info.setText("正在停止")

    def poll(self):
        status = self.job.poll()
        lines = self.job.status().strip().splitlines()
        text = lines[-1].partition(" s   ")[2] if lines else "校验编队"
        if status is None:
            self.info.setText(text.split(" · ")[0])
            self.info.setToolTip(text)
            return
        self.timer.stop()
        self.overlay.hide()
        job = self.job
        self.job = None
        if self.owner:
            self.owner.show()
        if status == 0:
            try:
                self.result = read_json(job.path / "trial.json")
                data = self.result
                hits = [" / ".join(x["candidates"]) for x in data["cards"]]
                self.warning.setText(
                    f"已暂停    ·    {data['dp']} 费    ·    记录 {len(data['samples'])} 个读数"
                )
                self.warning.setStyleSheet(f"color:{MINT}")
                self.detail.setText(
                    "底栏    " + "、".join(hits) if hits else "暂未读出底栏头像。可在操作轴里按 F5 重读。"
                )
            except (OSError, ValueError, KeyError) as exc:
                self.detail.setText(str(exc))
        else:
            self.detail.setText(text or "执行器已退出，请核对游戏状态。")
        self.go.hide()
        self.cancel.setText("关闭")
        self.adjustSize()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def reject(self):
        if self.job:
            self.stop_job()
            return
        self.overlay.deleteLater()
        super().reject()


def main():
    from arkdot.engine.adapter import Axis
    from arkdot.battle.trial import current_ticket
    from arkdot.desktop.theme import notice

    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app)
    try:
        engine = Axis(maa_root(maa_path()), preferences())
        request = current_ticket(engine)
    except Exception as error:
        notice(None, str(error), "未能确认编队")
        return 1
    dialog = TrialDialog(None, engine, request)
    dialog.exec()
    return 0


if __name__ == "__main__":
    sys.exit(main())
