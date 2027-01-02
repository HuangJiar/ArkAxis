"""Small Windows launcher for recruitment and ArkAxis."""

import argparse
import ctypes
import sys
from pathlib import Path

# Some portable Windows Python installations omit the script folder from sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    from arkdot.appdata import maa_path, maa_root

    parser = argparse.ArgumentParser(description="方舟助手 · 公招与操作轴")
    parser.add_argument("--maa-dir", type=Path, default=maa_path(), help="MAA 安装目录")
    parser.add_argument("--image", type=Path, help="在终端识别指定截图")
    parser.add_argument(
        "--session", action="store_true", help="本次打开助手时统一申请 Windows 管理员权限，退出失效"
    )
    parser.add_argument("--previous", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--handoff", help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.maa_dir = maa_root(args.maa_dir)

    if args.image:
        from arkdot.recruitment.recognition import Scanner

        pool, panels = Scanner(args.maa_dir).read_image(args.image)
        if not panels:
            print("未识别到完整的 5 个公招词条。")
            return 1
        for panel in panels:
            print("识别词条", " / ".join(pool.names[tag] for tag in panel))
            for result in pool.best(panel):
                tags = " + ".join(pool.names[tag] for tag in result.tags) or "不选词条"
                names = "、".join(f"{op.name} {op.stars}★" for op in result.operators)
                print(f"最低 {result.stars}★  {tags}  {names}")
        return 0

    if args.session:
        import win32gui

        from arkdot.session import authorized, await_previous, handoff_path, launch
        from arkdot.desktop.ball import TITLE

        if args.previous and authorized():
            if args.handoff and not handoff_path(args.handoff).is_file():
                raise ValueError("找不到切换前保存的编辑会话。")
            await_previous(args.previous)
        if win32gui.FindWindow(None, TITLE):
            ctypes.windll.user32.MessageBoxW(
                None,
                "请在已打开的助手中进入「操作轴」，从右上角的「更多」选择「本次会话授权」。已授权时无需再开。",
                "方舟助手已启动",
                0x40,
            )
            return 0
        if not authorized():
            return 0 if launch(args.maa_dir) else 1
    from arkdot.desktop.ball import run

    resume = bool(args.session and args.previous)
    return run(args.maa_dir, open_studio=resume, handoff=args.handoff if resume else None)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        if sys.stderr is not None:
            raise
        ctypes.windll.user32.MessageBoxW(None, str(exc), "方舟助手启动失败", 0x10)
        sys.exit(1)
