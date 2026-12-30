# -*- coding: utf-8 -*-
"""安全地看／改排版（layout）內容。

為什麼不能直接用 lay.itemAt()／takeAt()：它們會替每個排版項目建立一個 Python 物件，
而 Qt 銷毀排版時不會通知這些物件。之後新的選單、按鈕剛好用到同一塊記憶體，就會被認成舊項目，
輕則出現「QWidgetItem 沒有 triggered」這種錯誤，重則整個程式閃退（2026-12-30 使用者開權限後閃退）。
這裡只用元件和子排版本身（Qt 銷毀時會正確通知），不碰排版項目。
"""
from __future__ import annotations

from typing import List

from PySide6.QtWidgets import QLayout, QWidget


def sub_layouts(lay: QLayout) -> List[QLayout]:
    """直接放在 lay 裡的子排版，依畫面順序。"""
    subs = [c for c in lay.children() if isinstance(c, QLayout) and lay.indexOf(c) >= 0]
    return sorted(subs, key=lay.indexOf)


def widgets_in(lay: QLayout) -> List[QWidget]:
    """直接放在 lay 裡的元件（不含子排版裡的），依畫面順序。"""
    host = lay.parentWidget()
    if host is None:
        return []
    ws = [c for c in host.children() if isinstance(c, QWidget) and lay.indexOf(c) >= 0]
    return sorted(ws, key=lay.indexOf)


def empty_row(sub: QLayout) -> None:
    """把一排裡的元件都拿出來。空的那一排留在原地（不佔空間），不要刪：刪排版正是會出事的地方。"""
    for w in widgets_in(sub):
        sub.removeWidget(w)
