# -*- coding: utf-8 -*-
"""
深淺色主題層
============

設計：
- 程式原本的畫面全部是深色（Tailwind slate／sky 色系，寫在各處的 QSS 與 QPainter 裡）。
  **深色模式＝原本的顏色，一個像素都不改**；淺色模式由這裡把每個顏色換成對應的淺色版。
- 不必改 369 處 setStyleSheet：主題管理員在 QApplication 上裝事件過濾器，元件「套用樣式」
  （Polish／StyleChange）時自動把樣式表裡的顏色換成目前主題的顏色，切換主題時全部重套。
- 自己畫的元件（發光框、AI 游標、框選框…）改用 `theme.qcolor("#38bdf8")` 取色，並在
  `theme.manager().changed` 時 `update()`。
- 三種模式：dark／light／system（跟隨 Windows）。跟隨系統用 Qt 6.5+ 的
  `QStyleHints.colorScheme()`／`colorSchemeChanged`，沒有這個 API 時改讀登錄檔
  `HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize\\AppsUseLightTheme` 並定時檢查。

語意化顏色（token）參考 design-system skill（MIT）的分層概念：背景 → 卡片 → 前景文字 → 強調 → 狀態色。
淺色配色以 Tailwind CSS 色票（MIT）為基準。
"""
from __future__ import annotations

import colorsys
import re
import sys
from functools import lru_cache
from typing import Callable, Dict, Optional, Tuple

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QGuiApplication, QIcon, QPalette, QTextCursor, QTextDocument, QTextFormat
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QTextBrowser, QWidget, QGraphicsView

MODES = ("system", "light", "dark")
MODE_LABELS = {"system": "跟隨系統", "light": "淺色", "dark": "深色"}
SETTINGS_KEY = "ui_theme"

# ----------------------------------------------------------------------------- 色彩轉換
# 常用中性色：深色 → 淺色（背景越深的，淺色版越亮；文字越亮的，淺色版越深）
_NEUTRAL_MAP: Dict[str, str] = {
    # 最底層背景
    "#05070a": "#f1f5f9", "#0b0d12": "#f1f5f9", "#0b0d13": "#f1f5f9", "#0e1015": "#f1f5f9",
    "#0d1117": "#f1f5f9", "#0f1115": "#f1f5f9", "#0f172a": "#f8fafc", "#020617": "#f8fafc",
    # 卡片／面板
    "#111827": "#ffffff", "#12141c": "#ffffff", "#161922": "#ffffff", "#161b22": "#ffffff",
    "#1b1f2a": "#f8fafc", "#1c202c": "#f8fafc", "#1e2230": "#f8fafc", "#1f2937": "#f1f5f9",
    "#1e293b": "#f1f5f9", "#222838": "#e2e8f0", "#283044": "#e2e8f0", "#21262d": "#eef2f6",
    # 邊框／分隔線
    "#30363d": "#d0d7de", "#334155": "#cbd5e1", "#374151": "#d1d5db", "#3f3f46": "#d4d4d8",
    "#475569": "#94a3b8", "#4b5563": "#9ca3af",
    # 中間灰（兩邊都看得清楚，保留）
    "#64748b": "#64748b", "#6b7280": "#6b7280", "#8b949e": "#57606a",
    # 文字
    "#94a3b8": "#475569", "#9ca3af": "#4b5563", "#a1a1aa": "#52525b",
    "#cbd5e1": "#334155", "#d1d5db": "#374151", "#e2e8f0": "#1e293b", "#e5e7eb": "#1f2937",
    "#e6edf3": "#1f2328", "#f1f5f9": "#0f172a", "#f3f4f6": "#111827", "#f8fafc": "#0f172a",
}
# 常用強調色：淺底上要深到 Tailwind 700 才夠對比（WCAG AA 4.5:1，測試會檢查）
_ACCENT_TEXT_MAP: Dict[str, str] = {
    "#38bdf8": "#0369a1", "#60a5fa": "#1d4ed8", "#93c5fd": "#1d4ed8", "#818cf8": "#4338ca",
    "#a78bfa": "#6d28d9", "#22d3ee": "#0e7490", "#4ade80": "#15803d", "#34d399": "#047857",
    "#fbbf24": "#92400e", "#f59e0b": "#92400e", "#f87171": "#b91c1c", "#fca5a5": "#b91c1c",
    "#c084fc": "#7e22ce", "#f472b6": "#be185d", "#2dd4bf": "#0f766e", "#facc15": "#854d0e",
    "#86efac": "#15803d", "#7dd3fc": "#0369a1", "#a5b4fc": "#4338ca", "#fde68a": "#92400e",
}
_HEX_RE = re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
_RGBA_RE = re.compile(r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*(?:,\s*([0-9.]+%?)\s*)?\)", re.I)
_BLOCK_RE = re.compile(r"([^{}]*)\{([^{}]*)\}")
_DECL_RE = re.compile(r"([A-Za-z\-]+)\s*:\s*([^;{}]+)")
_FILL_PROPS = ("background", "background-color")       # 元件本身的底色（選取反白的底色不算）
_FG_PROPS = ("color", "selection-color", "alternate-background-color-text")
_BG_PROPS = ("background", "background-color", "selection-background-color", "alternate-background-color")


def _norm_hex(h: str) -> str:
    h = h.lower()
    if len(h) == 4:
        h = "#" + "".join(c * 2 for c in h[1:])
    return h


def _hls(rgb: Tuple[int, int, int]) -> Tuple[float, float, float]:
    return colorsys.rgb_to_hls(*(c / 255.0 for c in rgb))


def _rgb_from_hls(h: float, l: float, s: float) -> Tuple[int, int, int]:
    r, g, b = colorsys.hls_to_rgb(h, max(0.0, min(1.0, l)), max(0.0, min(1.0, s)))
    return int(round(r * 255)), int(round(g * 255)), int(round(b * 255))


def _rel_lum(rgb: Tuple[int, int, int]) -> float:
    f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4  # noqa: E731
    r, g, b = (c / 255.0 for c in rgb)
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def _contrast(a: Tuple[int, int, int], b: Tuple[int, int, int]) -> float:
    la, lb = sorted((_rel_lum(a), _rel_lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _hex(rgb: Tuple[int, int, int]) -> str:
    return "#%02x%02x%02x" % rgb


def light_color(hex6: str, role: str = "any") -> str:
    """把一個深色主題的顏色換成淺色主題的顏色。role：fg（文字／線條）、bg（背景）、any。"""
    h = _norm_hex(hex6)
    # 已經是淺色主題的顏色就不再轉（可重複套用：別的程式讀回轉好的樣式表再設回來時，不會被反轉回深色）
    _rgb0 = tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))
    if role == "bg" and _hls(_rgb0)[1] >= 0.8:
        return h
    if role == "fg" and _contrast(_rgb0, (241, 245, 249)) >= 4.6:   # 在淺底上本來就看得清楚的文字
        return h
    if role != "bg" and h in _ACCENT_TEXT_MAP:
        return _ACCENT_TEXT_MAP[h]
    if h in _NEUTRAL_MAP:
        if h == "#ffffff":
            return h
        return _NEUTRAL_MAP[h]
    rgb = (int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16))
    hue, light, sat = _hls(rgb)
    if h in ("#ffffff", "#fff"):
        return "#0f172a" if role == "fg" else "#ffffff"
    if h == "#000000":
        return "#000000" if role == "fg" else "#ffffff"
    if sat < 0.18:   # 中性色：亮度反轉，略為壓縮避免純黑純白
        return _hex(_rgb_from_hls(hue, 1.0 - light * 0.94, sat))
    # 有色彩的
    if light < 0.32:   # 深色底的帶色背景 → 淺色淡底
        return _hex(_rgb_from_hls(hue, 0.94 - light * 0.25, min(sat, 0.75)))
    if role in ("fg", "any"):   # 淺底上的彩色文字：一路調暗到對淺灰底也有 4.5:1 對比
        l = light
        rgb2 = rgb
        while _contrast(rgb2, (241, 245, 249)) < 4.6 and l > 0.05:
            l -= 0.02
            rgb2 = _rgb_from_hls(hue, l, sat)
        return _hex(rgb2)
    return h   # 實色按鈕底色（藍、紅、綠 600）兩邊都適用


def _light_rgba(r: int, g: int, b: int, a: Optional[str], role: str) -> str:
    alpha = 1.0
    if a is not None:
        alpha = float(a[:-1]) / 100 if a.endswith("%") else float(a)
        if alpha > 1:   # rgba(…, 0-255)
            alpha /= 255.0
    if a is not None and alpha <= 0.6 and _hls((r, g, b))[1] < 0.5:   # 半透明的深色疊層：淺底上就是淡淡的陰影，保留
        if alpha > 0.2 and role == "bg" and _hls((r, g, b))[1] < 0.28:     # 太濃的疊層在淺底上會變成一塊灰，字就看不清楚
            return f"rgba({r}, {g}, {b}, {0.2 * alpha:.3g})"
        return f"rgba({r}, {g}, {b}, {a})"
    if (r, g, b) == (255, 255, 255) and a is not None:      # 深底上的白色半透明疊層 → 淺底上的深色疊層
        return f"rgba(15, 23, 42, {min(1.0, alpha * 0.75):.3g})"
    if (r, g, b) == (0, 0, 0) and a is not None:             # 陰影／遮罩變淡
        return f"rgba(15, 23, 42, {alpha * 0.35:.3g})"
    new = light_color(_hex((r, g, b)), role if a is None or alpha > 0.6 else "bg")
    nr, ng, nb = int(new[1:3], 16), int(new[3:5], 16), int(new[5:7], 16)
    if a is None:
        return f"rgb({nr}, {ng}, {nb})"
    return f"rgba({nr}, {ng}, {nb}, {a})"


def _translate_value(value: str, role: str) -> str:
    def hex_sub(m: re.Match) -> str:
        raw = m.group(0)
        if len(raw) == 9:   # #rrggbbaa（Qt 是 #aarrggbb，保留透明度位置）
            return raw[:3] + light_color("#" + raw[3:], role)[1:]
        return light_color(raw, role)
    value = _HEX_RE.sub(hex_sub, value)
    return _RGBA_RE.sub(lambda m: _light_rgba(int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4), role), value)


def _is_strong_bg(decls: str, props=_FILL_PROPS) -> bool:
    """這個規則的背景是不是飽和的實色（例如藍色按鈕）——那上面的白字要保留白色。"""
    for prop, val in _DECL_RE.findall(decls):
        if prop.lower() in props:
            for hx in _HEX_RE.findall(val):
                hue, light, sat = _hls(tuple(int(_norm_hex(hx)[i:i + 2], 16) for i in (1, 3, 5)))
                if sat > 0.45 and 0.3 < light < 0.62:
                    return True
            if "gradient" in val and re.search(r"#(2563eb|1d4ed8|0284c7|0369a1|4f46e5|dc2626|059669|7c3aed)", val, re.I):
                return True
    return False


_NAMED = {"white": (255, 255, 255), "black": (0, 0, 0)}


def _decl_color(decls: str, props) -> Optional[Tuple[int, int, int]]:
    """這組宣告裡，指定屬性的第一個不透明顏色。"""
    for prop, val in _DECL_RE.findall(decls):
        if prop.lower() in props:
            m = _HEX_RE.search(val)
            if m and len(m.group(0)) != 9:
                h = _norm_hex(m.group(0))
                return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))
            if val.strip().lower() in _NAMED:
                return _NAMED[val.strip().lower()]
    return None


def _translate_decls(decls: str, keep_bg: bool = False) -> str:
    strong = keep_bg or _is_strong_bg(decls)
    solid = _decl_color(decls, _FILL_PROPS) if strong else None
    fg = _decl_color(decls, ("color",))
    if strong and not keep_bg and fg is None and solid is not None and _hls(solid)[1] < 0.32:
        strong = False    # 深色底又沒指定文字顏色：文字會跟著淺色主題變深，底色也要一起變淡

    strong_sel = _is_strong_bg(decls, ("selection-background-color",))

    def decl_sub(m: re.Match) -> str:
        prop, val = m.group(1), m.group(2)
        p = prop.lower()
        if p in _FG_PROPS:
            if (strong_sel if p == "selection-color" else strong) and re.search(r"#fff(fff)?\b|white|rgba?\(\s*255\s*,\s*255\s*,\s*255", val, re.I):
                return m.group(0)
            if solid is not None and fg is not None and p == "color" and _contrast(fg, solid) >= 4 \
                    and _rel_lum(fg) > _rel_lum(solid):
                return m.group(0)     # 實色底上的淺色字（不一定是純白）照舊
            if val.strip().lower() in _NAMED:      # white／black 也是顏色
                val = val.lower().replace("white", "#ffffff").replace("black", "#000000")
            role = "fg"
        elif p in _BG_PROPS or p.startswith("background"):
            if strong and p != "alternate-background-color" or p == "selection-background-color" and strong_sel:      # 實色按鈕（深綠、藍、紅…）底色照舊；換成淡色的話白字會看不見
                return m.group(0)
            role = "bg"
        elif p.startswith("border") or p.startswith("outline") or p == "gridline-color":
            role = "line"
        else:
            role = "any"
        return f"{prop}: {_translate_value(val, 'bg' if role == 'line' else role)}"
    return _DECL_RE.sub(decl_sub, decls)


_WHITE_FG_RE = re.compile(r"(?<![\w-])color\s*:\s*(#fff(fff)?\b|white)", re.I)


def _base_selector(sel: str) -> str:
    return re.sub(r":[\w!-]+", "", sel).strip()


def _is_dark_solid(decls: str) -> bool:
    """底色是有顏色的深色（白字在上面看得清楚）。"""
    for prop, val in _DECL_RE.findall(decls):
        if prop.lower() in _BG_PROPS:
            for hx in _HEX_RE.findall(val):
                rgb = tuple(int(_norm_hex(hx)[i:i + 2], 16) for i in (1, 3, 5))
                if _hls(rgb)[2] > 0.45 and _contrast(rgb, (255, 255, 255)) >= 3:
                    return True
    return False


@lru_cache(maxsize=2048)     # 同樣的樣式會重複出現幾百次
def translate_qss(qss: str) -> str:
    """把深色主題的樣式表換成淺色主題。可重複呼叫（輸入固定是原始的深色樣式表）。"""
    if not qss or ("#" not in qss and "rgb" not in qss.lower()):
        return qss
    if "{" in qss:
        out, last = [], 0
        # 實色按鈕的 :hover／:pressed 通常只寫底色、白字沿用原本那條：底色也要一起保留
        solid = {_base_selector(m.group(1)) for m in _BLOCK_RE.finditer(qss)
                 if ":" not in m.group(1) and _is_strong_bg(m.group(2)) and _WHITE_FG_RE.search(m.group(2))}
        for m in _BLOCK_RE.finditer(qss):
            out.append(qss[last:m.start()])
            keep = ":" in m.group(1) and _base_selector(m.group(1)) in solid and _is_dark_solid(m.group(2))
            out.append(m.group(1) + "{" + _translate_decls(m.group(2), keep) + "}")
            last = m.end()
        out.append(qss[last:])
        return "".join(out)
    return _translate_decls(qss)


_HTML_STYLE_RE = re.compile(r"(style\s*=\s*['\"])([^'\"]*)(['\"])", re.I)
_HTML_ATTR_RE = re.compile(r"\b(color|bgcolor)\s*=\s*(['\"]?)(#[0-9a-fA-F]{3,6})\2", re.I)


def translate_html(html: str) -> str:
    """富文字（QLabel／QTextBrowser）裡的 inline 顏色。"""
    if not html or "#" not in html and "rgb" not in html:
        return html
    html = _HTML_STYLE_RE.sub(lambda m: m.group(1) + _translate_decls(m.group(2)) + m.group(3), html)
    return _HTML_ATTR_RE.sub(lambda m: f"{m.group(1)}={m.group(2)}"
                             f"{light_color(m.group(3), 'bg' if m.group(1).lower() == 'bgcolor' else 'fg')}{m.group(2)}", html)


# ----------------------------------------------------------------------------- 系統色系偵測
def system_prefers_dark() -> bool:
    """Windows 目前的應用程式色系是不是深色。Qt 6.5+ 用 colorScheme()，否則讀登錄檔。"""
    app = QGuiApplication.instance()
    try:
        from PySide6.QtCore import Qt
        hints = app.styleHints() if app else None
        scheme = hints.colorScheme() if hints is not None and hasattr(hints, "colorScheme") else None
        if scheme is not None and scheme != Qt.ColorScheme.Unknown:
            return scheme == Qt.ColorScheme.Dark
    except Exception:
        pass
    return _registry_prefers_dark()


def _registry_prefers_dark() -> bool:
    if sys.platform != "win32":
        return True
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            val, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
            return int(val) == 0
    except OSError:
        return True   # 讀不到（舊版 Windows 10 之前）→ 維持原本的深色


# ----------------------------------------------------------------------------- 主題管理員
def normalize_mode(text: str) -> str:
    """「淺色模式」「Dark mode」「跟隨 Windows」「亮色」… → system／light／dark；認不出來原樣回傳（小寫）。"""
    t = re.sub(r"[\s　_\-]+", "", (text or "system").strip().lower())
    t = re.sub(r"(模式|主題|佈景|外觀|theme|mode)$", "", t) or t
    if t in MODES:
        return t
    for keys, m in ((("跟隨", "系統", "自動", "auto", "system", "windows", "os"), "system"),
                    (("淺", "亮", "白", "light", "bright", "day"), "light"),
                    (("深", "暗", "黑", "dark", "night"), "dark")):
        if any(k in t for k in keys):
            return m
    return t


_FG = QTextFormat.Property.ForegroundBrush
_BG = QTextFormat.Property.BackgroundBrush
_ORIG_FG = int(QTextFormat.Property.UserProperty) + 0x5e1
_ORIG_BG = int(QTextFormat.Property.UserProperty) + 0x5e2


class ThemeManager(QObject):
    """全程式唯一的主題狀態。changed(effective) 的參數是 "light" 或 "dark"。"""
    changed = Signal(str)

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._mode = "dark"
        self._effective = "dark"
        self._installed = False
        self._busy = False
        self._save: Optional[Callable[[str], None]] = None
        self._poll: Optional[QTimer] = None
        self._dark_palette: Optional[QPalette] = None

    # ---- 狀態
    @property
    def mode(self) -> str:
        return self._mode

    @property
    def effective(self) -> str:
        return self._effective

    def is_light(self) -> bool:
        return self._effective == "light"

    def describe(self) -> Dict[str, str]:
        return {"mode": self._mode, "mode_label": MODE_LABELS[self._mode], "effective": self._effective,
                "effective_label": MODE_LABELS[self._effective]}

    # ---- 安裝
    def install(self, app: QApplication, mode: str = "system", save: Optional[Callable[[str], None]] = None) -> None:
        self._save = save
        self._dark_palette = QPalette(app.palette())
        self._dark_palette.setColor(QPalette.ColorRole.Link, QColor("#60a5fa"))      # Qt 預設連結是深藍色，黑底上看不見
        if not self._installed:
            from ui import event_hub   # 共用單一過濾器，只收 Polish／StyleChange
            event_hub.subscribe(app, self, (QEvent.Type.Polish, QEvent.Type.StyleChange))
            self._installed = True
            hints = app.styleHints()
            if hasattr(hints, "colorSchemeChanged"):
                hints.colorSchemeChanged.connect(lambda *_: self._on_system_changed())
            else:   # 沒有 Qt 色系 API：每 5 秒讀一次登錄檔
                self._poll = QTimer(self)
                self._poll.setInterval(5000)
                self._poll.timeout.connect(self._on_system_changed)
                self._poll.start()
        self.set_mode(mode, persist=False, force=True)

    def set_mode(self, mode: str, persist: bool = True, force: bool = False) -> Dict[str, str]:
        mode = normalize_mode(mode)
        if mode not in MODES:
            raise ValueError(f"不支援的主題：{mode}（可用：{', '.join(MODES)}）")
        self._mode = mode
        if persist and self._save:
            try:
                self._save(mode)
            except Exception:
                pass
        self._apply(force=force)
        return self.describe()

    def _on_system_changed(self) -> None:
        if self._mode == "system":
            self._apply()

    def _resolve(self) -> str:
        if self._mode == "system":
            return "dark" if system_prefers_dark() else "light"
        return self._mode

    # ---- 套用
    def _apply(self, force: bool = False) -> None:
        eff = self._resolve()
        if eff == self._effective and not force:
            return
        self._effective = eff
        app = QApplication.instance()
        if app is None:
            return
        from ui import event_hub
        # 重套期間先不重畫（做完一次畫好），也不讓幾萬個樣式事件逐一進 Python 檢查
        frozen = [w for w in app.topLevelWidgets() if w.isVisible() and w.updatesEnabled()]
        for w in frozen:
            w.setUpdatesEnabled(False)
        try:
            with event_hub.quiet():
                self._apply_palette(app)
                for w in app.allWidgets():
                    self._restyle(w)
                    if isinstance(w, QAbstractButton):
                        _swap_icon(w, eff == "light")
                    if w.isWindow():
                        for act in w.findChildren(QAction):
                            _swap_icon(act, eff == "light")
                    if isinstance(w, QGraphicsView) and w.scene() is not None:
                        w.scene().update()
        finally:
            for w in frozen:
                try:
                    w.setUpdatesEnabled(True)      # 會連同底下所有元件重畫一次
                except RuntimeError:
                    pass
        self.changed.emit(eff)

    def _apply_palette(self, app: QApplication) -> None:
        if self._dark_palette is None:
            return
        if self._effective == "dark":
            app.setPalette(self._dark_palette)
            return
        pal = QPalette(self._dark_palette)
        roles = {
            QPalette.ColorRole.Window: "#f1f5f9", QPalette.ColorRole.WindowText: "#0f172a",
            QPalette.ColorRole.Base: "#ffffff", QPalette.ColorRole.AlternateBase: "#f8fafc",
            QPalette.ColorRole.Text: "#0f172a", QPalette.ColorRole.Button: "#f8fafc",
            QPalette.ColorRole.ButtonText: "#0f172a", QPalette.ColorRole.ToolTipBase: "#ffffff",
            QPalette.ColorRole.ToolTipText: "#0f172a", QPalette.ColorRole.Highlight: "#2563eb",
            QPalette.ColorRole.HighlightedText: "#ffffff", QPalette.ColorRole.PlaceholderText: "#64748b",
            QPalette.ColorRole.Link: "#2563eb", QPalette.ColorRole.BrightText: "#dc2626",
        }
        for role, col in roles.items():
            pal.setColor(role, QColor(col))
        app.setPalette(pal)

    def _restyle(self, w: QWidget) -> None:
        if self._busy:
            return
        self._busy = True
        try:
            src = w.property("_syntra_qss_src")
            cur = w.styleSheet()
            last = w.property("_syntra_qss_out")
            if cur and cur != last:      # 程式自己剛設了新的（深色）樣式表 → 記下原稿
                src = cur
                w.setProperty("_syntra_qss_src", src)
            if src:
                out = translate_qss(src) if self._effective == "light" else src
                w.setProperty("_syntra_qss_out", out)
                if out != cur:     # 有些元件改寫了 setStyleSheet（會把顏色換回深色版），這裡直接套用
                    QWidget.setStyleSheet(w, out)
            if isinstance(w, QLabel):
                self._restyle_label(w)
            elif isinstance(w, QTextBrowser):
                self._restyle_browser(w)
        finally:
            self._busy = False

    def _restyle_label(self, w: QLabel) -> None:
        text = w.text()
        if "<" not in text:
            return
        last = w.property("_syntra_text_out")
        src = w.property("_syntra_text_src")
        if text != last:
            src = text
            w.setProperty("_syntra_text_src", src)
        out = translate_html(src) if self._effective == "light" else src
        w.setProperty("_syntra_text_out", out)
        if out != text:
            w.setText(out)

    def _restyle_browser(self, w: QTextBrowser) -> None:
        """聊天紀錄等：逐段改字元／段落／表格格式的顏色，原本的顏色存在格式屬性裡。
        不重設 HTML，所以切換來回都不會丟訊息；之後新加的內容也會在插入當下轉換。"""
        doc = w.document()
        if not doc.property("_syntra_theme_hooked"):
            doc.setProperty("_syntra_theme_hooked", True)
            doc.contentsChange.connect(lambda pos, _rem, added, d=doc: self._recolor_range(d, pos, pos + added))
        self._recolor_range(doc, 0, doc.characterCount())

    def _map(self, fmt, prop: int, store: int, role: str) -> bool:
        """把 fmt 的某個 brush 屬性換成目前主題的顏色；原色存在 store。回傳有沒有改。"""
        if not fmt.hasProperty(prop) and not fmt.hasProperty(store):
            return False
        orig = fmt.property(store)
        if orig is None:
            brush = fmt.brushProperty(prop)
            if brush.style() == Qt.BrushStyle.NoBrush:
                return False
            orig = brush.color().name(QColor.NameFormat.HexArgb)
            fmt.setProperty(store, orig)
        want = _to_light_qcolor(QColor(orig), role) if self._effective == "light" else QColor(orig)
        if fmt.brushProperty(prop).color() == want and fmt.hasProperty(prop):
            return False
        fmt.setProperty(prop, QBrush(want))
        return True

    def _recolor_range(self, doc: QTextDocument, a: int, b: int) -> None:
        if doc.property("_syntra_recoloring"):
            return
        if self._effective != "light" and not doc.property("_syntra_was_light"):
            return   # 一直都是深色：什麼都不用做
        doc.setProperty("_syntra_recoloring", True)
        if self._effective == "light":
            doc.setProperty("_syntra_was_light", True)
        try:
            cur = QTextCursor(doc)
            cur.beginEditBlock()
            blk = doc.findBlock(max(0, a))
            last = doc.findBlock(max(0, min(b, doc.characterCount() - 1)))
            seen_tables = set()
            while blk.isValid():
                bf = blk.blockFormat()
                if self._map(bf, _BG, _ORIG_BG, "bg"):
                    c = QTextCursor(blk)
                    c.setBlockFormat(bf)
                tbl = QTextCursor(blk).currentTable()
                if tbl is not None and id(tbl) not in seen_tables:
                    seen_tables.add(id(tbl))
                    tf = tbl.format()
                    if self._map(tf, _BG, _ORIG_BG, "bg"):
                        tbl.setFormat(tf)
                    for r in range(tbl.rows()):
                        for col in range(tbl.columns()):
                            cell = tbl.cellAt(r, col)
                            cf = cell.format()
                            if self._map(cf, _BG, _ORIG_BG, "bg"):
                                cell.setFormat(cf)
                it = blk.begin()
                while not it.atEnd():
                    frag = it.fragment()
                    if frag.isValid():
                        f = frag.charFormat()
                        ch1 = self._map(f, _FG, _ORIG_FG, "fg")
                        ch2 = self._map(f, _BG, _ORIG_BG, "bg")
                        if ch1 or ch2:
                            c = QTextCursor(doc)
                            c.setPosition(frag.position())
                            c.setPosition(frag.position() + frag.length(), QTextCursor.MoveMode.KeepAnchor)
                            c.setCharFormat(f)
                    it += 1
                if blk == last:
                    break
                blk = blk.next()
            cur.endEditBlock()
        finally:
            doc.setProperty("_syntra_recoloring", False)

    def eventFilter(self, obj: QObject, ev: QEvent) -> bool:
        if self._effective == "light" and not self._busy and isinstance(obj, QWidget):
            t = ev.type()
            if t in (QEvent.Type.Polish, QEvent.Type.StyleChange):
                self._restyle(obj)
        return False

    # ---- 給自己畫圖的元件用
    def qcolor(self, color: str, role: str = "fg") -> QColor:
        """QPainter 用的顏色：深色主題原樣回傳，淺色主題轉換。可傳 #hex 或 rgba(...)。"""
        return QColor(self.color(color, role))

    def color(self, color: str, role: str = "fg") -> str:
        if self._effective != "light":
            return color
        m = _RGBA_RE.fullmatch(color.strip())
        if m:
            return _light_rgba(int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4), role)
        return light_color(color, role) if _HEX_RE.fullmatch(color.strip()) else color

    def css(self, qss: str) -> str:
        """手動轉換一段樣式表或 HTML（例如要插入聊天紀錄的新訊息）。"""
        if self._effective != "light":
            return qss
        return translate_html(qss) if "<" in qss else translate_qss(qss)


_MANAGER: Optional[ThemeManager] = None


_ICON_PAIRS: Dict[int, Tuple[QIcon, QIcon]] = {}     # 圖示識別碼 → (深色版, 淺色版)


def themed_icon(draw: Callable[[str], QIcon], color: str) -> QIcon:
    """畫一個會跟著深淺色換的圖示。draw(顏色) 回傳圖示；切換主題時，用到它的按鈕會自動換成另一版。

    以前圖示固定用深色主題的淺灰線條，淺色主題下幾乎看不見。白色圖示用在藍、紅等實色按鈕上，兩邊都保留白色。
    draw 如果自己用 pc() 取色也可以：畫每一版時會先切到對應的主題。"""
    m = manager()
    keep = color.lower() in ("#fff", "#ffffff")
    saved = m._effective
    try:
        m._effective = "dark"
        dark = draw(color)
        m._effective = "light"
        light = draw(color if keep else light_color(color, "fg"))
    finally:
        m._effective = saved
    pair = (dark, light)
    _ICON_PAIRS[dark.cacheKey()] = _ICON_PAIRS[light.cacheKey()] = pair
    return light if m.is_light() else dark


def _swap_icon(obj, light: bool) -> None:
    ic = obj.icon()
    if ic.isNull():
        return
    pair = _ICON_PAIRS.get(ic.cacheKey())
    if pair is not None and pair[light].cacheKey() != ic.cacheKey():
        obj.setIcon(pair[light])


def manager() -> ThemeManager:
    global _MANAGER
    if _MANAGER is None:
        _MANAGER = ThemeManager()
    return _MANAGER


def qcolor(color: str, role: str = "fg") -> QColor:
    return manager().qcolor(color, role)


def pc(*args, role: str = "fg") -> QColor:
    """QPainter 取色：參數跟 QColor(...) 一樣（"#hex"、QColor、r, g, b[, a]）。
    深色主題原樣回傳；淺色主題自動換成對應顏色。role：fg（文字、線條）或 bg（填色、底色）。"""
    c = QColor(*args)
    if manager().effective != "light" or not c.isValid():
        return c
    return _to_light_qcolor(c, role)


def _to_light_qcolor(c: QColor, role: str) -> QColor:
    if not c.isValid():
        return c
    if c.alpha() == 255:
        return QColor(light_color(c.name(), role))
    out = _light_rgba(c.red(), c.green(), c.blue(), f"{c.alpha() / 255:.4g}", role)
    m = _RGBA_RE.fullmatch(out)
    if not m:
        return c
    a = m.group(4)
    alpha = int(round(float(a) * 255)) if a is not None else 255
    return QColor(int(m.group(1)), int(m.group(2)), int(m.group(3)), max(0, min(255, alpha)))


def color(color: str, role: str = "fg") -> str:
    return manager().color(color, role)


def css(text: str) -> str:
    return manager().css(text)


def install(app: QApplication, settings_manager=None) -> ThemeManager:
    """桌面版啟動時呼叫一次：讀設定（預設跟隨系統）、裝事件過濾器、套用主題。"""
    mgr = manager()
    mode = "system"
    save = None
    if settings_manager is not None:
        try:
            got = settings_manager.get(SETTINGS_KEY) if hasattr(settings_manager, "get") else None
            if isinstance(got, str) and got in MODES:
                mode = got
        except Exception:
            pass

        def save(m: str) -> None:
            for name in ("set", "set_value", "update"):
                fn = getattr(settings_manager, name, None)
                if callable(fn):
                    try:
                        fn(SETTINGS_KEY, m)
                        return
                    except TypeError:
                        continue
    mgr.install(app, mode, save)
    return mgr
