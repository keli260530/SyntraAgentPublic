"""辨識語言包的安裝畫面：勾選要的語言，按一次全部裝好。只負責安裝與移除；下載在背景依序執行。"""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QGridLayout, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from core import speech_packs


def _ui_lang() -> str:
    try:
        from core.i18n import i18n
        return speech_packs.norm_lang(i18n.get_language())
    except Exception:
        return "zh_TW"


class SpeechPacksDialog(QDialog):
    _step = Signal(str, int, object)          # 語言, 已完成幾個, 結果（None＝開始裝這一個）
    _end = Signal(object)                     # [(語言, 結果)]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("辨識語言包（免費）")
        self.resize(560, 640)
        self._busy = False
        self._total = 0
        lay = QVBoxLayout(self)
        for text in ("裝了之後，AI 名稱、軟體名稱比較不會聽錯。每種語言一個，只有文字資料，不是模型。",
                     "勾選你會說的語言，再按「安裝選取的語言」。"):
            lb = QLabel(text)
            lb.setWordWrap(True)
            lay.addWidget(lb)
        self.chk_all = QCheckBox("全選")
        self.chk_all.clicked.connect(self._toggle_all)
        lay.addWidget(self.chk_all)
        box = QWidget()
        grid = QGridLayout(box)
        grid.setColumnStretch(0, 1)
        grid.setVerticalSpacing(8)
        self.rows = {}
        for i, (lang, name) in enumerate(speech_packs.LANGS.items()):
            chk = QCheckBox(name)
            chk.setProperty("_no_translate", True)
            chk.toggled.connect(self._sync)
            state = QLabel()
            btn = QPushButton("移除")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, x=lang: self._remove(x))
            keep = btn.sizePolicy()
            keep.setRetainSizeWhenHidden(True)
            btn.setSizePolicy(keep)
            for col, w in enumerate((chk, state, btn)):
                grid.addWidget(w, i, col)
            self.rows[lang] = (chk, state, btn)
        grid.setRowStretch(len(self.rows), 1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(box)
        lay.addWidget(area, 1)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.hide()
        lay.addWidget(self.bar)
        self.lbl = QLabel()
        self.lbl.setWordWrap(True)
        lay.addWidget(self.lbl)
        end = QHBoxLayout()
        end.addStretch(1)
        self.btn_install = QPushButton("安裝選取的語言")
        self.btn_install.setDefault(True)
        self.btn_install.clicked.connect(self.install_selected)
        end.addWidget(self.btn_install)
        close = QPushButton("關閉")
        close.clicked.connect(self.accept)
        end.addWidget(close)
        lay.addLayout(end)
        self._step.connect(self._on_step)
        self._end.connect(self._on_end)
        self.refresh()
        mine = self.rows[_ui_lang()][0]
        if mine.isEnabled():
            mine.setChecked(True)             # 先幫使用者勾好目前的介面語言

    # ── 畫面狀態 ──
    def refresh(self) -> None:
        for r in speech_packs.status():
            chk, state, btn = self.rows[r["lang"]]
            need = not r["installed"] or r["update"]
            state.setText("可以更新" if r["update"] else "已安裝" if r["installed"] else "未安裝")
            chk.setEnabled(need and not self._busy)
            if not need:
                chk.setChecked(False)
            btn.setVisible(r["installed"])
            btn.setEnabled(not self._busy)
        self._sync()

    def selected(self) -> list:
        return [k for k, (chk, _s, _b) in self.rows.items() if chk.isChecked()]

    def _available(self) -> list:
        return [chk for chk, _s, _b in self.rows.values() if chk.isEnabled()]

    def _sync(self, *_a) -> None:
        free = self._available()
        self.chk_all.setEnabled(bool(free))
        self.chk_all.setChecked(bool(free) and all(c.isChecked() for c in free))
        self.btn_install.setEnabled(bool(self.selected()) and not self._busy)

    def _toggle_all(self, on: bool) -> None:
        for chk in self._available():
            chk.setChecked(on)

    # ── 安裝與移除 ──
    def _remove(self, lang: str) -> None:
        if not self._busy:
            speech_packs.remove(lang)
            self.lbl.clear()
            self.refresh()

    def install_selected(self) -> None:
        langs = self.selected()
        if self._busy or not langs:
            return
        self._busy, self._total = True, len(langs)
        self.lbl.clear()
        self.bar.setRange(0, len(langs))
        self.bar.setValue(0)
        self.bar.show()
        self.refresh()

        def work():
            out = []
            try:
                for n, lang in enumerate(langs):
                    self._step.emit(lang, n, None)
                    try:
                        res = speech_packs.install(lang)
                    except Exception as e:  # noqa: BLE001 一種裝不起來，其他的照裝
                        res = {"ok": False, "error": str(e)}
                    out.append((lang, res))
                    self._step.emit(lang, n + 1, res)
                self._end.emit(out)
            except RuntimeError:
                pass                                        # 視窗已經關了；裝好的會留著
        threading.Thread(target=work, daemon=True).start()

    def _on_step(self, lang: str, done: int, res) -> None:
        self.bar.setValue(done)
        if res is None:
            self.rows[lang][1].setText("下載中…")
            self.lbl.setText(f"正在安裝：{speech_packs.LANGS[lang]}（{done + 1}/{self._total}）")
        else:
            self.rows[lang][1].setText("已安裝" if res.get("ok") else "未安裝")

    def _on_end(self, results) -> None:
        self._busy = False
        self.bar.hide()
        self.refresh()
        bad = [(k, r) for k, r in results if not r.get("ok")]
        if not bad:
            self.lbl.setText("裝好了，下一句話就會用到。")
            return
        from ui.ui_translate import tr
        names = "、".join(speech_packs.LANGS[k] for k, _r in bad)
        self.lbl.setText(f"沒有裝成功：{names}\n{tr(str(bad[0][1].get('error') or ''))}")


def open_dialog(parent=None) -> None:
    SpeechPacksDialog(parent).exec()
