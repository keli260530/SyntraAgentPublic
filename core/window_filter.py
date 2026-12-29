# -*- coding: utf-8 -*-
"""判斷一個視窗是不是「使用者會切換過去的應用程式視窗」（跟 Windows Alt+Tab 同一套規則）。

用來過濾畫面卡片：顯示卡浮層（例如 NVIDIA 疊加層）、輸入法、工具小視窗、背景隱藏的 UWP 視窗
都不是使用者開的軟體視窗。不寫死任何軟體名稱，任何 Windows 都適用。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt

GWL_STYLE = -16
GWL_EXSTYLE = -20
GW_OWNER = 4
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
WS_DISABLED = 0x08000000
DWMWA_CLOAKED = 14

try:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
    _user32.GetWindowLongW.restype = ctypes.c_long
    _user32.GetWindow.argtypes = [wt.HWND, ctypes.c_uint]
    _user32.GetWindow.restype = wt.HWND
    _dwm = ctypes.WinDLL("dwmapi")
except Exception:   # 非 Windows（測試環境）
    _user32 = None
    _dwm = None


def _cloaked(hwnd: int) -> bool:
    if _dwm is None:
        return False
    val = ctypes.c_int(0)
    try:
        if _dwm.DwmGetWindowAttribute(wt.HWND(hwnd), DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val)) == 0:
            return val.value != 0
    except Exception:
        pass
    return False


def classify(style: int, exstyle: int, has_owner: bool, cloaked: bool) -> bool:
    """純規則（方便測試）：True＝一般應用程式視窗"""
    if cloaked or style & WS_DISABLED:
        return False
    if exstyle & WS_EX_TOOLWINDOW and not exstyle & WS_EX_APPWINDOW:
        return False
    if exstyle & WS_EX_NOACTIVATE and not exstyle & WS_EX_APPWINDOW:
        return False
    if exstyle & WS_EX_LAYERED and exstyle & WS_EX_TRANSPARENT:   # 滑鼠點得穿的透明浮層
        return False
    if has_owner and not exstyle & WS_EX_APPWINDOW:               # 附屬在別的視窗下的小視窗
        return False
    return True


def is_app_window(hwnd: int) -> bool:
    if not hwnd or _user32 is None:
        return True
    try:
        style = _user32.GetWindowLongW(wt.HWND(hwnd), GWL_STYLE) & 0xFFFFFFFF
        exstyle = _user32.GetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE) & 0xFFFFFFFF
        owner = _user32.GetWindow(wt.HWND(hwnd), GW_OWNER)
    except Exception:
        return True
    return classify(style, exstyle, bool(owner), _cloaked(hwnd))
