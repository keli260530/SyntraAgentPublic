"""整個程式統一的滑鼠游標規則：游標跟著「滑鼠所在的地方能做什麼」變。

- 可以點的（按鈕、勾選、下拉選單、分頁、清單項目）：手指
- 停用中的按鈕：一般箭頭（不能點就不要顯示手指）
- 可以選字、打字的地方：文字游標（Qt 預設）
- 可以拖動的地方（畫布卡片、並排標題列…）：手掌，按住拖時握拳（各元件自己設）
- 邊框可以調大小：左右／上下／斜向箭頭（分隔線、畫布卡片邊框）
- 正在載入、要等：忙碌游標（ui/busy.py 開始時設定）

元件自己設過游標（setCursor）的一律尊重，這裡只補「沒設的」。"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSlider, QApplication, QComboBox,
                               QSplitterHandle, QTabBar, QWidget)

_AUTO = "_syntra_auto_cursor"


def _wanted(w: QWidget):
    if isinstance(w, QSplitterHandle):
        return None                                   # 分隔線：Qt 自己會顯示左右／上下箭頭
    if isinstance(w, (QAbstractButton, QComboBox, QTabBar, QAbstractSlider)):
        return Qt.PointingHandCursor if w.isEnabled() else Qt.ArrowCursor
    return None


def apply(w: QWidget) -> None:
    """依規則替這個元件設游標；元件自己設過的不動。"""
    try:
        want = _wanted(w)
        if want is None:
            parent = w.parentWidget()
            # 清單／樹狀的項目區：點一下就選，用手指（可編輯的表格例外）
            if isinstance(parent, QAbstractItemView) and w is parent.viewport() \
                    and parent.editTriggers() == QAbstractItemView.NoEditTriggers \
                    and not parent.testAttribute(Qt.WA_SetCursor) and not w.property(_AUTO) is False:
                if not w.testAttribute(Qt.WA_SetCursor) or w.property(_AUTO):
                    w.setCursor(Qt.PointingHandCursor)
                    w.setProperty(_AUTO, True)
            return
        if w.testAttribute(Qt.WA_SetCursor) and not w.property(_AUTO):
            return                                    # 程式自己設過：尊重
        if w.cursor().shape() != want:
            w.setCursor(want)
        w.setProperty(_AUTO, True)
    except RuntimeError:
        pass


class _Policy(QObject):
    def eventFilter(self, obj, ev):  # noqa: N802
        t = ev.type()
        if t in (QEvent.Polish, QEvent.EnabledChange, QEvent.Show) and isinstance(obj, QWidget):
            apply(obj)
        return False


_policy = None


def install(app: QApplication = None) -> None:
    """在 QApplication 上裝一次；之後新建的元件都會照規則補游標。已經存在的也掃一遍。"""
    global _policy
    app = app or QApplication.instance()
    if app is None or _policy is not None:
        return
    _policy = _Policy(app)
    app.installEventFilter(_policy)
    for w in app.allWidgets():
        apply(w)
