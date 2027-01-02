# -*- coding: utf-8 -*-
"""錯誤回報的畫面：第一次的告知與詢問、設定裡的開關、查看與刪除紀錄。"""
from __future__ import annotations

import json
import threading

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QGroupBox, QHBoxLayout, QLabel, QListWidget,
                               QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout)

from core import error_reports as er

WHAT = ("會傳送：錯誤類型、出錯的程式位置、出錯前的操作步驟（例如啟動到哪一步、選了哪個模型、用了什麼工具、花多久），"
        "以及當時的系統狀態（Syntra 與 Windows 版本、CPU、記憶體用量、是否在玩遊戲）。\n\n"
        "不會傳送：對話內容、檔案與檔名、網址、API 金鑰、帳號和電腦名稱。\n\n"
        "保存多久：這台電腦上 30 天、開發者的伺服器 90 天，到期自動刪除。")


def send_in_background() -> None:
    threading.Thread(target=er.send_pending, name="send-error-reports", daemon=True).start()


class ErrorReportConsentDialog(QDialog):
    """沒看過告知的人（更新上來的、用原始碼開的）第一次開啟時問一次。直接關掉視窗＝不同意。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Syntra · 條款更新與錯誤回報")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        title = QLabel("<h3 style='margin:0'>要不要幫忙回報錯誤？</h3>")
        lay.addWidget(title)
        for s in ("我們更新了服務條款與隱私權政策。Syntra 出錯時，可以把錯誤紀錄傳給開發者，幫助我們更快修好。", WHAT):
            text = QLabel(s)
            text.setWordWrap(True)
            lay.addWidget(text)
        self.agree = QCheckBox("同意自動回報錯誤（之後可在「設定 → 關於與法律」更改）")
        self.agree.setChecked(True)
        lay.addWidget(self.agree)
        row = QHBoxLayout()
        for doc, name in (("terms", "服務條款"), ("privacy", "隱私權政策")):
            b = QPushButton(name)
            b.clicked.connect(lambda _=False, d=doc: self._read(d))
            row.addWidget(b)
        row.addStretch(1)
        ok = QPushButton("確定")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        row.addWidget(ok)
        lay.addLayout(row)

    def _read(self, doc: str) -> None:
        from ui.about_legal_dialog import LegalDocDialog
        LegalDocDialog(doc, self).exec()

    def done(self, result: int) -> None:
        er.set_consent(result == QDialog.Accepted and self.agree.isChecked())
        super().done(result)


class ErrorReportGroup(QGroupBox):
    def __init__(self, parent=None):
        super().__init__("錯誤紀錄與回報", parent)
        lay = QVBoxLayout(self)
        self.switch = QCheckBox("自動把錯誤紀錄傳給開發者")
        self.switch.setChecked(bool(er.consent()))
        self.switch.clicked.connect(self._changed)
        lay.addWidget(self.switch)
        text = QLabel(WHAT)
        text.setWordWrap(True)
        lay.addWidget(text)
        row = QHBoxLayout()
        for name, fn in (("查看紀錄", lambda: ErrorReportViewer(self).exec()), ("刪除紀錄", self._delete)):
            b = QPushButton(name)
            b.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)

    def _changed(self, on: bool) -> None:
        er.set_consent(on)
        if on:
            send_in_background()

    def _delete(self) -> None:
        if QMessageBox.question(self, "刪除紀錄", "要刪除這台電腦上的錯誤紀錄和步驟紀錄嗎？無法復原。") == QMessageBox.Yes:
            n = er.delete_all()
            QMessageBox.information(self, "已刪除", f"已刪除 {n} 份錯誤紀錄，以及所有步驟紀錄。")


class ErrorReportViewer(QDialog):
    """看到的就是會傳出去的內容，一字不差。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Syntra · 錯誤紀錄")
        self.resize(860, 560)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("右邊就是會傳送的完整內容。"))
        split = QSplitter(Qt.Horizontal)
        self.list, self.body = QListWidget(), QPlainTextEdit()
        self.body.setReadOnly(True)
        split.addWidget(self.list)
        split.addWidget(self.body)
        split.setStretchFactor(1, 1)
        split.setSizes([280, 580])
        lay.addWidget(split, 1)
        self.items = [("今天的步驟紀錄", None)]
        for p in reversed(er._files()):
            d = er._read(p)
            if d:
                at, err = str(d.get("at"))[:16].replace("T", " "), d.get("error")
                self.items.append((f"{at}　{err}　已傳送" if d.get("sent") else f"{at}　{err}　未傳送", d))
        self.list.addItems([x[0] for x in self.items])
        self.list.currentRowChanged.connect(self._show)
        self.list.setCurrentRow(1 if len(self.items) > 1 else 0)
        box = QDialogButtonBox()
        close = box.addButton("關閉", QDialogButtonBox.RejectRole)
        close.clicked.connect(self.reject)
        lay.addWidget(box)

    def _show(self, i: int) -> None:
        d = self.items[i][1] if 0 <= i < len(self.items) else None
        if d is None:
            import datetime
            try:
                text = (er.folder() / f"steps-{datetime.date.today():%Y%m%d}.log").read_text(encoding="utf-8", errors="replace")
                text = "\n".join(x[9:] for x in text.splitlines()[-2000:])
            except OSError:
                text = ""
            self.body.setPlainText(text or "目前沒有紀錄")
            return
        self.body.setPlainText(json.dumps(er.payload(d), ensure_ascii=False, indent=2))


def maybe_ask(window) -> bool:
    """沒表示過意見才問。回傳 True＝不用再問了（問過或已經有答案）。"""
    from PySide6.QtWidgets import QApplication
    if er.consent() is not None:
        return True
    from core.yield_resources import under_pressure
    if not window.isVisible() or window.isMinimized() or QApplication.activeModalWidget() is not None or under_pressure():
        return False
    ErrorReportConsentDialog(window).exec()
    send_in_background()
    return True
