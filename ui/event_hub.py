# -*- coding: utf-8 -*-
"""全程式共用的單一事件過濾器。

QApplication.installEventFilter 掛上的 Python 過濾器，會收到整個程式「每一個」事件
（滑鼠移動、重畫、計時器……打開一次設定就有上萬個）。每個事件都要從 Qt 進到 Python 一次，
掛四個過濾器就是四倍，介面會明顯變慢、甚至短暫沒有回應。

這裡只掛一個過濾器，各模組登記自己關心的事件類型；其他事件查一次表就放行。
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Dict, Iterable, List

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication


class _EventHub(QObject):
    def __init__(self, app: QApplication):
        super().__init__(app)
        self._subs: Dict[object, List[QObject]] = {}

    def subscribe(self, flt: QObject, types: Iterable[object]) -> None:
        for t in types:
            lst = self._subs.setdefault(t, [])
            if flt not in lst:
                lst.append(flt)

    paused = False

    def eventFilter(self, obj, ev):  # noqa: N802
        if self.paused:
            return False
        subs = self._subs.get(ev.type())
        if not subs:
            return False
        for flt in tuple(subs):
            try:
                if flt.eventFilter(obj, ev):
                    return True
            except Exception:
                pass
        return False


_HUB: Dict[int, _EventHub] = {}


@contextmanager
def quiet():
    """重套整張樣式表時，Qt 會對底下幾千個元件各發好幾個事件；這段時間不必逐一進 Python 檢查。"""
    hubs = [h for h in _HUB.values() if not h.paused]
    app = QApplication.instance()
    for h in hubs:
        h.paused = True
        app.removeEventFilter(h)
    try:
        yield
    finally:
        for h in hubs:
            h.paused = False
            app.installEventFilter(h)


def subscribe(app: QApplication, flt: QObject, types: Iterable[object]) -> None:
    """讓 flt.eventFilter(obj, ev) 只收到 types 裡的事件（取代 app.installEventFilter(flt)）。"""
    hub = _HUB.get(id(app))
    if hub is None:
        hub = _EventHub(app)
        app.installEventFilter(hub)
        _HUB.clear()
        _HUB[id(app)] = hub
    hub.subscribe(flt, types)
