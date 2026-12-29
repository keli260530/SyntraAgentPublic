# -*- coding: utf-8 -*-
"""防止按鈕被連點：同一顆按鈕 0.35 秒內的第二下、以及按鈕上的「雙擊」都不再觸發一次。

很多按鈕會開視窗、掃描、刪除或送出；手快連點兩下會做兩次（開兩個視窗、刪兩次、同時跑兩個掃描），
容易卡住或出錯。這裡用全程式共用的事件過濾器（ui.event_hub）一次處理所有按鈕，不用每顆各寫。
會連續觸發的按鈕（捲軸箭頭、數字上下鍵這類 autoRepeat）不受影響。
"""
from __future__ import annotations

import time
import weakref

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QAbstractButton, QApplication

GAP_SECONDS = 0.35


class _ClickGuard(QObject):
    def __init__(self, app):
        super().__init__(app)
        self._last = weakref.WeakKeyDictionary()

    def eventFilter(self, obj, ev):  # noqa: N802
        if not isinstance(obj, QAbstractButton) or obj.autoRepeat():
            return False
        t = ev.type()
        if t == QEvent.Type.MouseButtonDblClick:
            return True                      # 雙擊按鈕＝只算第一下
        if t == QEvent.Type.MouseButtonPress:
            now = time.monotonic()
            try:
                last = self._last.get(obj, 0.0)
            except TypeError:
                return False
            if now - last < GAP_SECONDS:
                return True
            try:
                self._last[obj] = now
            except TypeError:
                pass
        return False


_GUARD = None


def install(app: QApplication) -> None:
    global _GUARD
    if _GUARD is not None:
        return
    from ui import event_hub
    _GUARD = _ClickGuard(app)
    event_hub.subscribe(app, _GUARD, (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick))
