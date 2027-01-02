"""Resolve application files and writable data for each Windows distribution."""

import json
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Distribution:
    edition: str
    version: str
    data: Path
    engine: Path
    maa: Path

    @property
    def packaged(self):
        return self.edition != "source"


def discover(root, local_app_data=None):
    marker = root / "distribution.json"
    if not marker.exists():
        return Distribution("source", "", root / ".arkdot", root / ".venv", Path(r"E:\MAA-v5.14.1-win-x64"))
    info = json.loads(marker.read_text("utf-8"))
    edition = info.get("edition")
    if info.get("product") != "ArkDot" or edition not in ("portable", "installed"):
        raise ValueError("发行版信息不完整，请重新解压或安装方舟助手。")
    if edition == "portable":
        # <folder>/ArkDot/app contains the code. Upgrades replace ArkDot only.
        data = root.parent.parent / "UserData"
    else:
        home = local_app_data or os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        data = Path(home) / "ArkDot"
    return Distribution(edition, info["version"], data, root / "engine", root / "resources" / "MAA")


DIST = discover(ROOT)
