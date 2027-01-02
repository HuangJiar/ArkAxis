"""Index the pinned ArkAxis portrait sources by stable game ID and PRTS form."""

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2 as cv
import numpy as np

from arkdot.operators.catalog import by_id, canonical

# A deployable operator and a summon have the same display name in CN.
SPECIAL = {"token_10002_kalts_mon3tr": "Mon3tr(召唤物)"}


def source_id(source, ids):
    if isinstance(source, int):
        return ids[source]
    if isinstance(source, Path):
        return source.stem
    return None  # Manual signatures use their owner's chosen label.


def install(portraits):
    """Use the same index in the editor, the recorder and the execution process.

    The library stores MAA paths, skin indices and user signatures together.
    Reassign only the first two. Do not change upstream files or the user's book.
    """
    if getattr(portraits, "_forms_installed", False):
        return
    original = portraits.catalog.__wrapped__
    old_lookup = portraits.lookup
    old_resolve = portraits.resolve
    old_suggest = portraits.suggest

    @lru_cache(maxsize=1)
    def catalog():
        names = by_id()
        ids = portraits.extracted()[1]
        result = defaultdict(list)
        for title, sources in original().items():
            for source in sources:
                uid = source_id(source, ids)
                key = names.get(uid, SPECIAL.get(uid, title)) if uid else title
                result[key].append(source)
        return dict(result)

    def lookup(name):
        book = catalog()
        if name in book:
            return name
        precise = canonical(name)
        if precise in book:
            return precise
        return old_lookup(name)

    def resolve(image, name):
        scale = image_scale(image)
        if scale == 1 and not has_badge(image, scale):
            return old_resolve(image, name)
        band = card_band(portraits, image, scale)
        row = portraits.scores(band, name)
        x = int(row.argmax())
        best = float(row[x])
        row[max(0, x - 40) : x + 41] = -1
        if best < 0.70 or best - float(row.max()) < 0.09:
            nearby = [m for m in match_cards(portraits, image, scale=scale) if lookup(name) in m.choices]
        else:
            nearby = match_cards(portraits, image, (x / band.shape[1], 0.924), scale=scale)
        if len(nearby) != 1 or nearby[0].name != lookup(name):
            raise RuntimeError(f"按名部署「{name}」有歧义或未匹配，请手动绑定头像。")
        hit = nearby[0]
        portraits.signature(image, hit.point)
        return hit.point, hit.score

    def suggest(image, names):
        scale = image_scale(image)
        if scale == 1 and not has_badge(image, scale):
            return old_suggest(image, names)
        cards = match_cards(portraits, image, scale=scale)
        result = {}
        for name in dict.fromkeys(names):
            related = [c for c in cards if lookup(name) in c.choices]
            if len(related) != 1 or not related[0].name:
                continue
            hit = related[0]
            try:
                chip = portraits.signature(image, hit.point)
            except (ValueError, RuntimeError):
                continue
            result[name] = (list(hit.point), chip, hit.score)
        return {
            name: value
            for name, value in result.items()
            if not any(
                name != other and abs(value[0][0] - entry[0][0]) < 0.05 for other, entry in result.items()
            )
        }

    portraits.catalog = catalog
    portraits.lookup = lookup
    portraits.resolve = resolve
    portraits.suggest = suggest
    portraits._forms_installed = True


@dataclass(frozen=True)
class CardMatch:
    point: tuple[float, float]
    score: float
    choices: tuple[str, ...]

    @property
    def name(self):
        return self.choices[0] if len(self.choices) == 1 else ""

    @property
    def label(self):
        return " / ".join(self.choices)


def _unit_vectors(blocks):
    vectors = np.array(blocks, copy=True, order="C", dtype=np.float32).reshape(len(blocks), -1)
    vectors -= vectors.mean(axis=1, keepdims=True)
    vectors /= np.maximum(np.sqrt(np.einsum("ij,ij->i", vectors, vectors))[:, None], 1e-5)
    return vectors


class _PortraitBank:
    """Compare a coarse grid of block averages before full-resolution verification."""

    def __init__(self, portraits):
        self.catalog = portraits.catalog()
        self.names = []
        self.extra = set()
        _, _, chips = portraits.extracted()
        indices = []
        for name, sources in self.catalog.items():
            stock = [i for i in sources if isinstance(i, int)]
            if not stock or any(isinstance(x, str) for x in sources):
                self.extra.add(name)
            self.names.extend([name] * len(stock))
            indices.extend(stock)
        self.features = None
        if indices and chips.shape[1:] == (44, 55):
            patches = chips[indices, 2:42, 3:51]
            blocks = patches.reshape(len(indices), 5, 8, 6, 8).mean(axis=(2, 4), dtype=np.float32)
            self.features = _unit_vectors(blocks)
            self.faces = _unit_vectors(blocks[:, 2:, :])

    def shortlist(self, band, *, badge=False, centers=()):
        if self.features is None:
            return dict.fromkeys(self.catalog)
        blur = cv.boxFilter(band, cv.CV_32F, (8, 8), anchor=(0, 0))
        # 6 columns by 5 rows, centred on the same region as the stock templates.
        grid = np.lib.stride_tricks.sliding_window_view(blur, (33, 41))
        blocks = grid[47:55:3, 3 : band.shape[1] - 50 : 3, ::8, ::8].reshape(-1, 30)
        if not len(blocks):
            return dict.fromkeys(self.catalog)
        samples = _unit_vectors(blocks)
        scores = self.features @ np.ascontiguousarray(samples.T)
        # In the PC client a red DP diamond covers the forehead on cards
        # affordable only through a special effect. Keep the lower patch as
        # an independent way into the shortlist, never as an identity.
        if badge:
            lower = _unit_vectors(blocks[:, 12:])
            extra = self.faces @ np.ascontiguousarray(lower.T)
            extra[extra < 0.817] = -1
            np.maximum(scores, extra - 0.028, out=scores)
        # Retain the best identities in each horizontal region, including ties.
        width = scores.shape[1] // 3
        scores = scores.reshape(len(self.names), 3, width).max(axis=1)
        found = defaultdict(set)
        if badge:
            # A high response from an adjacent portrait must not evict the
            # strongest local response, especially in a row of similar skins.
            for cx in centers:
                x = round((cx - 27) / 3)
                if not 0 <= x < width:
                    continue
                local = scores[:, max(0, x - 1) : x + 2].max(axis=1)
                cutoff = max(0.828, local.max() - 0.054)
                for i in np.flatnonzero(local >= cutoff):
                    found[self.names[i]].add(cx)
        for x in range(0, width, 22):
            region = scores[:, x : x + 22]
            quality = region.max(axis=1)
            idx = np.argpartition(quality, -min(9, len(quality)))[-9:]
            cutoff = max(0.58, min(0.78, quality[idx].max() - 0.18))
            for i in idx:
                if quality[i] >= cutoff:
                    found[self.names[i]].add(27 + 3 * (x + int(region[i].argmax())))
        return {**found, **dict.fromkeys(self.extra)}


def portrait_bank(portraits):
    bank = getattr(portraits, "_arkdot_portraits", None)
    if not bank or bank.catalog is not portraits.catalog():
        bank = portraits._arkdot_portraits = _PortraitBank(portraits)
    return bank


def _small_frame_score(portraits, band, name, center, raw, *, badge=False):
    """Recover fine-lined faces after a small client has lost fine detail.

    A near miss must independently match the low-frequency interior. The raw
    threshold and the full-resolution matcher stay unchanged in larger windows.
    """
    if not 0.70 <= raw < 0.86 or center < 27 or center + 28 > band.shape[1]:
        return raw
    region = band[45:96, center - 27 : center + 28]
    smooth = cv.GaussianBlur(region, (5, 5), 1.18)[2:-2, 2:-2]
    for source in portraits.catalog().get(name, ()):
        if not isinstance(source, int):
            continue
        template = portraits.template(source)
        # An unavailable card can have a moving, partially darkened border.
        # Check two overlapping interior patches at the same y position.
        upper = cv.matchTemplate(region[:, 7:48], template[3:35, 7:48], cv.TM_CCOEFF_NORMED)[3:11, 0]
        lower = cv.matchTemplate(region[:, 8:47], template[12:42, 8:47], cv.TM_CCOEFF_NORMED)[12:20, 0]
        both = float(np.minimum(upper, lower).max())
        if both >= 0.91 and max(float(upper.max()), float(lower.max())) >= 0.94:
            return min(0.902, both - 0.045)
        if badge:
            # The whole lower face AND both narrow edges above it must line
            # up at the same offset. A good match on hair alone is unsafe.
            face = cv.matchTemplate(region[:, 4:51], template[17:41, 4:51], cv.TM_CCOEFF_NORMED)[17:25, 0]
            if face.max() >= 0.927:
                left = cv.matchTemplate(region[:, 4:15], template[3:28, 4:15], cv.TM_CCOEFF_NORMED)[3:11, 0]
                right = cv.matchTemplate(region[:, 40:51], template[3:28, 40:51], cv.TM_CCOEFF_NORMED)[3:11, 0]
                good = (face >= 0.927) & (left > 0.79) & (right > 0.79) & (left + right > 1.70)
                if good.any():
                    return min(0.903, float(face[good].max()) - 0.058)
        if raw < 0.775:
            continue
        model = cv.GaussianBlur(template, (5, 5), 1.18)[3:-3, 3:-3]
        score = float(cv.matchTemplate(smooth, model, cv.TM_CCOEFF_NORMED).max())
        if score >= 0.932:
            return min(0.905, score - 0.07)
    return raw


def badge_centers(image, scale, width):
    h = image.shape[0]
    top = image[round(h * (1 - 0.128 * scale)) : round(h * (1 - 0.105 * scale)), ::2, :3]
    if not top.size:
        return []
    b, g, r = cv.split(top)
    raw = ((r > 134) & (g < 93) & (b < 108)).astype(np.uint8)
    if raw.sum() < 8:
        return []
    k = max(2, round(top.shape[1] * 0.006))
    joined = cv.morphologyEx(raw, cv.MORPH_CLOSE, np.ones((3, k | 1), np.uint8))
    rects = cv.connectedComponentsWithStats(joined)[2][1:]
    return [
        round((x + w / 2) * width / top.shape[1])
        for x, y, w, h, a in rects
        if a >= 8 and top.shape[1] * 0.004 < w < top.shape[1] * 0.055
    ]


def has_badge(image, scale):
    return bool(badge_centers(image, scale, 960))


def covered_score(portraits, band, name, center):
    """Last resort for a dark face where the bright badge dominates contrast."""
    if center < 27 or center + 28 > band.shape[1]:
        return 0.0
    region = band[45:96, center - 27 : center + 28]
    for src in portraits.catalog().get(name, ()):
        if not isinstance(src, int):
            continue
        template = portraits.template(src)
        lower = cv.matchTemplate(region[:, 4:51], template[17:41, 4:51], cv.TM_CCOEFF_NORMED)[17:25, 0]
        if lower.max() < 0.957:
            continue
        left = cv.matchTemplate(region[:, 4:15], template[3:28, 4:15], cv.TM_CCOEFF_NORMED)[3:11, 0]
        right = cv.matchTemplate(region[:, 40:51], template[3:28, 40:51], cv.TM_CCOEFF_NORMED)[3:11, 0]
        if ((lower >= 0.957) & (left > 0.917) & (right > 0.917)).any():
            return 0.88
    return 0.0


def image_scale(image):
    from arkdot.battle.clock import read_hud

    sample = read_hud(image)
    return sample.ui_scale if sample else 1.0


def card_band(portraits, image, scale):
    if scale == 1:
        return portraits.strip(image)
    height = round(image.shape[0] * 0.2 * scale)
    local = cv.resize(image[-height:], (round(960 / scale), 108), interpolation=cv.INTER_AREA)
    return cv.cvtColor(local, cv.COLOR_BGR2GRAY)


def match_cards(portraits, image, point=None, *, scale=None):
    """Score every appearance once, including units absent from a specific plan.

    Merge only appearances that share an ID. Different forms with near-identical
    portraits stay as explicit alternatives instead of silently picking one.
    """
    if scale is None:
        scale = image_scale(image)
    band = card_band(portraits, image, scale)
    width = band.shape[1]
    if point is None:
        left, right = 0, width
    else:
        x = max(0, min(width - 1, round(point[0] * width)))
        left, right = max(0, x - 54), min(width, x + 55)
        band = band[:, left:right]
    if band.shape[1] < 55 or band.std() < 4:
        return []
    peaks = []
    centers = [cx - left for cx in badge_centers(image, scale, width) if left <= cx < right]
    badge = bool(centers)
    covered = set()
    candidates = portrait_bank(portraits).shortlist(band, badge=badge, centers=centers)

    def add_peak(name, center, score):
        if badge and 0.47 <= score < 0.70:
            covered.add((name, center))
        if badge or image.shape[1] < 960 or scale != 1:
            score = _small_frame_score(portraits, band, name, center, score, badge=badge)
        if score >= 0.79:
            peaks.append((float(score), name, center + left))

    for name, centers in candidates.items():
        if point is not None:
            scores = portraits.scores(band, name)
            lo, hi = max(0, x - left - 27), min(len(scores), x - left + 28)
            cx = lo + int(scores[lo:hi].argmax())
            add_peak(name, cx, scores[cx])
        elif centers:
            for midpoint in centers:
                lo = max(0, midpoint - 37)
                hi = min(band.shape[1], midpoint + 38)
                scores = portraits.scores(band[:, lo:hi], name)
                cx = int(scores.argmax())
                add_peak(name, lo + cx, scores[cx])
        else:
            scores = portraits.scores(band, name)
            while True:
                cx = int(scores.argmax())
                value = float(scores[cx])
                if value < 0.79:
                    break
                peaks.append((value, name, cx))
                scores[max(0, cx - 40) : cx + 41] = -1
    strong = [cx for score, _, cx in peaks if score >= 0.86]
    for name, cx in covered:
        if any(abs(x - cx - left) <= 40 for x in strong):
            continue
        score = covered_score(portraits, band, name, cx)
        if score:
            peaks.append((score, name, cx + left))
    result = []
    peaks.sort(reverse=True)
    while peaks:
        best, _, center = peaks[0]
        if best < 0.86:
            break
        near = [
            name
            for score, name, cx in peaks
            if (point is not None or abs(cx - center) <= 40) and best - score < 0.065
        ]
        result.append(
            CardMatch((round(center / width, 5), round(1 - 0.076 * scale, 5)), best, tuple(dict.fromkeys(near)))
        )
        if point is not None:
            break
        peaks = [p for p in peaks if abs(p[2] - center) > 40]
    return sorted(result, key=lambda c: c.point[0])
