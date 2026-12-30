"""辨識語言包的下載畫面：一種介面語言一列，按一下就下載或移除。下載在背景執行。"""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from core import speech_packs


class SpeechPacksDialog(QDialog):
    _done = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("辨識語言包（免費）")
        self.resize(560, 620)
        lay = QVBoxLayout(self)
        intro = QLabel("裝了之後，AI 名稱、軟體名稱比較不會聽錯。每種語言一個，只有文字資料，不是模型。")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        box = QWidget()
        grid = QGridLayout(box)
        grid.setColumnStretch(0, 1)
        grid.setVerticalSpacing(8)
        self.rows = {}
        for i, (lang, name) in enumerate(speech_packs.LANGS.items()):
            title = QLabel(name)
            title.setProperty("_no_translate", True)
            state = QLabel()
            btn = QPushButton()
            btn.setMinimumWidth(110)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, x=lang: self._click(x))
            for col, w in enumerate((title, state, btn)):
                grid.addWidget(w, i, col)
            self.rows[lang] = (state, btn)
        grid.setRowStretch(len(self.rows), 1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(box)
        lay.addWidget(area, 1)
        self.lbl = QLabel()
        self.lbl.setWordWrap(True)
        lay.addWidget(self.lbl)
        end = QHBoxLayout()
        end.addStretch(1)
        close = QPushButton("關閉")
        close.clicked.connect(self.accept)
        end.addWidget(close)
        lay.addLayout(end)
        self._done.connect(self._finished)
        self.refresh()

    def refresh(self) -> None:
        for r in speech_packs.status():
            state, btn = self.rows[r["lang"]]
            state.setText("可以更新" if r["update"] else "已安裝" if r["installed"] else "未安裝")
            btn.setText("更新" if r["update"] else "移除" if r["installed"] else "免費下載")

    def _click(self, lang: str) -> None:
        r = next(x for x in speech_packs.status() if x["lang"] == lang)
        self.lbl.clear()
        if r["installed"] and not r["update"]:
            speech_packs.remove(lang)
            self.refresh()
            return
        from ui import busy
        btn = self.rows[lang][1]
        if not btn.isEnabled():
            return
        btn.setEnabled(False)
        busy.start(btn, "下載中…")

        def work():
            res = speech_packs.install(lang)
            try:
                self._done.emit(lang, res)
            except RuntimeError:
                pass                                        # 視窗已經關了
        threading.Thread(target=work, daemon=True).start()

    def _finished(self, lang: str, res: dict) -> None:
        from ui import busy
        btn = self.rows[lang][1]
        busy.stop(btn)
        btn.setEnabled(True)
        self.refresh()
        self.lbl.setText("裝好了，下一句話就會用到。" if res.get("ok") else str(res.get("error") or ""))


def open_dialog(parent=None) -> None:
    SpeechPacksDialog(parent).exec()
