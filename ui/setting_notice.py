"""「需要你打開一個設定」的通知：上面寫原因，下面的按鈕帶使用者到那個設定。不搶焦點、不擋住操作。"""
from __future__ import annotations

from typing import Any, Callable, Dict

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core import setting_gate


class SettingNotice(QFrame):
    def __init__(self, host: QWidget, notice: Dict[str, Any], go: Callable[[Dict[str, Any]], None]):
        super().__init__(host)
        self.notice, self._go = notice, go
        self.setObjectName("settingNotice")
        self.setStyleSheet("QFrame#settingNotice { background: #2A2214; border: 2px solid #F59E0B; border-radius: 12px; }"
                           "QLabel { color: #F1F5F9; background: transparent; font-size: 13px; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        title = QLabel(f"需要你打開設定：{notice['item']['name']}")
        title.setStyleSheet("font-size: 15px; font-weight: 700;")
        head = QLabel("原因")
        head.setStyleSheet("color: #FBBF24; font-size: 12px; font-weight: 700;")
        self.lbl_reason = QLabel(notice["reason"])
        tip = QLabel("打開並儲存後會自動接著做。不打開就跳過這一步。")
        tip.setStyleSheet("color: #CBD5E1; font-size: 12px;")
        for w in (title, head, self.lbl_reason, tip):
            w.setWordWrap(True)
            w.setTextFormat(Qt.PlainText)
            lay.addWidget(w)
        row = QHBoxLayout()
        self.btn_go = QPushButton("前往設定")
        self.btn_go.setStyleSheet("background: #F59E0B; color: #1C1917; font-weight: 700; border: none;"
                                  " border-radius: 8px; padding: 7px 16px;")
        self.btn_go.clicked.connect(self._open)
        row.addWidget(self.btn_go)
        for text, answer in (("這次不要", "later"), ("不要再問", "never")):
            b = QPushButton(text)
            b.setStyleSheet("background: transparent; color: #CBD5E1; border: 1px solid #57534E; border-radius: 8px; padding: 6px 12px;")
            b.clicked.connect(lambda _=False, a=answer: self._answer(a))
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.setFixedWidth(min(460, max(320, host.width() - 32)))
        self.adjustSize()
        self.place()
        self.show()
        self.raise_()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(500)

    def place(self) -> None:
        """右上角；同時有好幾張就往下排。"""
        host = self.parentWidget()
        y = 64
        for w in host.findChildren(SettingNotice):
            if w is self:
                break
            if not w.notice["closed"]:
                y = max(y, w.y() + w.height() + 8)
        self.move(max(8, host.width() - self.width() - 16), y)

    def _tick(self) -> None:
        if self.notice["closed"]:      # 已經打開、逾時或工作停止了
            self._timer.stop()
            self.hide()
            self.deleteLater()

    def _answer(self, answer: str) -> None:
        setting_gate.respond(self.notice["id"], answer)
        self.hide()

    def _open(self) -> None:
        setting_gate.respond(self.notice["id"], "open")
        self._go(self.notice["item"])
