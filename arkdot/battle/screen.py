"""Read the PC stage details and squad screens without interacting with the game."""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, replace
from functools import lru_cache

import cv2 as cv
import numpy as np

from arkdot.operators.catalog import normalize, roster


@dataclass(frozen=True)
class PreBattle:
    kind: str
    code: str = ""
    name: str = ""
    members: tuple[str, ...] = ()

    @property
    def description(self):
        if self.code:
            return f"关卡选择  ·  {self.code}  {self.name}  ·  进入战斗后开始读费"
        if self.members:
            return f"{self.kind}  ·  识别到 {len(self.members)} 名干员  ·  请核对关卡"
        return f"{self.kind}  ·  请核对关卡，进入战斗后开始读费"


@lru_cache(maxsize=1)
def _scanner(root):
    from arkdot.recruitment.recognition import Scanner

    model = Scanner(root)
    model.warm_up()
    return model


def _lines(root, crops):
    # Use proportionally resized lines padded to one common width.
    model = _scanner(root)
    batch = np.zeros((len(crops), 3, 48, 240), np.float32)
    for index, crop in enumerate(crops):
        width = max(1, min(240, round(crop.shape[1] * 48 / crop.shape[0])))
        batch[index, :, :, :width] = cv.resize(crop[:, :, :3], (width, 48)).transpose(2, 0, 1) / 127.5 - 1
    results = model.session.run(None, {model.input_name: batch})[0]
    for result in results:
        tokens = result.argmax(1)
        keep = (tokens != 0) & np.r_[True, tokens[1:] != tokens[:-1]]
        if not keep.any() or result[keep, tokens[keep]].mean() < 0.80:
            yield ""
        else:
            raw = "".join(model.characters[i] for i in tokens[keep])
            yield "".join(unicodedata.normalize("NFKC", raw).split()).strip(".·•。")


def level_from_text(engine, texts, titles):
    candidates = {}
    for original in texts:
        cleaned = re.sub(r"^(?:OPERATION|OPERA[TI1]+ON)", "", original.upper())
        code = cleaned.strip("·.-").replace("—", "-").replace("–", "-")
        if len(code) < 2 or code not in engine.plan.codes():
            continue
        try:
            level = engine.plan.level(code)
        except (ValueError, OSError, KeyError):
            continue
        name = level["name"]
        # A lone OCR result can confuse O, 0 and D. Require an independent
        # match on title or a second, different crop of the same stage code.
        candidates[code] = (name, candidates.get(code, ("", 0))[1] + 1)
    by_title = [code for code, (name, _) in candidates.items() if name and "".join(name.split()) in titles]
    if len(by_title) == 1:
        code = by_title[0]
    elif len(candidates) == 1 and not any(titles) and next(iter(candidates.values()))[1] > 1:
        code = next(iter(candidates))
    else:
        return None
    return PreBattle("关卡选择", code, candidates[code][0])


@lru_cache(maxsize=2)
def _start_templates(root):
    folder = root / "template" / "Battle" / "StartButton"
    models = []
    for kind in ("Normal", "Exercise", "Adverse", "Raid", "Trials", "TrialsRaid"):
        path = folder / f"BattleStart{kind}.png"
        if not path.is_file():
            continue
        source = cv.imdecode(np.fromfile(str(path), np.uint8), cv.IMREAD_COLOR)
        if source is None:
            continue
        for scale in (0.90, 1.0, 0.85, 0.95, 0.80, 1.05):
            template = cv.resize(source, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
            models.append((kind, scale, template))
    return models


def squad_layout(root, image):
    """Find the formation marker at common PC UI scales. Never used as an input target."""
    scaled = cv.resize(image[:, :, :3], (1280, 720), interpolation=cv.INTER_AREA)
    roi = scaled[280:708, 896:1250]
    # Skip matching large templates on unrelated screens.
    b, _, r = cv.split(roi)
    if np.mean(cv.absdiff(b, r) > 55) < 0.085:
        return None
    best = None
    for kind, scale, template in _start_templates(root):
        h, w = template.shape[:2]
        if h > roi.shape[0] or w > roi.shape[1]:
            continue
        _, score, _, (x, y) = cv.minMaxLoc(cv.matchTemplate(roi, template, cv.TM_CCOEFF_NORMED))
        if score < 0.87 or (best and score <= best[0]):
            continue
        blue, _, red, _ = cv.mean(roi[y : y + h, x : x + w])
        practice = kind == "Exercise"
        if (blue - red if practice else red - blue) < 35:
            continue
        best = (score, practice, scale, (896 + x + w / 2) * 1.5, (280 + y + h / 2) * 1.5)
        if score >= 0.977:
            break
    return best


ROLES = {
    "Caster": "术师",
    "Medic": "医疗",
    "Pioneer": "先锋",
    "Warrior": "近卫",
    "Tank": "重装",
    "Support": "辅助",
    "Special": "特种",
    "Sniper": "狙击",
}


@lru_cache(maxsize=2)
def _roles(root):
    icons = []
    for role, title in ROLES.items():
        path = root / "template" / "Battle" / "OperRole" / f"BattleOperRole{role}.png"
        if not path.is_file():
            continue
        src = cv.imdecode(np.fromfile(str(path), np.uint8), cv.IMREAD_GRAYSCALE)
        if src is None:
            continue
        icons.append(
            (title, tuple(cv.resize(255 - src, None, fx=s, fy=s) for s in (1.2, 1.25, 1.30, 1.35, 1.40)))
        )
    return icons


def squad_role(root, patch):
    if not patch.size:
        return ""
    gray = cv.cvtColor(cv.resize(patch, (46, 45)), cv.COLOR_BGR2GRAY)
    scores = sorted(
        (
            (max(float(cv.matchTemplate(gray, t, cv.TM_CCOEFF_NORMED).max()) for t in variants), role)
            for role, variants in _roles(root)
        ),
        reverse=True,
    )
    if len(scores) < 2 or scores[0][0] < 0.686 or scores[0][0] - scores[1][0] < 0.049:
        return ""
    return scores[0][1]


@lru_cache(maxsize=1)
def _display_names():
    names = {}
    for title in roster()[0]:
        names.setdefault(normalize(title.split("(")[0]), []).append(title)
    return names


def squad_name(votes, role):
    """Do not silently assign a profession or resolve indistinguishable event variants."""
    known = roster()[0]
    names = _display_names()
    counts = Counter(normalize(text) for text in votes if text and normalize(text) in names)
    if not counts:
        return ""
    text, total = counts.most_common(1)[0]
    if total < 2:
        return ""
    if len(names[text]) == 1:
        return names[text][0]
    matches = [n for n in names[text] if role and known[n]["profession"] == role]
    return matches[0] if len(matches) == 1 else ""


def squad_members(root, image, layout):
    _, _, scale, cx, cy = layout
    h, w = image.shape[:2]
    zoom = scale / 0.90

    def crop(x, y, r, b):
        def col(n):
            return max(0, min(w, round((cx + (n - 1587) * zoom) * w / 1920)))

        def row(n):
            return max(0, min(h, round((cy + (n - 737.25) * zoom) * h / 1080)))

        return image[row(y) : row(b), col(x) : col(r), :3]

    patches = []
    icons = []
    for dy in (0, 390):
        for i in range(6):
            dx = round(i * 208.8)
            icons.append(crop(240 + dx, 159 + dy, 286 + dx, 204 + dy))
            for left, top, right, bottom in ((240, 495, 415, 529), (245, 494, 414, 528), (254, 493, 412, 530)):
                p = crop(left + dx, top + dy, right + dx, bottom + dy)
                patches.append(p if p.size else np.zeros((34, 175, 3), np.uint8))
    texts = list(_lines(root.parent, patches))
    result = []
    for i, icon in enumerate(icons):
        group = texts[3 * i : 3 * i + 3]
        if not any(group):
            continue
        name = squad_name(group, "")
        if not name and any(len(_display_names().get(normalize(s), ())) > 1 for s in group):
            name = squad_name(group, squad_role(root, icon))
        if name and name not in result:
            result.append(name)
    return tuple(result)


def confirm_squad(first, second):
    """A moving cursor or an effect on a card must not switch the selected name."""
    if not second or second.kind != first.kind:
        return replace(first, members=())
    return replace(first, members=tuple(n for n in first.members if n in second.members))


def panel_patches(image, scale):
    """Only retain two tiny text lines from an active deployment gesture."""
    h, w = image.shape[:2]
    zoom = scale / 0.9

    def crop(x, y, u, v):
        def col(a):
            return round(a * zoom * w / 1920)

        def row(a):
            return round((540 + (a - 540) * zoom) * h / 1080)

        return image[row(y) : row(v), col(x) : col(u), :3].copy()

    return crop(11, 302, 310, 345), crop(118, 606, 412, 647)


def panel_identity(root, patches):
    """Require agreement between the exact operator label and one of its skills."""
    if not patches or any(not p.size or p.std() < 6 for p in patches):
        return "", None
    title, skill = _lines(root, patches)

    def clean(text):
        return normalize(text).strip(".·。")

    if not title or not skill:
        return "", None
    found = [
        (name, i)
        for name in _display_names().get(normalize(title), ())
        for i, info in enumerate(roster()[0][name]["skills"], 1)
        if clean(info["name"]) == clean(skill)
    ]
    return found[0] if len(found) == 1 else ("", None)


def prebattle(engine, image):
    """Only the stage detail panel identifies a level. A squad button is not a level."""
    from runner import squad_button

    h, w = image.shape[:2]
    if w < 640 or abs(9 * w - 16 * h) > 24:
        return None

    def crop(x, y, ex, ey):
        return image[round(y * h / 1080) : round(ey * h / 1080), round(x * w / 1920) : round(ex * w / 1920), :3]

    button = crop(1595, 957, 1866, 1020)
    b, g, r = cv.split(button)
    if np.mean((b > 110) & (g > 60) & (r < 92)) > 0.30:
        line1, line2, title, title2, label = _lines(
            engine.paths.RESOURCE.parent,
            [
                crop(1320, 99, 1732, 153),
                crop(1430, 96, 1720, 156),
                crop(1325, 145, 1775, 211),
                crop(1338, 146, 1558, 202),
                crop(1702, 963, 1858, 1016),
            ],
        )
        # Filled stars can trail the code. Keep only the leading identifier.
        lines = []
        for s in (line1, line2):
            m = re.match(r"[A-Za-z0-9\-—–]+", s)
            if m:
                lines.append(m[0])
        if "开始行动" in label:
            return level_from_text(engine, lines, [title, title2]) or PreBattle("关卡选择")
    layout = squad_layout(engine.paths.RESOURCE, image)
    if layout:
        members = squad_members(engine.paths.RESOURCE, image, layout)
        return PreBattle("演习编队" if layout[1] else "行动编队", members=members)
    squad = squad_button(image[:, :, :3])
    if squad:
        return PreBattle("演习编队" if squad[0] else "行动编队")
    return None
