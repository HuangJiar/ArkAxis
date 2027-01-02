"""Measure a battle HUD without interpreting spendable DP as elapsed time."""

from collections import deque
from dataclasses import dataclass
from threading import local

import cv2 as cv
import numpy as np

from arkdot.operators.catalog import rate_options

# The renderer clips the beginning of the bright line. Its uncut length is
# longer than the strip. Use the geometry shared by HUD and ArkAxis.
COMMON = (15, 20, 24, 25, 30, 33, 36, 37.5, 39, 40, 42, 45, 48, 50, 54, 60, 75, 90, 120, 150, 180)


@dataclass(frozen=True, slots=True)
class Mode:
    speed: float | None = None
    paused: bool | None = None
    aiming: bool = False

    @property
    def text(self):
        label = {0.2: "子弹时间", 1: "常速", 2: "双倍速"}.get(self.speed, "")
        if self.aiming:
            return "选择方向"
        if self.paused:
            return f"暂停 · {label}" if self.speed == 0.2 else "暂停"
        return label or "状态待核对"


def controls(crop):
    """Read the two independent glyphs. A stationary DP strip alone is not a pause."""
    g = cv.resize(crop[:, :, :3], (240, 96), interpolation=cv.INTER_AREA).min(axis=2)
    pause = g[38:69, 148:190]
    speed = g[28:79, 33:87]
    lit = int(np.count_nonzero(pause >= 175))
    middle = float(np.median(pause[8:24, 17:25]))
    right = float(np.median(pause[8:24, 27:33]))
    if 365 <= lit <= 516 and middle - right > 70:
        paused = True
    elif 548 <= lit <= 738 and right - middle > 80:
        paused = False
    else:
        # No positive evidence of pause in direction selection.
        dim = float(np.median(speed[21:30, 12:25]))
        if lit < 35 and 10 < abs(middle - right) < 134:
            if 57 < dim < 165 and 350 < (pause > 58).sum() <= 1260:
                return Mode(0.2, None, True)
            # Dragging a card dims the two bars on bright maps as well. Do
            # not classify this as an ordinary pause just because the wall is bright.
            left = float(np.median(pause[8:24, 9:13]))
            if min(left, right) - middle > 39 and 125 < right < 175 and dim >= 165:
                return Mode(0.2, False)
        return Mode()
    arrows = int(np.count_nonzero(speed[31:, :] > 177))
    total = int(np.count_nonzero(speed > 177))
    if 104 <= arrows <= 165 and 345 <= total <= 536:
        return Mode(1, paused)
    if 209 <= arrows <= 304 and 538 <= total <= 760:
        return Mode(2, paused)
    # The game cursor can cover the right arrow. Its semi-transparent edge
    # inflates the low-threshold count, so check the white cores too.
    if arrows > 304 or total > 760:
        core = int(np.count_nonzero(speed > 225))
        tips = int(np.count_nonzero(speed[31:] > 225))
        digit = int(np.count_nonzero(speed[:29, :23] > 210))
        if 198 <= tips <= 310 and 490 <= core <= 780 and digit >= 146:
            return Mode(2, paused)
        if 83 <= tips <= 181 and 310 <= core <= 560 and 77 <= digit < 146:
            return Mode(1, paused)
    if arrows <= 70 and total < 330:
        return Mode(0.2, paused)
    return Mode(None, paused)


def minus_sign(image):
    """Search for a long isolated horizontal stroke just left of the units digit."""
    h, w = image.shape[:2]
    roi = image[
        round(h * 508 / 720) : round(h * 524 / 720), round(w * 1207 / 1280) : round(w * 1240 / 1280), :3
    ]
    ratio = w / 1280
    # During aiming and bullet time the HUD can be dimmed as a whole.
    # Require local contrast instead of mistaking a dim minus for an empty tens place.
    light = roi.min(axis=2)
    if light.size == 0:
        return False
    dark, bright = int(light.min()), int(light.max())
    if bright - dark < 55:
        return False
    pixels = (light > min(230, dark + 0.78 * (bright - dark))).astype(np.uint8)
    # Digit stems, the border of a selection and a white background are not minus signs.
    n, _, boxes, _ = cv.connectedComponentsWithStats(pixels, 8)
    for x, y, width, height, area in boxes[1:n]:
        if (
            13 * ratio <= width <= 26 * ratio
            and 0 < height <= 6 * ratio
            and 4 * ratio <= y + height / 2 <= 10 * ratio
            and x < 10 * ratio
            and width >= height * 3
            and area >= width * height * 0.68
        ):
            return True
    return False


@dataclass(frozen=True, slots=True)
class Reading:
    at: float
    dp: int
    pixels: int | None
    k: float
    native: int | None
    mode: Mode
    confidence: float = 1.0
    ui_scale: float = 1.0
    capped: bool = False

    @property
    def width(self):
        return round(181 * self.k) - round(self.k)

    @property
    def length(self):
        return 180 * self.k * 1.03892

    @property
    def percent(self):
        if self.pixels is None:
            return None
        return min(99.99, round(100 * self.pixels / self.width, 2))

    def tick(self, cycle):
        if self.pixels is None:
            return None
        if cycle == 30 and self.native is not None:
            return self.native
        from recovery import native_tick

        return native_tick(self.pixels, cycle, self.k)


UI_SCALES = (1.0, 0.9, 0.8, 0.95, 0.85, 0.75)
_readers = local()


def hud_view(image, scale, *, upper=False):
    """View the native pixels at the right-hand HUD anchor, without resampling."""
    if scale == 1:
        return image
    h, w = image.shape[:2]
    height, width = round(h * scale), round(w * scale)
    return image[:height, -width:] if upper else image[-height:, -width:]


def read_hud(image):
    h, w = image.shape[:2]
    if w < 960 or abs(9 * w - 16 * h) > 16:
        return None
    if not hasattr(_readers, "hud"):
        from types import SimpleNamespace

        import hud

        _readers.hud = HudReader(SimpleNamespace(hud=hud))
    return _readers.hud.read(image, 0)


def obscured_scale(image):
    """Return the scale only when a recognizable HUD has a contaminated digit."""
    if (
        read_hud(image) is not None
        or image.shape[1] < 960
        or abs(image.shape[1] * 9 - image.shape[0] * 16) > 16
    ):
        return None
    reader = _readers.hud
    return reader.ui_scale if reader.obscured else None


def stray_glyph(crop):
    # Reader._digits drops oversized or partial components. A cursor over
    # the tens digit can leave a plausible units digit with ~99% confidence.
    digits = crop[:91, 84:]
    low, high = np.percentile(digits, [30, 97])
    mask = (digits > low + 0.62 * (high - low)).astype(np.uint8)
    boxes = cv.connectedComponentsWithStats(mask)[2][1:]
    for x, _y, w, h, area in boxes:
        if area < 94:
            continue
        if not (49 <= h <= 74 and 13 <= w <= 65 and area >= 220):
            return True
        if x + w / 2 < 50:
            return True
    return False


def max_label(crop):
    """Distinguish the centered white MAX on a solid gray rail from an obscured bar."""
    left = crop[99:105, 7:92]
    right = crop[99:105, 168:235]
    level = float(np.median(left))
    if not 75 <= level <= 183 or abs(level - float(np.median(right))) > 18:
        return False
    if left.std() > 28 or right.std() > 28:
        return False
    # During facing selection the rail and text both dim to about 60%.
    mask = crop[93:110] > level * 1.32
    if mask[:, :94].mean() > 0.025 or mask[:, 164:].mean() > 0.025:
        return False
    # All three letters must extend above the track and through its center.
    return all(
        0.20 < mask[:, x:y].mean() < 0.85 and mask[:5, x:y].sum() > 2
        for x, y in ((105, 122), (124, 137), (139, 152))
    )


def native_position(reading):
    """Represent a verified cap as an integer DP boundary for native control only."""
    if reading and reading.capped:
        from dataclasses import replace

        return replace(reading, pixels=0, native=0)
    return reading


class HudReader:
    def __init__(self, engine):
        self.hud = engine.hud
        self.reader = engine.hud.Reader(30)
        self.ui_scale = 1.0
        self.obscured = False

    def read(self, image, at):
        self.obscured = False
        h, w = image.shape[:2]
        if abs(w * 9 - h * 16) > 16 or w < 960:
            raise ValueError("录制需要宽度至少 960 像素的 16∶9 游戏客户区。")
        # Fees and speed are anchored to opposite corners. At 90% scale
        # the unscaled pause ROI can even classify two bars as a triangle.
        for scale in (self.ui_scale, *(q for q in UI_SCALES if q != self.ui_scale)):
            view = hud_view(image, scale)
            crop = self.hud.patch(view)
            digits = self.reader._digits(crop)
            if digits:
                break
        else:
            return None
        self.ui_scale = scale
        dp, confidence, white, black = digits
        if minus_sign(view):
            if not 1 <= dp <= 9:
                return None
            dp = -dp
        elif dp < 10 and stray_glyph(crop):
            self.obscured = True
            return None
        k = min(w / 1920, h / 1080) * scale
        mode = controls(image[: round(144 * k), -round(360 * k) :])
        # Measure in original client pixels before any resizing. Keep the stock
        # 30-tick reading too, so ordinary replays use the same convention.
        y = round(h - 266.5 * k)
        band = image[y - 1 : y + 2, w - round(181 * k) : w - round(k), :3]
        row = np.median(band.min(axis=2), axis=0)
        lit = row > 250
        if not lit.any() and (row[-1] <= 165 or white < 245):
            lit = row > min(150, black + (white - black) * 0.72)
        indices = np.flatnonzero(lit)
        width = int(indices[-1]) + 1 if indices.size else 0
        normalized = np.median(crop[100:105, :], axis=0) > black + (white - black) * 0.72
        n = int(normalized.sum())
        contiguous = np.count_nonzero(normalized != (np.arange(len(normalized)) < n)) <= 12
        native = round(n * 29 / len(normalized))
        if not contiguous or width - indices.size > 2 or abs(width / len(row) - n / len(normalized)) > 0.055:
            width = native = None
        capped = width is None and confidence > 0.93 and dp > 0 and max_label(crop)
        return Reading(at, dp, width, k, native, mode, confidence, scale, capped)


@dataclass(frozen=True, slots=True)
class Rate:
    base: float
    bonus: int = 0

    def period(self, negative=False):
        return self.base * (2 if negative else 1) / (1 + self.bonus / 100)


class RateProbe:
    """Fit the pixel lattice, allowing skipped transitions and an arbitrary phase.

    Pauses and repeated renders add no samples. No wall-clock time or integer
    DP deltas enter the estimate. Reset the sample set at a sign boundary.
    """

    def __init__(self, base=None):
        self.base = base
        rates = tuple(dict.fromkeys(([base] if base else []) + list(COMMON)))
        self.candidates = [Rate(x, bonus) for x in rates for bonus in (0, *rate_options())]
        self.samples = deque(maxlen=40)
        self.last_key = None
        self.fitted = None
        self.counter = 0

    def clear(self):
        self.samples.clear()
        self.fitted = None
        self.counter = 0

    def add(self, r):
        key = (r.dp < 0, r.width)
        if key != self.last_key:
            self.clear()
            self.last_key = key
        # At 2x a 30 Hz render can show exactly every other logic frame.
        # Without a separate reference this looks like a level with double
        # natural recovery. Keep a prior calibration, but do not learn from it.
        if r.mode.speed == 2:
            if self.samples:
                self.samples.clear()
                self.counter = 0
            return self.fitted
        if r.pixels is None or r.mode.paused or r.pixels < 2 or r.pixels >= r.width:
            return self.fitted
        if self.samples and self.samples[-1] == r.pixels:
            return self.fitted
        if self.samples and r.pixels < self.samples[-1]:
            if self.samples[-1] < 0.65 * r.width or r.pixels > 0.35 * r.width:
                return self.fitted
            # Residual phase after the full bar need not be the same.
            self.samples.clear()
            self.counter = 0
        self.samples.append(r.pixels)
        self.counter += 1
        if len(self.samples) >= 13 and self.counter % 4 == 1:
            fit = self.fit(self.samples, r.length, r.dp < 0)
            if fit:
                self.fitted = fit
        return self.fitted

    def fit(self, widths, length, negative=False):
        if len(widths) < 10:
            return None
        values = np.asarray(widths, float)
        periods = np.array([rate.period(negative) for rate in self.candidates])
        step = length / periods
        # For each spacing, fit an offset on the circle. Subpixel quantisation
        # can move the two extreme edges by a half pixel each.
        grid = values[None, :] / step[:, None]
        phase = np.angle(np.exp(2j * np.pi * grid).mean(axis=1)) / (2 * np.pi)
        index = np.rint(grid - phase[:, None])
        errors = (grid - index - phase[:, None]) * step[:, None]
        gaps = np.diff(index, axis=1)
        missing = np.maximum(0, gaps - 1).mean(axis=1)
        score = np.sqrt(np.mean(errors * errors, axis=1)) + 0.53 * missing
        score += np.maximum(0, np.ptp(errors, axis=1) - 1.02) * 0.35
        # Reject periods with invisible transitions or undersampled traces.
        score[(gaps.min(axis=1) < 1) | (step < 1.01) | (missing > 0.48)] = np.inf
        order = np.argsort(score, kind="stable")
        best = order[0]
        if score[best] > 0.58:
            return None
        # Distinct stage/bonus pairs can be indistinguishable at 720p.
        # Prefer a known stage, and otherwise the simplest explanation.
        near = order[score[order] <= score[best] + 0.028]
        if len(near) > 1:
            matches = [self.candidates[i] for i in near if self.candidates[i].base == self.base]
            if len(matches) == 1:
                return matches[0]
            if np.ptp(periods[near]) > 0.005 * periods[best]:
                return None
            return min((self.candidates[i] for i in near), key=lambda x: (x.base != self.base, x.bonus))
        return self.candidates[best]


class BarProgress:
    """Integrate observed strip movement in units of base natural DP cycles.

    Raw DP only selects the negative-cost rate. Deliberate pauses, refunds and
    spend never advance time. The wall clock only rejects gaps, never fills them.
    """

    def __init__(self, nominal=None):
        self.nominal = nominal
        self.segment = 0
        self.reset()

    def reset(self):
        self.segment += 1
        self.units = 0.0
        self.last = None
        self.blank = False
        self.point = None

    def observe(self, r):
        if r.pixels is None:
            self.reset()
            return
        # The renderer can hide several logical frames at the left edge.
        # Bridge a short blank only if a subsequent visible frame confirms a wrap.
        if r.pixels < 2:
            if self.last and self.last[0] < 0.7:
                self.reset()
            self.point = None
            self.blank = True
            return
        phase = min(1, (r.pixels - 1 + r.length - r.width) / r.length)
        if self.last:
            prev, old = self.last
            wrapped = prev > 0.65 and phase < 0.35
            diff = phase - prev + int(wrapped)
            # A short sampling gap is tolerated across the clipped first pixels.
            # Never guess how many full cycles have gone by.
            scale = old.mode.speed or 2
            limit = min(0.39, (self.nominal or 15) / 30 * 0.67 / scale)
            interrupted = r.at - old.at > limit and not (old.mode.paused and r.mode.paused and phase == prev)
            if self.blank:
                interrupted = not wrapped or r.at - old.at > max(
                    limit, (self.nominal or 30) * 0.105 / 30 / scale * (2 if old.dp < 0 else 1) + 0.09
                )
            if interrupted or diff < 0 or diff > 0.48 or old.width != r.width:
                self.reset()
            elif old.dp < 0 and r.dp >= 0 and wrapped:
                self.units += (1 - prev) * 2 + phase
            elif (old.dp < 0) != (r.dp < 0) and diff > 0.055:
                self.reset()
            else:
                # Two paused samples can bracket a deliberate single-step operation.
                self.units += diff * (2 if old.dp < 0 else 1)
        self.blank = False
        self.last = phase, r
        self.point = (self.segment, self.units)
