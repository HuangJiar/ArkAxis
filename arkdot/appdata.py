"""Keep user plans, preferences and journals separate from the virtual environment."""

import json
import os
import tempfile
from pathlib import Path

from arkdot.distribution import DIST, ROOT as ROOT

DATA = DIST.data
PLANS = DATA / "plans"
PREFS = DATA / "settings.json"
DEFAULT_MAA = DIST.maa

# Store paths inside a movable archive relative to its data directory.
_PLAN_PATHS = ("last", "open_dir", "save_dir")
_PORTABLE = "@UserData/"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    with tempfile.NamedTemporaryFile(
        mode="w", dir=path.parent, encoding="utf-8", suffix=".tmp", delete=False
    ) as out:
        tmp = Path(out.name)
        out.write(text + "\n")
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def preferences():
    try:
        data = read_json(PREFS)
        if not isinstance(data, dict):
            return {}
        if DIST.edition == "portable":
            for key in _PLAN_PATHS:
                value = data.get(key)
                if isinstance(value, str) and value.startswith(_PORTABLE):
                    path = (DATA / value[len(_PORTABLE) :]).resolve()
                    if path.is_relative_to(DATA.resolve()):
                        data[key] = str(path)
                    else:
                        data.pop(key)
        return data
    except (OSError, ValueError):
        return {}


def remember(**changes):
    values = {**preferences(), **changes}
    if DIST.packaged and values.get("maa") and maa_root(values["maa"]) == DEFAULT_MAA:
        values.pop("maa")
    if DIST.edition == "portable":
        for key in _PLAN_PATHS:
            if not values.get(key):
                continue
            path = Path(values[key]).resolve()
            if path.is_relative_to(DATA.resolve()):
                values[key] = _PORTABLE + path.relative_to(DATA.resolve()).as_posix()
    save_json(PREFS, values)


def maa_path():
    return Path(os.environ.get("MAA_DIR") or preferences().get("maa") or DEFAULT_MAA)


def maa_root(value):
    path = Path(os.path.expandvars(str(value).strip().strip('"'))).expanduser().resolve()
    return path.parent if path.name.lower() == "resource" else path


def validate_paths(values):
    maa = maa_root(values["maa"])
    resources = maa / "resource"
    for name in (
        "recruitment.json",
        "PaddleOCR/rec/inference.onnx",
        "PaddleOCR/rec/keys.txt",
        "Arknights-Tile-Pos",
    ):
        if not (resources / name).exists():
            raise ValueError(f"MAA 目录中缺少 resource/{name}，请选择完整安装目录。")
    values["maa"] = str(maa)
    if values.get("game_data"):
        base = Path(values["game_data"])
        for sub in ("", "zh_CN/gamedata", "gamedata"):
            if (base / sub / "levels").is_dir():
                values["game_data"] = str((base / sub).resolve())
                break
        else:
            raise ValueError("关卡数据中找不到 levels 文件夹。不需要时可留空。")
    if values.get("arklab"):
        lab = Path(values["arklab"])
        if not (lab / "battle.py").is_file() or not (lab / ".venv/Scripts/python.exe").is_file():
            raise ValueError("ArkLab 目录需要 battle.py 和 .venv/Scripts/python.exe。不使用时可留空。")
        values["arklab"] = str(lab.resolve())
    return values
