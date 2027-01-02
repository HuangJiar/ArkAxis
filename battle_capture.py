"""Small reusable GDI surface for a single foreground game client."""

import ctypes
import time
from ctypes import wintypes

import numpy as np
import win32gui as gui
from mss.windows import BITMAPINFO, BITMAPINFOHEADER, SRCCOPY


class BattleCapture:
    """Capture the HUD into a reused, top-down BGRA bitmap.

    The caller verifies window identity and foreground both before and after.
    Only the control and DP rectangles, plus an occasional bottom strip, are
    copied out of the bitmap. No desktop-wide fallback is used for recording.
    """

    def __init__(self, hwnd, size):
        self.h = hwnd
        self.width, self.height = w, h = size
        self.gdi = ctypes.WinDLL("gdi32")
        self.gdi.CreateDIBSection.restype = wintypes.HBITMAP
        self.gdi.GdiFlush.restype = wintypes.BOOL
        info = BITMAPINFO()
        info.bmiHeader = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32)
        self.dst = self.bitmap = self.old = None
        self.next_strip = 0
        self.visible = False
        self.next_labels = 0
        self.read_labels = False
        bits = ctypes.c_void_p()
        src = gui.GetDC(hwnd)
        try:
            self.dst = gui.CreateCompatibleDC(src)
            self.bitmap = self.gdi.CreateDIBSection(
                wintypes.HDC(src), ctypes.byref(info), 0, ctypes.byref(bits), None, 0
            )
            if not self.bitmap or not bits.value:
                raise RuntimeError("无法创建战斗采集缓冲，请切换到 FramePool。")
            self.old = gui.SelectObject(self.dst, self.bitmap)
            buf = (ctypes.c_ubyte * (w * h * 4)).from_address(bits.value)
            self.raw = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 4)
            self.image = np.zeros_like(self.raw)
            self.top = (w - round(240 * w / 1280), 0, w, round(96 * w / 1280) + 1)
            self.cost = (w - round(0.102 * w), round(0.678 * h), w, round(0.826 * h))
            self.cards = (0, round(0.8 * h), w, h)
            self.labels = (0, round(h * 0.235), round(w * 0.249), round(h * 0.625))
        except BaseException:
            self.close()
            raise
        finally:
            gui.ReleaseDC(hwnd, src)

    def grab(self):
        now = time.monotonic()
        rects = [self.top, self.cost]
        if now >= self.next_strip:
            rects.append(self.cards)
            self.next_strip = now + 0.08
        if self.read_labels and now >= self.next_labels:
            rects.append(self.labels)
            self.next_labels = now + 0.10
        target = self.h
        dx = dy = 0
        copies = rects
        if self.visible:
            # Some Unity clients only present on the compositor. A single narrow
            # blit avoids synchronizing twice per frame. Never capture other windows.
            if gui.GetForegroundWindow() != self.h:
                raise RuntimeError("请将游戏切回前台。")
            dx, dy = gui.ClientToScreen(self.h, (0, 0))
            copies = [(self.top[0], 0, self.width, self.cost[3])]
            copies.extend(rects[2:])
            for x, y, r, b in copies:
                if any(
                    gui.WindowFromPoint((dx + i, dy + j)) != self.h
                    for i in (x + 8, (x + r) // 2, r - 9)
                    for j in (y + 8, (y + b) // 2, b - 9)
                ):
                    raise RuntimeError("游戏区域有遮挡，转用窗口采集。")
            target = 0
        src = gui.GetDC(target)
        try:
            for x, y, x2, y2 in copies:
                gui.BitBlt(self.dst, x, y, x2 - x, y2 - y, src, x + dx, y + dy, SRCCOPY)
            if not self.gdi.GdiFlush():
                raise RuntimeError("读取战斗画面失败，请切换到 FramePool。")
            if self.visible and (
                gui.GetForegroundWindow() != self.h or gui.ClientToScreen(self.h, (0, 0)) != (dx, dy)
            ):
                raise RuntimeError("游戏位置或焦点已改变。")
            for x, y, x2, y2 in rects:
                self.image[y:y2, x:x2] = self.raw[y:y2, x:x2]
            return self.image
        finally:
            gui.ReleaseDC(target, src)

    def close(self):
        self.raw = None
        if self.old:
            gui.SelectObject(self.dst, self.old)
            self.old = None
        if self.bitmap:
            gui.DeleteObject(self.bitmap)
            self.bitmap = None
        if self.dst:
            gui.DeleteDC(self.dst)
            self.dst = None
