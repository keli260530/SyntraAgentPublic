# -*- coding: utf-8 -*-
"""代理做完時，框的邊緣閃一圈彩色光：繞一圈就淡出（約 1.2 秒），不擋滑鼠、不重複閃。"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QConicalGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

DURATION_S = 1.2
_COLORS = ("#22d3ee", "#818cf8", "#f472b6", "#fbbf24", "#34d399", "#22d3ee")


class DoneFlash(QWidget):
    def __init__(self, target: QWidget, radius: float):
        super().__init__(target)
        self.setObjectName("doneFlash")
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self._r = radius
        self._t0 = time.monotonic()
        target.installEventFilter(self)
        self.setGeometry(target.rect())
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._step)
        self._timer.start(25)
        self.show()
        self.raise_()

    def _step(self) -> None:
        if time.monotonic() - self._t0 >= DURATION_S:
            self._timer.stop()
            self.hide()
            self.deleteLater()
            return
        self.update()

    def eventFilter(self, obj, ev):  # noqa: N802
        if ev.type() == QEvent.Resize and obj is self.parentWidget():
            self.setGeometry(obj.rect())
        return False

    def paintEvent(self, _ev):  # noqa: N802
        k = min(1.0, (time.monotonic() - self._t0) / DURATION_S)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        fade = math.sin(math.pi * min(1.0, 0.12 + k * 0.88))              # 很快亮起，慢慢淡出
        g = QConicalGradient(self.rect().center(), 90 - 360 * k)
        for i, c in enumerate(_COLORS):
            g.setColorAt(i / (len(_COLORS) - 1), QColor(c))
        p.setBrush(Qt.NoBrush)
        for width, alpha in ((7.0, 0.28), (2.6, 1.0)):                    # 外面一層柔光＋裡面一條亮線
            p.setPen(QPen(QBrush(g), width))
            p.setOpacity(fade * alpha)
            m = width / 2 + 0.5
            p.drawRoundedRect(QRectF(self.rect()).adjusted(m, m, -m, -m), self._r, self._r)
        p.end()


def flash(target, radius: float = 12.0) -> None:
    """在 target 邊緣閃一次；看不到就不閃，已經在閃就不疊加。"""
    try:
        if target is None or not target.isVisible() or target.findChild(DoneFlash, "doneFlash", Qt.FindDirectChildrenOnly):
            return
        DoneFlash(target, radius)
    except RuntimeError:
        pass
