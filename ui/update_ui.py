# -*- coding: utf-8 -*-
"""
自動更新的介面（核心在 core/app_updater.py）

- 開機 6 分鐘後在背景檢查一次，之後每小時看一下是否滿 24 小時（玩遊戲時下載會暫停）。
- 新版本下載、驗證好：左邊圖示列「設定」上方出現藍色的「更新」按鈕，並跳一次提示。
- 點「更新」：看這版改了什麼 →「更新並重開」／「稍後」／「略過這個版本」。
- AI 還在做事時，可以選「做完再更新」，全部代理都停下來後自動更新。
- 更新完重開後，跳一次「已更新到 Vx」；失敗會說已還原到哪一版。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QTextBrowser, QToolButton,
                               QVBoxLayout)

from core import app_updater as up

# 開機（或啟動）後 1 分鐘就查一次，不管上次什麼時候查過；
# 之後每 10 分鐘看一下是否已滿 2 小時，所以電腦從睡眠醒來後也會很快補查。
FIRST_CHECK_MS = 60 * 1000
TICK_MS = 10 * 60 * 1000

_controller: Optional["UpdateController"] = None


def controller() -> Optional["UpdateController"]:
    return _controller


def _gaming() -> bool:
    try:
        from core.process_event_hub import process_hub
        return bool(process_hub.is_gaming())
    except Exception:
        return False


class UpdateController(QObject):
    changed = Signal(dict)          # 背景執行緒 → 介面執行緒

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.state: Dict[str, Any] = up.load_state()
        self._notified = ""
        self._wait_timer: Optional[QTimer] = None
        self.worker = up.BackgroundUpdater(on_change=self.changed.emit, should_pause=_gaming)
        self.changed.connect(self._on_state)
        self.button = self._make_button()
        QTimer.singleShot(FIRST_CHECK_MS, self._startup_check)
        self._hook_tray()
        self._tick = QTimer(self)
        self._tick.timeout.connect(lambda: self.check(force=False))
        self._tick.start(TICK_MS)
        QTimer.singleShot(4000, self._show_last_result)
        self._refresh_button()

    # ───── 檢查
    def check(self, force: bool = True, download: Optional[bool] = None) -> bool:
        return self.worker.run_async(force=force, download_allowed=download)

    def _startup_check(self) -> None:
        """啟動後的第一次檢查：一律去 GitHub 看，不管距離上次多久。"""
        self.check(force=True)

    # ───── 系統匣通知（視窗縮在系統匣、最小化或在背景時用 Windows 通知）
    def _tray(self):
        tray = getattr(self.win, "tray", None)
        try:
            return tray if tray is not None and tray.isVisible() else None
        except Exception:
            return None

    def _hook_tray(self) -> None:
        tray = self._tray()
        if tray is None or getattr(tray, "_syntra_update_hooked", False):
            return
        tray._syntra_update_hooked = True
        tray._syntra_msg_owner = ""
        orig = tray.showMessage

        def _show(*a, **k):          # 別的功能跳通知時，點了不該打開更新視窗
            tray._syntra_msg_owner = ""
            return orig(*a, **k)
        tray.showMessage = _show
        tray._syntra_orig_show = orig
        tray.messageClicked.connect(self._on_tray_message_clicked)

    def _window_in_front(self) -> bool:
        try:
            return bool(self.win.isVisible() and not self.win.isMinimized() and self.win.isActiveWindow())
        except Exception:
            return False

    def _notify_tray(self, title: str, text: str) -> bool:
        self._hook_tray()
        tray = self._tray()
        if tray is None:
            return False
        try:
            from PySide6.QtWidgets import QSystemTrayIcon
            show = getattr(tray, "_syntra_orig_show", tray.showMessage)
            show(title, text, QSystemTrayIcon.Information, 15000)
            tray._syntra_msg_owner = "update"
            return True
        except Exception:
            return False

    def _on_tray_message_clicked(self) -> None:
        tray = self._tray()
        if tray is None or getattr(tray, "_syntra_msg_owner", "") != "update":
            return
        tray._syntra_msg_owner = ""
        try:
            if hasattr(self.win, "show_and_activate"):
                self.win.show_and_activate()
            else:
                self.win.showNormal(); self.win.raise_(); self.win.activateWindow()
        except Exception:
            pass
        QTimer.singleShot(200, self.open_dialog)

    def _on_state(self, st: Dict[str, Any]) -> None:
        self.state = st or {}
        self._refresh_button()
        ver = self._version()
        if ver and self.state.get("status") in ("ready", "manual", "available") \
                and ver != up.skipped_version() and ver != self._notified:
            self._notified = ver
            text = {"ready": f"新版本 {ver} 已下載好", "available": f"有新版本 {ver}",
                    "manual": f"有新版本 {ver}"}[self.state["status"]]
            self._toast(text, "查看", self.open_dialog, ms=12000)
            if not self._window_in_front():
                tip = "點這裡查看更新內容" if self.state["status"] != "ready" else "點這裡查看並更新"
                self._notify_tray(f"Syntra {text}", tip)

    def _version(self) -> str:
        return str((self.state.get("info") or {}).get("version") or "")

    def has_update(self) -> bool:
        return (self.state.get("status") in ("ready", "manual", "available")
                and up.is_newer(self._version(), up.current_version()))

    # ───── 圖示列按鈕
    def _make_button(self) -> Optional[QToolButton]:
        rail = getattr(self.win, "icon_rail", None)
        if rail is None:
            return None
        try:
            from ui.shell_v2 import make_icon
            icon = make_icon("download", "#38bdf8")
        except Exception:
            icon = None
        b = QToolButton(rail)
        if icon is not None:
            b.setIcon(icon)
        b.setIconSize(QSize(20, 20))
        b.setFixedSize(40, 40)
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet("QToolButton { background: rgba(56,189,248,0.16); border: none; border-radius: 10px; }"
                        "QToolButton:hover { background: rgba(56,189,248,0.28); }")
        b.clicked.connect(self.open_dialog)
        lay = rail.layout()
        menu = rail.buttons.get("menu")
        idx = lay.indexOf(menu) if menu is not None else lay.count()
        lay.insertWidget(max(0, idx), b, 0, Qt.AlignHCenter)
        b.hide()
        return b

    def _refresh_button(self) -> None:
        if self.button is None:
            return
        show = self.has_update() and self._version() != up.skipped_version()
        self.button.setVisible(show)
        if show:
            tip = f"有新版本 {self._version()}"
            if self.state.get("status") == "ready":
                tip += "（已下載好，點一下更新）"
            self.button.setToolTip(tip)
            self.button.setAccessibleName(tip)

    def _toast(self, text: str, action_text: str = "", action=None, ms: int = 8000) -> None:
        try:
            from ui.shell_v2 import show_toast
            show_toast(self.win.centralWidget() or self.win, text, action_text, action, ms=ms)
        except Exception:
            pass

    # ───── 更新後第一次開啟
    def _show_last_result(self) -> None:
        res = up.pop_result()
        if not res:
            return
        if res.get("ok"):
            self._toast(f"已更新到 {res.get('new_version')}", "看更新內容", self._show_notes, ms=12000)
        else:
            QMessageBox.warning(self.win, "更新沒有完成", str(res.get("message") or "更新沒有完成，已維持原本的版本。"))

    def _show_notes(self) -> None:
        info = self.state.get("info") or {}
        dlg = UpdateDialog(self.win, info, "installed_now", "")
        dlg.exec()

    # ───── 對話框與安裝
    def open_dialog(self) -> None:
        info = self.state.get("info") or {}
        if not info:
            self._toast("目前已經是最新版本")
            return
        dlg = UpdateDialog(self.win, info, self.state.get("status", ""), str(self.state.get("reason") or ""))
        r = dlg.exec()
        choice = dlg.choice
        if choice == "skip":
            up.skip_version(info.get("version", ""))
            self._refresh_button()
        elif choice == "download":
            self.check(force=True, download=True)
            self._toast("開始在背景下載，好了會通知你")
        elif choice == "web":
            QDesktopServices.openUrl(QUrl(info.get("page") or f"https://github.com/{up.repo()}/releases"))
        elif choice == "install":
            self.request_install()
        return r

    def _busy_agents(self) -> int:
        slots = getattr(self.win, "agent_slots", {}) or {}
        return sum(1 for s in slots.values() if str(getattr(s, "status", "")).upper() == "RUNNING")

    def request_install(self) -> None:
        busy = self._busy_agents()
        if busy:
            box = QMessageBox(self.win)
            box.setWindowTitle("AI 還在工作")
            box.setText(f"有 {busy} 個代理還在做事。")
            wait = box.addButton("做完再自動更新", QMessageBox.AcceptRole)
            now = box.addButton("現在就更新（會中斷）", QMessageBox.DestructiveRole)
            box.addButton("取消", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is wait:
                self._wait_then_install()
                return
            if box.clickedButton() is not now:
                return
        self._install_now()

    def _wait_then_install(self) -> None:
        self._toast("AI 做完後會自動更新並重開")
        if self._wait_timer is None:
            self._wait_timer = QTimer(self)
            self._wait_timer.timeout.connect(self._poll_idle)
        self._wait_timer.start(3000)

    def _poll_idle(self) -> None:
        if self._busy_agents() == 0:
            self._wait_timer.stop()
            self._install_now()

    def _install_now(self) -> None:
        plan = up.prepare_apply(self.state)
        if not plan.get("ok"):
            QMessageBox.warning(self.win, "沒辦法更新", plan.get("reason") or "沒辦法更新")
            return
        try:
            proc = up.launch_apply(plan["cmd"])
        except Exception as e:
            QMessageBox.warning(self.win, "沒辦法更新", f"啟動更新程式失敗：{e}")
            return
        quit_fn = getattr(self.win, "_safe_quit", None)
        if callable(quit_fn):
            quit_fn()
        # _safe_quit 可能被使用者取消（例如要輸入驗證碼時按了取消）：還在執行就把更新程式收掉
        QTimer.singleShot(2500, lambda: self._abort_if_still_running(proc))

    @staticmethod
    def _abort_if_still_running(proc) -> None:
        try:
            if proc is not None and proc.poll() is None:
                proc.terminate()
        except Exception:
            pass


class UpdateDialog(QDialog):
    """新版本說明：版本、改了什麼、按鈕依狀態不同。"""

    def __init__(self, parent, info: Dict[str, Any], status: str, reason: str):
        super().__init__(parent)
        self.choice = ""
        ver = info.get("version", "")
        cur = up.current_version()
        self.setWindowTitle("Syntra 更新")
        self.setMinimumSize(520, 420)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        if status == "installed_now":
            head = f"已更新到 {cur}"
        else:
            head = f"有新版本：{cur} → {ver}" + ("（測試版）" if info.get("prerelease") else "")
        t = QLabel(head)
        t.setStyleSheet("font-size: 16px; font-weight: 700;")
        lay.addWidget(t)
        sub = {
            "ready": "已在背景下載好，並確認過官方簽章。按「更新並重開」會先存好你的對話，再安裝並自動重開。"
                     "你的設定與資料都不會動。",
            "available": "你關掉了自動下載。按「下載」會在背景下載，好了再通知你。",
            "manual": reason or "這個版本不能自動安裝。",
        }.get(status, "")
        if sub:
            s = QLabel(sub)
            s.setWordWrap(True)
            s.setStyleSheet("color: #94a3b8;")
            lay.addWidget(s)
        notes = QTextBrowser()
        notes.setOpenExternalLinks(True)
        notes.setMarkdown(info.get("notes") or "（這一版沒有寫更新說明）")
        lay.addWidget(notes, 1)
        row = QHBoxLayout()
        if status not in ("installed_now",):
            skip = QPushButton("略過這個版本")
            skip.clicked.connect(lambda: self._pick("skip"))
            row.addWidget(skip)
        row.addStretch(1)
        later = QPushButton("關閉" if status == "installed_now" else "稍後")
        later.clicked.connect(self.reject)
        row.addWidget(later)
        main = None
        if status == "ready":
            main = QPushButton("更新並重開")
            main.clicked.connect(lambda: self._pick("install"))
        elif status == "available":
            main = QPushButton("下載")
            main.clicked.connect(lambda: self._pick("download"))
        elif status == "manual":
            main = QPushButton("到網站下載")
            main.clicked.connect(lambda: self._pick("web"))
        if main is not None:
            main.setDefault(True)
            main.setStyleSheet("QPushButton { background: #0284c7; color: white; border-radius: 6px; padding: 6px 14px; }")
            row.addWidget(main)
        lay.addLayout(row)

    def _pick(self, what: str) -> None:
        self.choice = what
        self.accept()


def install(win) -> Optional[UpdateController]:
    """桌面版啟動時呼叫一次。"""
    global _controller
    if _controller is None or getattr(_controller, "win", None) is not win:
        if _controller is not None:
            _controller.worker.stop()          # 舊視窗（例如測試開過的）留下的，不再用
        _controller = UpdateController(win)
        win._updater = _controller
    return _controller
