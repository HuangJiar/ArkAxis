"""Locate the recruitment buttons before running MAA's text recognizer."""

import ctypes
import hashlib
import os
import unicodedata
from collections import OrderedDict
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

import cv2
import mss
import numpy as np
import onnxruntime as ort

from arkdot.recruitment.pool import Recruitment

Box = tuple[int, int, int, int]


@dataclass(frozen=True)
class Panel:
    tags: tuple[str, ...]
    bounds: Box


def game_client() -> Box | None:
    """Read the PC client's current screen bounds without bringing it to the front."""
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = wintypes.HWND
    window = wintypes.HWND(user32.FindWindowW(None, "明日方舟"))
    if not window or not user32.IsWindowVisible(window) or user32.IsIconic(window):
        return None
    origin = wintypes.POINT()
    rect = wintypes.RECT()
    if not user32.GetClientRect(window, ctypes.byref(rect)):
        return None
    if not user32.ClientToScreen(window, ctypes.byref(origin)):
        return None
    return origin.x, origin.y, rect.right, rect.bottom


def capture_screen():
    with mss.mss() as desktop:
        bounds = desktop.monitors[0]
        client = game_client()
        return np.asarray(desktop.grab(bounds)), bounds, client


def capture_client():
    """Retry the game surface if the desktop compositor supplied a blank or obscured frame."""
    import win32gui as gui
    from mss.windows import BITMAPINFO, BITMAPINFOHEADER, SRCCOPY

    window = gui.FindWindow(None, "明日方舟")
    if not window or not gui.IsWindowVisible(window) or gui.IsIconic(window):
        return None
    left, top = gui.ClientToScreen(window, (0, 0))
    _, _, width, height = gui.GetClientRect(window)
    if not width or not height:
        return None
    info = BITMAPINFO()
    info.bmiHeader = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32)
    bits = ctypes.c_void_p()
    gdi = ctypes.WinDLL("gdi32")
    gdi.CreateDIBSection.restype = wintypes.HBITMAP
    src = gui.GetDC(window)
    dst = bitmap = old = None
    try:
        dst = gui.CreateCompatibleDC(src)
        bitmap = gdi.CreateDIBSection(wintypes.HDC(src), ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        if not bitmap or not bits.value:
            return None
        old = gui.SelectObject(dst, bitmap)
        gui.BitBlt(dst, 0, 0, width, height, src, 0, 0, SRCCOPY)
        gdi.GdiFlush()
        raw = (ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)
        image = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 4).copy()
        return image, {"left": left, "top": top}, None
    finally:
        if old:
            gui.SelectObject(dst, old)
        if bitmap:
            gui.DeleteObject(bitmap)
        if dst:
            gui.DeleteDC(dst)
        gui.ReleaseDC(window, src)


def button_boxes(frame: np.ndarray) -> list[Box]:
    """Find dark, blue and gold buttons against the light recruitment panel."""
    # Use a reduced mask for large desktops. OCR always uses the original pixels.
    scale = 2 if frame.shape[0] >= 1400 or frame.shape[1] >= 2400 else 1
    small = frame
    if scale == 2:
        small = cv2.resize(frame, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_NEAREST)
    mask = cv2.inRange(small, (100, 100, 100, 0), (255, 255, 255, 255))
    contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if w * scale < 40 or not 2.2 <= w / h <= 4.1:
            continue
        if cv2.contourArea(contour) < 0.76 * w * h:
            continue
        # The white contour encloses the button by one pixel on each side.
        boxes.append(((x + 1) * scale, (y + 1) * scale, (w - 2) * scale, (h - 2) * scale))
    return boxes


def grid_candidates(anchor: Box, boxes: list[Box]):
    """Measure the pitch from a pair of upper buttons and the gap from the lower row."""
    x, y, w, h = anchor
    nearby = [
        box
        for box in boxes
        if abs(box[0] - x) <= 3.3 * w and abs(box[2] - w) <= 0.18 * w and abs(box[3] - h) <= 0.30 * h
    ]
    top = [box for box in nearby if abs(box[1] - y) <= 0.30 * h]
    bottom = [box for box in nearby if 1.02 * h <= box[1] - y <= 2.45 * h]
    if not bottom or len(top) < 2 or len(top) + len(bottom) < 4:
        return

    for partner in top:
        distance = partner[0] - x
        # A missing middle border leaves two column intervals between the visible buttons.
        intervals = 2 if distance > 1.8 * w else 1
        pitch = distance / intervals
        if not 0.94 * w <= pitch <= 1.62 * w:
            continue
        for start_col in range(3 - intervals):
            origin = x - start_col * pitch
            slots = []
            # The lower pair can be offset slightly relative to the three upper buttons.
            for row, count, tolerance in ((top, 3, 0.22), (bottom, 2, 0.34)):
                for col in range(count):
                    expected = origin + col * pitch
                    hit = min(row, key=lambda b: abs(b[0] - expected))
                    slots.append(hit if abs(hit[0] - expected) <= tolerance * pitch else None)
            if slots.count(None) > 1:
                continue
            if all(slots[3:]) and abs(slots[3][1] - slots[4][1]) > 0.30 * h:
                continue
            # Prefer five observed boxes to any reconstruction of a missing edge.
            matches = frozenset(box for box in slots if box)
            if None in slots:
                index = slots.index(None)
                if index < 3:
                    slots[index] = (round(origin + index * pitch), y, w, h)
                else:
                    other, offset = (slots[4], -pitch) if index == 3 else (slots[3], pitch)
                    slots[index] = (round(other[0] + offset), other[1], w, h)
            yield matches, slots


def find_grids(boxes: list[Box]) -> list[list[Box]]:
    candidates = [grid for anchor in boxes for grid in grid_candidates(anchor, boxes)]
    grids = []
    claimed = set()
    for matches, grid in sorted(candidates, key=lambda pair: -len(pair[0])):
        if claimed.isdisjoint(matches):
            grids.append(grid)
            claimed.update(matches)
    return sorted(grids, key=lambda grid: (grid[0][1], grid[0][0]))


class Scanner:
    def __init__(self, maa_dir: Path):
        self.resources = maa_dir / "resource"
        self.session: ort.InferenceSession | None = None
        self._pool = None
        self._stamp = None
        # Only remember fingerprints and valid words, never pixels or positions.
        self._words: OrderedDict[bytes, str] = OrderedDict()

    def load_pool(self) -> Recruitment:
        path = self.resources / "recruitment.json"
        try:
            stat = path.stat()
        except FileNotFoundError as exc:
            raise FileNotFoundError(f"找不到 MAA 的招募库。请检查安装目录。\n{path}") from exc
        stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        if self._pool is None or stamp != self._stamp:
            self._pool = Recruitment.from_file(path)
            self._stamp = stamp
            self._words.clear()
        return self._pool

    def warm_up(self) -> None:
        if self.session is not None:
            return
        rec = self.resources / "PaddleOCR" / "rec"
        model = rec / "inference.onnx"
        dictionary = rec / "keys.txt"
        for path in (model, dictionary):
            if not path.is_file():
                raise FileNotFoundError(f"找不到 MAA 的 OCR 文件。\n{path}")
        with dictionary.open(encoding="utf-8-sig") as keys:
            self.characters = [""] + [line.rstrip("\n") for line in keys] + [" "]

        options = ort.SessionOptions()
        options.intra_op_num_threads = min(8, max(1, (os.cpu_count() or 1) // 2))
        options.inter_op_num_threads = 1
        # Clicks are occasional. Let workers sleep between kernels so a game
        # sharing the machine has CPU time for its own rendering.
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        session = ort.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
        self.input_name = session.get_inputs()[0].name
        # Use a blank batch to initialise the convolution kernels before the first click.
        output = session.run(None, {self.input_name: np.zeros((5, 3, 48, 152), np.float32)})[0]
        if output.shape[-1] != len(self.characters):
            raise ValueError("MAA 的识别模型和字典版本不匹配，请更新 MAA 资源。")
        self.session = session

    def read_tags(self, crops: list[np.ndarray], names: dict[str, str], tight: bool) -> list[str | None]:
        # PaddleOCR expects BGR, normalised to [-1, 1], height 48.
        width = 224 if tight else 152
        batch = np.empty((len(crops), 3, 48, width), dtype=np.uint8)
        results = [None] * len(crops)
        pending = []
        for i, crop in enumerate(crops):
            if tight:
                h = crop.shape[0]
                margin = round(h * 0.16)
                crop = crop[margin : h - margin]
            resized = cv2.resize(crop, (width, 48))
            target = batch[len(pending)]
            target[:] = resized[:, :, :3].transpose(2, 0, 1)
            # Exact equality on the same pixels the network would see. Moving
            # the game window is free, even a one-pixel text change gets OCR.
            key = hashlib.blake2b(target, digest_size=16).digest()
            known = self._words.get(key)
            if known in names:
                self._words.move_to_end(key)
                results[i] = names[known]
            else:
                pending.append((i, key))
        if not pending:
            return results
        inputs = batch[: len(pending)].astype(np.float32)
        inputs /= 127.5
        inputs -= 1
        self.warm_up()
        predictions = self.session.run(None, {self.input_name: inputs})[0]
        for (i, key), prediction in zip(pending, predictions, strict=True):
            # CTC decoding skips blanks and collapses adjacent identical tokens.
            tokens = prediction.argmax(axis=1)
            keep = (tokens != 0) & np.r_[True, tokens[1:] != tokens[:-1]]
            if not keep.any():
                continue
            confidence = prediction[keep, tokens[keep]].mean()
            if confidence < 0.65:
                continue
            text = "".join(self.characters[token] for token in tokens[keep])
            normalized = "".join(unicodedata.normalize("NFKC", text).split())
            # The game animates small particles over buttons, sometimes read as dots.
            word = normalized.strip("·.。•")
            results[i] = names.get(word)
            if results[i] is not None and confidence >= 0.88:
                self._words[key] = word
                if len(self._words) > 96:
                    self._words.popitem(last=False)
        return results

    def locate(self, frame: np.ndarray, pool: Recruitment, offset=(0, 0)) -> list[Panel]:
        names = {name: tag for tag, name in pool.names.items()}
        height, width = frame.shape[:2]
        panels = []
        for grid in find_grids(button_boxes(frame)):
            if any(x < 0 or y < 0 or x + w > width or y + h > height for x, y, w, h in grid):
                continue
            crops = [frame[y : y + h, x : x + w] for x, y, w, h in grid]
            tags = self.read_tags(crops, names, tight=False)
            missing = [i for i, tag in enumerate(tags) if tag is None or tags.count(tag) > 1]
            if missing and any(tags):
                retry = self.read_tags([crops[i] for i in missing], names, tight=True)
                for i, tag in zip(missing, retry, strict=True):
                    tags[i] = tag
            if None in tags or len(set(tags)) != 5:
                continue
            left = min(x for x, y, w, h in grid)
            top = min(y for x, y, w, h in grid)
            right = max(x + w for x, y, w, h in grid)
            bottom = max(y + h for x, y, w, h in grid)
            bounds = (left + offset[0], top + offset[1], right - left, bottom - top)
            panels.append(Panel(tuple(tags), bounds))
        return panels

    def recognize(self, frame: np.ndarray, pool: Recruitment) -> list[tuple[str, ...]]:
        return list(dict.fromkeys(panel.tags for panel in self.locate(frame, pool)))

    def read_image(self, path: Path) -> tuple[Recruitment, list[tuple[str, ...]]]:
        frame = cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError(f"无法读取图片。\n{path}")
        pool = self.load_pool()
        return pool, self.recognize(frame, pool)

    def read_desktop(self, snapshot) -> tuple[Recruitment, list[Panel]]:
        pool = self.load_pool()
        frame, bounds, client = snapshot
        left, top = bounds["left"], bounds["top"]
        if client:
            # Clip the client to the desktop, including displays with negative origins.
            x, y, w, h = client
            x0, y0 = max(0, x - left), max(0, y - top)
            x1 = min(frame.shape[1], x + w - left)
            y1 = min(frame.shape[0], y + h - top)
            if x1 > x0 and y1 > y0:
                frame = frame[y0:y1, x0:x1]
                left += x0
                top += y0
        return pool, self.locate(frame, pool, (left, top))
