# -*- coding: utf-8 -*-
"""
Syntra 啟動畫面（獨立的小程式）

為什麼另開一個程式：主程式啟動時前段幾乎都在「讀入程式碼」，那段時間主執行緒完全沒空；
啟動畫面如果放在主程式裡，動畫會跟著停住、看起來像當機。另開一個程式就能一直順順地動。

- 只用 Qt 與標準函式庫，不載入 Syntra 其他模組（要比主程式快很多出現）。
- 文字依使用者在 Syntra 設的語言；還沒設過就看 Windows 的顯示語言。
- 深淺色跟 Syntra 的外觀設定（跟隨系統時看 Windows）。
- 主視窗一出現就淡出關掉；主程式結束（例如已經有一個 Syntra 在跑）也會跟著關；最多等 3 分鐘。

用法：Syntra.exe -I ui/splash_screen.py --parent-pid <主程式 PID>
"""
from __future__ import annotations

import ctypes
import json
import math
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent

TEXTS = {
    "zh_TW": ("Syntra 星樞", "載入中"),
    "zh_CN": ("Syntra 星枢", "加载中"),
    "en": ("Syntra", "Loading"),
    "ja": ("Syntra", "読み込み中"),
    "ko": ("Syntra", "로딩 중"),
}
MAX_WAIT_S = 180


# ───────── 語言、外觀（只讀設定檔，不載入 Syntra 模組）─────────

def _settings() -> dict:
    try:
        if str(PROJECT_DIR) not in sys.path:
            sys.path.insert(0, str(PROJECT_DIR))
        from core import runtime_paths as rp          # 純標準函式庫，載入很快
        p = rp.writable_data_dir() / "settings.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except Exception:
        return {}


def _windows_lang() -> str:
    try:
        lid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
    except Exception:
        return "en"
    primary = lid & 0x3FF
    if primary == 0x04:                                # 中文：繁體（台、港、澳）／簡體（中、新）
        return "zh_CN" if lid in (0x0804, 0x1004) else "zh_TW"
    return {0x11: "ja", 0x12: "ko"}.get(primary, "en")


def pick_lang(settings: dict) -> str:
    lang = str(settings.get("language") or "").strip()
    return lang if lang in TEXTS else _windows_lang()


def _windows_is_light() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return bool(winreg.QueryValueEx(k, "AppsUseLightTheme")[0])
    except Exception:
        return False


def pick_light(settings: dict) -> bool:
    mode = settings.get("ui_theme")
    if mode == "light":
        return True
    if mode == "dark":
        return False
    return _windows_is_light()


# ───────── 偵測主程式狀態 ─────────

_u32 = ctypes.windll.user32
_k32 = ctypes.windll.kernel32
_EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def parent_alive(pid: int) -> bool:
    h = _k32.OpenProcess(0x1000, False, pid)           # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = wintypes.DWORD()
    ok = _k32.GetExitCodeProcess(h, ctypes.byref(code))
    _k32.CloseHandle(h)
    return bool(ok) and code.value == 259              # STILL_ACTIVE


def main_window_shown(pid: int) -> bool:
    """主程式有沒有一個看得見、夠大的視窗（主視窗）。"""
    found = []

    def cb(hwnd, _):
        if not _u32.IsWindowVisible(hwnd):
            return True
        owner = wintypes.DWORD()
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid:
            return True
        r = wintypes.RECT()
        _u32.GetWindowRect(hwnd, ctypes.byref(r))
        if (r.right - r.left) >= 480 and (r.bottom - r.top) >= 320:
            found.append(hwnd)
            return False
        return True
    _u32.EnumWindows(_EnumProc(cb), 0)
    return bool(found)


# ───────── 畫面 ─────────

def run(parent_pid: int) -> int:
    from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
    from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen, QPixmap
    from PySide6.QtWidgets import QApplication, QWidget

    settings = _settings()
    name, loading = TEXTS[pick_lang(settings)]
    light = pick_light(settings)

    app = QApplication([sys.argv[0]])
    icon = QPixmap(str(PROJECT_DIR / "assets" / "syntra_icon.png"))

    if light:
        bg, border, fg, sub, accent = "#ffffff", "#dbe3ef", "#0f172a", "#64748b", "#0284c7"
    else:
        bg, border, fg, sub, accent = "#0f121a", "#263041", "#e6e8ec", "#94a3b8", "#38bdf8"

    class Splash(QWidget):
        W, H = 380, 250

        def __init__(self):
            super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint | Qt.Tool)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.setAttribute(Qt.WA_ShowWithoutActivating)
            self.setFixedSize(self.W, self.H)
            self.setWindowTitle(name)
            self.setAccessibleName(f"{name} {loading}")
            self._t0 = time.monotonic()
            self._fade = None
            scr = QGuiApplication.screenAt(QGuiApplication.primaryScreen().geometry().center()) \
                or QGuiApplication.primaryScreen()
            g = scr.availableGeometry()
            self.move(g.center().x() - self.W // 2, g.center().y() - self.H // 2)
            self._anim = QTimer(self)
            self._anim.timeout.connect(self.update)
            self._anim.start(16)                        # 約 60 fps
            self._watch = QTimer(self)
            self._watch.timeout.connect(self._check)
            self._watch.start(150)

        def _check(self):
            if self._fade is not None:
                return
            if (not parent_alive(parent_pid) or main_window_shown(parent_pid)
                    or time.monotonic() - self._t0 > MAX_WAIT_S):
                self._fade = time.monotonic()

        def paintEvent(self, _ev):
            t = time.monotonic() - self._t0
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            if self._fade is not None:                  # 淡出 0.18 秒
                a = max(0.0, 1.0 - (time.monotonic() - self._fade) / 0.18)
                if a <= 0:
                    p.end()
                    QTimer.singleShot(0, app.quit)
                    return
                p.setOpacity(a)
            else:
                p.setOpacity(min(1.0, t / 0.15))       # 出現時淡入
            # 卡片
            p.setPen(QPen(QColor(border), 1))
            p.setBrush(QColor(bg))
            p.drawRoundedRect(QRectF(0.5, 0.5, self.W - 1, self.H - 1), 18, 18)
            # 圖示：輕輕呼吸
            cx, cy = self.W / 2, 92
            s = 64 * (1.0 + 0.04 * math.sin(t * 2.6))
            if not icon.isNull():
                p.drawPixmap(QRectF(cx - s / 2, cy - s / 2, s, s), icon, QRectF(icon.rect()))
            # 外圈：一段會轉的光弧
            ring = QRectF(cx - 46, cy - 46, 92, 92)
            p.setBrush(Qt.NoBrush)
            track = QColor(accent)
            track.setAlpha(40)
            p.setPen(QPen(track, 3))
            p.drawEllipse(ring)
            pen = QPen(QColor(accent), 3)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            start = int(-(t * 300) % 360 * 16)
            span = int((70 + 40 * math.sin(t * 1.7)) * 16)
            p.drawArc(ring, start, span)
            # 名稱
            f = QFont("Segoe UI", 15)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor(fg))
            p.drawText(QRectF(0, 152, self.W, 30), Qt.AlignCenter, name)
            # 載入中＋會跳的三個點
            f2 = QFont("Segoe UI", 10)
            p.setFont(f2)
            p.setPen(QColor(sub))
            fm = p.fontMetrics()
            tw = fm.horizontalAdvance(loading)
            x0 = (self.W - tw - 24) / 2
            p.drawText(QRectF(x0, 190, tw + 4, 22), Qt.AlignVCenter | Qt.AlignLeft, loading)
            for i in range(3):
                ph = (t * 3.0 - i * 0.35) % 1.6
                lift = 3 * math.sin(ph / 1.6 * math.pi) if ph < 1.6 else 0
                dot = QColor(accent if ph < 0.8 else sub)
                p.setPen(Qt.NoPen)
                p.setBrush(dot)
                p.drawEllipse(QPointF(x0 + tw + 8 + i * 8, 202 - max(0.0, lift)), 2.2, 2.2)
            p.end()

    w = Splash()
    w.show()
    snap = os.environ.get("SYNTRA_SPLASH_SNAPSHOT")      # 測試用：存一張畫面就結束
    if snap:
        QTimer.singleShot(900, lambda: (w.grab().save(snap), app.quit()))
    return app.exec()


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        pid = int(argv[argv.index("--parent-pid") + 1])
    except (ValueError, IndexError):
        return 2
    try:
        return run(pid)
    except Exception:
        return 1


if __name__ == "__main__":
    sys.exit(main())
