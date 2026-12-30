# -*- coding: utf-8 -*-
"""主視窗新版外殼（2026-12 重新設計）：左側圖示列、對話清單分組、代理卡片列、代理總覽。

設計原則：
- 一次專心看一個代理；出錯的、有新回覆等你看的代理自動排到最前面。
- 很多代理同時跑時，用「總覽」看數字、篩選、搜尋，點一張卡片就回去聚焦。
- 深色底、一個藍色強調色、線條圖示（自己畫的簡單路徑，不引用外部圖示檔）。
淺色主題由 ui.theme 自動轉換這裡的樣式表顏色。
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from PySide6.QtCore import QByteArray, QEvent, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

try:
    from PySide6.QtSvg import QSvgRenderer
except Exception:  # pragma: no cover - QtSvg 缺少時退回文字圖示
    QSvgRenderer = None

# ───────────── 配色 ─────────────
BG = "#0B0C0F"
SIDEBAR = "#0E0F13"
SURF = "#14161B"
SURF2 = "#1A1C22"
SURF3 = "#23262F"
HAIR = "rgba(255,255,255,0.07)"
TEXT = "#E6E8EC"
TEXT2 = "#B7BDC8"
MUTED = "#8A919E"
ACCENT = "#5B8CFF"

# 狀態：(文字顏色, 外框顏色, 中文)
STATE_STYLE: Dict[str, Tuple[str, str, str]] = {
    "err": ("#FF8A8A", "rgba(255,107,107,0.55)", "出錯，需要你看"),
    "quota": ("#FF8A8A", "rgba(255,107,107,0.55)", "額度用完"),
    "wait": ("#8FB3FF", "rgba(91,140,255,0.55)", "有新回覆"),
    "run": ("#FFC979", "rgba(255,184,77,0.40)", "執行中"),
    "idle": ("#7FE0AE", "rgba(255,255,255,0.08)", "待命"),
    "done": ("#7FE0AE", "rgba(255,255,255,0.08)", "完成"),
}
STATE_ORDER = {"err": 0, "quota": 0, "wait": 1, "run": 2, "idle": 3, "done": 4}

# ───────────── 圖示（24×24 線條路徑） ─────────────
_ICON_PATHS = {
    "menu": '<path d="M4 6h16M4 12h16M4 18h16"/>',
    "power": '<path d="M12 3v9M6.3 6.3a8 8 0 1 0 11.4 0"/>',
    "download": '<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "focus": '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>',
    "chev-left": '<path d="M15 6l-6 6 6 6"/>',
    "chev-up": '<path d="M6 15l6-6 6 6"/>',
    "chev-right": '<path d="M9 6l6 6-6 6"/>',
    "chat": '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "bolt": '<path d="M13 3L5 14h6l-1 7 8-11h-6z"/>',
    "puzzle": '<path d="M9 4h6v4h4v6h-4v6H9v-6H5V8h4z"/>',
    "monitor": '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
    # 齒輪：路徑取自 Tabler Icons「settings」（MIT 授權，見 THIRD_PARTY_NOTICES.md）
    "settings": '<path d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 0 0 2.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 0 0 1.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 0 0-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 0 0-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 0 0-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 0 0-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 0 0 1.066-2.573c-.94-1.543.826-3.31 2.37-2.37c1 .608 2.296.07 2.572-1.065z"/><circle cx="12" cy="12" r="3"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
    "grid": '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
}


_ICON_CACHE: Dict[tuple, QIcon] = {}


def make_icon(name: str, color: str = MUTED, size: int = 20) -> QIcon:
    """把線條路徑畫成 QIcon（2 倍解析度，高 DPI 不糊）；同樣的圖示只畫一次"""
    key = (name, color, size)
    from ui.theme import manager
    key = key + (manager().is_light(),)
    hit = _ICON_CACHE.get(key)
    if hit is not None:
        return hit
    from ui.theme import themed_icon
    icon = themed_icon(lambda c: _make_icon_uncached(name, c, size), color)
    _ICON_CACHE[key] = icon
    return icon


def _make_icon_uncached(name: str, color: str, size: int) -> QIcon:
    body = _ICON_PATHS.get(name, "")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    px = QPixmap(size * 2, size * 2)
    px.fill(Qt.transparent)
    if QSvgRenderer is not None:
        r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        p = QPainter(px)
        r.render(p)
        p.end()
    px.setDevicePixelRatio(2.0)
    return QIcon(px)


# ───────────── 代理狀態 ─────────────

def agent_state(slot: Any) -> str:
    st = str(getattr(slot, "status", "IDLE") or "IDLE").upper()
    if st == "ERROR":
        return "quota" if getattr(slot, "error_kind", "") == "quota" else "err"
    if getattr(slot, "needs_user", False):
        return "wait"
    if st == "RUNNING":
        return "run"
    if st == "DONE":
        return "done"
    return "idle"


def order_by_attention(ids: Iterable[str], slots: Dict[str, Any]) -> List[str]:
    """出錯 → 有新回覆 → 執行中 → 待命 → 完成；同一類維持原本順序"""
    ids = list(ids)
    return sorted(ids, key=lambda a: (STATE_ORDER.get(agent_state(slots[a]), 9), ids.index(a)))


def last_preview(slot: Any, limit: int = 80) -> str:
    for m in reversed(list(getattr(slot, "messages", []) or [])):
        txt = str(m.get("text") or "").strip()
        if txt and m.get("role") in ("agent", "assistant", "user"):
            txt = " ".join(txt.split())
            return txt if len(txt) <= limit else txt[:limit] + "…"
    return str(getattr(slot, "task_summary", "") or "還沒有對話")


# ───────────── 左側圖示列 ─────────────

class IconRail(QFrame):
    """最左邊的細圖示列。按鈕：(key, 圖示, 說明)；同一組 checkable 按鈕互斥。"""

    clicked = Signal(str)

    def __init__(self, top: List[Tuple[str, str, str]], bottom: List[Tuple[str, str, str]], parent=None):
        super().__init__(parent)
        self.setObjectName("iconRail")
        self.setFixedWidth(56)
        self.setStyleSheet(
            f"QFrame#iconRail {{ background: {BG}; border-right: 1px solid {HAIR}; }}"
            f"QToolButton {{ background: transparent; border: none; border-radius: 10px; }}"
            f"QToolButton:hover {{ background: {SURF2}; }}"
            f"QToolButton:checked {{ background: {SURF3}; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 12, 8, 12)
        lay.setSpacing(6)
        logo = QLabel()
        logo.setFixedSize(36, 36)
        logo.setAlignment(Qt.AlignCenter)
        logo.setToolTip("Syntra 星樞")
        _png = Path(__file__).resolve().parent.parent / "assets" / "syntra_icon.png"
        _pm = QPixmap(str(_png)) if _png.exists() else QPixmap()
        if not _pm.isNull():  # 用 Syntra 原本的圖示
            dpr = self.devicePixelRatioF() or 1.0
            _pm = _pm.scaled(int(36 * dpr), int(36 * dpr), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            _pm.setDevicePixelRatio(dpr)
            logo.setPixmap(_pm)
            logo.setStyleSheet("background: transparent;")
        else:
            logo.setText("S")
            logo.setStyleSheet(f"background: {ACCENT}; color: {BG}; border-radius: 10px; font-weight: 700; font-size: 16px;")
        lay.addWidget(logo, 0, Qt.AlignHCenter)
        lay.addSpacing(8)
        self.buttons: Dict[str, QToolButton] = {}
        for key, icon, tip in top:
            if key == "-":
                line = QFrame()
                line.setFixedSize(26, 1)
                line.setStyleSheet("background: rgba(255,255,255,0.10);")
                lay.addSpacing(4)
                lay.addWidget(line, 0, Qt.AlignHCenter)
                lay.addSpacing(4)
                continue
            lay.addWidget(self._make(key, icon, tip), 0, Qt.AlignHCenter)
        lay.addStretch(1)
        for key, icon, tip in bottom:
            lay.addWidget(self._make(key, icon, tip), 0, Qt.AlignHCenter)

    def _make(self, key: str, icon: str, tip: str) -> QToolButton:
        b = QToolButton()
        b.setIcon(make_icon(icon))
        b.setIconSize(QSize(20, 20))
        b.setFixedSize(40, 40)
        b.setToolTip(tip)
        b.setAccessibleName(tip)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda _=False, k=key: self.clicked.emit(k))
        self.buttons[key] = b
        return b

    def set_checked(self, key: Optional[str]) -> None:
        for k, b in self.buttons.items():
            b.setCheckable(True)
            b.setChecked(k == key)


# ───────────── 對話清單（依釘選／今天／昨天分組） ─────────────

def _day_group(ts: float, now: Optional[float] = None) -> str:
    now = now or time.time()
    lt = time.localtime(now)
    midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    if ts >= midnight:
        return "今天"
    if ts >= midnight - 86400:
        return "昨天"
    if ts >= midnight - 6 * 86400:
        return "過去 7 天"
    return "更早"


def group_sessions(sessions: Dict[str, List[Dict[str, Any]]], now: Optional[float] = None) -> List[Tuple[str, List[Dict[str, Any]]]]:
    """永久＋暫存合在一起：釘選一組，其餘依最後更新日期分組（新的在前）"""
    allx = []
    for cat in ("permanent", "temp"):
        for s in sessions.get(cat, []) or []:
            allx.append(dict(s, category=cat))
    pinned = [s for s in allx if s.get("is_pinned")]
    rest = [s for s in allx if not s.get("is_pinned")]
    pinned.sort(key=lambda s: -(s.get("updated_at") or 0))
    rest.sort(key=lambda s: -(s.get("updated_at") or 0))
    out: List[Tuple[str, List[Dict[str, Any]]]] = []
    if pinned:
        out.append(("釘選", pinned))
    order = ["今天", "昨天", "過去 7 天", "更早"]
    buckets: Dict[str, List[Dict[str, Any]]] = {k: [] for k in order}
    for s in rest:
        buckets[_day_group(float(s.get("updated_at") or 0), now)].append(s)
    out.extend((k, buckets[k]) for k in order if buckets[k])
    return out


ROLE_ID = Qt.UserRole
ROLE_CAT = Qt.UserRole + 1
ROLE_HEADER = Qt.UserRole + 2


class ConversationList(QListWidget):
    """對話清單：組標題不能點；項目帶 session id 與分類（永久／暫存）"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("conversationList")
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTextElideMode(Qt.ElideRight)
        self.setUniformItemSizes(False)
        self.setStyleSheet(
            f"QListWidget#conversationList {{ background: transparent; color: {TEXT2}; outline: none; font-size: 13px; }}"
            f"QListWidget#conversationList::item {{ padding: 7px 10px; border-radius: 8px; margin: 1px 0; }}"
            f"QListWidget#conversationList::item:hover {{ background: #17191F; }}"
            f"QListWidget#conversationList::item:selected {{ background: {SURF2}; color: #F2F4F7; }}")

    def populate(self, groups: List[Tuple[str, List[Dict[str, Any]]]], current_id: Optional[str] = None) -> None:
        self.clear()
        for title, items in groups:
            h = QListWidgetItem(title)
            h.setFlags(Qt.NoItemFlags)
            h.setData(ROLE_HEADER, True)
            h.setForeground(Qt.gray)
            f = h.font()
            f.setPointSizeF(max(8.0, f.pointSizeF() * 0.9))
            h.setFont(f)
            self.addItem(h)
            for s in items:
                it = QListWidgetItem(str(s.get("title") or "未命名對話"))
                it.setData(ROLE_ID, s.get("id"))
                it.setData(ROLE_CAT, s.get("category", "temp"))
                t_str = time.strftime("%m/%d %H:%M", time.localtime(s["updated_at"])) if s.get("updated_at") else ""
                where = "永久保存" if s.get("category") == "permanent" else "暫存（2 週沒動會自動清理）"
                it.setToolTip(f"{s.get('title', '')}\n更新：{t_str}\n{where}\n訊息數：{s.get('message_count', 0)}")
                self.addItem(it)
                if current_id and s.get("id") == current_id:
                    it.setSelected(True)

    def show_results(self, query: str, results: List[Dict[str, Any]], current_id: Optional[str] = None) -> None:
        """搜尋模式：標題命中在前，內容命中附上找到的那一小段"""
        self.clear()
        h = QListWidgetItem(f"搜尋結果 · {len(results)} 筆" if results else f"找不到「{query.strip()}」")
        h.setFlags(Qt.NoItemFlags)
        h.setData(ROLE_HEADER, True)
        h.setForeground(Qt.gray)
        self.addItem(h)
        for r in results:
            s = r.get("session") or {}
            title = str(s.get("title") or "未命名對話")
            snip = r.get("snippet") or ""
            where = {"title": "標題符合", "fuzzy": "標題相近", "content": "內容符合"}.get(r.get("where"), "")
            it = QListWidgetItem(f"{title}\n{snip}" if snip else title)
            it.setData(ROLE_ID, s.get("id"))
            it.setData(ROLE_CAT, s.get("category", "temp"))
            t_str = time.strftime("%m/%d %H:%M", time.localtime(s["updated_at"])) if s.get("updated_at") else ""
            it.setToolTip(f"{title}\n{where}" + (f"：{snip}" if snip else "") + (f"\n更新：{t_str}" if t_str else ""))
            self.addItem(it)
            if current_id and s.get("id") == current_id:
                it.setSelected(True)

    def apply_filter(self, query: str) -> None:
        q = (query or "").strip().lower()
        for i in range(self.count()):
            it = self.item(i)
            if it.data(ROLE_HEADER):
                it.setHidden(bool(q))
            else:
                it.setHidden(bool(q) and q not in it.text().lower())


# ───────────── 代理卡片 ─────────────

class AgentCard(QPushButton):
    """一張代理卡：名稱＋狀態（或進行中的最後一句）。點一下切過去；右上角 ✕（或滑鼠中鍵）關閉。"""

    closeRequested = Signal()

    def __init__(self, name: str, state: str, detail: str, active: bool, width: int = 176, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(width, 58)
        self._close = QPushButton("✕", self)
        self._close.setFixedSize(20, 20)
        self._close.move(width - 24, 4)
        self._close.setCursor(Qt.PointingHandCursor)
        self._close.setToolTip("關閉這個代理（6 秒內可復原）")
        self._close.setAccessibleName("關閉代理")
        self._close.setStyleSheet(f"QPushButton {{ background: transparent; color: {TEXT2}; border: none; border-radius: 10px;"
                                  f" font-size: 11px; padding: 0; }}"
                                  f"QPushButton:hover {{ background: rgba(248,113,113,0.18); color: #f87171; }}")
        self._close.clicked.connect(self.closeRequested.emit)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(3)
        self._name_lbl = n = QLabel()
        n.setStyleSheet(f"color: {TEXT}; font-size: 13px; font-weight: 600; background: transparent; border: none;")
        n.setAttribute(Qt.WA_TransparentForMouseEvents)
        lay.addWidget(n)
        self._sub_lbl = sub = QLabel()
        sub.setAttribute(Qt.WA_TransparentForMouseEvents)
        lay.addWidget(sub)
        for w in (n, sub):
            w.setMinimumWidth(0)
            w.setMaximumWidth(width - 44)        # 留位置給右上角的 ✕
        self._shown = None
        self._base_w = width
        self.update_card(name, state, detail, active)

    def on_ui_scale(self, s: float) -> None:
        """字放大時整張卡一起變大，名稱和狀態才不會被切掉"""
        w, h = int(self._base_w * s), int(58 * s)
        if self.width() != w or self.height() != h:
            self.setFixedSize(w, h)
            self._close.move(w - 24, 4)
            for lb in (self._name_lbl, self._sub_lbl):
                lb.setMaximumWidth(w - 44)

    def update_card(self, name: str, state: str, detail: str, active: bool) -> None:
        """只改有變的部分（切換代理時不用整排卡片拆掉重建）"""
        key = (name, state, detail, active)
        if key == self._shown:
            return
        old = self._shown
        self._shown = key
        fg, border, label = STATE_STYLE.get(state, STATE_STYLE["idle"])
        if active:
            border = ACCENT
        self.setToolTip(f"{name}\n{label}\n{detail}")
        self.setAccessibleName(f"{name}，{label}")
        if old is None or old[1] != state or old[3] != active:
            bw = "1.5px" if active or state in ("err", "quota", "wait", "run") else "1px"
            self.setStyleSheet(
                f"QPushButton {{ background: {'#171B26' if active else SURF}; border: {bw} solid {border};"
                f" border-radius: 12px; text-align: left; padding: 0; }}"
                f"QPushButton:hover {{ background: {SURF2}; }}")
            self._sub_lbl.setStyleSheet(f"color: {fg}; font-size: 11.5px; background: transparent; border: none;")
        self._name_lbl.setText(name)
        self._sub_lbl.setText(label if state in ("err", "quota", "wait", "done", "idle") else (detail or label))
        self._close.setVisible(active or self.underMouse())
        self._close.raise_()
        from ui.font_scaler import apply_scale_to_widget_tree, chrome_scale, current_app_scale
        if current_app_scale() != 1.0:                  # 上面剛寫回原本字級，重新套目前的大小
            apply_scale_to_widget_tree(self, chrome_scale(current_app_scale()))

    def enterEvent(self, ev) -> None:  # noqa: N802
        super().enterEvent(ev)
        self._close.show()
        self._close.raise_()

    def leaveEvent(self, ev) -> None:  # noqa: N802
        super().leaveEvent(ev)
        self._close.setVisible(bool(self._shown and self._shown[3]))

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if ev.button() == Qt.MiddleButton and self.rect().contains(ev.position().toPoint()):
            self.closeRequested.emit()          # 滑鼠中鍵關閉，跟瀏覽器分頁一樣
            return
        super().mouseReleaseEvent(ev)


def elide(text: str, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


# ───────────── 代理總覽 ─────────────

class AgentOverview(QWidget):
    """很多代理同時跑時的總覽：四個數字、篩選、搜尋、卡片格。"""

    FILTERS = (("all", "全部"), ("need", "需要你"), ("run", "執行中"), ("done", "完成／待命"))

    def __init__(self, get_rows: Callable[[], List[Dict[str, Any]]], on_open: Callable[[str], None], parent=None):
        super().__init__(parent)
        self._get_rows = get_rows
        self._on_open = on_open
        self._filter = "all"
        self._sig = None
        self.setObjectName("agentOverview")
        self.setStyleSheet(f"QWidget#agentOverview {{ background: {BG}; }}")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 18, 24, 18)
        outer.setSpacing(14)

        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        self._tile_vals: Dict[str, QLabel] = {}
        for key, title, color in (("need", "需要你處理", "#8FB3FF"), ("err", "出錯／額度用完", "#FF8A8A"),
                                  ("run", "執行中", "#FFC979"), ("done", "完成／待命", "#7FE0AE")):
            box = QFrame()
            box.setStyleSheet(f"QFrame {{ background: {SURF}; border-radius: 14px; }}")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(16, 12, 16, 12)
            bl.setSpacing(2)
            t = QLabel(title)
            t.setStyleSheet(f"color: {MUTED}; font-size: 12px; background: transparent;")
            v = QLabel("0")
            v.setStyleSheet(f"color: {color}; font-size: 24px; font-weight: 600; background: transparent;")
            bl.addWidget(t)
            bl.addWidget(v)
            self._tile_vals[key] = v
            tiles.addWidget(box, 1)
        outer.addLayout(tiles)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self._chips: Dict[str, QPushButton] = {}
        for key, label in self.FILTERS:
            c = QPushButton(label)
            c.setCheckable(True)
            c.setCursor(Qt.PointingHandCursor)
            c.setStyleSheet(
                f"QPushButton {{ background: transparent; color: {TEXT2}; border: 1px solid rgba(255,255,255,0.12);"
                f" border-radius: 15px; padding: 5px 14px; font-size: 12.5px; }}"
                f"QPushButton:checked {{ background: {TEXT}; color: {BG}; border-color: {TEXT}; }}")
            c.clicked.connect(lambda _=False, k=key: self.set_filter(k))
            bar.addWidget(c)
            self._chips[key] = c
        bar.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜尋代理或任務")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(240)
        self.search.setStyleSheet(f"QLineEdit {{ background: {SURF}; color: {TEXT}; border: 1px solid {HAIR};"
                                  f" border-radius: 10px; padding: 6px 10px; }}")
        self.search.textChanged.connect(lambda *_: self.refresh(force=True))
        bar.addWidget(self.search)
        outer.addLayout(bar)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self._host = QWidget()
        self._host.setStyleSheet("background: transparent;")
        self._grid = QGridLayout(self._host)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(12)
        self._scroll.setWidget(self._host)
        outer.addWidget(self._scroll, 1)
        self._chips["all"].setChecked(True)

    def set_filter(self, key: str) -> None:
        self._filter = key
        for k, c in self._chips.items():
            c.setChecked(k == key)
        self.refresh(force=True)

    def resizeEvent(self, ev):  # noqa: N802
        super().resizeEvent(ev)
        self.refresh(force=True)

    def _columns(self) -> int:
        w = max(1, self._scroll.viewport().width())
        return max(1, (w + 12) // (260 + 12))

    def refresh(self, force: bool = False) -> None:
        if not self.isVisible() and not force:
            return
        rows = self._get_rows()
        counts = {"err": 0, "wait": 0, "run": 0, "done": 0}
        for r in rows:
            st = r["state"]
            if st == "quota":
                st = "err"
            if st in ("done", "idle"):
                counts["done"] += 1
            elif st in counts:
                counts[st] += 1
        self._tile_vals["need"].setText(str(counts["err"] + counts["wait"]))
        self._tile_vals["err"].setText(str(counts["err"]))
        self._tile_vals["run"].setText(str(counts["run"]))
        self._tile_vals["done"].setText(str(counts["done"]))
        total = len(rows)
        need = counts["err"] + counts["wait"]
        labels = {"all": f"全部 {total}", "need": f"需要你 {need}", "run": f"執行中 {counts['run']}",
                  "done": f"完成／待命 {counts['done']}"}
        for k, c in self._chips.items():
            c.setText(labels[k])

        f = self._filter
        q = self.search.text().strip().lower()
        shown = []
        for r in rows:
            st = r["state"]
            if f == "need" and st not in ("err", "quota", "wait"):
                continue
            if f == "run" and st != "run":
                continue
            if f == "done" and st not in ("done", "idle"):
                continue
            if q and q not in (r["name"] + " " + r["preview"]).lower():
                continue
            shown.append(r)
        cols = self._columns()
        sig = (cols, tuple((r["id"], r["name"], r["state"], r["preview"], r.get("model", "")) for r in shown))
        if sig == self._sig and not force:
            return
        if sig == self._sig:
            return
        self._sig = sig
        while self._grid.count():
            it = self._grid.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        if not shown:
            empty = QLabel("沒有符合的代理")
            empty.setStyleSheet(f"color: {MUTED}; padding: 24px; background: transparent;")
            self._grid.addWidget(empty, 0, 0)
            return
        for i, r in enumerate(shown):
            self._grid.addWidget(self._card(r), i // cols, i % cols)
        self._grid.setRowStretch(len(shown) // cols + 1, 1)
        for c in range(cols):
            self._grid.setColumnStretch(c, 1)

    def _card(self, r: Dict[str, Any]) -> QWidget:
        fg, border, label = STATE_STYLE.get(r["state"], STATE_STYLE["idle"])
        b = QPushButton()
        b.setCursor(Qt.PointingHandCursor)
        b.setMinimumHeight(116)
        b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        b.setAccessibleName(f"{r['name']}，{label}")
        b.setToolTip(f"{r['name']}\n{label}\n{r['preview']}")
        b.setStyleSheet(f"QPushButton {{ background: {SURF}; border: 1px solid {border}; border-radius: 14px;"
                        f" text-align: left; padding: 0; }} QPushButton:hover {{ background: {SURF2}; }}")
        b.clicked.connect(lambda _=False, a=r["id"]: self._on_open(a))
        lay = QVBoxLayout(b)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(8)
        dot = QLabel()
        dot.setFixedSize(8, 8)
        dot.setStyleSheet(f"background: {fg}; border-radius: 4px;")
        name = QLabel(elide(r["name"], 22))
        name.setStyleSheet(f"color: {TEXT}; font-size: 13.5px; font-weight: 600; background: transparent;")
        st = QLabel(label)
        st.setStyleSheet(f"color: {fg}; font-size: 11.5px; background: transparent;")
        head.addWidget(dot)
        head.addWidget(name, 1)
        head.addWidget(st)
        lay.addLayout(head)
        prev = QLabel(elide(r["preview"], 70))
        prev.setWordWrap(True)
        prev.setStyleSheet(f"color: {MUTED}; font-size: 12px; background: transparent;")
        lay.addWidget(prev, 1)
        foot = QLabel(r.get("model") or "")
        foot.setStyleSheet(f"color: {MUTED}; font-size: 11.5px; background: transparent;")
        lay.addWidget(foot)
        for w in (dot, name, st, prev, foot):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        return b


# ───────────── 待處理輪播 ─────────────

from PySide6.QtCore import QEasingCurve, QRectF, QVariantAnimation  # noqa: E402
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainterPath, QPen  # noqa: E402


class AttentionCarousel(QWidget):
    """環狀輪播：中間大卡是目前這一件，左右兩張半透明露出，第一張和最後一張相連。
    可以點旁邊的卡、按左右箭頭、滾輪或左右拖曳轉動；停下來就切到那個代理。"""

    picked = Signal(str)
    open_overview = Signal()

    CARD_W, CARD_H, STEP = 300.0, 150.0, 280.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("attentionCarousel")
        self.setMinimumHeight(232)
        self.setMaximumHeight(232)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("需要你處理的代理輪播（左右鍵切換）")
        self._items: List[Dict[str, Any]] = []
        self._pos = 0.0           # 不取餘數的位置，動畫才能走最短路
        self._background = 0
        self._drag_x: Optional[float] = None
        self._drag_pos = 0.0
        self._moved = False
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(380)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self._anim.finished.connect(self._settle)

        self.btn_prev = self._nav_btn("‹", "上一個", -1)
        self.btn_next = self._nav_btn("›", "下一個", 1)
        self.btn_bg = QPushButton(self)
        self.btn_bg.setCursor(Qt.PointingHandCursor)
        self.btn_bg.setStyleSheet(f"QPushButton {{ background: transparent; color: {TEXT2}; border: 1px solid rgba(255,255,255,0.10);"
                                  f" border-radius: 13px; padding: 3px 12px; font-size: 12px; }}"
                                  f"QPushButton:hover {{ background: {SURF2}; }}")
        self.btn_bg.clicked.connect(self.open_overview.emit)

    def _nav_btn(self, text: str, tip: str, step: int) -> QPushButton:
        b = QPushButton(text, self)
        b.setFixedSize(36, 36)
        b.setToolTip(tip)
        b.setAccessibleName(tip)
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet(f"QPushButton {{ background: {SURF}; color: {TEXT}; border: 1px solid rgba(255,255,255,0.12);"
                        f" border-radius: 18px; font-size: 20px; padding: 0 0 3px 0; }}"
                        f"QPushButton:hover {{ background: {SURF2}; }}")
        b.clicked.connect(lambda: self.step(step))
        return b

    # ---- 資料 ----
    def set_items(self, items: List[Dict[str, Any]], background: int, current_id: Optional[str] = None) -> None:
        """items：[{id, name, state, preview, model}]；保持目前那一件在中間"""
        old_id = self.current_id()
        self._items = list(items)
        self._background = background
        self.btn_bg.setText(f"背景執行中 {background} 個 · 看總覽")
        want = current_id or old_id
        idx = next((i for i, it in enumerate(self._items) if it["id"] == want), None)
        if idx is not None and self._anim.state() != QVariantAnimation.Running and self._drag_x is None:
            self._pos = float(idx)
        elif self._items:
            self._pos = float(round(self._pos) % len(self._items))
        self.btn_prev.setVisible(len(self._items) > 1)
        self.btn_next.setVisible(len(self._items) > 1)
        self._layout_buttons()
        self.update()

    def current_id(self) -> Optional[str]:
        if not self._items:
            return None
        return self._items[int(round(self._pos)) % len(self._items)]["id"]

    # ---- 轉動 ----
    def step(self, d: int) -> None:
        if len(self._items) < 2:
            return
        start = self._anim.currentValue() if self._anim.state() == QVariantAnimation.Running else self._pos
        target = round(float(start)) + d
        self._animate_to(float(target))

    def go_to(self, idx: int) -> None:
        n = len(self._items)
        if not n:
            return
        cur = self._pos
        delta = (idx - round(cur)) % n
        if delta > n / 2:
            delta -= n
        self._animate_to(float(round(cur) + delta))

    def _animate_to(self, target: float) -> None:
        self._anim.stop()
        if _reduce_motion():
            self._pos = target
            self._settle()
            return
        self._anim.setStartValue(float(self._pos))
        self._anim.setEndValue(float(target))
        self._anim.start()

    def _on_anim(self, v) -> None:
        self._pos = float(v)
        self.update()

    def _settle(self) -> None:
        self.update()
        cid = self.current_id()
        if cid:
            self.picked.emit(cid)

    # ---- 版面 ----
    def resizeEvent(self, ev):  # noqa: N802
        super().resizeEvent(ev)
        self._layout_buttons()

    def _layout_buttons(self) -> None:
        w = self.width()
        cy = 20 + int(self.CARD_H) // 2
        self.btn_prev.move(16, cy - 18 + 14)
        self.btn_next.move(w - 52, cy - 18 + 14)
        self.btn_bg.adjustSize()
        self.btn_bg.move(w - self.btn_bg.width() - 16, 8)

    def _geom(self, offset: float) -> Tuple[QRectF, float, float]:
        a = abs(offset)
        scale = 1.0 - min(a, 2.0) * 0.15
        opacity = max(0.0, 1.0 - a * 0.42) if a <= 2.4 else 0.0
        w, h = self.CARD_W * scale, self.CARD_H * scale
        step = min(self.STEP, max(160.0, (self.width() - 120) / 3.2))
        cx = self.width() / 2 + offset * step
        cy = 34 + self.CARD_H / 2
        return QRectF(cx - w / 2, cy - h / 2, w, h), scale, opacity

    def _offsets(self) -> List[Tuple[int, float]]:
        n = len(self._items)
        out = []
        for i in range(n):
            o = (i - self._pos) % n
            if o > n / 2:
                o -= n
            out.append((i, o))
        return sorted(out, key=lambda t: -abs(t[1]))

    def paintEvent(self, ev):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        light = _is_light()
        bg_card = QColor("#FFFFFF") if light else QColor(SURF)
        bg_center = QColor("#F4F6FB") if light else QColor("#181A21")
        fg = QColor("#1F2430") if light else QColor(TEXT)
        fg2 = QColor("#4A5263") if light else QColor(TEXT2)
        muted = QColor("#5F6675") if light else QColor(MUTED)
        if not self._items:
            p.setPen(muted)
            f = self.font()
            f.setPointSizeF(f.pointSizeF() * 1.05)
            p.setFont(f)
            p.drawText(self.rect().adjusted(0, 20, 0, -30), Qt.AlignCenter,
                       "目前沒有需要你處理的代理\n執行中的代理都在背景跑，有新回覆或出錯會自動排到這裡")
            return
        for i, o in self._offsets():
            rect, scale, op = self._geom(o)
            if op <= 0.01:
                continue
            it = self._items[i]
            fgc, border, label = STATE_STYLE.get(it["state"], STATE_STYLE["idle"])
            p.setOpacity(op)
            path = QPainterPath()
            path.addRoundedRect(rect, 16, 16)
            p.fillPath(path, bg_center if abs(o) < 0.5 else bg_card)
            pen_c = QColor(fgc) if abs(o) < 0.5 else QColor(255, 255, 255, 22) if not light else QColor(0, 0, 0, 30)
            p.setPen(QPen(pen_c, 1.6 if abs(o) < 0.5 else 1.0))
            p.drawPath(path)
            pad = 16 * scale
            x, y, w = rect.x() + pad, rect.y() + pad, rect.width() - 2 * pad
            f = QFont(self.font())
            f.setPointSizeF(max(7.0, 9.0 * scale))
            p.setFont(f)
            p.setPen(muted)
            p.drawText(QRectF(x, y, 40 * scale, 18 * scale), Qt.AlignLeft | Qt.AlignVCenter, f"#{i + 1}")
            p.setBrush(QColor(fgc))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QRectF(x + 34 * scale, y + 6 * scale, 7 * scale, 7 * scale))
            p.setPen(QColor(fgc))
            p.drawText(QRectF(x + 46 * scale, y, w, 18 * scale), Qt.AlignLeft | Qt.AlignVCenter, label)
            f2 = QFont(self.font())
            f2.setPointSizeF(max(8.0, 12.0 * scale))
            f2.setBold(True)
            p.setFont(f2)
            p.setPen(fg)
            fm2 = QFontMetrics(f2)
            p.drawText(QRectF(x, y + 24 * scale, w, 24 * scale), Qt.AlignLeft | Qt.AlignVCenter,
                       fm2.elidedText(it["name"], Qt.ElideRight, int(w)))
            f3 = QFont(self.font())
            f3.setPointSizeF(max(7.0, 9.5 * scale))
            p.setFont(f3)
            p.setPen(fg2)
            fm3 = QFontMetrics(f3)
            txt = it.get("preview") or ""
            lines, rest = [], txt
            for _ in range(3):
                if not rest:
                    break
                cut = len(rest)
                while cut > 1 and fm3.horizontalAdvance(rest[:cut]) > w:
                    cut -= 1
                lines.append(rest[:cut])
                rest = rest[cut:]
            if rest and lines:
                lines[-1] = fm3.elidedText(lines[-1] + rest, Qt.ElideRight, int(w))
            ly = y + 54 * scale
            for ln in lines:
                p.drawText(QRectF(x, ly, w, fm3.height()), Qt.AlignLeft | Qt.AlignVCenter, ln)
                ly += fm3.height() + 2
        p.setOpacity(1.0)
        n = len(self._items)
        p.setPen(muted)
        p.setFont(self.font())
        p.drawText(QRectF(0, self.height() - 26, self.width(), 20), Qt.AlignCenter,
                   f"{int(round(self._pos)) % n + 1} / {n}　·　左右拖曳、滾輪或方向鍵切換")

    # ---- 操作 ----
    def _hit(self, pt) -> Optional[int]:
        for i, o in sorted(self._offsets(), key=lambda t: abs(t[1])):
            rect, _, op = self._geom(o)
            if op > 0.05 and rect.contains(pt):
                return i
        return None

    def mousePressEvent(self, ev):  # noqa: N802
        if ev.button() == Qt.LeftButton and self._items:
            self._anim.stop()
            self._drag_x = ev.position().x()
            self._drag_pos = self._pos
            self._moved = False
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):  # noqa: N802
        if self._drag_x is not None and len(self._items) > 1:
            dx = ev.position().x() - self._drag_x
            if abs(dx) > 6:
                self._moved = True
            if self._moved:
                step = min(self.STEP, max(160.0, (self.width() - 120) / 3.2))
                self._pos = self._drag_pos - dx / step
                self.update()
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev):  # noqa: N802
        if self._drag_x is None:
            return super().mouseReleaseEvent(ev)
        self._drag_x = None
        if self._moved:
            self._animate_to(float(round(self._pos)))
        else:
            i = self._hit(ev.position())
            if i is not None:
                if i == int(round(self._pos)) % max(1, len(self._items)):
                    self.picked.emit(self._items[i]["id"])
                else:
                    self.go_to(i)
        super().mouseReleaseEvent(ev)

    def wheelEvent(self, ev):  # noqa: N802
        d = ev.angleDelta().y() or ev.angleDelta().x()
        if d:
            self.step(-1 if d > 0 else 1)
            ev.accept()

    def keyPressEvent(self, ev):  # noqa: N802
        if ev.key() == Qt.Key_Left:
            self.step(-1)
        elif ev.key() == Qt.Key_Right:
            self.step(1)
        else:
            super().keyPressEvent(ev)


def _is_light() -> bool:
    try:
        from ui.theme import manager
        return manager().is_light()
    except Exception:
        return False


def _reduce_motion() -> bool:
    """Windows「顯示動畫」關掉時不播轉動動畫"""
    try:
        import ctypes
        v = ctypes.c_int(1)
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(v), 0)  # SPI_GETCLIENTAREAANIMATION
        return not bool(v.value)
    except Exception:
        return False


# ───────────── ＋ 面板：加入內容、叫出功能、常用指令（可搜尋） ─────────────

_ICON_PATHS.update({
    "file": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
    "shot": '<path d="M4 8V6a2 2 0 0 1 2-2h2M16 4h2a2 2 0 0 1 2 2v2M20 16v2a2 2 0 0 1-2 2h-2M8 20H6a2 2 0 0 1-2-2v-2"/>',
    "snip": '<path d="M4 4h6M4 4v6M20 20h-6M20 20v-6"/><rect x="9" y="9" width="6" height="6" rx="1"/>',
    "at": '<circle cx="12" cy="12" r="4"/><path d="M16 12v1.5a2.5 2.5 0 0 0 5 0V12a9 9 0 1 0-3.5 7.1"/>',
    "globe": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 3 2.5 15 0 18M12 3c-2.5 3-2.5 15 0 18"/>',
    "agent": '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
    "slash": '<path d="M15 4L9 20"/>',
    "shield": '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>',
    "pulse": '<path d="M3 12h4l3-7 4 14 3-7h4"/>',
    "bell": '<path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
    "spark": '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5L18 18M6 18l2.5-2.5M15.5 8.5L18 6"/>',
})


class PlusPanel(QFrame):
    """按「＋」跳出的面板。entries：attach / tools 兩組 (圖示, 名稱, 說明, 動作)；commands：(指令, 名稱, 說明, 動作)"""

    def __init__(self, attach, tools, commands, parent=None):
        # 不用 Qt.Popup：彈出選單型視窗不會變成「作用中視窗」，Windows 的輸入法（注音、倉頡…）就切不到搜尋框。
        # 改成一般的無邊框小視窗，打開時拿到焦點，點到外面（失去作用中）或按 Esc 就關。
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setObjectName("plusPanel")
        self.setFixedWidth(420)
        self.setStyleSheet(
            f"QFrame#plusPanel {{ background: #16181E; border: 1px solid rgba(255,255,255,0.12); border-radius: 14px; }}"
            f"QLabel#sec {{ color: {MUTED}; font-size: 11.5px; padding: 2px 4px; background: transparent; }}"
            f"QPushButton#tile {{ background: {SURF2}; color: {TEXT}; border: 1px solid rgba(255,255,255,0.06);"
            f" border-radius: 12px; font-size: 12.5px; padding: 6px 4px; }}"
            f"QPushButton#tile:hover {{ background: {SURF3}; border-color: rgba(91,140,255,0.6); }}"
            f"QPushButton#row {{ background: transparent; color: {TEXT}; border: none; border-radius: 9px;"
            f" text-align: left; padding: 7px 8px; font-size: 13px; }}"
            f"QPushButton#row:hover {{ background: {SURF2}; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜尋功能、技能或指令（可直接打字）")
        self.search.setClearButtonEnabled(True)
        self.search.setStyleSheet(f"QLineEdit {{ background: #0E0F13; color: {TEXT}; border: 1px solid rgba(255,255,255,0.08);"
                                  f" border-radius: 10px; padding: 7px 10px; font-size: 13px; }}")
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._run_first)
        lay.addWidget(self.search)

        self._items: List[Tuple[QWidget, str, Callable]] = []
        self._sections: List[Tuple[QLabel, List[QWidget]]] = []

        sec = self._section(lay, "加入內容")
        grid = QGridLayout()
        grid.setSpacing(6)
        tiles = []
        for i, (icon, name, tip, fn) in enumerate(attach):
            b = QPushButton(name)
            b.setObjectName("tile")
            b.setIcon(make_icon(icon, "#A9C1FF"))
            b.setIconSize(QSize(18, 18))
            b.setMinimumHeight(52)
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, f=fn: self._run(f))
            grid.addWidget(b, i // 3, i % 3)
            tiles.append(b)
            self._items.append((b, f"{name} {tip}", fn))
        lay.addLayout(grid)
        self._sections.append((sec, tiles))

        sec = self._section(lay, "叫出功能")
        rows = [self._row(lay, icon, name, tip, fn) for icon, name, tip, fn in tools]
        self._sections.append((sec, rows))

        if commands:
            sec = self._section(lay, "指令")
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setStyleSheet("QScrollArea { background: transparent; }")
            scroll.setMaximumHeight(190)
            host = QWidget()
            host.setStyleSheet("background: transparent;")
            hl = QVBoxLayout(host)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(0)
            crow = [self._row(hl, "slash", f"{c}  {name}", desc, fn) for c, name, desc, fn in commands]
            hl.addStretch(1)
            scroll.setWidget(host)
            lay.addWidget(scroll)
            self._sections.append((sec, crow))
        self._empty = QLabel("找不到符合的功能")
        self._empty.setObjectName("sec")
        self._empty.hide()
        lay.addWidget(self._empty)

    def _section(self, lay, title: str) -> QLabel:
        lb = QLabel(title)
        lb.setObjectName("sec")
        lay.addWidget(lb)
        return lb

    def _row(self, lay, icon, name, tip, fn) -> QPushButton:
        b = QPushButton(name.replace("&", "&&"))   # 「&」在按鈕上會被當成快捷鍵記號吃掉
        b.setObjectName("row")
        if tip:   # 說明放右邊、淡色，不跟名稱擠在一起
            hl = QHBoxLayout(b)
            hl.setContentsMargins(0, 0, 10, 0)
            hl.addStretch(1)
            hint = QLabel(tip)
            hint.setAttribute(Qt.WA_TransparentForMouseEvents)
            hint.setStyleSheet(f"color: {MUTED}; font-size: 11.5px; background: transparent;")
            hl.addWidget(hint)
        b.setIcon(make_icon(icon, TEXT2, 16))
        b.setIconSize(QSize(16, 16))
        b.setToolTip(tip)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda _=False, f=fn: self._run(f))
        lay.addWidget(b)
        self._items.append((b, f"{name} {tip}", fn))
        return b

    def _filter(self, q: str) -> None:
        q = q.strip().lower()
        any_shown = False
        for sec, widgets in self._sections:
            shown = 0
            for w in widgets:
                text = next(t for ww, t, _ in self._items if ww is w)
                ok = not q or q in text.lower()
                w.setVisible(ok)
                shown += ok
            sec.setVisible(shown > 0)
            any_shown = any_shown or shown > 0
        self._empty.setVisible(not any_shown)
        self.adjustSize()

    def show(self) -> None:  # noqa: D401
        super().show()
        self.raise_()
        self.activateWindow()

    def changeEvent(self, ev) -> None:  # noqa: N802
        super().changeEvent(ev)
        if ev.type() == QEvent.ActivationChange and self.isActiveWindow():
            self._was_active = True
        if ev.type() == QEvent.ActivationChange and not self.isActiveWindow() and self.isVisible():
            QTimer.singleShot(0, self._close_if_inactive)   # 點到外面：關掉（等一下再看，避免切換中途誤關）

    def _close_if_inactive(self) -> None:
        # 只有「曾經是作用中視窗、後來被點到外面」才關；沒拿到作用中（Windows 不讓搶前景）就不要一打開就自己關掉
        if self.isVisible() and not self.isActiveWindow() and getattr(self, "_was_active", False):
            self.close()

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if ev.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(ev)

    def _run_first(self) -> None:
        for w, _, fn in self._items:
            if w.isVisible():
                self._run(fn)
                return

    def _run(self, fn) -> None:
        self.close()
        try:
            fn()
        except Exception as e:
            print(f"[PlusPanel] {e}")

    def popup_above(self, anchor: QWidget) -> None:
        self.adjustSize()
        g = anchor.mapToGlobal(QPoint(0, 0))
        y = g.y() - self.sizeHint().height() - 8
        scr = anchor.screen().availableGeometry() if anchor.screen() else None
        if scr is not None and y < scr.top():
            y = g.y() + anchor.height() + 8
        self.move(g.x(), y)
        self.show()
        self.search.setFocus()


# ───────────── 提示泡泡（可帶「復原」之類的按鈕） ─────────────

from PySide6.QtCore import QTimer as _QTimer  # noqa: E402


class Toast(QFrame):
    """浮在視窗下方中間的小提示；action 有給就多一顆按鈕（例如「復原」）。"""

    _LEVELS = {"info": ("rgba(255,255,255,0.12)", "#23262F", ""),
               "ok": ("#22C55E", "#16241C", "✓"),
               "warn": ("#F59E0B", "#2A2214", "⚠"),
               "error": ("#EF4444", "#2C1618", "⚠")}

    def __init__(self, host: QWidget, text: str, action_text: str = "", action: Optional[Callable] = None,
                 ms: int = 6000, on_timeout: Optional[Callable] = None, level: str = "info",
                 at: Optional[QPoint] = None):
        super().__init__(host)
        self.setObjectName("toast")
        self._at = at
        border, bg, mark = self._LEVELS.get(level, self._LEVELS["info"])
        width = 1 if level == "info" else 2
        self.setStyleSheet(f"QFrame#toast {{ background: {bg}; border: {width}px solid {border}; border-radius: 12px; }}"
                           f"QLabel {{ color: {TEXT}; font-size: 13px; background: transparent; }}"
                           f"QPushButton {{ background: transparent; color: #8FB3FF; border: none; font-size: 13px;"
                           f" font-weight: 600; padding: 2px 6px; }} QPushButton:hover {{ color: #B7CDFF; }}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 10, 10, 10)
        lay.setSpacing(12)
        if mark:
            icon = QLabel(mark)
            icon.setStyleSheet(f"color: {border}; font-size: 18px; font-weight: 700;")
            lay.addWidget(icon)
        msg = QLabel(text)
        msg.setWordWrap(True)
        msg.setMaximumWidth(460)
        if level in ("warn", "error"):
            msg.setStyleSheet("font-size: 14px; font-weight: 600;")
        lay.addWidget(msg)
        self._on_timeout = on_timeout
        self._done = False
        if action is not None:
            b = QPushButton(action_text or "復原")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda: self._finish(action))
            lay.addWidget(b)
        x = QPushButton("✕")
        x.setAccessibleName("關閉提示")
        x.setStyleSheet(f"QPushButton {{ color: {MUTED}; font-weight: 400; }}")
        x.clicked.connect(lambda: self._finish(None))
        lay.addWidget(x)
        self.adjustSize()
        self._place()
        self.show()
        self.raise_()
        _QTimer.singleShot(ms, lambda: self._finish(None))

    def _place(self) -> None:
        host = self.parentWidget()
        if self._at is not None:          # 跳在出事的地方旁邊（例如放開滑鼠的位置），不超出畫面
            x = min(max(8, self._at.x() - self.width() // 2), max(8, host.width() - self.width() - 8))
            y = self._at.y() + 18
            if y + self.height() > host.height() - 8:
                y = self._at.y() - self.height() - 18
            self.move(x, max(8, y))
            return
        self.move(max(8, (host.width() - self.width()) // 2), max(8, host.height() - self.height() - 96))

    def _finish(self, action) -> None:
        if self._done:
            return
        self._done = True
        try:
            if action is not None:
                action()
            elif self._on_timeout is not None:
                self._on_timeout()
        finally:
            self.hide()
            self.deleteLater()


def show_toast(host: QWidget, text: str, action_text: str = "", action: Optional[Callable] = None,
               ms: int = 6000, on_timeout: Optional[Callable] = None, level: str = "info",
               at: Optional[QPoint] = None) -> Toast:
    """level：info（一般）／ok（成功，綠框）／warn（注意，橘框）／error（錯誤，紅框＋⚠）。at：要跳在哪（host 座標）。"""
    for old in host.findChildren(Toast):   # 同時只留一個，舊的直接收掉（照它自己的逾時處理）
        old._finish(None)
    if level == "error":
        try:
            from PySide6.QtWidgets import QApplication
            QApplication.beep()
        except Exception:
            pass
    return Toast(host, text, action_text, action, ms, on_timeout, level, at)


# ───────────── 空白對話的引導 ─────────────

class EmptyState(QWidget):
    """新對話還沒有內容時，畫面中間的說明＋範例任務（點一下就直接開始做）"""

    def __init__(self, examples: List[Tuple[str, str]], on_pick: Callable[[str], None], parent=None):
        super().__init__(parent)
        self.setObjectName("emptyState")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("QWidget#emptyState { background: transparent; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(10)
        lay.addStretch(1)
        t = QLabel("想讓 Syntra 幫你做什麼？")
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet(f"color: {TEXT}; font-size: 20px; font-weight: 600; background: transparent;")
        lay.addWidget(t)
        s = QLabel("用一般說話的方式交代就好，它會自己操作電腦上的軟體和網頁。也可以按「＋」附檔案、分享螢幕，或按 Ctrl+K 找任何功能。")
        s.setWordWrap(True)
        s.setAlignment(Qt.AlignCenter)
        s.setMaximumWidth(560)
        self._sub = s
        s.setStyleSheet(f"color: {MUTED}; font-size: 13px; background: transparent;")
        lay.addWidget(s, 0, Qt.AlignHCenter)
        grid = QGridLayout()
        grid.setSpacing(10)
        for i, (title, prompt) in enumerate(examples):
            b = QPushButton(title)
            b.setToolTip(prompt)
            b.setCursor(Qt.PointingHandCursor)
            b.setMinimumHeight(48)
            b.setStyleSheet(f"QPushButton {{ background: {SURF}; color: {TEXT2}; border: 1px solid {HAIR};"
                            f" border-radius: 12px; padding: 8px 14px; font-size: 13px; text-align: left; }}"
                            f"QPushButton:hover {{ background: {SURF2}; color: {TEXT}; }}")
            b.clicked.connect(lambda _=False, p=prompt: on_pick(p))
            grid.addWidget(b, i // 2, i % 2)
        box = QWidget()
        box.setMaximumWidth(620)
        self._box = box
        box.setLayout(grid)
        lay.addSpacing(8)
        lay.addWidget(box, 0, Qt.AlignHCenter)
        lay.addStretch(2)


    def on_ui_scale(self, s: float) -> None:
        self._sub.setMaximumWidth(int(560 * max(1.0, s)))
        self._box.setMaximumWidth(int(620 * max(1.0, s)))


# ───────────── 第一次使用的導覽 ─────────────

class Tour(QFrame):
    """一步一步指出介面上的位置：(元件, 標題, 說明)。結束或略過時呼叫 on_done。"""

    def __init__(self, host: QWidget, steps: List[Tuple[QWidget, str, str]], on_done: Callable[[], None]):
        super().__init__(host)
        self.setObjectName("tour")
        self.setStyleSheet(f"QFrame#tour {{ background: #1B2233; border: 1.5px solid {ACCENT}; border-radius: 14px; }}"
                           f"QLabel {{ background: transparent; }}")
        self._steps = [s for s in steps if s[0] is not None and s[0].isVisible()]
        self._i = 0
        self._on_done = on_done
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(6)
        self._count = QLabel()
        self._count.setStyleSheet(f"color: {MUTED}; font-size: 11.5px;")
        self._title = QLabel()
        self._title.setStyleSheet(f"color: {TEXT}; font-size: 14.5px; font-weight: 600;")
        self._body = QLabel()
        self._body.setWordWrap(True)
        self._body.setStyleSheet(f"color: {TEXT2}; font-size: 13px;")
        lay.addWidget(self._count)
        lay.addWidget(self._title)
        lay.addWidget(self._body)
        row = QHBoxLayout()
        skip = QPushButton("略過導覽")
        skip.setStyleSheet(f"QPushButton {{ background: transparent; color: {MUTED}; border: none; font-size: 12.5px; }}")
        skip.clicked.connect(self._end)
        self._next = QPushButton()
        self._next.setStyleSheet(f"QPushButton {{ background: {ACCENT}; color: {BG}; border: none; border-radius: 8px;"
                                 f" padding: 6px 14px; font-size: 13px; font-weight: 600; }}")
        self._next.clicked.connect(self._advance)
        row.addWidget(skip)
        row.addStretch(1)
        row.addWidget(self._next)
        lay.addLayout(row)
        self.setFixedWidth(320)
        if not self._steps:          # 還看不到任何目標：不算看過，下次再顯示
            self._on_done = lambda: None
            _QTimer.singleShot(0, self._end)
            return
        self._show_step()

    def _show_step(self) -> None:
        w, title, body = self._steps[self._i]
        self._count.setText(f"新介面導覽 {self._i + 1} / {len(self._steps)}")
        self._title.setText(title)
        self._body.setText(body)
        self._next.setText("開始使用" if self._i == len(self._steps) - 1 else "下一步")
        self.adjustSize()
        host = self.parentWidget()
        g = w.mapTo(host, QPoint(0, 0))
        x = g.x() + w.width() + 12
        y = g.y()
        if x + self.width() > host.width() - 8:
            x = max(8, g.x() - self.width() - 12)
        if x < 8 or abs(x - g.x()) > host.width():   # 左右都放不下：放在下面
            x = min(max(8, g.x()), host.width() - self.width() - 8)
            y = g.y() + w.height() + 10
        if y + self.height() > host.height() - 8:
            y = max(8, g.y() - self.height() - 10)
        self.move(x, max(8, y))
        self.show()
        self.raise_()

    def _advance(self) -> None:
        self._i += 1
        if self._i >= len(self._steps):
            self._end()
        else:
            self._show_step()

    def _end(self) -> None:
        self.hide()
        self.deleteLater()
        try:
            self._on_done()
        except Exception:
            pass
