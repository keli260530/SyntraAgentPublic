# -*- coding: utf-8 -*-
"""學軟體時右下角的「停止學習」浮動列。

- 什麼時候出現：core.app_auto_mapper 標記「正在學習」（建圖、實測、按鈕學習）就出現，結束就消失。
- 按「停止學習」：正在跑的學習在下一個檢查點收手並收拾測試時開的視窗，之後也不再自動學，
  直到使用者按系統匣的「繼續自動學軟體」或在對話說「繼續學軟體」。
- 不搶焦點、不出現在工作列，而且排除在截圖之外（AI 自己截圖、畫面比對看不到它）。

主程式只要在介面執行緒呼叫一次 install_learning_stop_bar(main_window)。
"""
from __future__ import annotations

import ctypes
import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

POLL_MS = 400
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW, _WS_EX_NOACTIVATE = 0x80, 0x08000000
_WDA_EXCLUDEFROMCAPTURE = 0x11


class LearningStopBar(QWidget):
    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus)
        self.setObjectName("learningStopBar")
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            "#learningStopBar{background:#1e293b; border:1px solid #475569; border-radius:10px;}"
            "QLabel{color:#e2e8f0; font-size:13px;}"
            "QPushButton{background:#dc2626; color:white; font-weight:bold; border:none;"
            " border-radius:6px; padding:5px 12px;}"
            "QPushButton:hover{background:#b91c1c;} QPushButton:disabled{background:#64748b;}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 8, 8)
        lay.setSpacing(10)
        self.label = QLabel("🧠 Syntra 正在學軟體")
        self.btn = QPushButton("⏹ 停止學習")
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.setToolTip("停止目前的學習並暫停之後的自動學軟體（已學到的會保留）")
        self.btn.clicked.connect(self._stop)
        lay.addWidget(self.label)
        lay.addWidget(self.btn)
        self._win32_done = False
        self._poll = QTimer()
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self._check)
        self._poll.start()

    # ------------------------------------------------------------ 顯示
    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        if os.name == "nt" and not self._win32_done:
            try:
                hwnd = int(self.winId())
                u32 = ctypes.windll.user32
                ex = u32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
                u32.SetWindowLongW(hwnd, _GWL_EXSTYLE, ex | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE)
                u32.SetWindowDisplayAffinity(hwnd, _WDA_EXCLUDEFROMCAPTURE)
                self._win32_done = True
            except Exception:
                pass

    def _place(self) -> None:
        self.adjustSize()
        scr = QGuiApplication.primaryScreen()
        if scr is None:
            return
        area = scr.availableGeometry()
        self.move(area.right() - self.width() - 16, area.bottom() - self.height() - 16)

    def _check(self) -> None:
        try:
            from core import app_auto_mapper
            # 每 0.4 秒跑一次，只取記憶體裡的狀態；learning_status() 會讀好幾個檔案，放在介面執行緒會卡
            st = app_auto_mapper.learning_active_brief()
        except Exception:
            st = {"active": False}
        if not st.get("active"):
            if self.isVisible():
                self.hide()
            return
        what = st.get("what") or "學軟體"
        if st.get("stopping"):
            text, btn_on = f"⏳ 正在停止：{what}…", False
        else:
            text, btn_on = f"🧠 Syntra 正在{what}" if not what.startswith("正在") else f"🧠 {what}", True
        if self.label.text() != text:
            self.label.setText(text)
            if self.isVisible():
                self._place()
        self.btn.setEnabled(btn_on)
        self.btn.setText("⏹ 停止學習" if btn_on else "停止中…")
        if not self.isVisible():
            self._place()
            self.show()
            self.raise_()

    def _stop(self) -> None:
        try:
            from core import app_auto_mapper
            app_auto_mapper.request_learning_stop(pause_auto=True)
        except Exception:
            pass
        self.btn.setEnabled(False)
        self.btn.setText("停止中…")


def install_learning_stop_bar(main_window) -> None:
    main_window._learning_stop_bar = LearningStopBar()    # 保持參考
