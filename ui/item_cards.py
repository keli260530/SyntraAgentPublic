"""窄面板用的「卡片清單」：取代寬表格（窄的時候欄位擠成一團看不清）。

一張卡＝一個項目：左邊色帶、粗體名稱、右邊狀態小標籤、下面兩行說明；點一下展開完整內容，再點收起。
"""
from __future__ import annotations

import html
from typing import Callable, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QVBoxLayout, QWidget


class ItemCard(QFrame):
    def __init__(self, item: Dict, on_toggle: Optional[Callable] = None):
        super().__init__()
        self.setObjectName("itemCard")
        self.item = item
        self.expanded = False
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        color = item.get("color") or "#60a5fa"
        self._color = color
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 10, 0)
        outer.setSpacing(10)
        stripe = QFrame()
        stripe.setFixedWidth(4)
        stripe.setStyleSheet(f"background: {color}; border: none; border-top-left-radius: 10px;"
                             f" border-bottom-left-radius: 10px;")
        outer.addWidget(stripe)
        col = QVBoxLayout()
        col.setContentsMargins(0, 9, 0, 9)
        col.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        name = QLabel(item.get("title", ""))
        name.setStyleSheet("background: transparent; border: none; font-size: 13px; font-weight: 700; color: #f1f5f9;")
        name.setWordWrap(True)
        top.addWidget(name, 1)
        chip_text = item.get("chip") or ""
        if chip_text:
            chip_color = item.get("chip_color") or "#94a3b8"
            chip = QLabel(chip_text)
            chip.setStyleSheet(f"background: #22{chip_color[1:]}; color: {chip_color}; border: 1px solid #55{chip_color[1:]};"
                               f" border-radius: 9px; padding: 1px 8px; font-size: 11px; font-weight: 600;")
            top.addWidget(chip, 0, Qt.AlignTop)
        col.addLayout(top)
        self.lbl_desc = QLabel()
        self.lbl_desc.setWordWrap(True)
        self.lbl_desc.setStyleSheet("background: transparent; border: none; font-size: 12px; color: #a8b0bd;")
        col.addWidget(self.lbl_desc)
        self.lbl_more = QLabel()
        self.lbl_more.setWordWrap(True)
        self.lbl_more.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_more.setCursor(Qt.IBeamCursor)
        self.lbl_more.setStyleSheet("background: #0f131b; border: 1px solid rgba(255,255,255,0.06); border-radius: 6px;"
                                    " padding: 6px 8px; font-size: 12px; color: #cbd5e1;")
        self.lbl_more.hide()
        col.addWidget(self.lbl_more)
        outer.addLayout(col, 1)
        self._on_toggle = on_toggle
        self._set_desc()
        self._style()
        tip = item.get("tooltip")
        self.setToolTip(tip if tip else "點一下看完整說明")

    def _set_desc(self):
        d = " ".join(str(self.item.get("desc") or "").split())
        if not self.expanded and len(d) > 90:
            d = d[:88] + "…"
        self.lbl_desc.setText(d or "（沒有說明）")
        self.lbl_desc.setVisible(bool(d) or not self.item.get("details"))

    def _style(self):
        border = self._color if self.expanded else "rgba(255,255,255,0.08)"
        self.setStyleSheet(f"QFrame#itemCard {{ background: {'#1a2030' if self.expanded else '#151821'};"
                           f" border: 1px solid {border}; border-radius: 10px; }}"
                           f"QFrame#itemCard:hover {{ border-color: {self._color}; }}")

    def set_expanded(self, on: bool):
        self.expanded = on
        det = self.item.get("details") or []
        if on and det:
            rows = "".join(f"<div style='margin:2px 0'><b>{html.escape(k)}</b>：{html.escape(str(v))}</div>"
                           for k, v in det if str(v).strip())
            self.lbl_more.setText(rows)
        self.lbl_more.setVisible(on and bool(det))
        self._set_desc()
        self._style()

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton and not self.lbl_more.geometry().contains(e.position().toPoint()):
            self.set_expanded(not self.expanded)
            if self._on_toggle:
                self._on_toggle(self)
        super().mousePressEvent(e)


class CardList(QScrollArea):
    """set_items([{title, chip, chip_color, color, desc, details:[(標題, 內容)], tooltip}])"""

    def __init__(self, empty_text: str = "目前沒有項目", parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        host = QWidget()
        host.setStyleSheet("background: transparent;")
        self._lay = QVBoxLayout(host)
        self._lay.setContentsMargins(0, 0, 4, 0)
        self._lay.setSpacing(8)
        self._lay.addStretch(1)
        self.setWidget(host)
        self._empty_text = empty_text
        self.cards: List[ItemCard] = []
        self._sig = None

    def set_items(self, items: List[Dict]) -> None:
        sig = repr(items)
        if sig == self._sig:
            return                         # 沒變就不重建（不會把使用者展開的卡片收起來）
        self._sig = sig
        open_titles = {c.item.get("title") for c in self.cards if c.expanded}
        while self._lay.count() > 1:
            it = self._lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.cards = []
        if not items:
            lbl = QLabel(self._empty_text)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setWordWrap(True)
            lbl.setStyleSheet("color: #7b8494; padding: 24px; background: transparent;")
            self._lay.insertWidget(0, lbl)
            return
        for i, it in enumerate(items):
            c = ItemCard(it)
            if it.get("title") in open_titles:
                c.set_expanded(True)
            self._lay.insertWidget(i, c)
            self.cards.append(c)
