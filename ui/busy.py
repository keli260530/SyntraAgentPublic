"""共用的「載入中」動畫：任何要等的地方都用這個，讓使用者知道程式正在做事、沒有當掉。

    from ui import busy
    busy.start(btn, "檢查中…")       # 按鈕：轉圈圖示＋文字，等待期間不能再按
    busy.start(label, "正在連線…")   # 文字標籤：左邊加一個轉圈
    busy.start(text_view, "掃描中…") # 其他區塊（文字框、清單…）：半透明遮罩＋轉圈＋文字
    busy.stop(btn)                   # 結束；可傳 text 換成結果文字

只能在介面執行緒呼叫。動畫只在看得到時才跑，看不到就停，不吃資源。
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional

from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractButton, QHBoxLayout, QLabel, QVBoxLayout, QWidget)

ACCENT = "#5B8CFF"
FRAMES = 12
FRAME_MS = 70
_frame_cache: Dict[tuple, List[QPixmap]] = {}


def _clean(text: Optional[str]) -> Optional[str]:
    if text is None:
        return None
    t = str(text)
    for mark in ("⏳", "⌛"):
        t = t.replace(mark, "")
    return t.strip()


def _frames(size: int, color: str) -> List[QPixmap]:
    key = (size, color)
    if key in _frame_cache:
        return _frame_cache[key]
    out = []
    for i in range(FRAMES):
        pm = QPixmap(size * 2, size * 2)          # 2 倍解析度，高 DPI 也清楚
        pm.fill(Qt.transparent)
        pm.setDevicePixelRatio(2.0)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        w = max(1.6, size / 7.5)
        r = QRectF(w, w, size - 2 * w, size - 2 * w)
        base = QColor(color)
        base.setAlphaF(0.22)
        p.setPen(QPen(base, w))
        p.drawEllipse(r)
        pen = QPen(QColor(color), w)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        start = -int(i * 360 / FRAMES * 16)
        p.drawArc(r, start + 90 * 16, -100 * 16)
        p.end()
        out.append(pm)
    _frame_cache[key] = out
    return out


class Spinner(QWidget):
    """轉圈動畫。看得到才轉。"""

    def __init__(self, size: int = 16, color: str = ACCENT, parent=None):
        super().__init__(parent)
        self._size, self._color, self._i = size, color, 0
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self._tick)

    def _tick(self):
        self._i = (self._i + 1) % FRAMES
        self.update()

    def showEvent(self, ev):  # noqa: N802
        super().showEvent(ev)
        self._timer.start()

    def hideEvent(self, ev):  # noqa: N802
        super().hideEvent(ev)
        self._timer.stop()

    def paintEvent(self, ev):  # noqa: N802
        p = QPainter(self)
        p.drawPixmap(0, 0, _frames(self._size, self._color)[self._i])
        p.end()


class _Overlay(QWidget):
    """蓋在區塊上的半透明遮罩＋轉圈＋文字；跟著區塊大小走。"""

    def __init__(self, target: QWidget, text: str):
        super().__init__(target)
        self.setObjectName("syntraBusyOverlay")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("QWidget#syntraBusyOverlay { background: rgba(12,14,20,0.62); border-radius: 8px; }")
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.setAlignment(Qt.AlignCenter)
        self.spinner = Spinner(22, ACCENT, self)
        self.label = QLabel(text or "載入中…", self)
        self.label.setStyleSheet("color: #E6E9EF; font-size: 13px; background: transparent;")
        self.label.setWordWrap(True)
        row.addWidget(self.spinner)
        row.addWidget(self.label)
        lay.addLayout(row)
        target.installEventFilter(self)
        self._fit()

    def _fit(self):
        p = self.parentWidget()
        if p is not None:
            self.setGeometry(p.rect())
            self.raise_()

    def eventFilter(self, obj, ev):  # noqa: N802
        if obj is self.parentWidget() and ev.type() in (QEvent.Resize, QEvent.Show):
            self._fit()
        return False


class _Follow(QObject):
    """元件改變大小時叫一下 callback（用來讓轉圈跟著標籤置中）"""

    def __init__(self, target: QWidget, cb):
        super().__init__(target)
        self._cb = cb
        target.installEventFilter(self)

    def eventFilter(self, obj, ev):  # noqa: N802
        if ev.type() in (QEvent.Resize, QEvent.Show):
            self._cb()
        return False


class _ButtonBusy:
    def __init__(self, btn: QAbstractButton, text: Optional[str]):
        self.btn = btn
        self.text0, self.icon0 = btn.text(), btn.icon()
        self.size0, self.enabled0 = btn.iconSize(), btn.isEnabled()
        self.i = 0
        sz = max(12, min(18, btn.fontMetrics().height()))
        self.frames = _frames(sz, ACCENT)
        btn.setIconSize(QSize(sz, sz))
        if text is not None:
            btn.setText(text)
        btn.setEnabled(False)
        self.timer = QTimer(btn)
        self.timer.setInterval(FRAME_MS)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        self._tick()

    def _tick(self):
        if not self.btn.isVisible():
            return
        self.i = (self.i + 1) % FRAMES
        self.btn.setIcon(QIcon(self.frames[self.i]))

    def set_text(self, text: str):
        self.btn.setText(text)

    def stop(self, text: Optional[str]):
        self.timer.stop()
        self.timer.deleteLater()
        self.btn.setIcon(self.icon0)
        self.btn.setIconSize(self.size0)
        self.btn.setText(self.text0 if text is None else text)
        if self.enabled0:            # 原本能按才恢復；原本就被別的程式關掉的，交給那段程式自己打開
            self.btn.setEnabled(True)


class _LabelBusy:
    def __init__(self, lbl: QLabel, text: Optional[str]):
        self.lbl = lbl
        self.margins0 = lbl.contentsMargins()
        sz = max(12, min(18, lbl.fontMetrics().height()))
        self.spinner = Spinner(sz, ACCENT, lbl)
        m = self.margins0
        lbl.setContentsMargins(m.left() + sz + 6, m.top(), m.right(), m.bottom())
        if text is not None:
            lbl.setText(text)
        self.follow = _Follow(lbl, self._place)   # 跟著標籤大小調整位置
        self._place()
        self.spinner.show()
        if not lbl.isVisible():
            lbl.show()

    def _place(self):
        try:
            sz = self.spinner.width()
            self.spinner.move(self.margins0.left() + 1, max(0, (self.lbl.height() - sz) // 2))
        except RuntimeError:
            pass

    def set_text(self, text: str):
        self.lbl.setText(text)

    def stop(self, text: Optional[str]):
        try:
            self.lbl.removeEventFilter(self.follow)
            self.follow.deleteLater()
        except RuntimeError:
            pass
        self.spinner.hide()
        self.spinner.deleteLater()
        self.lbl.setContentsMargins(self.margins0)
        if text is not None:
            self.lbl.setText(text)


class _OverlayBusy:
    def __init__(self, w: QWidget, text: Optional[str]):
        self.overlay = _Overlay(w, text or "載入中…")
        self.overlay.show()

    def set_text(self, text: str):
        self.overlay.label.setText(text)

    def stop(self, text: Optional[str]):
        self.overlay.hide()
        self.overlay.deleteLater()


def start(widget: Optional[QWidget], text: Optional[str] = None, overlay: bool = False) -> None:
    """開始顯示載入動畫；同一個元件重複呼叫只會更新文字。overlay=True 一律用遮罩（例如置中的大標籤）。"""
    if widget is None:
        return
    text = _clean(text)
    try:
        cur = getattr(widget, "_syntra_busy", None)
        if cur is not None:
            if text is not None:
                cur.set_text(text)
            return
        if overlay:
            h = _OverlayBusy(widget, text)
        elif isinstance(widget, QAbstractButton):
            h = _ButtonBusy(widget, text)
        elif isinstance(widget, QLabel):
            h = _LabelBusy(widget, text)
        else:
            h = _OverlayBusy(widget, text)
        widget._syntra_busy = h
        # 游標：滑到正在載入的地方顯示「忙碌」，結束後還原成原本的
        widget._syntra_busy_cursor = widget.cursor() if widget.testAttribute(Qt.WA_SetCursor) else None
        widget.setCursor(Qt.BusyCursor)
    except RuntimeError:
        pass        # 元件已經被刪掉


def stop(widget: Optional[QWidget], text: Optional[str] = None) -> None:
    """結束載入動畫；text 有給就換成這段文字（例如結果）。"""
    if widget is None:
        return
    try:
        h = getattr(widget, "_syntra_busy", None)
        if h is None:
            if text is not None and hasattr(widget, "setText"):
                widget.setText(text)
            return
        widget._syntra_busy = None
        h.stop(text)
        old = getattr(widget, "_syntra_busy_cursor", None)
        if old is not None:
            widget.setCursor(old)
        else:
            widget.unsetCursor()
            try:
                from ui import cursor_policy
                widget.setProperty("_syntra_auto_cursor", False)
                cursor_policy.apply(widget)        # 按鈕回到手指（停用時箭頭）
            except Exception:
                pass
    except RuntimeError:
        pass


def is_busy(widget: Optional[QWidget]) -> bool:
    try:
        return getattr(widget, "_syntra_busy", None) is not None
    except RuntimeError:
        return False
