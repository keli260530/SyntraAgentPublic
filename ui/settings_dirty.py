"""設定視窗的「未儲存變更」追蹤：

- 打開（或重新讀取設定）時記下每個勾選框、下拉選單、輸入框、數字框、滑桿的值；
- 改了之後，那一頁的分頁名稱前面加「● 」；改回原值記號就消失；
- 按取消、✕、Esc 關閉時，列出「哪一頁 › 哪一項」還沒儲存，讓使用者選：儲存並套用／放棄變更／回去看。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import (QAbstractButton, QAbstractSlider, QAbstractSpinBox, QCheckBox, QComboBox, QFormLayout,
                               QGroupBox, QLabel, QLineEdit, QPlainTextEdit, QRadioButton, QScrollArea, QSlider,
                               QSpinBox, QDoubleSpinBox, QTextEdit, QWidget)

MARK = "● "
_TAG = re.compile(r"<[^>]+>")


def _clean(text: str) -> str:
    text = _TAG.sub("", text or "").replace("&nbsp;", " ").replace("&amp;", "&")
    text = text.split("\n")[0].strip().rstrip("：:")
    return (text[:40] + "…") if len(text) > 40 else text


class DirtyTracker(QObject):
    def __init__(self, dlg):
        super().__init__(dlg)
        self.dlg = dlg
        self._base: Dict[int, Tuple[QWidget, Any]] = {}
        self._hooked: set = set()
        self._names: Dict[int, str] = {}
        self._apps_base = None            # 「應用程式」頁：允許哪些程式（清單項目的勾選）
        self._apps_hooked = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self.refresh_marks)

    # ------------------------------------------------------------ 哪些元件要追
    def _tracked(self) -> List[QWidget]:
        dlg = self.dlg
        api = getattr(dlg, "embedded_api_panel", None)
        nav = getattr(dlg, "combo_section", None)
        out = []
        for cls in (QCheckBox, QRadioButton, QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QSlider, QPlainTextEdit):
            for w in dlg.findChildren(cls):
                if w is nav or w.property("_no_dirty"):
                    continue
                if api is not None and (w is api or api.isAncestorOf(w)):
                    continue                       # API 金鑰表單有自己的「儲存這組 API Key」
                if isinstance(w, QLineEdit) and isinstance(w.parentWidget(), (QComboBox, QAbstractSpinBox)):
                    continue                       # 下拉選單／數字框裡面的輸入框，由外層追
                if isinstance(w, (QLineEdit, QPlainTextEdit)) and w.isReadOnly():
                    continue
                if isinstance(w, QLineEdit) and "搜尋" in (w.placeholderText() or ""):
                    continue
                out.append(w)
        return out

    @staticmethod
    def _value(w: QWidget) -> Any:
        if isinstance(w, QAbstractButton):
            return w.isChecked()
        if isinstance(w, QComboBox):
            return (w.currentData(), w.currentText())
        if isinstance(w, QLineEdit):
            return w.text()
        if isinstance(w, QPlainTextEdit):
            return w.toPlainText()
        if isinstance(w, (QSpinBox, QDoubleSpinBox, QAbstractSlider)):
            return w.value()
        return None

    def _hook(self, w: QWidget) -> None:
        if id(w) in self._hooked:
            return
        self._hooked.add(id(w))
        sig = None
        if isinstance(w, QAbstractButton):
            sig = w.toggled
        elif isinstance(w, QComboBox):
            sig = w.currentIndexChanged
        elif isinstance(w, (QLineEdit, QPlainTextEdit)):
            sig = w.textChanged
        elif isinstance(w, (QSpinBox, QDoubleSpinBox, QAbstractSlider)):
            sig = w.valueChanged
        if sig is not None:
            sig.connect(lambda *_: self._timer.start())
        w.destroyed.connect(lambda *_, k=id(w): (self._base.pop(k, None), self._hooked.discard(k)))

    # ------------------------------------------------------------ 基準值
    def _apps_state(self):
        lst = getattr(self.dlg, "list_allowed_apps", None)
        if lst is None or not getattr(self.dlg, "_apps_loaded", False):
            return None
        from PySide6.QtCore import Qt
        out = {}
        for i in range(lst.count()):
            it = lst.item(i)
            k = it.data(Qt.UserRole)
            if k:
                out[k] = (it.checkState() == Qt.Checked, it.text())
        if not self._apps_hooked:
            self._apps_hooked = True
            lst.itemChanged.connect(lambda *_: self._timer.start())
        return out

    def snapshot(self) -> None:
        """現在的值就是「已儲存」的值（讀完設定、儲存之後呼叫）。"""
        self._base = {}
        for w in self._tracked():
            self._base[id(w)] = (w, self._value(w))
            self._hook(w)
        self._apps_base = self._apps_state()
        self.refresh_marks()

    def adopt(self) -> None:
        """後來才建出來的元件（例如背景掃完的程式清單）：用它現在的值當基準。"""
        for w in self._tracked():
            if id(w) not in self._base:
                self._base[id(w)] = (w, self._value(w))
                self._hook(w)
        if self._apps_base is None:
            self._apps_base = self._apps_state()

    # ------------------------------------------------------------ 找出改了什麼
    def _label(self, w: QWidget) -> str:
        if isinstance(w, QAbstractButton) and w.text():
            name = _clean(w.text())
        else:
            name = ""
            p = w.parentWidget()
            lay = p.layout() if p is not None else None
            stack = [lay] if lay is not None else []
            while stack and not name:
                L = stack.pop()
                if isinstance(L, QFormLayout):
                    lb = L.labelForField(w)
                    if isinstance(lb, QLabel):
                        name = _clean(lb.text())
                        break
                for k in range(L.count()):
                    it = L.itemAt(k)
                    if it.layout() is not None:
                        stack.append(it.layout())
                    elif it.widget() is w and k > 0:
                        prev = L.itemAt(k - 1).widget()
                        if isinstance(prev, QLabel):
                            name = _clean(prev.text())
            if not name:
                name = _clean(w.accessibleName() or w.toolTip() or getattr(w, "placeholderText", lambda: "")() or "")
        grp = w.parentWidget()
        while grp is not None and not isinstance(grp, QGroupBox):
            grp = grp.parentWidget()
        g = _clean(grp.title()) if isinstance(grp, QGroupBox) else ""
        g = re.sub(r"^[^\w\u4e00-\u9fff]+", "", g)
        name = name or "（未命名的選項）"
        return f"{g} › {name}" if g and g not in name else name

    def changes(self) -> List[Tuple[int, str, QWidget]]:
        tabs = self.dlg.tabs
        out = []
        for _k, (w, v) in list(self._base.items()):
            try:
                if self._value(w) == v:
                    continue
            except RuntimeError:          # 元件已被刪掉
                continue
            idx = next((i for i in range(tabs.count()) if tabs.widget(i).isAncestorOf(w)), -1)
            out.append((idx, self._label(w), w))
        now = self._apps_state() if self._apps_base is not None else None
        if now is not None:
            lst = self.dlg.list_allowed_apps
            idx = next((i for i in range(tabs.count()) if tabs.widget(i).isAncestorOf(lst)), -1)
            for k, (on, text) in now.items():
                was = self._apps_base.get(k)
                if was is None or was[0] != on:
                    name = _clean(text) or k
                    out.append((idx, f"允許使用的程式 › {name}（{'改成允許' if on else '改成不允許'}）", lst))
            for k, (on, text) in self._apps_base.items():
                if k not in now:
                    out.append((idx, f"允許使用的程式 › {_clean(text) or k}（已移除）", lst))
        api = getattr(self.dlg, "embedded_api_panel", None)
        if api is not None and getattr(api, "current_id", None) is None:
            key = getattr(api, "input_key", None)
            if key is not None and key.text().strip():
                idx = next((i for i in range(tabs.count()) if tabs.widget(i).isAncestorOf(api)), -1)
                out.append((idx, "新增 API Key › 金鑰（還沒按「儲存這組 API Key」）", key))
        out.sort(key=lambda x: x[0])
        return out

    # ------------------------------------------------------------ 分頁上的記號
    def _base_name(self, i: int) -> str:
        t = self.dlg.tabs.tabText(i)
        return t[len(MARK):] if t.startswith(MARK) else t

    def refresh_marks(self) -> None:
        tabs = self.dlg.tabs
        dirty = {i for i, _l, _w in self.changes()}
        combo = getattr(self.dlg, "combo_section", None)
        for i in range(tabs.count()):
            name = self._base_name(i)
            want = (MARK + name) if i in dirty else name
            if tabs.tabText(i) != want:
                tabs.setTabText(i, want)
                if combo is not None and i < combo.count():
                    combo.setItemText(i, want)
        self.dlg.setWindowModified(bool(dirty))

    def summary_text(self, items) -> str:
        tabs = self.dlg.tabs
        lines, last = [], None
        for i, label, _w in items[:30]:
            page = self._base_name(i) if i >= 0 else "其他"
            if page != last:
                lines.append(f"【{page}】")
                last = page
            lines.append(f"　・{label}")
        if len(items) > 30:
            lines.append(f"…還有 {len(items) - 30} 項")
        return "\n".join(lines)

    def go_to(self, item) -> None:
        i, _label, w = item
        if i >= 0:
            self.dlg.select_tab(i)
        sc = w.parentWidget()
        while sc is not None and not isinstance(sc, QScrollArea):
            sc = sc.parentWidget()
        if isinstance(sc, QScrollArea):
            QTimer.singleShot(0, lambda: sc.ensureWidgetVisible(w, 40, 80))
        QTimer.singleShot(0, w.setFocus)
        old = w.styleSheet()
        w.setStyleSheet(old + "\n*{ border: 2px solid #fbbf24; border-radius: 6px; }")
        QTimer.singleShot(1800, lambda: w.setStyleSheet(old))
