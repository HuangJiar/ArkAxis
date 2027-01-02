"""One interactive Windows elevation request per desktop session, valid until exit."""

import ctypes
import re
import subprocess
import sys
import time
import uuid
from dataclasses import asdict
from pathlib import Path

from arkdot.appdata import DATA, ROOT, read_json, save_json


def authorized():
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def recording_permission(hwnd):
    """A readable game surface does not imply access to its foreground input."""
    if authorized():
        return ""
    import pywintypes
    import win32api
    import win32process
    import win32security

    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    try:
        process = win32api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        try:
            token = win32security.OpenProcessToken(process, 8)  # TOKEN_QUERY
            try:
                elevated = win32security.GetTokenInformation(token, win32security.TokenElevation)
            finally:
                token.Close()
        finally:
            process.Close()
    except pywintypes.error as exc:
        if exc.winerror == 5:
            return "Windows 拒绝查询游戏权限，普通模式可能收不到鼠标和 F9。"
        raise
    return "游戏以管理员权限运行，普通模式可能收不到鼠标和 F9。" if elevated else ""


def launch(maa_dir, *, previous=0, handoff=None):
    """Ask Windows to elevate only the same local assistant, with fixed launcher arguments."""
    import pywintypes
    import win32con
    from win32com.shell import shell

    args = ["-I", "-B", "-X", "utf8", str(ROOT / "main.py"), "--elevated-child", "--maa-dir", str(maa_dir)]
    if previous:
        args.extend(["--previous", str(int(previous))])
        if handoff:
            args.extend(["--handoff", handoff])
    try:
        result = shell.ShellExecuteEx(
            hwnd=int(previous),
            lpVerb="runas",
            lpFile=str(Path(sys.executable).with_name("pythonw.exe")),
            lpParameters=subprocess.list2cmdline(args),
            lpDirectory=str(ROOT),
            nShow=win32con.SW_SHOWNORMAL,
        )
        return bool(result)
    except pywintypes.error as exc:
        if exc.winerror == 1223:
            return False
        raise


def await_previous(previous):
    """Never close an unrelated window or discard edits from the new process."""
    import win32gui

    from arkdot.desktop.ball import TITLE

    stop = time.monotonic() + 15
    while win32gui.IsWindow(previous) and win32gui.GetWindowText(previous) == TITLE:
        if time.monotonic() >= stop:
            raise RuntimeError("原助手尚未退出，已取消切换。")
        time.sleep(0.05)


def handoff_path(key):
    if not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("无效的会话编号。")
    return DATA / "session" / (key + ".json")


def restart_editor(window, options=None, *, assist=None):
    """Save only editable data while switching privilege. Never start execution."""
    key = uuid.uuid4().hex
    path = handoff_path(key)
    state = {
        "plan": window.plan,
        "path": str(window.path) if window.path else None,
        "saved": window.saved,
        "index": window.index,
        "undo": window.undo_stack,
        "redo": window.redo_stack,
        "stage": window.recognized_stage,
        "record": asdict(options) if options else None,
        "assist": assist,
    }
    if window.last_take:
        from dataclasses import replace

        # Preserve the previous editable review without persisting screen images.
        take = window.last_take
        state["review"] = asdict(replace(take, rows=[replace(r, card=None) for r in take.rows]))
    save_json(path, state)
    started = False
    try:
        started = launch(window.ball.maa_dir, previous=int(window.ball.winId()), handoff=key)
        return started
    finally:
        if not started:
            path.unlink(missing_ok=True)


def restore_editor(window, key):
    from arkdot.battle.clock import Rate
    from arkdot.recording.gestures import Options, ReviewRow, Take

    path = handoff_path(key)
    state = read_json(path)
    options = Options(**state["record"]) if state.get("record") else None
    window.path = Path(state["path"]) if state["path"] else None
    window.saved = state["saved"]
    window.undo_stack = state["undo"]
    window.redo_stack = state["redo"]
    window.recognized_stage = state["stage"]
    if review := state.get("review"):
        review["options"] = Options(**review["options"])
        review["rates"] = tuple(Rate(**r) for r in review["rates"])
        review["rows"] = [ReviewRow(**r) for r in review["rows"]]
        window.last_take = Take(**review)
    window.replace(state["plan"], state["index"])
    path.unlink(missing_ok=True)
    return options or state.get("assist")
