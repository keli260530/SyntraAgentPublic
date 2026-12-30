# -*- coding: utf-8 -*-
"""
代理畫布：每個代理一張卡片，工具（便利貼 / 圖片 / 連結 / 讀取電腦）也是卡片。

- 每張卡片上下左右四邊都有 ● 接點；從任一個接點拖線到另一張卡片：
    代理 → 代理：選「串接（共用終端＋互傳訊息）」「開始對話」「掛為子代理」
    代理 ↔ 工具：把工具連給代理（一個工具可以連很多代理，一個代理也可以連很多工具）
- 線：灰色虛線＝主代理→子代理；青色＝串接；琥珀色點線＝工具。線上按右鍵可以斷開。
- 卡片右鍵：代理（開啟、新增子代理、模型、設為主控、重新命名、關閉）；工具（編輯、刪除）。
- 空白處右鍵：新增主代理、新增工具；滾輪縮放；卡片可拖動。

畫布只負責顯示與操作，資料與動作都透過 CanvasModel（由主視窗提供）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QLineF, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPainterPathStroker, QPen, QPixmap
)
from PySide6.QtWidgets import (
    QApplication, QGraphicsItem, QGraphicsLineItem, QGraphicsObject, QGraphicsPathItem, QGraphicsScene, QGraphicsView,
    QHBoxLayout, QMenu, QTabBar, QWidget
)

from ui.usage_bar import usage_color, usage_text
from ui.font_scaler import current_app_scale
from ui.theme import pc

CARD_W, CARD_H = 310.0, 224.0
MIN_CARD_W, MIN_CARD_H = 240.0, 175.0
MAX_CARD_W, MAX_CARD_H = 780.0, 640.0
MODEL_CHIP = QRectF(10, 45, CARD_W - 20, 22)  # 卡片上的模型標籤（點一下選模型）
TOOL_W, TOOL_H = 220.0, 124.0
PORT_R = 6.5
PORT_HIT_PX = 18       # 接點可以按的範圍（螢幕像素；畫布縮小時不會跟著變小）
LINK_SNAP_PX = 60      # 拉線放開時，離卡片這麼近就算連到（螢幕像素）
RESIZE_GRIP = 18.0
RESIZE_EDGE = 5.0          # 滑鼠離邊框幾像素內算「在邊框上」，可以拖曳調整大小
SIDES = ("left", "right", "top", "bottom")


@dataclass
class CanvasModel:
    nodes: Callable[[], List[dict]]           # 代理 [{id, name, is_main, is_master, parent, status, preview, usage, active, model}]
    links: Callable[[], List[Tuple[str, str]]]
    term_tail: Callable[[str], List[str]]
    focus: Callable[[str], None]
    new_main: Callable[[], None]
    new_sub: Callable[[str], None]
    close: Callable[[str], None]
    link: Callable[[str, str], None]
    unlink: Callable[[str, str], None]
    set_master: Callable[[str], None]
    rename: Callable[[str], None]
    # v2
    tools: Callable[[], List[dict]] = field(default=lambda: [])          # [{id, kind, icon, label, title, content}]
    tool_links: Callable[[], List[Tuple[str, str]]] = field(default=lambda: [])  # (tool_id, agent_id)
    connect: Callable[[str, str, QPoint], None] = field(default=lambda a, b, p: None)  # 拖線放開
    unlink_tool: Callable[[str, str], None] = field(default=lambda t, a: None)
    add_tool: Callable[[str, Optional[QPointF]], None] = field(default=lambda kind, pos: None)
    edit_tool: Callable[[str], None] = field(default=lambda t: None)
    remove_tool: Callable[[str], None] = field(default=lambda t: None)
    agent_menu_extra: Callable[[str, QMenu], Callable[[object], bool]] = field(default=lambda a, m: (lambda act: False))
    pick_model: Callable[[str, QPoint], None] = field(default=lambda a, p: None)
    moved: Callable[[], None] = field(default=lambda: None)
    run_note: Callable[[str], None] = field(default=lambda t: None)   # 便利貼「▶ 交給團隊執行」
    drop_item: Callable[[str, QPointF], None] = field(default=lambda kind, pos: None)  # 工具列按鈕拖到畫布放開


# 工具列按鈕拖到畫布時用的 MIME 類型（內容＝要新增的東西：agent / note / image / link / computer / fit）
CANVAS_ITEM_MIME = "application/x-syntra-canvas-item"


# 狀態顏色（跟側欄一致）：執行中＝黃、出錯／額度用完＝紅、有新回覆／等你回覆＝藍、待命／完成＝綠
STATUS_COLORS = {"run": "#FFC979", "err": "#FF8A8A", "wait": "#8FB3FF", "idle": "#7FE0AE"}
STATE_LABELS = {"run": "執行中", "err": "出錯或額度用完", "wait": "有新回覆", "idle": "待命／完成"}
_STATE_RANK = {"err": 0, "wait": 1, "run": 2, "idle": 3}
LOD_SCALE = 0.45   # 縮小到這個比例以下，代理卡片改畫成精簡膠囊
FIT_MIN_SCALE = 0.4   # 「全部顯示」最多縮到這裡：再小就看不到名字，放不下改用捲動（滾輪仍可自己縮更小）
GAP_X, GAP_Y = 40.0, 60.0          # 自動排位置時卡片之間的空隙（留得下連線）
ROW_SCALE = 0.6                    # 一排放幾張：以縮到這個比例時不超出畫布寬度來算

_STATUS = {"RUNNING": ("⏳ 執行中", STATUS_COLORS["run"]), "DONE": ("✅ 完成", STATUS_COLORS["idle"]),
           "ERROR": ("🔴 錯誤", STATUS_COLORS["err"]), "IDLE": ("🟢 待命", STATUS_COLORS["idle"])}


def node_state(d: dict) -> str:
    """代理節點 → 狀態分類：err / wait / run / idle。"""
    st = str(d.get("status") or "IDLE").upper()
    if st == "ERROR" or d.get("error_kind") == "quota":
        return "err"
    if d.get("needs_user"):
        return "wait"
    if st == "RUNNING":
        return "run"
    return "idle"


def status_label(d: dict) -> Tuple[str, str]:
    """卡片右上角的狀態文字與顏色。"""
    state = node_state(d)
    if state == "err":
        return ("🔴 額度用完" if d.get("error_kind") == "quota" else "🔴 錯誤"), STATUS_COLORS["err"]
    if state == "wait":
        return "💬 有新回覆", STATUS_COLORS["wait"]
    return _STATUS.get(str(d.get("status") or "IDLE").upper(), _STATUS["IDLE"])


def worst_state(states) -> str:
    """群組狀態：有錯誤→紅；有人等你→藍；有人執行中→黃；否則綠。"""
    return min(states, key=lambda s: _STATE_RANK.get(s, 9), default="idle")


@dataclass(frozen=True)
class CanvasGroup:
    key: str                 # 群組代表（根）代理的 id
    name: str                # 代表代理的名稱
    ids: Tuple[str, ...]     # 群組內所有代理（依畫布順序）
    state: str               # err / wait / run / idle

    @property
    def label(self) -> str:
        name = self.name if len(self.name) <= 14 else self.name[:13] + "…"
        return f"{name}（{len(self.ids)}）"


def compute_groups(nodes: List[dict], links: List[Tuple[str, str]], min_size: int = 2) -> List[CanvasGroup]:
    """串接（links）或主代理／子代理（parent）連在一起的代理算同一組（連通分量）。
    只回傳至少 min_size 個代理的群組，依畫布上第一次出現的順序排列。"""
    order = {n["id"]: i for i, n in enumerate(nodes)}
    up: Dict[str, str] = {aid: aid for aid in order}

    def find(x: str) -> str:
        while up[x] != x:
            up[x] = up[up[x]]
            x = up[x]
        return x

    def union(a: str, b: str):
        if a in up and b in up:
            ra, rb = find(a), find(b)
            if ra != rb:
                if order[ra] > order[rb]:
                    ra, rb = rb, ra
                up[rb] = ra

    for n in nodes:
        if n.get("parent"):
            union(n["parent"], n["id"])
    for pair in links or ():
        if len(pair) >= 2:
            union(pair[0], pair[1])
    members: Dict[str, List[dict]] = {}
    for n in nodes:
        members.setdefault(find(n["id"]), []).append(n)
    out: List[CanvasGroup] = []
    for root in sorted(members, key=lambda r: order[r]):
        ms = members[root]
        if len(ms) < min_size:
            continue
        lead = (next((n for n in ms if n.get("is_master")), None)
                or next((n for n in ms if not n.get("parent")), None) or ms[0])
        out.append(CanvasGroup(key=lead["id"], name=str(lead.get("name") or lead["id"]),
                               ids=tuple(n["id"] for n in ms), state=worst_state(node_state(n) for n in ms)))
    return out


class _Card(QGraphicsObject):
    """代理卡片與工具卡片共用：四邊接點、拖動、拖線、右下角自由縮放大小。"""
    W, H = CARD_W, CARD_H
    MIN_W, MIN_H = MIN_CARD_W, MIN_CARD_H

    def __init__(self, view: "AgentCanvas", data: dict):
        super().__init__()
        self.view = view
        self.data = data
        saved_size = getattr(view, "sizes", {}).get(data["id"])
        self.w: float = float(saved_size[0]) if saved_size else float(self.W)
        self.h: float = float(saved_size[1]) if saved_size else float(self.H)
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable |
                      QGraphicsItem.ItemSendsGeometryChanges)
        # 卡片畫好就存成圖：卡片上的 emoji 文字在 Windows 每畫一次都要找字型（一張卡幾十毫秒），
        # 拖曳、捲動、別張卡更新時直接貼圖；內容有變（update()）或縮放改變才重畫
        self.setCacheMode(QGraphicsItem.DeviceCoordinateCache)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.OpenHandCursor)
        self.setZValue(2)
        self._hover_side: Optional[str] = None
        self._hover_resize: bool = False
        self._hover_edges: str = ""
        self._resizing: bool = False
        self._resize_edges: str = ""
        self._resize_start_pos: QPointF = QPointF()
        self._link_target = False
        self._resize_start_scene: QPointF = QPointF()
        self._resize_start_size: Tuple[float, float] = (self.w, self.h)

    @property
    def node_id(self) -> str:
        return self.data["id"]

    def boundingRect(self) -> QRectF:
        m = max(PORT_R + 5, min(self.w, self.h) / 4) + 2   # 接點外圍也要收得到滑鼠；用最大值，縮放時才不會變
        return QRectF(-m, -m, self.w + 2 * m, self.h + 2 * m)

    def _port_reach(self) -> float:
        """接點可以按的半徑（畫布座標）。縮小畫布時放大，但最多到卡片短邊的四分之一，中間還要能拖卡片。"""
        tr = getattr(self.view, "transform", None)
        z = max(0.05, tr().m11()) if tr is not None else 1.0
        return max(PORT_R + 5, min(PORT_HIT_PX / z, min(self.w, self.h) / 4))

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(QRectF(-RESIZE_EDGE, -RESIZE_EDGE, self.w + 2 * RESIZE_EDGE, self.h + 2 * RESIZE_EDGE))
        r = min(self._port_reach(), GAP_X / 2)        # 卡片外面最多到兩張卡中間，不會搶到隔壁卡的接點
        path.setFillRule(Qt.WindingFill)
        for side in SIDES:
            path.addEllipse(self.port_local(side), r, r)
        return path

    def port_local(self, side: str) -> QPointF:
        return {"left": QPointF(0, self.h / 2), "right": QPointF(self.w, self.h / 2),
                "top": QPointF(self.w / 2, 0), "bottom": QPointF(self.w / 2, self.h)}[side]

    def port_scene(self, side: str) -> QPointF:
        return self.mapToScene(self.port_local(side))

    def side_at(self, local: QPointF) -> Optional[str]:
        d, side = min((QLineF(local, self.port_local(x)).length(), x) for x in SIDES)
        reach = self._port_reach()
        if not QRectF(0, 0, self.w, self.h).contains(local):
            reach = min(reach, GAP_X / 2)
        return side if d <= reach else None

    def _in_resize_grip(self, local: QPointF) -> bool:
        return (self.w - RESIZE_GRIP <= local.x() <= self.w + 2) and (self.h - RESIZE_GRIP <= local.y() <= self.h + 2)

    def resize_edges(self, local: QPointF) -> str:
        """滑鼠在哪個邊框上：l／r／t／b 的組合（角落兩個都有），不在邊框上回傳空字串。
        右下角的縮放把手範圍大一點；四邊中間的連線接點優先給連線用。"""
        if self._in_resize_grip(local):
            return "rb"
        x, y, m = local.x(), local.y(), RESIZE_EDGE
        if not (-m <= x <= self.w + m and -m <= y <= self.h + m):
            return ""
        e = ""
        if x <= m:
            e += "l"
        elif x >= self.w - m:
            e += "r"
        if y <= m:
            e += "t"
        elif y >= self.h - m:
            e += "b"
        return e

    @staticmethod
    def resize_cursor(edges: str):
        if edges in ("l", "r"):
            return Qt.SizeHorCursor
        if edges in ("t", "b"):
            return Qt.SizeVerCursor
        if edges in ("lt", "rb"):
            return Qt.SizeFDiagCursor
        if edges in ("rt", "lb"):
            return Qt.SizeBDiagCursor
        return None

    def set_card_size(self, w: float, h: float, notify: bool = True):
        new_w = max(self.MIN_W, min(MAX_CARD_W, float(w)))
        new_h = max(self.MIN_H, min(MAX_CARD_H, float(h)))
        if abs(new_w - self.w) < 0.5 and abs(new_h - self.h) < 0.5:
            return
        self.prepareGeometryChange()
        self.w, self.h = new_w, new_h
        self.view.sizes[self.node_id] = (self.w, self.h)
        self.view.update_edges()
        self.update()
        if notify:
            self.view.model.moved()

    def reset_card_size(self):
        self.set_card_size(self.W, self.H, notify=True)

    def _paint_extra_sig(self):
        """paint() 會讀、但不在 data 裡的內容（子類別覆寫）。"""
        return ()

    def set_data(self, data: dict):
        # 畫布每秒同步一次資料；內容沒變就不重畫，否則閒置時主執行緒一直在畫卡片，介面會卡
        try:
            sig = (data, self._paint_extra_sig(), current_app_scale())
        except Exception:
            sig = None
        self.data = data
        if sig is not None and sig == getattr(self, "_last_paint_sig", None):
            return
        self._last_paint_sig = sig
        self.update()

    def _paint_ports(self, p: QPainter, color: str):
        for side in SIDES:
            p.setPen(QPen(pc("#0b0d13", role="fg"), 2))
            p.setBrush(pc("#22d3ee", role="bg") if side == self._hover_side else pc(color, role="bg"))
            r = PORT_R + (4 if side == self._hover_side else 0)        # 滑到附近就變大，看得出可以拉
            p.drawEllipse(self.port_local(side), r, r)
        if self._link_target:                                          # 拉線靠近時整張卡亮起來：放開就會連到它
            p.setPen(QPen(pc("#22d3ee", role="fg"), 3))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(0, 0, self.w, self.h), 10, 10)

    def _paint_resize_grip(self, p: QPainter):
        grip_col = pc("#38bdf8", role="fg") if (self._hover_resize or self._resizing) else pc(148, 163, 184, 130, role="fg")
        pen = QPen(grip_col, 1.8, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        for offset in (5.0, 9.5, 14.0):
            p.drawLine(QPointF(self.w - offset, self.h - 3.0), QPointF(self.w - 3.0, self.h - offset))

    def hoverMoveEvent(self, e):
        side = self.side_at(e.pos())                       # 連線接點優先
        edges = "" if side else self.resize_edges(e.pos())
        in_grip = edges == "rb" and self._in_resize_grip(e.pos())
        if side != self._hover_side or in_grip != self._hover_resize or edges != self._hover_edges:
            self._hover_side = side
            self._hover_resize = in_grip
            self._hover_edges = edges
            if edges:
                self.setCursor(self.resize_cursor(edges))
                self.setToolTip("拖曳邊框或角落調整卡片大小")
            elif side:
                self.setCursor(Qt.CrossCursor)
                self.setToolTip("拖到另一張卡片來連線")
            else:
                self.setCursor(Qt.OpenHandCursor)
                self.setToolTip("")
            self.update()

    def hoverLeaveEvent(self, e):
        self._hover_side = None
        self._hover_resize = False
        self._hover_edges = ""
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            side = self.side_at(e.pos())
            edges = "" if side else self.resize_edges(e.pos())
            if edges:
                self._resizing = True
                self._resize_edges = edges
                self._resize_start_scene = e.scenePos()
                self._resize_start_size = (self.w, self.h)
                self._resize_start_pos = self.pos()
                self.setZValue(10)
                e.accept()
                return
            if side:
                self.view.begin_link(self, side)
                e.accept()
                return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._resizing:
            delta = e.scenePos() - self._resize_start_scene
            w0, h0 = self._resize_start_size
            edges = self._resize_edges or "rb"
            w = w0 + (delta.x() if "r" in edges else -delta.x() if "l" in edges else 0)
            h = h0 + (delta.y() if "b" in edges else -delta.y() if "t" in edges else 0)
            self.set_card_size(w, h, notify=False)
            if "l" in edges or "t" in edges:          # 拉左邊／上邊：右下角不動，卡片往左上長
                pos0 = self._resize_start_pos
                self.setPos(pos0.x() + (w0 - self.w if "l" in edges else 0),
                            pos0.y() + (h0 - self.h if "t" in edges else 0))
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._resizing:
            self._resizing = False
            self._resize_edges = ""
            self.setZValue(2)
            self.view.model.moved()
            self.update()
            e.accept()
            return
        super().mouseReleaseEvent(e)
        self.view._check_messy()

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionHasChanged:
            self.view.positions[self.node_id] = self.pos()
            self.view.update_edges()
            self.view.model.moved()
        return super().itemChange(change, value)


class AgentCard(_Card):
    W, H = CARD_W, CARD_H
    MIN_W, MIN_H = MIN_CARD_W, MIN_CARD_H

    def __init__(self, view: "AgentCanvas", data: dict):
        super().__init__(view, data)
        self._hover_chip = False

    def _chip_rect(self) -> QRectF:
        return QRectF(10, 45, self.w - 20, 22)

    def _chip_hit(self, pos: QPointF) -> bool:
        if getattr(self.view, "compact", False):   # 精簡模式不畫模型標籤，也不能點
            return False
        return self._chip_rect().contains(pos) and not self.side_at(pos) and not self._in_resize_grip(pos)

    def hoverMoveEvent(self, e):
        hit = self._chip_hit(e.pos())
        if hit != self._hover_chip:
            self._hover_chip = hit
            self.update()
        super().hoverMoveEvent(e)
        if hit:
            self.setCursor(Qt.PointingHandCursor)
            self.setToolTip("點一下選擇這個代理要用的模型")

    def hoverLeaveEvent(self, e):
        self._hover_chip = False
        super().hoverLeaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self._chip_hit(e.pos()):
            self.view.model.pick_model(self.agent_id, e.screenPos())
            e.accept()
            return
        super().mousePressEvent(e)

    def _paint_extra_sig(self):
        # 終端內容是 paint() 時直接向 model 取的，也要比對，才不會漏更新
        return tuple(self.view.model.term_tail(self.agent_id) or ())

    @property
    def agent_id(self) -> str:
        return self.data["id"]

    @staticmethod
    def _wrap_name(name: str, fm: QFontMetrics, width: int, max_lines: int) -> List[str]:
        """照寬度斷行（中文沒有空格也能斷）；超過行數最後一行省略。"""
        lines, rest = [], name.strip()
        while rest and len(lines) < max_lines - 1:
            n = len(rest)
            while n > 1 and fm.horizontalAdvance(rest[:n]) > width:
                n -= 1
            if n < len(rest):
                cut = rest.rfind(" ", 1, n + 1)
                n = cut if cut > n // 2 else n
            lines.append(rest[:n].strip())
            rest = rest[n:].strip()
        if rest:
            lines.append(fm.elidedText(rest, Qt.ElideRight, width))
        return lines

    def _paint_compact(self, p: QPainter):
        """縮得很小時：只畫狀態顏色膠囊＋短名稱（不畫內文／終端），代理很多時也清楚、畫得快。"""
        d = self.data
        state = node_state(d)
        col = pc(STATUS_COLORS[state], role="fg")
        rect = QRectF(0, 0, self.w, self.h)
        radius = min(self.h / 2, 48.0)
        is_active = bool(d.get("active"))
        border = pc("#a78bfa", role="fg") if self.isSelected() else (pc("#38bdf8", role="fg") if is_active else col)
        p.setPen(QPen(border, 7.0 if (self.isSelected() or is_active) else 4.0))
        p.setBrush(pc("#141a28", role="bg") if d.get("is_main") else pc("#111622", role="bg"))
        p.drawRoundedRect(rect, radius, radius)
        tint = pc(STATUS_COLORS[state], role="bg")
        tint.setAlpha(46)
        p.setPen(Qt.NoPen)
        p.setBrush(tint)
        p.drawRoundedRect(rect.adjusted(3, 3, -3, -3), radius, radius)
        dot_r = min(self.h * 0.12, 26.0)
        cx = 20.0 + dot_r
        p.setBrush(col)
        p.drawEllipse(QPointF(cx, self.h / 2), dot_r, dot_r)
        f = QFont(p.font())
        f.setBold(True)
        # 縮得越小字畫得越大，螢幕上大約維持 16px；名字最多三行，排不下才省略
        zoom = max(0.05, self.view.transform().m11())
        f.setPixelSize(int(max(24.0, min(16.0 / zoom, self.h * 0.28, 64.0))))
        p.setFont(f)
        p.setPen(pc("#f8fafc", role="fg"))
        left = cx + dot_r + 14.0
        name = ("⭐" if d.get("is_master") else "") + str(d.get("name", ""))
        lines = self._wrap_name(name, QFontMetrics(f), int(self.w - left - 14.0), 3)
        p.drawText(QRectF(left, 0, self.w - left - 8.0, self.h), Qt.AlignLeft | Qt.AlignVCenter, "\n".join(lines))
        self._paint_ports(p, "#0891b2")

    def paint(self, p: QPainter, _opt, _w=None):
        d = self.data
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        if getattr(self.view, "compact", False):
            self._paint_compact(p)
            return
        rect = QRectF(0, 0, self.w, self.h)
        is_active = bool(d.get("active"))
        border = pc("#38bdf8", role="fg") if is_active else pc(148, 163, 184, 65, role="fg")
        if self.isSelected():
            border = pc("#38bdf8", role="fg") if is_active else pc("#a78bfa", role="fg")
        p.setPen(QPen(border, 2.2 if (is_active or self.isSelected()) else 1.2))
        p.setBrush(pc("#141a28", role="bg") if d.get("is_main") else pc("#111622", role="bg"))
        p.drawRoundedRect(rect, 10, 10)

        scale = max(0.85, min(1.6, current_app_scale()))
        badge = "主" if d.get("is_main") else "子"
        p.setPen(Qt.NoPen)
        p.setBrush(pc("#0284c7", role="bg") if d.get("is_main") else pc("#475569", role="bg"))
        p.drawRoundedRect(QRectF(10, 10, 22, 20), 5, 5)
        f = QFont(p.font())
        f.setBold(True)
        f.setPointSizeF(round(9.0 * scale, 1))
        p.setFont(f)
        p.setPen(pc("#ffffff", role="fg"))
        p.drawText(QRectF(10, 10, 22, 20), Qt.AlignCenter, badge)

        f.setPointSizeF(round(10.8 * scale, 1))
        p.setFont(f)
        p.setPen(pc("#f8fafc", role="fg"))
        name = d.get("name", "") + ("  ⭐" if d.get("is_master") else "")
        p.drawText(QRectF(38, 8, self.w - 134, 24), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(f).elidedText(name, Qt.ElideRight, int(self.w - 134)))
        st, col = status_label(d)
        f.setBold(False)
        f.setPointSizeF(round(8.8 * scale, 1))
        p.setFont(f)
        p.setPen(pc(col, role="fg"))
        p.drawText(QRectF(self.w - 94, 8, 84, 24), Qt.AlignRight | Qt.AlignVCenter, st)

        u = d.get("usage") or {}
        ratio = float(u.get("ratio") or 0)
        p.setPen(Qt.NoPen)
        p.setBrush(pc(255, 255, 255, 28, role="bg"))
        p.drawRoundedRect(QRectF(10, 36, self.w - 20, 5), 2, 2)
        if ratio > 0:
            p.setBrush(usage_color(ratio))
            p.drawRoundedRect(QRectF(10, 36, max(3.0, (self.w - 20) * ratio), 5), 2, 2)

        # 模型標籤：直接看到目前用哪個模型，點一下就能換
        chip = self._chip_rect()
        own = bool(d.get("model"))
        p.setPen(QPen(pc("#38bdf8", role="fg") if self._hover_chip else pc(255, 255, 255, 55, role="fg"), 1))
        p.setBrush(pc(14, 165, 233, 48, role="bg") if own else pc(255, 255, 255, 18, role="bg"))
        p.drawRoundedRect(chip, 5, 5)
        f.setPointSizeF(round(8.8 * scale, 1))
        p.setFont(f)
        p.setPen(pc("#e0f2fe", role="fg") if own else pc("#cbd5e1", role="fg"))
        label = d.get("model_display") or d.get("model") or "跟隨全域設定"
        text = f"🧠 {label}"
        p.drawText(chip.adjusted(8, 0, -20, 0), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(f).elidedText(text, Qt.ElideRight, int(chip.width() - 28)))
        p.setPen(pc("#94a3b8", role="fg"))
        p.drawText(chip.adjusted(0, 0, -6, 0), Qt.AlignRight | Qt.AlignVCenter, "▾")

        p.setPen(pc("#cbd5e1", role="fg"))
        f.setPointSizeF(round(8.2 * scale, 1))
        p.setFont(f)
        p.drawText(QRectF(10, 70, self.w - 20, 16), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(f).elidedText(usage_text(u), Qt.ElideRight, int(self.w - 20)))

        # 動態分配對話預覽區與終端機高度（卡片拉大時自動顯示更多行數與清晰文字）
        avail_h = max(80.0, self.h - 94.0)
        preview_h = max(36.0, min(avail_h * 0.48, avail_h - 52.0))
        preview_rect = QRectF(10, 88, self.w - 20, preview_h)

        f.setPointSizeF(round(9.2 * scale, 1))
        p.setFont(f)
        p.setPen(pc("#f1f5f9", role="fg"))
        preview = " ".join((d.get("preview") or "（還沒有對話，雙擊開啟或拉大卡片檢視更多內容）").split())
        p.drawText(preview_rect, Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, preview[:900])

        term_top = 88.0 + preview_h + 6.0
        term = QRectF(8, term_top, self.w - 16, max(44.0, self.h - term_top - 10.0))
        p.setPen(QPen(pc(255, 255, 255, 22, role="fg"), 1))
        p.setBrush(pc("#090b10", role="bg"))
        p.drawRoundedRect(term, 6, 6)
        mono = QFont("Consolas")
        mono.setPointSizeF(round(8.4 * scale, 1))
        p.setFont(mono)
        fmm = QFontMetrics(mono)
        line_h = max(15, int(round(16 * scale)))
        max_lines = max(2, int((term.height() - 8) // line_h))
        all_lines = self.view.model.term_tail(self.agent_id) or ["PS> （終端尚未使用）"]
        lines = all_lines[-max_lines:]
        p.setPen(pc("#cbd5e1", role="fg"))
        for i, ln in enumerate(lines):
            p.drawText(QRectF(term.x() + 7, term.y() + 4 + i * line_h, term.width() - 14, line_h),
                       Qt.AlignLeft | Qt.AlignVCenter,
                       fmm.elidedText(ln, Qt.ElideRight, int(term.width() - 14)))
        self._paint_ports(p, "#0891b2")
        self._paint_resize_grip(p)

    def mouseDoubleClickEvent(self, e):
        self.view.model.focus(self.agent_id)

    def contextMenuEvent(self, e):
        m = self.view.model
        d = self.data
        menu = QMenu()
        a_open = menu.addAction("開啟這個代理")
        a_sub = menu.addAction("＋ 新增子代理") if d.get("is_main") else None
        extra = m.agent_menu_extra(self.agent_id, menu)
        a_master = menu.addAction("⭐ 已是主控" if d.get("is_master") else "⭐ 設為主控")
        a_master.setEnabled(not d.get("is_master"))
        a_rename = menu.addAction("✏️ 重新命名…")
        a_reset_size = menu.addAction("📐 重設卡片預設大小")
        menu.addSeparator()
        a_close = menu.addAction("✕ 關閉這個代理")
        chosen = menu.exec(e.screenPos())
        if chosen is None:
            return
        if chosen is a_open:
            m.focus(self.agent_id)
        elif a_sub is not None and chosen is a_sub:
            m.new_sub(self.agent_id)
        elif chosen is a_master:
            m.set_master(self.agent_id)
        elif chosen is a_rename:
            m.rename(self.agent_id)
        elif chosen is a_reset_size:
            self.reset_card_size()
        elif chosen is a_close:
            m.close(self.agent_id)
        else:
            extra(chosen)


_THUMBS: Dict[str, Tuple[float, Optional[QPixmap]]] = {}
_THUMB_MAX = 720


def _image_thumb(path: str) -> Optional[QPixmap]:
    """圖片卡的縮圖：只讀一次並縮到 720 像素以內存起來，檔案改過才重讀；讀不到（不是圖、檔案不見）回傳 None。"""
    import os
    path = str(path or "").strip().strip('"')
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    hit = _THUMBS.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    from PySide6.QtGui import QImageReader
    r = QImageReader(path)
    r.setAutoTransform(True)                  # 手機照片的旋轉方向
    sz = r.size()
    if sz.isValid() and max(sz.width(), sz.height()) > _THUMB_MAX:
        r.setScaledSize(sz.scaled(_THUMB_MAX, _THUMB_MAX, Qt.KeepAspectRatio))
    img = r.read()
    pm = QPixmap.fromImage(img) if not img.isNull() else None
    if len(_THUMBS) > 64:
        _THUMBS.clear()
    _THUMBS[path] = (mtime, pm)
    return pm


class ToolCard(_Card):
    W, H = TOOL_W, TOOL_H
    MIN_W, MIN_H = 180.0, 96.0
    _COLORS = {"note": "#fbbf24", "image": "#a78bfa", "link": "#34d399", "computer": "#60a5fa"}

    def paint(self, p: QPainter, _opt, _w=None):
        d = self.data
        col = pc(self._COLORS.get(d.get("kind"), "#94a3b8"), role="fg")
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setPen(QPen(pc("#a78bfa", role="fg") if self.isSelected() else col, 1.5))
        bg = pc(col, role="bg")
        bg.setAlpha(28)
        p.setBrush(pc("#11141c", role="bg"))
        p.drawRoundedRect(QRectF(0, 0, self.w, self.h), 9, 9)
        p.setBrush(bg)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(1, 1, self.w - 2, 26), 8, 8)
        scale = max(0.85, min(1.5, current_app_scale()))
        f = QFont(p.font())
        f.setBold(True)
        f.setPointSizeF(round(9.5 * scale, 1))
        p.setFont(f)
        p.setPen(col)
        pv = d.get("preview") if d.get("kind") == "link" else None
        title = f"{d.get('icon', '')} {d.get('title') or (pv or {}).get('title') or d.get('label', '')}"
        p.drawText(QRectF(10, 3, self.w - 20, 22), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(f).elidedText(title, Qt.ElideRight, int(self.w - 20)))
        f.setBold(False)
        f.setPointSizeF(round(8.8 * scale, 1))
        p.setFont(f)
        p.setPen(pc("#f1f5f9", role="fg"))
        body = d.get("content") or "（雙擊編輯）"
        thumb = _image_thumb(d.get("path") or body) if d.get("kind") == "image" and d.get("content") else None
        if pv is not None:
            self._paint_link_preview(p, f, scale, pv, body)
        elif thumb is not None:
            # 圖片卡：畫縮圖（等比例縮放置中），底下一行小字放檔名
            area = QRectF(8, 31, self.w - 16, self.h - 31 - 22)
            ts = thumb.size()
            k = min(area.width() / max(1, ts.width()), area.height() / max(1, ts.height()), 1.0 * 4)
            tw, th = ts.width() * k, ts.height() * k
            target = QRectF(area.x() + (area.width() - tw) / 2, area.y() + (area.height() - th) / 2, tw, th)
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(area, 6, 6)
            p.setClipPath(clip)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(target, thumb, QRectF(0, 0, ts.width(), ts.height()))
            p.restore()
            f.setPointSizeF(round(8.0 * scale, 1))
            p.setFont(f)
            p.setPen(pc("#94a3b8", role="fg"))
            name = body.replace("\\", "/").rsplit("/", 1)[-1]
            p.drawText(QRectF(10, self.h - 21, self.w - 20, 18), Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetrics(f).elidedText(name, Qt.ElideMiddle, int(self.w - 20)))
        else:
            p.drawText(QRectF(10, 32, self.w - 20, self.h - 40), Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                       body[:500])
        self._paint_ports(p, self._COLORS.get(d.get("kind"), "#64748b"))
        self._paint_resize_grip(p)

    def _paint_link_preview(self, p: QPainter, f: QFont, scale: float, pv: dict, url: str):
        """連結卡：上面縮圖、下面網站名稱＋說明；還在讀或讀不到時顯示網址和狀態。"""
        top, bottom = 31.0, self.h - 8.0
        thumb = _image_thumb(pv.get("image")) if pv.get("image") else None
        text_h = 44.0 if pv.get("desc") else 22.0
        if thumb is not None and bottom - top - text_h >= 40:
            area = QRectF(8, top, self.w - 16, bottom - top - text_h - 4)
            ts = thumb.size()
            k = max(area.width() / max(1, ts.width()), area.height() / max(1, ts.height()))   # 填滿、裁掉多的
            sw, sh = area.width() / k, area.height() / k
            src = QRectF((ts.width() - sw) / 2, (ts.height() - sh) / 2, sw, sh)
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(area, 6, 6)
            p.setClipPath(clip)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(area, thumb, src)
            p.restore()
            top = area.bottom() + 4
        f.setPointSizeF(round(8.0 * scale, 1))
        p.setFont(f)
        fm = QFontMetrics(f)
        p.setPen(pc("#34d399", role="fg"))
        if pv.get("loading"):
            site = "正在讀取網頁預覽…"
        elif pv.get("error") and not pv.get("title"):
            site = "讀不到網頁預覽（雙擊可改網址）"
        else:
            site = pv.get("site") or ""
        p.drawText(QRectF(10, top, self.w - 20, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(site, Qt.ElideRight, int(self.w - 20)))
        p.setPen(pc("#cbd5e1", role="fg"))
        desc = pv.get("desc") or (url if not pv.get("title") else "")
        if desc:
            p.drawText(QRectF(10, top + 18, self.w - 20, max(0.0, bottom - top - 18)),
                       Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, desc[:300])

    def mouseDoubleClickEvent(self, e):
        self.view.model.edit_tool(self.node_id)

    def contextMenuEvent(self, e):
        menu = QMenu()
        d = next((t for t in self.view.model.tools() if t.get("id") == self.node_id), {})
        a_open = menu.addAction("🌐 在瀏覽器開啟") if d.get("kind") == "link" and d.get("content") else None
        a_run = menu.addAction("▶ 交給團隊執行（連著的代理分工完成）") if d.get("kind") == "note" else None
        a_edit = menu.addAction("✏️ 編輯內容…")
        a_del = menu.addAction("🗑 刪除這個工具")
        chosen = menu.exec(e.screenPos())
        if a_open is not None and chosen is a_open:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl(d.get("content")))
        elif a_run is not None and chosen is a_run:
            self.view.model.run_note(self.node_id)
        elif chosen is a_edit:
            self.view.model.edit_tool(self.node_id)
        elif chosen is a_del:
            self.view.model.remove_tool(self.node_id)


class EdgeItem(QGraphicsPathItem):
    STYLES = {
        "parent": (pc(148, 163, 184, 150, role="fg"), 1.4, Qt.DashLine, "主代理 → 子代理（可互傳訊息）"),
        "link": (pc("#22d3ee", role="fg"), 2.4, Qt.SolidLine, "串接：共用終端、可互傳訊息（右鍵可斷開）"),
        "tool": (pc("#f59e0b", role="fg"), 1.8, Qt.DotLine, "工具連線：代理每一輪都會看到這個工具的內容（右鍵可斷開）"),
    }

    def __init__(self, view: "AgentCanvas", a: str, b: str, kind: str):
        super().__init__()
        self.view, self.a, self.b, self.kind = view, a, b, kind
        self.setZValue(1)
        color, width, style, tip = self.STYLES[kind]
        self.setPen(QPen(color, width, style))
        self.setToolTip(tip)
        if kind != "parent":
            self.setCursor(Qt.PointingHandCursor)

    def shape(self) -> QPainterPath:
        st = QPainterPathStroker()
        st.setWidth(12)
        return st.createStroke(self.path())

    def refresh(self):
        ca, cb = self.view.card(self.a), self.view.card(self.b)
        if not ca or not cb:
            return
        if self.kind == "parent":
            sa, sb = "bottom", "top"
        else:
            sa, sb = min(((x, y) for x in SIDES for y in SIDES),
                         key=lambda s: QLineF(ca.port_scene(s[0]), cb.port_scene(s[1])).length())
        p1, p2 = ca.port_scene(sa), cb.port_scene(sb)
        out = {"left": QPointF(-1, 0), "right": QPointF(1, 0), "top": QPointF(0, -1), "bottom": QPointF(0, 1)}
        bend = max(40.0, QLineF(p1, p2).length() / 3)
        path = QPainterPath(p1)
        path.cubicTo(p1 + out[sa] * bend, p2 + out[sb] * bend, p2)
        self.setPath(path)

    def contextMenuEvent(self, e):
        if self.kind == "parent":
            return
        menu = QMenu()
        text = "✂ 斷開串接（各自回到自己的終端）" if self.kind == "link" else "✂ 斷開工具連線"
        a = menu.addAction(text)
        if menu.exec(e.screenPos()) is a:
            if self.kind == "link":
                self.view.model.unlink(self.a, self.b)
            else:
                self.view.model.unlink_tool(self.a, self.b)


class AgentCanvas(QGraphicsView):
    groupsChanged = Signal(object)   # List[CanvasGroup]：群組（或群組狀態）有變才發
    messyChanged = Signal(bool)      # 排成一長條或卡片互相重疊：提醒使用者可以按「自動排列」

    def _apply_theme_bg(self) -> None:
        self.setBackgroundBrush(QBrush(pc("#0b0e15", role="bg")))
        if self.scene() is not None:
            for it in self.scene().items():      # 卡片有存圖：換主題要逐張重畫，不然會留著舊顏色
                it.update()
            self.scene().update()

    def __init__(self, model: CanvasModel, parent=None):
        super().__init__(parent)
        self.model = model
        self.scene_ = QGraphicsScene(self)
        self.setScene(self.scene_)
        self.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        self._apply_theme_bg()
        try:
            from ui.theme import manager as _theme_manager
            _theme_manager().changed.connect(lambda _m: self._apply_theme_bg())
        except Exception:
            pass
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setStyleSheet("border: none;")
        self.cards: Dict[str, AgentCard] = {}
        self.tool_cards: Dict[str, ToolCard] = {}
        self.edges: List[EdgeItem] = []
        self.positions: Dict[str, QPointF] = {}
        self.sizes: Dict[str, Tuple[float, float]] = {}
        self._drag_from: Optional[_Card] = None
        self._drag_line: Optional[QGraphicsLineItem] = None
        self.setAcceptDrops(True)
        # 群組分頁＋縮小時的精簡顯示
        self.compact: bool = False                 # True＝代理卡片畫成精簡膠囊（見 LOD_SCALE）
        self.groups: List[CanvasGroup] = []
        self.group_key: Optional[str] = None       # None＝「全部」，否則只顯示這個群組
        self._groups_sig = None
        self._struct_sig = None
        self._tool_pairs: List[Tuple[str, str]] = []
        self.messy: bool = False
        self._before_arrange: Optional[Dict[str, QPointF]] = None

    # ------------------------------------------------ 從工具列拖進來
    @staticmethod
    def _is_canvas_item_drag(e) -> bool:
        md = e.mimeData()
        return md is not None and md.hasFormat(CANVAS_ITEM_MIME)

    def dragEnterEvent(self, e):
        if self._is_canvas_item_drag(e):
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if self._is_canvas_item_drag(e):
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e):
        if not self._is_canvas_item_drag(e):
            return super().dropEvent(e)
        kind = bytes(e.mimeData().data(CANVAS_ITEM_MIME)).decode("utf-8", "replace").strip()
        e.acceptProposedAction()
        # Qt 6：QDropEvent.pos() 已移除，改用 position()（QPointF）
        self.model.drop_item(kind, self.mapToScene(e.position().toPoint()))

    def card(self, node_id: str) -> Optional[_Card]:
        return self.cards.get(node_id) or self.tool_cards.get(node_id)

    # ------------------------------------------------ 版面
    def _place(self, node: dict, nodes: List[dict]) -> QPointF:
        if node["id"] in self.positions:
            return self.positions[node["id"]]
        parent = node.get("parent")
        if parent and parent in self.positions:
            siblings = [n["id"] for n in nodes if n.get("parent") == parent]
            i = siblings.index(node["id"]) if node["id"] in siblings else len(siblings)
            base = self.positions[parent]
            want = QPointF(base.x() + (i - (len(siblings) - 1) / 2) * (CARD_W + 30), base.y() + CARD_H + 70)
            if self._is_free(want, CARD_W, CARD_H):
                return want
            return self._free_cell(QPointF(base.x(), want.y()), 3)
        mains = [pt for k, pt in self.positions.items() if k in self.cards]
        if not mains:
            return QPointF(0, 0)
        origin = QPointF(min(pt.x() for pt in mains), min(pt.y() for pt in mains))
        return self._free_cell(origin, self._columns())

    def _view_size(self) -> Tuple[float, float]:
        """畫布看得到的大小；還沒顯示過時 Qt 給的是很小的假尺寸，先用一般視窗大小估。"""
        w, h = self.viewport().width(), self.viewport().height()
        return (float(w), float(h)) if w >= 300 and h >= 150 else (1200.0, 700.0)

    def showEvent(self, e):
        super().showEvent(e)
        self._check_messy()

    def _columns(self) -> int:
        """新卡片一排放幾張：依畫布寬度，滿了就換行。"""
        return max(3, int((self._view_size()[0] / ROW_SCALE + GAP_X) // (CARD_W + GAP_X)))

    def _node_rect(self, node_id: str) -> QRectF:
        pt = self.positions[node_id]
        card = self.card(node_id)
        if card is not None:
            return QRectF(pt.x(), pt.y(), card.w, card.h)
        w, h = self.sizes.get(node_id) or (CARD_W, CARD_H)
        return QRectF(pt.x(), pt.y(), float(w), float(h))

    def _is_free(self, pt: QPointF, w: float, h: float) -> bool:
        r = QRectF(pt.x() - 12, pt.y() - 12, w + 24, h + 24)
        return not any(r.intersects(self._node_rect(k)) for k in self.positions)

    def _free_cell(self, origin: QPointF, cols: int) -> QPointF:
        """從 origin 開始一排一排找第一個沒有卡片的位置。"""
        for i in range(cols * (len(self.positions) * 3 + 2)):
            pt = QPointF(origin.x() + (i % cols) * (CARD_W + GAP_X), origin.y() + (i // cols) * (CARD_H + GAP_Y))
            if self._is_free(pt, CARD_W, CARD_H):
                return pt
        bottom = max(self._node_rect(k).bottom() for k in self.positions)
        return QPointF(origin.x(), bottom + GAP_Y)

    def _place_tool(self, idx: int) -> QPointF:
        ys = [pt.y() for k, pt in self.positions.items() if k in self.cards]
        top = (min(ys) if ys else 0) - TOOL_H - 70
        cols = max(3, int(self._columns() * (CARD_W + GAP_X) // (TOOL_W + 30)))
        for i in range(idx, idx + cols * (len(self.positions) + 2)):
            pt = QPointF((i % cols) * (TOOL_W + 30), top - (i // cols) * (TOOL_H + 30))
            if self._is_free(pt, TOOL_W, TOOL_H):
                return pt
        return QPointF((idx % cols) * (TOOL_W + 30), top - (idx // cols) * (TOOL_H + 30))

    # ------------------------------------------------ 自動排列
    def _arranged(self) -> Dict[str, QPointF]:
        """把所有卡片排整齊的位置：子代理排在主代理下面，一家人放一起、一排放不下就換行，工具放最上面。
        試幾種寬度，選縮放後字最大的那一種。只計算，不移動卡片。"""
        nodes = [n for n in self.model.nodes() if n["id"] in self.cards]
        ids = {n["id"] for n in nodes}
        kids: Dict[str, List[str]] = {}
        roots: List[str] = []
        for n in nodes:
            parent = n.get("parent")
            if parent in ids and parent != n["id"]:
                kids.setdefault(parent, []).append(n["id"])
            else:
                roots.append(n["id"])
        # 串在一起的代理排在隔壁
        group_of = {i: g.key for g in self.groups for i in g.ids}
        order = {g.key: i for i, g in enumerate(self.groups)}
        roots.sort(key=lambda r: order.get(group_of.get(r), len(order)))

        def rows(items: List[Tuple[str, float, float]], width: float) -> Tuple[Dict[str, QPointF], float, float]:
            out: Dict[str, QPointF] = {}
            x = y = row_h = full = 0.0
            for key, w, h in items:
                if x > 0 and x + w > width:
                    x, y, row_h = 0.0, y + row_h + GAP_Y, 0.0
                out[key] = QPointF(x, y)
                full = max(full, x + w)
                x += w + GAP_X
                row_h = max(row_h, h)
            return out, full, y + row_h

        blocks: List[Tuple[Dict[str, QPointF], float, float]] = []
        seen: set = set()
        for root in roots + [n["id"] for n in nodes]:      # 後半段：資料裡互為上下層的也不會漏掉
            if root in seen:
                continue
            seen.add(root)
            below, queue = [], [root]
            while queue:
                for k in kids.get(queue.pop(0), []):
                    if k not in seen:
                        seen.add(k)
                        below.append(k)
                        queue.append(k)
            card = self.cards[root]
            sub = [(k, self.cards[k].w, self.cards[k].h) for k in below]
            pos, w, h = rows(sub, 3 * (CARD_W + GAP_X)) if sub else ({}, 0.0, 0.0)
            shift = QPointF(max(0.0, (card.w - w) / 2), card.h + GAP_Y)
            local = {k: p + shift for k, p in pos.items()}
            width = max(card.w, w)
            local[root] = QPointF((width - card.w) / 2, 0)
            blocks.append((local, width, card.h + (GAP_Y + h if sub else 0)))
        tools = [(t, c.w, c.h) for t, c in self.tool_cards.items()]
        vw, vh = self._view_size()
        widest = max([b[1] for b in blocks] + [CARD_W])
        total = sum(b[1] + GAP_X for b in blocks)
        best, best_scale = {}, -1.0
        width = widest
        while True:
            place, w, h = rows([(str(i), b[1], b[2]) for i, b in enumerate(blocks)], width)
            tpos, tw, th = rows(tools, max(width, TOOL_W)) if tools else ({}, 0.0, 0.0)
            head = th + GAP_Y if tools else 0.0
            scale = min(vw / (max(w, tw) + 80), vh / (h + head + 80), 1.0)
            # 裝不下時寧可上下捲：寬度塞得進最小可讀比例的優先
            score = scale if scale >= FIT_MIN_SCALE else min(scale, vw / (max(w, tw) + 80)) * 0.5
            if score > best_scale + 1e-6:
                best_scale = score
                best = {k: p + place[str(i)] for i, b in enumerate(blocks) for k, p in b[0].items()}
                best.update({t: p - QPointF(0, head) for t, p in tpos.items()})
            if width >= total:
                break
            width += CARD_W + GAP_X
        return best

    def arrange(self) -> None:
        """使用者按「自動排列」才會動；右鍵選單可以復原。"""
        target = self._arranged()
        if not target:
            return
        self._before_arrange = {k: QPointF(p) for k, p in self.positions.items()}
        self._move_to(target)

    def undo_arrange(self) -> None:
        if self._before_arrange:
            old, self._before_arrange = self._before_arrange, None
            self._move_to(old)

    def _move_to(self, target: Dict[str, QPointF]) -> None:
        for k, pt in target.items():
            card = self.card(k)
            if card is not None:
                self.positions[k] = pt
                card.setPos(pt)
        self._grow_scene()
        self.fit_all()
        self._check_messy()

    def _grow_scene(self) -> None:
        rect = self.scene_.itemsBoundingRect().adjusted(-300, -300, 600, 600)
        if QApplication.mouseButtons() != Qt.NoButton:      # 正在拖曳：不要把畫面推開
            rect = rect.united(self.scene_.sceneRect())
        self.scene_.setSceneRect(rect)

    def _fit_scale(self, rects: List[QRectF]) -> float:
        box = QRectF()
        for r in rects:
            box = box.united(r)
        vw, vh = self._view_size()
        return min(vw / (box.width() + 80), vh / (box.height() + 80), 1.0)

    def _check_messy(self) -> None:
        rects = [self._node_rect(k) for k in list(self.cards) + list(self.tool_cards) if k in self.positions]
        messy = False
        for i, a in enumerate(rects):
            for b in rects[i + 1:]:
                o = a.intersected(b)
                if not o.isEmpty() and o.width() * o.height() > 0.15 * min(a.width() * a.height(), b.width() * b.height()):
                    messy = True
                    break
            if messy:
                break
        if not messy and len(rects) > 3:
            now = self._fit_scale(rects)
            if now < FIT_MIN_SCALE:                       # 縮到看不清楚，而且重排真的會變大才提醒
                tidy = self._arranged()
                new = [QRectF(tidy[k], self._node_rect(k).size()) for k in tidy]
                messy = self._fit_scale(new) > now * 1.3
        if messy != self.messy:
            self.messy = messy
            self.messyChanged.emit(messy)

    def refresh(self):
        nodes = self.model.nodes()
        tools = self.model.tools()
        ids = {n["id"] for n in nodes}
        tids = {t["id"] for t in tools}
        for aid in list(self.cards):
            if aid not in ids:
                self.scene_.removeItem(self.cards.pop(aid))
                self.positions.pop(aid, None)
        for tid in list(self.tool_cards):
            if tid not in tids:
                self.scene_.removeItem(self.tool_cards.pop(tid))
                self.positions.pop(tid, None)
        for n in sorted(nodes, key=lambda x: 0 if not x.get("parent") else 1):
            card = self.cards.get(n["id"])
            if card is None:
                card = AgentCard(self, n)
                self.cards[n["id"]] = card
                self.scene_.addItem(card)
                pos = self._place(n, nodes)
                self.positions[n["id"]] = pos
                card.setPos(pos)
            else:
                card.set_data(n)
        for i, t in enumerate(tools):
            card = self.tool_cards.get(t["id"])
            if card is None:
                card = ToolCard(self, t)
                self.tool_cards[t["id"]] = card
                self.scene_.addItem(card)
                pos = self.positions.get(t["id"]) or self._place_tool(i)
                self.positions[t["id"]] = pos
                card.setPos(pos)
            else:
                card.set_data(t)
        for e in self.edges:
            self.scene_.removeItem(e)
        self.edges = []
        links = list(self.model.links() or ())
        tool_pairs = list(self.model.tool_links() or ())
        for n in nodes:
            if n.get("parent") and n["parent"] in self.cards:
                self.edges.append(EdgeItem(self, n["parent"], n["id"], "parent"))
        for a, b in links:
            if a in self.cards and b in self.cards:
                self.edges.append(EdgeItem(self, a, b, "link"))
        for t, a in tool_pairs:
            if t in self.tool_cards and a in self.cards:
                self.edges.append(EdgeItem(self, t, a, "tool"))
        for e in self.edges:
            self.scene_.addItem(e)
        self.update_edges()
        self._tool_pairs = tool_pairs
        self._struct_sig = self._structure_sig(nodes, links, tool_pairs)
        self._update_groups(nodes, links)
        self.apply_group_filter()
        self._grow_scene()
        self._check_messy()

    def update_cards(self):
        nodes = self.model.nodes()
        links = list(self.model.links() or ())
        tool_pairs = list(self.model.tool_links() or ())
        if self._struct_sig is not None and self._structure_sig(nodes, links, tool_pairs) != self._struct_sig:
            self.refresh()   # 串接／子代理／工具連線變了：線與群組都要重建
            return
        data = {n["id"]: n for n in nodes}
        for aid, card in self.cards.items():
            if aid in data:
                card.set_data(data[aid])
        tdata = {t["id"]: t for t in self.model.tools()}
        for tid, card in self.tool_cards.items():
            if tid in tdata:
                card.set_data(tdata[tid])
        self._update_groups(nodes, links)

    # ------------------------------------------------ 群組分頁
    @staticmethod
    def _structure_sig(nodes: List[dict], links, tool_pairs):
        return (tuple(sorted((str(n["id"]), str(n.get("parent") or "")) for n in nodes)),
                tuple(sorted(tuple(sorted(map(str, p[:2]))) for p in links)),
                tuple(sorted(tuple(map(str, p[:2])) for p in tool_pairs)))

    def _update_groups(self, nodes: List[dict], links) -> None:
        groups = compute_groups(nodes, links)
        sig = tuple((g.key, g.name, g.ids, g.state) for g in groups)
        if sig == self._groups_sig:
            return
        self._groups_sig = sig
        self.groups = groups
        if self.group_key is not None and not any(g.key == self.group_key for g in groups):
            # 代表代理換了（例如兩組串在一起）：找仍然包含原本代表代理的那一組；找不到就回到「全部」
            follow = next((g for g in groups if self.group_key in g.ids), None)
            self.group_key = follow.key if follow else None
        self.apply_group_filter()
        self.groupsChanged.emit(groups)

    def group_ids(self, key: Optional[str] = None) -> Optional[set]:
        """群組裡的代理 id；「全部」回傳 None。"""
        key = self.group_key if key is None else key
        if key is None:
            return None
        g = next((g for g in self.groups if g.key == key), None)
        return set(g.ids) if g else None

    def apply_group_filter(self) -> None:
        """選了群組分頁：只顯示該群組的代理卡片、連到它們的工具卡片和線；「全部」全部顯示。"""
        ids = self.group_ids()
        for aid, c in self.cards.items():
            c.setVisible(ids is None or aid in ids)
        tools_in = None if ids is None else {t for t, a in self._tool_pairs if a in ids}
        for tid, c in self.tool_cards.items():
            c.setVisible(tools_in is None or tid in tools_in)
        for e in self.edges:
            ca, cb = self.card(e.a), self.card(e.b)
            e.setVisible(bool(ca and cb and ca.isVisible() and cb.isVisible()))

    def show_group(self, key: Optional[str], fit: bool = True) -> None:
        if key is not None and not any(g.key == key for g in self.groups):
            key = None
        self.group_key = key
        self.apply_group_filter()
        if fit:
            self.fit_all()

    # ------------------------------------------------ 縮放細節層級
    def _sync_lod(self, repaint: bool = True) -> bool:
        compact = self.transform().m11() < LOD_SCALE
        if compact != self.compact:
            self.compact = compact
            if repaint:
                for c in self.cards.values():
                    c.update()
        return compact

    def paintEvent(self, e):
        self._sync_lod(repaint=False)   # 任何方式改了縮放（fitInView、scale…）都在畫之前同步
        super().paintEvent(e)

    def update_edges(self):
        for e in self.edges:
            e.refresh()

    # ------------------------------------------------ 拖線
    def begin_link(self, card: _Card, side: str):
        self._drag_from = card
        start = card.port_scene(side)
        self._drag_line = QGraphicsLineItem(QLineF(start, start))
        self._drag_line.setPen(QPen(pc("#22d3ee", role="fg"), 2, Qt.DashLine))
        self._drag_line.setZValue(5)
        self.scene_.addItem(self._drag_line)
        self.setDragMode(QGraphicsView.NoDrag)

    def mouseMoveEvent(self, e):
        if self._drag_line is not None:
            pt = self.mapToScene(e.position().toPoint())
            target = self._link_target_at(pt)
            self._mark_target(target)
            line = self._drag_line.line()
            if target is not None:                 # 靠近卡片：線直接吸到最近的接點
                pt = min((target.port_scene(x) for x in SIDES), key=lambda q: QLineF(line.p1(), q).length())
            line.setP2(pt)
            self._drag_line.setLine(line)
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._drag_line is not None:
            pt = e.position().toPoint()  # Qt 6：QMouseEvent.pos() 已棄用
            target = self._link_target_at(self.mapToScene(pt))
            self._mark_target(None)
            src = self._drag_from
            self.scene_.removeItem(self._drag_line)
            self._drag_line, self._drag_from = None, None
            self.setDragMode(QGraphicsView.RubberBandDrag)
            if target is not None and src is not None and target is not src:
                self.model.connect(src.node_id, target.node_id, self.viewport().mapToGlobal(pt))
            return
        super().mouseReleaseEvent(e)

    _target_card = None

    def _mark_target(self, card: Optional[_Card]) -> None:
        old = self._target_card
        if old is card:
            return
        self._target_card = card
        for c, on in ((old, False), (card, True)):
            if c is not None:
                try:
                    c._link_target = on
                    c.update()
                except RuntimeError:               # 拉線途中卡片被刪掉
                    pass

    def _link_target_at(self, pt: QPointF) -> Optional[_Card]:
        """拉線要連到誰：滑鼠底下的卡片優先，沒有就找附近最近的一張。"""
        src = self._drag_from
        hit = self._card_at(pt)
        if hit is not None and hit is not src:
            return hit
        if hit is src:
            return None
        reach = LINK_SNAP_PX / max(0.05, self.transform().m11())
        best, best_d = None, reach
        for item in self.scene_.items(QRectF(pt.x() - reach, pt.y() - reach, 2 * reach, 2 * reach)):
            if isinstance(item, _Card) and item.isVisible() and item is not src:
                q = item.mapFromScene(pt)
                dx = max(-q.x(), 0, q.x() - item.w)
                dy = max(-q.y(), 0, q.y() - item.h)
                d = (dx * dx + dy * dy) ** 0.5
                if d <= best_d:
                    best, best_d = item, d
        return best

    def _card_at(self, scene_pt: QPointF) -> Optional[_Card]:
        for item in self.scene_.items(scene_pt):
            if isinstance(item, _Card) and item.isVisible():
                return item
        return None

    # ------------------------------------------------ 其他
    def wheelEvent(self, e):
        factor = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
        scale = self.transform().m11() * factor
        # 代理很多時「全部顯示」可能縮到 0.3 以下：仍要能放大回來，也允許再縮小一點（精簡顯示）
        if (factor > 1 and scale <= 2.5) or (factor < 1 and scale >= 0.08):
            self._zoom_at(e.position().toPoint(), factor)
            self._sync_lod()

    def _zoom_at(self, pt: QPoint, factor: float) -> None:
        """以滑鼠位置為準縮放，滑鼠底下的東西一定留在滑鼠底下。
        碰到畫布邊界時 Qt 會把畫面推開，按住卡片縮放的話，卡片就被甩到別的卡片上；所以先把畫布加大再對準。"""
        keep = self.mapToScene(pt)
        self.scale(factor, factor)
        view = self.mapToScene(self.viewport().rect()).boundingRect()
        center = view.center() + (keep - self.mapToScene(pt))
        need = QRectF(center.x() - view.width() / 2, center.y() - view.height() / 2, view.width(), view.height())
        self.scene_.setSceneRect(self.scene_.sceneRect().united(need.adjusted(-20, -20, 20, 20)))
        self.centerOn(center)

    def contextMenuEvent(self, e):
        if self.itemAt(e.pos()) is not None:
            return super().contextMenuEvent(e)
        scene_pt = self.mapToScene(e.pos())
        menu = QMenu(self)
        a_new = menu.addAction("＋ 新增主代理")
        sub = menu.addMenu("＋ 新增工具")
        tool_acts = {sub.addAction(text): kind for kind, text in
                     (("note", "📝 便利貼"), ("image", "🖼 圖片"), ("link", "🔗 連結"), ("computer", "🖥 讀取電腦"))}
        a_fit = menu.addAction("🔍 全部顯示")
        a_tidy = menu.addAction("▦ 自動排列")
        a_undo = menu.addAction("↩ 復原自動排列") if self._before_arrange else None
        chosen = menu.exec(e.globalPos())
        if chosen is a_new:
            self.model.new_main()
        elif chosen in tool_acts:
            self.model.add_tool(tool_acts[chosen], scene_pt)
        elif chosen is a_fit:
            self.fit_all()
        elif chosen is a_tidy:
            self.arrange()
        elif a_undo is not None and chosen is a_undo:
            self.undo_arrange()

    def visible_center(self) -> QPointF:
        return self.mapToScene(self.viewport().rect().center())

    def fit_all(self):
        # 只縮放目前看得到的卡片（選了群組分頁就只看那一組）
        cards = [c for c in list(self.cards.values()) + list(self.tool_cards.values()) if c.isVisible()]
        if cards:
            rect = QRectF()
            for card in cards:
                rect = rect.united(card.sceneBoundingRect())
            rect = rect.adjusted(-40, -40, 40, 40)
            self.fitInView(rect, Qt.KeepAspectRatio)
            center = rect.center()
            if self.transform().m11() > 1.0:
                self.resetTransform()
            elif self.transform().m11() < FIT_MIN_SCALE:
                # 全部塞進來會小到看不到字：停在看得到名字的大小，對準使用中的代理，其餘用捲動看
                self.resetTransform()
                self.scale(FIT_MIN_SCALE, FIT_MIN_SCALE)
                focus = next((c for c in cards if c.data.get("active")), cards[0]).sceneBoundingRect().center()
                half_w = self.viewport().width() / FIT_MIN_SCALE / 2
                half_h = self.viewport().height() / FIT_MIN_SCALE / 2

                def clamp(v, lo, hi, half):              # 某個方向放得下就置中；放不下也不要露出一大片空白
                    return (lo + hi) / 2 if hi - lo <= 2 * half else max(lo + half, min(hi - half, v))
                center = QPointF(clamp(focus.x(), rect.left(), rect.right(), half_w),
                                 clamp(focus.y(), rect.top(), rect.bottom(), half_h))
            self.centerOn(center)
        self._sync_lod()


class CanvasGroupBar(QWidget):
    """畫布上方的群組分頁：「全部」＋每個有 2 個以上代理的群組（串接或主／子代理連在一起）。
    分頁上的圓點：紅＝有人出錯／額度用完、藍＝有人等你回覆、黃＝有人執行中、綠＝其餘。"""

    def __init__(self, canvas: AgentCanvas, parent=None):
        super().__init__(parent)
        self.canvas = canvas
        self.setObjectName("canvasGroupBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 2, 8, 2)
        lay.setSpacing(0)
        self.tabs = QTabBar(self)
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.ElideRight)
        self.tabs.setFocusPolicy(Qt.NoFocus)
        lay.addWidget(self.tabs, 1)
        self._keys: Tuple = ()
        self._sig = None
        self._icons: Dict[Tuple[str, str], QIcon] = {}
        self.tabs.currentChanged.connect(self._on_current_changed)
        canvas.groupsChanged.connect(self.set_groups)
        try:
            from ui.theme import manager as _theme_manager
            _theme_manager().changed.connect(lambda _m: self._on_theme())
        except Exception:
            pass
        self.set_groups(canvas.groups)

    def _icon(self, state: str) -> QIcon:
        try:
            from ui.theme import manager as _theme_manager
            theme = _theme_manager().effective
        except Exception:
            theme = ""
        key = (state, theme)
        icon = self._icons.get(key)
        if icon is None:
            px = QPixmap(24, 24)
            px.fill(Qt.transparent)
            p = QPainter(px)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(pc(STATUS_COLORS.get(state, STATUS_COLORS["idle"]), role="fg"))
            p.drawEllipse(QRectF(5, 5, 14, 14))
            p.end()
            px.setDevicePixelRatio(2.0)
            icon = self._icons[key] = QIcon(px)
        return icon

    def _on_theme(self):
        self._sig = None
        self.set_groups(self.canvas.groups)

    def set_groups(self, groups) -> None:
        groups = list(groups or [])
        sig = (tuple((g.key, g.label, g.state, len(g.ids)) for g in groups), self.canvas.group_key)
        if sig == self._sig:
            return   # 沒變就不動分頁（每秒都會呼叫）
        self._sig = sig
        self.setVisible(bool(groups))
        keys = (None,) + tuple(g.key for g in groups)
        self.tabs.blockSignals(True)
        try:
            if keys != self._keys:
                while self.tabs.count():
                    self.tabs.removeTab(0)
                self.tabs.addTab("全部")
                self.tabs.setTabData(0, None)
                self.tabs.setTabToolTip(0, "顯示所有代理")
                for g in groups:
                    i = self.tabs.addTab(self._icon(g.state), g.label)
                    self.tabs.setTabData(i, g.key)
                self._keys = keys
            for i, g in enumerate(groups, start=1):   # 只更新文字、圓點、提示
                if self.tabs.tabText(i) != g.label:
                    self.tabs.setTabText(i, g.label)
                self.tabs.setTabIcon(i, self._icon(g.state))
                self.tabs.setTabToolTip(i, f"{g.name}：{len(g.ids)} 個代理 · {STATE_LABELS.get(g.state, '')}\n"
                                           "只顯示這一組的代理、工具與連線")
            want = keys.index(self.canvas.group_key) if self.canvas.group_key in keys else 0
            if self.tabs.currentIndex() != want:
                self.tabs.setCurrentIndex(want)
        finally:
            self.tabs.blockSignals(False)

    def _on_current_changed(self, index: int):
        if index < 0:
            return
        key = self.tabs.tabData(index)
        self.canvas.show_group(key, fit=True)
        self._sig = None
        self.set_groups(self.canvas.groups)
