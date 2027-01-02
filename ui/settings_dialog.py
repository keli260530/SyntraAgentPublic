# -*- coding: utf-8 -*-
"""
Syntra 星樞 · 系統設定與偏好中心 (Settings Dialog)
提供繁體中文、簡體中文、英文、日語、韓文之動態切換，
並整合 API 金鑰、Discord 整合、資安 PIN 碼、免打擾及開機自啟動設定。
"""

from pathlib import Path
from typing import Any, Callable, Dict, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (
    QSpinBox, QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget, QFileDialog, QListWidget,
    QListWidgetItem, QTextEdit, QApplication
)

import os
import shutil
import webbrowser
from core.google_workspace_suite import google_suite
from ui.google_signin_button import (CONSOLE_URL, SETUP_GUIDE_HTML, GoogleLoginWorker, GoogleSignInButton,
                                     check_client_secrets, describe_import_error, prompt_cloud_profile_after_login,
                                     revoke_google_access)
from core.permissions import (ALLOW, ASK, DENY, AGENT_PERMISSION_CATEGORIES, FEATURE_TREE, GOOGLE_SCOPE_OPTIONS,
                              KNOWN_APPS, POLICY_LABELS, allowed_apps, default_permissions, enabled_google_scopes,
                              identify_app, sensitive_category)
from core.permissions import denied_apps as perm_denied_apps
from core.habit_sync_engine import habit_sync_engine
from core.user_profile_manager import user_profile_manager
from core.addon_module_manager import addon_module_manager
from core.app_discovery_and_launcher import (
    compute_effective_allowed_apps,
    is_google_application,
    scan_all_local_apps,
)
from core.i18n import SUPPORTED_LANGUAGES, i18n, t
from core.settings_manager import SettingsManager
from scripts.setup_startup_and_shortcut import configure_windows_autostart
from ui.control_arrows import CONTROL_QSS
from ui.font_scaler import (
    BASE_FONT_PT,
     WordFontSizeToolbarWidget,
    WordStatusZoomWidget,
    apply_scale_to_widget_tree,
    current_app_pt,
    current_app_scale,
    next_word_size,
    pt_to_scale,
    scale_css_font_sizes,
)
from core import safe_io


def _user_active(within_s: float = 1.5) -> bool:
    """使用者剛剛有沒有動滑鼠或鍵盤（問不到就當作沒有）。"""
    if QApplication.platformName() != "windows":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class _Info(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
        info = _Info(ctypes.sizeof(_Info), 0)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return False
        return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) < within_s * 1000
    except Exception:
        return False


def _grid_cols(ws, limit: int) -> int:
    from PySide6.QtWidgets import QLabel as _L
    others = [w for w in ws if not isinstance(w, _L)]
    need = lambda w: max(w.minimumSizeHint().width(), w.minimumWidth())  # noqa: E731
    widest = max((need(others[n]) + need(others[n + 1])
                  for n in range(0, len(others) - 1, 2)), default=0)
    return 2 if widest + 8 <= limit else 1


def _reflow_wide_rows(lay, limit: int) -> None:
    """把太寬的橫排改成格子：文字標籤佔一整行，其他元件兩個一排（兩個放不下就一個一排）。
    視窗大小改變後會再算一次：變窄就改成一個一排，變寬再改回兩個一排。"""
    from PySide6.QtWidgets import QBoxLayout, QGridLayout, QHBoxLayout, QLabel as _L
    from ui.layout_tools import empty_row, sub_layouts, widgets_in
    for sub in sub_layouts(lay):
        marked = bool(sub.property("_syntra_reflowed"))
        done = marked and isinstance(sub, QGridLayout)
        if marked and not done:
            continue            # 標了記號的橫排（字級、縮放工具列）本來就排好了，不要拆
        if isinstance(lay, QBoxLayout) and (done or isinstance(sub, QHBoxLayout) and sub.minimumSize().width() > limit):
            ws = widgets_in(sub) if not sub_layouts(sub) else []   # 裡面還有巢狀排版就不動，避免拆壞
            cols = _grid_cols(ws, limit) if ws else 0
            if len(ws) >= 2 and not (done and sub.property("_syntra_cols") == cols):
                empty_row(sub)
                if done:
                    grid = sub               # 已經是格子：同一個格子重排，不另外建
                else:
                    grid = QGridLayout()
                    grid.setProperty("_syntra_reflowed", True)
                    grid.setHorizontalSpacing(8)
                    grid.setVerticalSpacing(6)
                grid.setProperty("_syntra_cols", cols)
                row = col = 0
                for w in ws:
                    if isinstance(w, _L):
                        if col:
                            row, col = row + 1, 0
                        w.setWordWrap(True)
                        grid.addWidget(w, row, 0, 1, cols)
                        row += 1
                        continue
                    grid.addWidget(w, row, col)
                    col += 1
                    if col >= cols:
                        row, col = row + 1, 0
                for c in range(2):
                    grid.setColumnStretch(c, 1 if c < cols else 0)
                if not done:
                    lay.insertLayout(lay.indexOf(sub) + 1, grid)
                continue
        _reflow_wide_rows(sub, limit)


def _split_lines(text: str, width: int) -> str:
    """把一行長文字拆成幾行（每行約 width 個字）；先在「—」「（」「，」這些地方斷。"""
    parts = []
    for seg in text.replace("　—　", "\n").replace(" — ", "\n").split("\n"):
        seg = seg.strip()
        while len(seg) > width:
            cut = max(seg.rfind(ch, 0, width) for ch in "（，、；： ,;(")
            cut = cut if cut >= width // 2 else width
            if seg[cut:cut + 1] in "，、；：":
                cut += 1
            parts.append(seg[:cut].rstrip())
            seg = seg[cut:].lstrip()
        if seg:
            parts.append(seg)
    return "\n".join(parts)


class SettingsDialog(QDialog):
    """
    系統設定選單對話框
    頁籤包含：
    1. 🌐 常規與語言 (General & Language) - 繁體中文、簡體中文、英文、日語、韓文
    2. 🔑 API Key 接入管理 (API Providers)
    3. 📡 遠端連線（Discord、Telegram、Webhook、AI 連線）
    4. 🛡️ 資安與交易 PIN (Security PIN & Transaction Guard)
    5. 🔕 免打擾與自啟動 (DND & Startup)
    """

    sig_settings_saved = Signal(object)  # PySide6 的 Signal(object) 會轉成 QVariantMap（非字串鍵會整包變空）；用 object 原樣傳遞，與 PyQt5 相同
    sig_language_changed = Signal(str)
    sig_dlc_changed = Signal()
    sig_apps_scanned = Signal(object)   # 背景掃描完成（從背景執行緒送回介面執行緒）
    sig_redeem_done = Signal(object)    # 線上兌換碼回應（背景連線完成後送回介面執行緒）
    sig_google_revoked = Signal(object)  # Google 登出（背景通知 Google 撤銷後送回介面執行緒）

    def _quit_after_wipe(self):
        """「刪除我的所有資料」確認後：關掉設定，交給主視窗正常結束；結束後才會刪除。"""
        self.reject()
        main = self.parent()
        if main is not None and hasattr(main, "_safe_quit"):
            QTimer.singleShot(0, main._safe_quit)
        else:
            from PySide6.QtWidgets import QApplication as _QApp
            _QApp.quit()

    def __init__(
        self,
        settings_manager: SettingsManager,
        api_manager: Optional[Any] = None,
        async_worker: Optional[Any] = None,
        parent: Optional[QWidget] = None,
        initial_tab_index=0,
        incremental: bool = False,
    ):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.api_manager = api_manager
        self.async_worker = async_worker

        self.setWindowTitle(t("settings_title"))
        # 可以放大成全螢幕：右上角有「最大化」，雙擊標題列、按 F11 也行
        self.setWindowFlags(self.windowFlags() | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        from PySide6.QtGui import QKeySequence, QShortcut
        self._sc_full = QShortcut(QKeySequence("F11"), self)
        self._sc_full.activated.connect(lambda: self.showNormal() if self.isMaximized() else self.showMaximized())
        self._apply_initial_geometry()
        self.sig_apps_scanned.connect(self._on_apps_scanned)
        self.sig_redeem_done.connect(self._on_redeem_done)
        self._redeem_busy = False
        self.sig_google_revoked.connect(self._on_google_revoked)
        self._revoke_busy = False

        # 保持現代暗色風格（明確指定 QLabel 與 QScrollBar 配色，杜絕 Windows 預設黑字或白色捲軸殘留）
        self.setStyleSheet("""
            QDialog {
                background-color: #12141c;
                color: #f1f5f9;
            }
            QLabel, QRadioButton, QListWidget, QTreeWidget, QTableWidget, QToolButton {
                font-size: 13px;
            }
            QLabel {
                color: #e2e8f0;
                background: transparent;
            }
            QScrollBar:vertical, QScrollBar:horizontal {
                background: #0f1420;
                width: 8px;
                height: 8px;
                margin: 0px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
                background: rgba(148, 163, 184, 0.32);
                border-radius: 4px;
                min-height: 24px;
                min-width: 24px;
            }
            QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {
                background: rgba(96, 165, 250, 0.65);
            }
            QScrollBar::add-line, QScrollBar::sub-line,
            QScrollBar::add-page, QScrollBar::sub-page {
                background: none;
                height: 0px;
                width: 0px;
            }
            QTabWidget::pane {
                border: 1px solid rgba(255, 255, 255, 0.08);
                background-color: #161922;
                border-radius: 8px;
            }
            QTabBar::tab {
                background: #0e1015;
                color: #94a3b8;
                padding: 9px 18px;
                font-weight: 700;
                font-size: 13px;
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
                margin-right: 3px;
            }
            QTabBar::tab:selected {
                background: #161922;
                color: #60a5fa;
                border-bottom: 2px solid #60a5fa;
            }
            QGroupBox {
                font-weight: 700;
                font-size: 13px;
                color: #e2e8f0;
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 8px;
                margin-top: 14px;
                padding-top: 16px;
                padding-left: 10px;
                padding-right: 10px;
                padding-bottom: 10px;
                background: rgba(255, 255, 255, 0.02);
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                padding: 0 8px;
                color: #38bdf8;
            }
            QLineEdit, QComboBox, QSpinBox {
                background-color: #1c202c;
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 6px;
                color: #f1f5f9;
                padding: 7px 12px;
                font-size: 13px;
            }
            QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
                border-color: #60a5fa;
            }
            QSpinBox:disabled { color: #94a3b8; }
            QComboBox QAbstractItemView {
                background-color: #161922;
                color: #f1f5f9;
                selection-background-color: #283044;
                selection-color: #ffffff;
                border: 1px solid rgba(255, 255, 255, 0.12);
            }
            QCheckBox {
                font-size: 13px;
                color: #e2e8f0;
                background: transparent;
                spacing: 8px;
            }
            QCheckBox::indicator {
                width: 17px;
                height: 17px;
                border-radius: 4px;
                border: 1px solid #475569;
                background: #1e293b;
            }
            QCheckBox::indicator:checked {
                background-color: #0284c7;
                border-color: #38bdf8;
            }
            QPushButton#primaryBtn {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2563eb, stop:1 #4f46e5);
                color: #ffffff;
                font-weight: 700;
                font-size: 13px;
                border-radius: 6px;
                padding: 8px 20px;
                border: none;
            }
            QPushButton#primaryBtn:hover {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1d4ed8, stop:1 #4338ca);
            }
            QPushButton#secondaryBtn {
                background: rgba(255, 255, 255, 0.06);
                color: #cbd5e1;
                font-size: 13px;
                border-radius: 6px;
                padding: 8px 16px;
                border: 1px solid rgba(255, 255, 255, 0.12);
            }
            QPushButton#secondaryBtn:hover {
                background: rgba(255, 255, 255, 0.12);
                color: #ffffff;
            }
        """ + CONTROL_QSS)
        # 先把整個視窗的樣式表依字級縮放好再建子元件：若等幾百個元件都建好才替換根樣式表，
        # Qt 會把所有子元件重新套一次樣式，打開設定要多卡好幾百毫秒
        _orig_qss = self.styleSheet()
        _scaled_qss = scale_css_font_sizes(_orig_qss, current_app_scale())
        self.setProperty("_orig_qss", _orig_qss)
        self.setProperty("_last_scaled_qss", _scaled_qss)
        if _scaled_qss != _orig_qss:
            self.setStyleSheet(_scaled_qss)

        self._build_ui()
        self._initial_tab = initial_tab_index
        self._built = False
        self._step_waits = 0
        if incremental:
            self._step_timer = QTimer(self)
            self._step_timer.setSingleShot(True)
            self._step_timer.setInterval(30)
            self._step_timer.timeout.connect(self._run_one_step)
            self._step_timer.start()
        else:
            self.ensure_built()

    def _run_one_step(self) -> None:
        if self._built:
            return
        # 使用者正在點、正在打字就先等：預先建立每一步要零點幾秒，會讓他覺得切換功能卡卡的
        if self._step_waits < 90 and _user_active():
            self._step_waits += 1
            self._step_timer.start(1000)
            return
        self._step_timer.setInterval(30)
        if self._tab_steps:
            n = self.tabs.count()
            self._tab_steps.pop(0)()
            for i in range(n, self.tabs.count()):   # 每建一頁就先縮放好，不要最後一次做幾百個元件
                apply_scale_to_widget_tree(self.tabs.widget(i), current_app_scale())
            self._step_timer.start()
        else:
            self.ensure_built()

    def ensure_built(self) -> None:
        """把還沒建的分頁一次建完，再載入設定（開機預建中途就被打開時也會走這裡）"""
        if self._built:
            return
        t = getattr(self, "_step_timer", None)
        if t is not None:
            t.stop()
        while self._tab_steps:
            self._tab_steps.pop(0)()
        self._built = True
        self._sync_section_combo()
        self._load_settings_to_ui()
        self.select_tab(self._initial_tab)
        apply_scale_to_widget_tree(self, current_app_scale())
        # 記下「已儲存」的值：之後改了沒存，分頁會標 ●、關閉時會提醒
        from ui.settings_dirty import DirtyTracker
        self._dirty = DirtyTracker(self)
        QTimer.singleShot(0, self._dirty.snapshot)
        self._apply_initial_geometry()
        if getattr(self, "embedded_api_panel", None) is not None:
            self.embedded_api_panel.refresh_table_metrics()

    def _apply_initial_geometry(self):
        """依目前螢幕可用範圍計算合適的預設與最小尺寸，避免視窗過大或超出工作列。"""
        target_w, target_h = 1120, 780          # 預設就要看得清楚，不用自己拉大
        min_w, min_h = 720, 520
        try:
            from PySide6.QtWidgets import QApplication
            screen = self.screen() or QApplication.primaryScreen()
            if screen is not None:
                avail = screen.availableGeometry()
                min_w = min(min_w, max(480, int(avail.width() * 0.80)))
                min_h = min(min_h, max(380, int(avail.height() * 0.75)))
                target_w = min(target_w, max(min_w, int(avail.width() * 0.88)))
                target_h = min(target_h, max(min_h, int(avail.height() * 0.88)))
        except Exception:
            pass
        self.setMinimumSize(min_w, min_h)
        self.resize(target_w, target_h)

    @staticmethod
    def _wrap_scroll(widget: QWidget) -> QScrollArea:
        """將分頁包進透明 QScrollArea，避免長表單把整個設定視窗的 minimumSizeHint 撐爆。"""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)   # 平常寬度跟著視窗、文字自動換行；字放很大真的放不下才左右捲
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        scroll.setWidget(widget)
        return scroll

    def _fit_page_width(self, *_):
        """讓每一頁盡量塞進視窗寬度、長文字自動換行；字放到很大、真的放不下時才出現左右捲軸。"""
        from PySide6.QtWidgets import QAbstractScrollArea, QLabel as _QLabel
        for sc in self.findChildren(QScrollArea):
            if sc.widgetResizable() and sc.horizontalScrollBarPolicy() != Qt.ScrollBarAsNeeded:
                sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        for lbl in self.findChildren(_QLabel):
            if lbl.wordWrap() or lbl.pixmap() is not None and not lbl.pixmap().isNull():
                continue
            if lbl.parent() is not None and isinstance(lbl.parent(), QAbstractScrollArea):
                continue
            txt = lbl.text() or ""
            if len(txt) > 28 or "<br" in txt.lower():
                lbl.setWordWrap(True)
        for lbl in self.findChildren(_QLabel):
            # 路徑沒有空白可以斷行：在 \ 後面加「可斷行點」，長路徑才會換行而不是把整頁撐寬
            txt = lbl.text() or ""
            if lbl.wordWrap() and "\\" in txt and "\u200b" not in txt:
                lbl.setText(txt.replace("\\", "\\\u200b"))
        from PySide6.QtWidgets import QCheckBox as _QCB, QComboBox as _QCombo, QRadioButton as _QRB
        for cb in self.findChildren(_QCB) + self.findChildren(_QRB):
            # 勾選框的文字不會自動換行：太長就手動分行（優先在「—」「（」斷開）
            txt = cb.text() or ""
            if txt and txt == cb.property("_syntra_wrapped"):
                txt = cb.property("_syntra_full") or txt     # 上次是我們斷的行：用原文照現在的寬度重算
            try:   # 介面換成別的語言時，依「畫面上的譯文」決定怎麼斷行
                from ui.ui_translate import tr as _tr
                txt = _tr(txt)
            except Exception:
                pass
            if "\n" in txt:
                continue
            # 依「這一格實際放得下幾個字」斷行：有空間就排成一行，不要提早換行
            page = cb.parentWidget()
            while page is not None and not (isinstance(page.parentWidget(), QWidget)
                                            and isinstance(page.parentWidget().parentWidget(), QScrollArea)):
                page = page.parentWidget()
            view = page.parentWidget().width() if page is not None else self.width() - 60
            left = cb.mapTo(page, cb.rect().topLeft()).x() if page is not None and cb.isVisible() else 40
            room = max(240, view - max(0, left) - 70)
            need = cb.fontMetrics().horizontalAdvance(txt)
            width = len(txt) if need <= room else max(10, int(len(txt) * room / need) - 1)
            new = _split_lines(txt, width) if need > room else txt
            if new != txt and not cb.toolTip():
                cb.setToolTip(txt)
            if cb.text() != new:
                cb.setText(new)
            cb.setProperty("_syntra_full", txt)
            cb.setProperty("_syntra_wrapped", cb.text())
        for box in self.findChildren(QGroupBox):
            # 群組標題不會換行，太長會把整頁撐寬、右邊被切掉：放不下就截短，完整標題放提示
            full = box.property("_syntra_full_title")
            if full is None or box.title() != box.property("_syntra_short_title"):
                full = box.title()
                try:
                    from ui.ui_translate import tr as _tr
                    full = _tr(full)
                except Exception:
                    pass
                box.setProperty("_syntra_full_title", full)
            fm = box.fontMetrics()
            short = fm.elidedText(full, Qt.ElideRight, max(200, int((self.width() - 150) * 0.85)))
            box.setProperty("_syntra_short_title", short)
            if box.title() != short:
                box.setTitle(short)
            if short != full and not box.toolTip():
                box.setToolTip(full)
        for combo in self.findChildren(_QCombo):
            # 下拉選單不要因為選項文字很長就把整頁撐寬
            combo.setSizeAdjustPolicy(_QCombo.AdjustToMinimumContentsLengthWithIcon)
            if combo.minimumContentsLength() == 0 or combo.minimumContentsLength() > 22:
                combo.setMinimumContentsLength(14)
            if combo.minimumWidth() == 0 and combo.minimumSizeHint().width() > 360:
                combo.setMinimumWidth(200)
        # 一排並列太多東西（按鈕、說明文字）就改成上下排：說明文字自己一行，按鈕排成兩欄
        # 只有「這個視窗寬度真的放不下」的橫排才拆（以前固定 500，連放得下的按鈕列也被拆成兩排）
        limit = max(480, self.width() - 140)
        for host in self.findChildren(QWidget):
            # 字級工具列、縮放滑桿這種「一個小元件」本身不拆（拆了按鈕會散掉）
            if host.layout() is not None and not host.property("_skip_font_scaler"):
                _reflow_wide_rows(host.layout(), limit)

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        self._fit_page_width()

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        if self.isVisible():        # 拖曳視窗大小時不要每一下都重排，停下來再做一次
            if getattr(self, "_fit_timer", None) is None:
                self._fit_timer = QTimer(self)
                self._fit_timer.setSingleShot(True)
                self._fit_timer.setInterval(120)
                self._fit_timer.timeout.connect(self._fit_page_width)
            self._fit_timer.start()

    def _build_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(18, 16, 18, 16)
        main_layout.setSpacing(14)

        # 頂部標題說明列（避免與語系字串內建的 ⚙️ 重複顯示雙齒輪）
        header_row = QHBoxLayout()
        raw_title = str(t("settings_title") or "")
        if not raw_title.lstrip().startswith("⚙️"):
            header_icon = QLabel("⚙️")
            header_icon.setFont(QFont("Segoe UI Emoji", 18))
            header_row.addWidget(header_icon)

        self.lbl_header_title = QLabel(f"<b>{raw_title}</b>")
        self.lbl_header_title.setFont(QFont("Segoe UI", 14, QFont.Bold))
        header_row.addWidget(self.lbl_header_title)
        header_row.addStretch()
        main_layout.addLayout(header_row)

        # 主分頁結構（長表單分頁統一包 QScrollArea，避免撐爆視窗最小高度）
        self.tabs = QTabWidget()

        def _default_apps():
            try:   # 每種檔案／網址交給誰處理：Windows 預設、指定程式或使用者的技能
                from ui.default_apps_panel import DefaultAppsPanel
                self.tabs.addTab(self._wrap_scroll(DefaultAppsPanel(self, lazy=True)), "🗂 預設程式")
            except Exception as _da_err:
                self.tabs.addTab(QLabel(f"預設程式設定無法載入：{_da_err}"), "🗂 預設程式")

        def _vault():
            try:
                from ui.credential_vault_panel import CredentialVaultPanel
                self.tabs.addTab(self._wrap_scroll(CredentialVaultPanel(self)), "🔐 個人資訊")
            except Exception as _vault_err:  # 個人資訊壞掉不能讓整個設定頁打不開
                self.tabs.addTab(QLabel(f"個人資訊無法載入：{_vault_err}"), "🔐 個人資訊")

        def _about():
            try:
                from ui.about_legal_dialog import AboutLegalDialog
                self.tabs.addTab(self._wrap_scroll(AboutLegalDialog(self, on_wipe_confirmed=self._quit_after_wipe,
                                                                    embedded=True)), "ℹ️ 關於與法律（隱私／條款／刪除資料）")
            except Exception as _about_err:
                self.tabs.addTab(QLabel(f"關於頁面無法載入：{_about_err}"), "ℹ️ 關於與法律（隱私／條款／刪除資料）")

        # 每一步建一個分頁：平常一次做完；開機預先建立時一步一步做（每步之間讓介面喘口氣，不會整個卡住）
        self._tab_steps = [
            lambda: self.tabs.addTab(self._wrap_scroll(self._create_general_tab()), t("settings_tab_general")),
            lambda: self.tabs.addTab(self._create_api_tab(), t("settings_tab_api")),
            lambda: self.tabs.addTab(self._wrap_scroll(self._create_discord_tab()), t("settings_tab_discord")),
            lambda: self.tabs.addTab(self._wrap_scroll(self._create_security_tab()), t("settings_tab_security")),
            lambda: self.tabs.addTab(self._wrap_scroll(self._create_dnd_tab()), t("settings_tab_dnd")),
            lambda: self.tabs.addTab(self._create_google_habit_tab(), "🌐 Google & 習慣同步"),
            lambda: self.tabs.addTab(self._create_apps_tab(), "📱 應用程式"),
            _default_apps,
            _vault,
            lambda: self.tabs.addTab(self._create_permissions_tab(), "🔐 權限與功能"),
            lambda: self.tabs.addTab(self._create_addons_tab(), "🧩 選配模組 (DLC)"),
            _about,
        ]
        # 分頁太多、一排放不下 → 不顯示分頁列，改用標題列右邊的下拉選單切換
        self.tabs.tabBar().hide()
        self.combo_section = QComboBox()
        self.combo_section.setObjectName("settingsSectionCombo")
        self.combo_section.setMinimumWidth(240)
        self.combo_section.setMaxVisibleItems(12)
        self.combo_section.setCursor(Qt.PointingHandCursor)
        self.combo_section.currentIndexChanged.connect(self._on_section_chosen)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        header_row.addWidget(self.combo_section)
        main_layout.addWidget(self.tabs, stretch=1)

        # 底部動作列 (儲存、取消)
        btn_bar = QHBoxLayout()
        btn_bar.setSpacing(10)

        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet("color: #4ade80; font-weight: 700;")
        btn_bar.addWidget(self.lbl_status)
        btn_bar.addStretch()

        self.btn_cancel = QPushButton(t("btn_cancel"))
        self.btn_cancel.setObjectName("secondaryBtn")
        self.btn_cancel.clicked.connect(self.reject)
        btn_bar.addWidget(self.btn_cancel)

        self.btn_save = QPushButton(t("btn_save_settings"))
        self.btn_save.setObjectName("primaryBtn")
        self.btn_save.clicked.connect(self.save_settings)
        btn_bar.addWidget(self.btn_save)

        main_layout.addLayout(btn_bar)

    def _on_theme_selection_changed(self, _idx: int) -> None:
        mode = self.combo_theme.currentData()
        if not mode:
            return
        def work():
            try:
                from ui import theme as _theme
                _theme.manager().set_mode(mode)
            except Exception as e:  # noqa: BLE001
                print(f"[Theme] 切換失敗：{e}")
        from ui import adjusting_pill
        adjusting_pill.run(self, "theme", work)

    def _open_ai_bridge(self) -> None:
        from core import ai_bridge
        if ai_bridge.BRIDGE is None:
            QMessageBox.information(self, "AI 連線", "AI 連線還沒準備好，請重新開啟 Syntra 再試。")
            return
        from ui.ai_bridge_ui import AiBridgeDialog
        AiBridgeDialog(ai_bridge.BRIDGE, self).exec()

    def _open_speech_packs(self) -> None:
        from ui.speech_packs_ui import open_dialog
        open_dialog(self)

    def _build_voice_group(self, layout) -> None:
        from ui.voice_ui import voice_settings
        grp = QGroupBox("🎙 語音對話")
        grp.setObjectName("grpVoice")
        form = QFormLayout(grp)
        cfg = voice_settings(self.parent()) if self.parent() is not None else {}
        if not cfg and self.settings_manager is not None:
            cfg = dict(self.settings_manager.get_raw().get("voice") or {})
        cands = []
        try:
            from core import voice_input
            api = getattr(self.parent(), "api_manager", None)
            cands = voice_input.cloud_candidates(api) if api is not None else []
        except Exception:
            pass
        self.combo_voice_engine = QComboBox()
        self.combo_voice_engine.addItem("自動（建議）", "auto")
        self.combo_voice_engine.addItem("只用這台電腦", "local")
        self.combo_voice_engine.setMinimumContentsLength(10)
        engine = cfg.get("engine") or "auto"
        if engine == "auto" and cfg.get("cloud_consent") is False:
            engine = "local"
        self.combo_voice_engine.setCurrentIndex(max(0, self.combo_voice_engine.findData(engine)))
        self.combo_voice_engine.setProperty("_no_dirty", True)
        form.addRow("辨識方式：", self.combo_voice_engine)
        names = "、".join(dict.fromkeys(c["name"] for c in cands))
        self.lbl_voice_providers = QLabel()
        self.lbl_voice_providers.setWordWrap(True)

        def _voice_desc(*_):
            if self.combo_voice_engine.currentData() == "local":
                txt = "聲音不離開這台電腦，但辨識比較不準。"
            elif names:
                txt = f"用你接的服務商辨識（比較準）：{names}。沒網路時改用這台電腦。"
            else:
                txt = "你接的服務商裡沒有能辨識語音的（Groq、Mistral、OpenAI、Gemini 可以），目前會用這台電腦辨識。"
            self.lbl_voice_providers.setText(txt)
        _voice_desc()
        self.combo_voice_engine.currentIndexChanged.connect(_voice_desc)
        self.lbl_voice_providers.setStyleSheet("color: #94a3b8; font-size: 12px;")
        form.addRow("", self.lbl_voice_providers)
        self.btn_speech_packs = QPushButton("下載辨識語言包（免費）…")
        self.btn_speech_packs.setToolTip("AI 名稱、軟體名稱常被聽錯時，裝你說的那個語言")
        self.btn_speech_packs.clicked.connect(self._open_speech_packs)
        form.addRow("", self.btn_speech_packs)
        self.chk_voice_auto_send = QCheckBox("說完直接送出")
        self.chk_voice_auto_send.setToolTip("取消勾選：辨識好的文字只填進輸入框，你自己按送出")
        self.chk_voice_auto_send.setChecked(bool(cfg.get("auto_send", True)))
        self.chk_voice_auto_send.setProperty("_no_dirty", True)
        form.addRow("", self.chk_voice_auto_send)
        self.chk_voice_speak = QCheckBox("用講的問，就念出回答")
        self.chk_voice_speak.setToolTip("用 Windows 內建的聲音念；念的時候再按一次語音鈕就停")
        self.chk_voice_speak.setChecked(bool(cfg.get("speak_reply", True)))
        self.chk_voice_speak.setProperty("_no_dirty", True)
        form.addRow("", self.chk_voice_speak)
        self.chk_voice_call = QCheckBox("通話模式（一直聽，開口就能打斷）")
        self.chk_voice_call.setToolTip("取消勾選：每按一次只聽一句。通話中可以按「靜音」或「掛斷」，"
                                       "也可以照樣打字；說「掛斷」或很久沒人說話會自動結束。")
        self.chk_voice_call.setChecked(bool(cfg.get("call_mode", True)))
        self.chk_voice_call.setProperty("_no_dirty", True)
        form.addRow("", self.chk_voice_call)
        self.chk_voice_live = QCheckBox("通話用即時語音（自然人聲）")
        self.chk_voice_live.setToolTip("Google、OpenAI、Grok、千問、智譜、階躍、豆包語音的金鑰可以用。通話期間的聲音會即時傳給服務商；取消勾選就改用一般通話。")
        self.chk_voice_live.setChecked(bool(cfg.get("live", True)) and cfg.get("live_consent") is not False)
        self.chk_voice_live.setProperty("_no_dirty", True)
        form.addRow("", self.chk_voice_live)
        from core import live_vendors as _lv
        try:
            _live = {c["vid"]: c["name"] for c in _lv.candidates(getattr(self.parent(), "api_manager", None))}
        except Exception:
            _live = {}
        self.combo_live_vendor = QComboBox()
        self.combo_live_vendor.addItem("自動", "")
        for _vid, _nm in _live.items():
            self.combo_live_vendor.addItem(_nm, _vid)
        self.combo_live_vendor.setCurrentIndex(max(0, self.combo_live_vendor.findData(str(cfg.get("live_vendor") or ""))))
        self.combo_live_vendor.setProperty("_no_dirty", True)
        form.addRow("即時語音的服務商：", self.combo_live_vendor)
        self.combo_live_voice = QComboBox()

        def _fill_voices(*_):
            vid = self.combo_live_vendor.currentData() or next(iter(_live), "google")
            self.combo_live_voice.clear()
            for x in _lv.BY_ID[vid].voices:
                self.combo_live_voice.addItem(x or "自動", x)
        _fill_voices()
        self.combo_live_voice.setCurrentIndex(max(0, self.combo_live_voice.findData(str(cfg.get("live_voice") or ""))))
        self.combo_live_vendor.activated.connect(_fill_voices)
        self.combo_live_voice.setProperty("_no_dirty", True)
        form.addRow("即時語音的聲音：", self.combo_live_voice)
        self.chk_voice_fast = QCheckBox("通話中簡單的話馬上接")
        self.chk_voice_fast.setToolTip("由你接的模型裡反應最快、能力夠的先回答；要動手或查資料的，才交給完整的代理。")
        self.chk_voice_fast.setChecked(bool(cfg.get("fast_talk", True)))
        self.chk_voice_fast.setProperty("_no_dirty", True)
        form.addRow("", self.chk_voice_fast)
        self.combo_voice_mic = QComboBox()
        self.combo_voice_mic.addItem("自動（沒聲音就換一支）", "")
        try:
            from core import voice_input as _vi
            for _i, _n in _vi.list_microphones():
                self.combo_voice_mic.addItem(_n, _n)
        except Exception:
            pass
        _cur_mic = str(cfg.get("mic") or "")
        if _cur_mic and self.combo_voice_mic.findData(_cur_mic) < 0:
            self.combo_voice_mic.addItem(f"{_cur_mic}（目前沒接）", _cur_mic)
        self.combo_voice_mic.setCurrentIndex(max(0, self.combo_voice_mic.findData(_cur_mic)))
        self.combo_voice_mic.setMinimumContentsLength(10)
        self.combo_voice_mic.setProperty("_no_dirty", True)
        form.addRow("輸入來源（麥克風）：", self.combo_voice_mic)
        try:
            from ui.voice_ui import LevelMeter, MicTester
            _row = QWidget()
            _rl = QHBoxLayout(_row)
            _rl.setContentsMargins(0, 0, 0, 0)
            self.btn_voice_test = QPushButton("測試麥克風")
            self.btn_voice_test.setCursor(Qt.PointingHandCursor)
            self.meter_voice_test = LevelMeter(_row)
            _rl.addWidget(self.btn_voice_test)
            _rl.addWidget(self.meter_voice_test, 1)
            form.addRow("", _row)
            self.lbl_voice_test = QLabel("按「測試麥克風」錄 4 秒並說一句話：會顯示音量，並把你說的話辨識出來。")
            self.lbl_voice_test.setWordWrap(True)
            self.lbl_voice_test.setStyleSheet("color: #94a3b8; font-size: 12px;")
            form.addRow("", self.lbl_voice_test)
            self._voice_tester = MicTester(self.btn_voice_test, self.meter_voice_test, self.lbl_voice_test,
                                           get_mic=lambda: self.combo_voice_mic.currentData() or "",
                                           get_engine=lambda: self.combo_voice_engine.currentData() or "auto",
                                           api_manager=getattr(self.parent(), "api_manager", None))
        except Exception as e:  # noqa: BLE001
            print(f"[settings] 麥克風測試無法載入：{e}")
        hk = str(cfg.get("hotkey") or "ctrl+alt+v")
        hint = QLabel(f"快捷鍵：{hk.upper().replace('+', ' + ')}（在任何程式裡都能按）。代理正在做事時，"
                      "說「停」會停下那一輪，說別的會直接插話改方向。錄音辨識完就刪，不會留在電腦。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #94a3b8; font-size: 12px;")
        form.addRow("", hint)

        def _save_voice(*_):
            try:
                raw = dict(self.settings_manager.get_raw().get("voice") or {})
                eng = self.combo_voice_engine.currentData()
                raw["engine"] = eng
                raw["cloud_consent"] = eng == "auto"   # 在這裡選「自動」就是同意送到服務商
                raw["auto_send"] = self.chk_voice_auto_send.isChecked()
                raw["speak_reply"] = self.chk_voice_speak.isChecked()
                raw["call_mode"] = self.chk_voice_call.isChecked()
                raw["fast_talk"] = self.chk_voice_fast.isChecked()
                raw["live"] = self.chk_voice_live.isChecked()
                if raw["live"] and raw.get("live_consent") is False:
                    raw["live_consent"] = None          # 之前按過「用一般通話」：重新打開時再問一次
                raw["live_voice"] = self.combo_live_voice.currentData() or ""
                raw["live_vendor"] = self.combo_live_vendor.currentData() or ""
                raw["mic"] = self.combo_voice_mic.currentData() or ""
                self.settings_manager.update_settings({"voice": raw})
            except Exception as e:  # noqa: BLE001
                print(f"[settings] 儲存語音設定失敗：{e}")
        self.combo_voice_engine.activated.connect(_save_voice)
        self.chk_voice_auto_send.toggled.connect(_save_voice)
        self.chk_voice_speak.toggled.connect(_save_voice)
        self.chk_voice_call.toggled.connect(_save_voice)
        self.chk_voice_fast.toggled.connect(_save_voice)
        self.chk_voice_live.toggled.connect(_save_voice)
        self.combo_live_vendor.activated.connect(_save_voice)
        self.combo_live_voice.activated.connect(_save_voice)
        self.combo_voice_mic.activated.connect(_save_voice)
        layout.addWidget(grp)

    def _create_general_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(14)

        # 1. 軟體顯示語言選擇群組
        self.grp_lang = QGroupBox(t("lang_group_title"))
        lang_layout = QVBoxLayout(self.grp_lang)
        lang_layout.setSpacing(10)

        row_sel = QHBoxLayout()
        self.lbl_lang = QLabel(t("lang_label"))
        self.lbl_lang.setFont(QFont("Segoe UI", 10, QFont.Bold))
        row_sel.addWidget(self.lbl_lang)

        self.combo_lang = QComboBox()
        self.combo_lang.setMinimumWidth(280)
        for code, name in SUPPORTED_LANGUAGES.items():
            self.combo_lang.addItem(name, code)
        self.combo_lang.currentIndexChanged.connect(self._on_language_selection_changed)
        row_sel.addWidget(self.combo_lang)
        row_sel.addStretch()
        lang_layout.addLayout(row_sel)

        self.lbl_lang_desc = QLabel(t("lang_desc"))
        self.lbl_lang_desc.setStyleSheet("color: #94a3b8; font-size: 12px;")
        self.lbl_lang_desc.setWordWrap(True)
        lang_layout.addWidget(self.lbl_lang_desc)
        layout.addWidget(self.grp_lang)

        # 1b. 外觀主題（深色／淺色／跟隨 Windows）：選了立刻套用，不用按儲存
        self.grp_theme = QGroupBox("🎨 外觀主題")
        th_layout = QVBoxLayout(self.grp_theme)
        th_row = QHBoxLayout()
        th_lbl = QLabel("介面顏色：")
        th_lbl.setFont(QFont("Segoe UI", 10, QFont.Bold))
        th_row.addWidget(th_lbl)
        self.combo_theme = QComboBox()
        self.combo_theme.setObjectName("combo_theme")
        self.combo_theme.setMinimumWidth(200)
        try:
            from ui import theme as _theme
            for _m in _theme.MODES:
                self.combo_theme.addItem(_theme.MODE_LABELS[_m], _m)
            _cur = _theme.manager().mode
            self.combo_theme.setCurrentIndex(max(0, self.combo_theme.findData(_cur)))
        except Exception:
            self.combo_theme.addItem("深色", "dark")
        self.combo_theme.currentIndexChanged.connect(self._on_theme_selection_changed)
        th_row.addWidget(self.combo_theme)
        th_row.addStretch()
        th_layout.addLayout(th_row)
        th_desc = QLabel("「跟隨系統」會依 Windows 設定 → 個人化 → 色彩 的深淺色自動切換，Windows 改了這裡也會立刻跟著變。"
                         "也可以直接跟 AI 說「切換成淺色模式」。")
        th_desc.setStyleSheet("color: #94a3b8; font-size: 12px;")
        th_desc.setWordWrap(True)
        th_layout.addWidget(th_desc)
        layout.addWidget(self.grp_theme)

        # 1b-2. 自動監督（即時畫面頁的「啟動自動監督」）：卡關幾次停下來問你、多久檢查一次
        grp_sup = QGroupBox("🤖 自動監督")
        sup_form = QFormLayout(grp_sup)
        _sup = (self.settings_manager.get_raw().get("supervisor") or {}) if self.settings_manager else {}
        self.spin_sup_fail = QSpinBox()
        self.spin_sup_fail.setRange(1, 20)
        self.spin_sup_fail.setSuffix(" 次")
        self.spin_sup_fail.setValue(int(_sup.get("max_failures", 3) or 3))
        self.spin_sup_fail.setToolTip("AI 連續修不好幾次就自動停下來，等你決定要不要繼續")
        sup_form.addRow("連續卡關幾次就停下來問你：", self.spin_sup_fail)
        self.spin_sup_poll = QSpinBox()
        self.spin_sup_poll.setRange(4, 120)
        self.spin_sup_poll.setSuffix(" 秒")
        self.spin_sup_poll.setValue(int(float(_sup.get("poll_interval_seconds", 6) or 6)))
        self.spin_sup_poll.setToolTip("多久看一次畫面有沒有新進度或錯誤；越短越即時，但比較耗電腦資源")
        sup_form.addRow("多久檢查一次畫面：", self.spin_sup_poll)

        def _save_sup(*_):
            try:
                raw = self.settings_manager.get_raw().get("supervisor") or {}
                raw = dict(raw, max_failures=self.spin_sup_fail.value(),
                           poll_interval_seconds=self.spin_sup_poll.value())
                self.settings_manager.update_settings({"supervisor": raw})
                parent = self.parent()
                if parent is not None and hasattr(parent, "_refresh_supervisor_labels"):
                    parent._refresh_supervisor_labels()
            except Exception as e:  # noqa: BLE001
                print(f"[settings] 儲存自動監督設定失敗：{e}")
        self.spin_sup_fail.valueChanged.connect(_save_sup)
        self.spin_sup_poll.valueChanged.connect(_save_sup)
        layout.addWidget(grp_sup)

        # 1b-3. 成果檢查：多代理互相審查、上鎖的驗收測試，沒過就繼續改，最多檢查幾次
        grp_rev = QGroupBox("🔎 成果檢查")
        rev_form = QFormLayout(grp_rev)
        from core import acceptance_lock as _acc
        self.spin_max_checks = QSpinBox()
        self.spin_max_checks.setRange(_acc.MIN_CHECKS, _acc.MAX_CHECKS)
        self.spin_max_checks.setSuffix(" 次")
        self.spin_max_checks.setValue(_acc.max_checks(self))
        self.spin_max_checks.setProperty("_no_dirty", True)      # 改了就馬上存
        self.spin_max_checks.setToolTip("檢查沒過會繼續改；最後一次檢查之前會換個做法重做，還是沒過就停下來告訴你")
        rev_form.addRow("同一份成果最多檢查幾次：", self.spin_max_checks)

        def _save_rev(*_):
            try:
                self.settings_manager.update_settings({"review": {"max_checks": self.spin_max_checks.value()}})
            except Exception as e:  # noqa: BLE001
                print(f"[settings] 儲存成果檢查設定失敗：{e}")
        self.spin_max_checks.valueChanged.connect(_save_rev)
        layout.addWidget(grp_rev)

        # 1c. 軟體更新（從 GitHub Releases；切換馬上生效）
        self.grp_update = QGroupBox("🔄 軟體更新")
        up_layout = QVBoxLayout(self.grp_update)
        try:
            from core import app_updater as _up
            _cur_ver = _up.current_version()
            _kind = _up.install_kind()
        except Exception:
            _up, _cur_ver, _kind = None, "未知", "unknown"
        up_row = QHBoxLayout()
        self.lbl_update_version = QLabel(f"目前版本：{_cur_ver}")
        self.lbl_update_version.setFont(QFont("Segoe UI", 10, QFont.Bold))
        up_row.addWidget(self.lbl_update_version)
        up_row.addStretch()
        self.btn_check_update = QPushButton("立即檢查更新")
        self.btn_check_update.clicked.connect(self._on_check_update_now)
        up_row.addWidget(self.btn_check_update)
        up_layout.addLayout(up_row)
        self.chk_update_auto = QCheckBox("有新版本時自動在背景下載（下載好會問你要不要更新，不會自己安裝）")
        self.chk_update_beta = QCheckBox("也接收測試版")
        if _up is not None:
            self.chk_update_auto.setChecked(_up.auto_download_enabled())
            self.chk_update_beta.setChecked(_up.include_beta())
        self.chk_update_auto.toggled.connect(lambda v: self._save_update_pref("update_auto_download", bool(v)))
        self.chk_update_beta.toggled.connect(lambda v: self._save_update_pref("update_include_beta", bool(v)))
        up_layout.addWidget(self.chk_update_auto)
        up_layout.addWidget(self.chk_update_beta)
        up_desc = QLabel("新版本從 GitHub Releases 下載，安裝前會確認官方簽章；更新前會先備份，失敗會自動還原，"
                         "你的設定與對話都不會動。" + ("" if _kind == "installed" else
                                             "\n（你現在是用原始碼執行，有新版只會提醒，請用 git pull 更新。）"))
        up_desc.setStyleSheet("color: #94a3b8; font-size: 12px;")
        up_desc.setWordWrap(True)
        up_layout.addWidget(up_desc)
        layout.addWidget(self.grp_update)

        # 1d. 語音輸入（用講的下指令；改了馬上生效）
        try:   # 語音功能另外發佈；沒有這個檔案（例如公開版）就不顯示
            from ui.voice_ui import feature_enabled as _voice_on
        except Exception:
            _voice_on = lambda: False  # noqa: E731
        if _voice_on():
            self._build_voice_group(layout)

        # 2. 開機自啟動
        self.grp_autostart = QGroupBox(t("autostart_group_title"))
        as_layout = QVBoxLayout(self.grp_autostart)
        self.chk_autostart = QCheckBox(t("autostart_check"))
        as_layout.addWidget(self.chk_autostart)
        layout.addWidget(self.grp_autostart)

        # 3. Word 風格全介面文字大小調節
        self.grp_font_size = QGroupBox("🔤 全介面文字大小調節 (Word 字級與無段縮放)")
        fs_layout = QVBoxLayout(self.grp_font_size)
        fs_layout.setSpacing(10)

        # 兩行：① 字號＋A▲／A▼＋重設　② 縮放滑桿（不再塞成一長排）
        cur_pt = current_app_pt()
        fs_row = QHBoxLayout()
        fs_row.setProperty("_syntra_reflowed", True)
        fs_row.addWidget(QLabel("字號"))
        self.word_font_toolbar = WordFontSizeToolbarWidget(cur_pt, self)
        self.word_font_toolbar.sig_font_pt_changed.connect(self._on_dialog_font_pt_changed)
        self.word_font_toolbar.sig_step_requested.connect(self._on_dialog_font_step)
        fs_row.addWidget(self.word_font_toolbar)
        btn_reset_fs = QPushButton("重設（13pt）")
        btn_reset_fs.setObjectName("secondaryBtn")
        btn_reset_fs.setCursor(Qt.PointingHandCursor)
        btn_reset_fs.setToolTip("回到預設字級 13pt（100%）")
        btn_reset_fs.clicked.connect(lambda: self._on_dialog_font_pt_changed(BASE_FONT_PT))
        fs_row.addWidget(btn_reset_fs)
        fs_row.addStretch()
        fs_layout.addLayout(fs_row)

        zoom_row = QHBoxLayout()
        zoom_row.setProperty("_syntra_reflowed", True)
        zoom_row.addWidget(QLabel("縮放"))
        self.word_zoom_slider = WordStatusZoomWidget(cur_pt, self)
        self.word_zoom_slider.sig_font_pt_changed.connect(self._on_dialog_font_pt_changed)
        self.word_zoom_slider.sig_step_requested.connect(self._on_dialog_font_step)
        zoom_row.addWidget(self.word_zoom_slider)
        zoom_row.addStretch()
        fs_layout.addLayout(zoom_row)

        lbl_fs_hint = QLabel(
            "可以直接輸入字號（8～72）、按 A▲／A▼ 或 －／＋ 每次加減 1pt、拖動滑桿；"
            "在主視窗按住 <b>Ctrl ＋ 滑鼠滾輪</b>也能調整，<b>Ctrl＋0</b> 回到預設。"
        )
        lbl_fs_hint.setStyleSheet("color: #94a3b8; font-size: 12px;")
        lbl_fs_hint.setWordWrap(True)
        fs_layout.addWidget(lbl_fs_hint)
        layout.addWidget(self.grp_font_size)

        # 4. 智慧路由：所有模型都不能用時的最後手段
        self.grp_short_budget = QGroupBox("🧭 智慧路由：所有模型都不能用時的最後手段")
        sb_layout = QVBoxLayout(self.grp_short_budget)
        sb_layout.setSpacing(8)
        self.chk_short_budget = QCheckBox("所有模型都失敗時，改用「餘額只付得起較短回覆」的模型，縮短回覆上限再試一次")
        sb_layout.addWidget(self.chk_short_budget)
        sb_row = QHBoxLayout()
        sb_row.addWidget(QLabel("最少要付得起的回覆長度（token）："))
        self.spin_short_budget = QSpinBox()
        from core.settings_manager import SHORT_BUDGET_MIN, SHORT_BUDGET_MAX
        self.spin_short_budget.setRange(SHORT_BUDGET_MIN, SHORT_BUDGET_MAX)
        self.spin_short_budget.setSingleStep(512)
        self.spin_short_budget.setMinimumWidth(120)
        sb_row.addWidget(self.spin_short_budget)
        sb_row.addStretch()
        sb_layout.addLayout(sb_row)
        self.chk_short_budget.toggled.connect(self.spin_short_budget.setEnabled)
        lbl_sb_hint = QLabel(
            "💡 平常不會用到：只要還有其他模型能用，路由一定先換模型，回覆長度維持正常。"
            "只有每個可用模型都失敗、也沒有快恢復的，才會用這個。數字越小越容易撐下去，"
            "但長篇回覆或寫檔時越容易被截斷（建議 4096 以上）。"
        )
        lbl_sb_hint.setStyleSheet("color: #94a3b8; font-size: 12px;")
        lbl_sb_hint.setWordWrap(True)
        sb_layout.addWidget(lbl_sb_hint)
        layout.addWidget(self.grp_short_budget)

        # 解除安裝 Syntra：只開啟圖形化解除安裝程式，由它再確認一次並問要不要保留個人資料
        self.grp_uninstall = QGroupBox("🗑️ 解除安裝")
        un_layout = QVBoxLayout(self.grp_uninstall)
        lbl_un = QLabel("從這台電腦移除 Syntra（程式、捷徑、開機自動啟動）。「文件\\Syntra」裡的個人資料預設保留，"
                        "解除安裝程式會問你要不要一起刪。")
        lbl_un.setWordWrap(True)
        lbl_un.setStyleSheet("color: #94a3b8; font-size: 12px;")
        un_layout.addWidget(lbl_un)
        un_row = QHBoxLayout()
        self.btn_uninstall_syntra = QPushButton("🗑️ 解除安裝 Syntra")
        self.btn_uninstall_syntra.setToolTip("開啟 Syntra 的解除安裝程式（會先請你確認）")
        self.btn_uninstall_syntra.setStyleSheet("background-color: #b91c1c; color: white; font-weight: bold; padding: 6px 14px;")
        self.btn_uninstall_syntra.clicked.connect(self._on_uninstall_syntra)
        un_row.addWidget(self.btn_uninstall_syntra)
        un_row.addStretch()
        un_layout.addLayout(un_row)
        layout.addWidget(self.grp_uninstall)

        layout.addStretch()
        return widget

    def _sync_active_defense_row(self):
        row = getattr(self, "_perm_active_defense_row", None)
        if not row:
            return
        try:
            on = bool(addon_module_manager.is_guardian_enabled(self.settings_manager))
        except Exception:
            on = False
        for w in row:
            w.setVisible(on)

    def _on_uninstall_syntra(self):
        from core import uninstall_launcher as ul
        info = ul.find_uninstaller()
        if info["kind"] == "none":
            QMessageBox.warning(self, "解除安裝 Syntra", ul.launch(info)["message"])
            return
        text = ul.confirm_text(info, ul.protection_lock_on(self.settings_manager))
        box = QMessageBox(QMessageBox.Warning, "解除安裝 Syntra", text, QMessageBox.Yes | QMessageBox.Cancel, self)
        box.button(QMessageBox.Yes).setText("開啟解除安裝程式")
        box.button(QMessageBox.Cancel).setText("取消")
        box.setDefaultButton(QMessageBox.Cancel)
        if box.exec() != QMessageBox.Yes:
            return
        res = ul.launch(info)
        if res["ok"]:
            QMessageBox.information(self, "解除安裝 Syntra", res["message"])
        else:
            QMessageBox.warning(self, "解除安裝 Syntra", res["message"])

    def _on_dialog_font_step(self, step: int):
        host = self.parent()                                     # 連點時以「剛按到的大小」繼續加減
        new_pt = next_word_size(getattr(host, "ui_font_pt", None) or current_app_pt(), step)
        self._on_dialog_font_pt_changed(new_pt)

    def _on_dialog_font_pt_changed(self, pt: float):
        self.word_font_toolbar.set_font_pt(pt)
        self.word_zoom_slider.set_font_pt(pt)
        host = self.parent()
        if host is not None and hasattr(host, "request_ui_font_size"):
            host.request_ui_font_size(pt, done=self._after_font_change)   # 分段套用，連點不會卡住
            return
        apply_scale_to_widget_tree(self, pt_to_scale(pt))
        self._after_font_change()

    def _after_font_change(self):
        if getattr(self, "embedded_api_panel", None) is not None:
            self.embedded_api_panel.refresh_table_metrics()
        self._fit_page_width()

    def _create_api_tab(self) -> QWidget:
        """直接內嵌完整 API Key 智慧管理器，移除多餘的二層跳轉中轉頁。"""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        self.embedded_api_panel = None
        if self.api_manager is not None and self.async_worker is not None:
            try:
                from desktop_app import ApiManagerDialog
                self.embedded_api_panel = ApiManagerDialog(
                    self.api_manager,
                    self.async_worker,
                    parent=self,
                    embedded=True,
                )
                # 視窗矮或字放大時上下捲，不要把按鈕壓扁
                layout.addWidget(self._wrap_scroll(self.embedded_api_panel), stretch=1)
                return widget
            except Exception:
                self.embedded_api_panel = None

        self.lbl_api_summary = QLabel("讀取金鑰清單中...")
        self.lbl_api_summary.setStyleSheet("background: #0e1015; border: 1px solid rgba(255,255,255,0.08); border-radius: 6px; padding: 12px; color: #cbd5e1;")
        self.lbl_api_summary.setWordWrap(True)
        layout.addWidget(self.lbl_api_summary, stretch=1)
        return widget

    def _create_discord_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        self.chk_discord_enabled = QCheckBox(t("discord_enabled_check"))
        layout.addWidget(self.chk_discord_enabled)

        form = QFormLayout()
        form.setSpacing(10)

        self.lbl_dc_token = QLabel(t("discord_token_label"))
        self.input_dc_token = QLineEdit()
        self.input_dc_token.setEchoMode(QLineEdit.Password)
        self.input_dc_token.setPlaceholderText("貼上 Discord Bot Token...")
        form.addRow(self.lbl_dc_token, self.input_dc_token)

        self.lbl_dc_channel = QLabel(t("discord_channel_label"))
        self.input_dc_channel = QLineEdit()
        self.input_dc_channel.setPlaceholderText("例如: 123456789012345678（可留空：直接私訊 Bot 對話，通知也改用私訊）")
        form.addRow(self.lbl_dc_channel, self.input_dc_channel)

        self.input_dc_users = QLineEdit()
        self.input_dc_users.setPlaceholderText("你的 Discord 使用者 ID，多個用逗號分隔（空白＝沒有人能下指令；先傳訊息給機器人，它會回你的 ID）")
        form.addRow(QLabel("允許下指令的使用者 ID"), self.input_dc_users)

        self.lbl_dc_webhook = QLabel(t("discord_webhook_label"))
        self.input_dc_webhook = QLineEdit()
        self.input_dc_webhook.setPlaceholderText("https://discord.com/api/webhooks/...")
        form.addRow(self.lbl_dc_webhook, self.input_dc_webhook)

        layout.addLayout(form)

        # Telegram 雙向遠端（下指令、收結果、批准卡）
        grp_tg = QGroupBox("✈️ Telegram 雙向遠端")
        tg_form = QFormLayout(grp_tg)
        self.chk_tg_enabled = QCheckBox("啟用 Telegram（在手機下指令給 Syntra、收結果與批准卡）")
        tg_form.addRow(self.chk_tg_enabled)
        self.input_tg_token = QLineEdit()
        self.input_tg_token.setEchoMode(QLineEdit.Password)
        self.input_tg_token.setPlaceholderText("向 @BotFather 建立機器人後拿到的 Token")
        tg_form.addRow(QLabel("Bot Token"), self.input_tg_token)
        self.input_tg_chats = QLineEdit()
        self.input_tg_chats.setPlaceholderText("允許的聊天 ID，多個用逗號分隔（先傳訊息給機器人，它會回你的 ID）")
        tg_form.addRow(QLabel("允許的聊天 ID"), self.input_tg_chats)
        self.chk_tg_security = QCheckBox("高風險操作的批准卡也推到 Telegram")
        tg_form.addRow(self.chk_tg_security)
        layout.addWidget(grp_tg)

        # LINE 雙向遠端（Webhook＋自動 Cloudflare 通道）
        grp_line = QGroupBox("💬 LINE 雙向遠端")
        ln_form = QFormLayout(grp_line)
        ln_guide = QLabel(
            "① 到 <a href='https://developers.line.biz/console/'>LINE Developers</a> 建立 Messaging API 頻道"
            "（會一起建好 LINE 官方帳號）。<br>"
            "② 複製 Basic settings 的 <b>Channel secret</b>，和 Messaging API 分頁最下面發行的 "
            "<b>Channel access token</b>，貼到下面。<br>"
            "③ 在 Messaging API 分頁打開 <b>Use webhook</b>；到 LINE Official Account Manager 把「自動回應訊息」關掉。<br>"
            "④ LINE 需要公開網址才連得到這台電腦：裝好免費的 Cloudflare Tunnel，Syntra 會自動開通道、自動設好網址"
            "（在 PowerShell 執行 <code>winget install --id Cloudflare.cloudflared</code>）。<br>"
            "⑤ 用手機加官方帳號好友、傳一句話，它會回你的使用者 ID，貼到「允許的使用者 ID」再儲存。<br>"
            "說明：回覆你的訊息免費；主動推播（提醒、做太久才回的結果）會用到每月免費則數。LINE 不能傳一般檔案。")
        ln_guide.setWordWrap(True)
        ln_guide.setOpenExternalLinks(True)
        ln_form.addRow(ln_guide)
        self.chk_line_enabled = QCheckBox("啟用 LINE（私訊官方帳號跟 Syntra 對話、交代任務、收提醒與批准卡）")
        ln_form.addRow(self.chk_line_enabled)
        self.input_line_secret = QLineEdit()
        self.input_line_secret.setEchoMode(QLineEdit.Password)
        self.input_line_secret.setPlaceholderText("Basic settings → Channel secret")
        ln_form.addRow(QLabel("Channel secret"), self.input_line_secret)
        self.input_line_token = QLineEdit()
        self.input_line_token.setEchoMode(QLineEdit.Password)
        self.input_line_token.setPlaceholderText("Messaging API → Channel access token（長期）")
        ln_form.addRow(QLabel("Channel access token"), self.input_line_token)
        self.input_line_users = QLineEdit()
        self.input_line_users.setPlaceholderText("你的 LINE 使用者 ID（U 開頭），多個用逗號分隔（空白＝沒有人能下指令）")
        ln_form.addRow(QLabel("允許的使用者 ID"), self.input_line_users)
        self.chk_line_tunnel = QCheckBox("自動開 Cloudflare 臨時通道並設定 Webhook 網址（建議）")
        ln_form.addRow(self.chk_line_tunnel)
        self.input_line_url = QLineEdit()
        self.input_line_url.setPlaceholderText("選填：自己的固定公開網址，例如 https://syntra.example.com（填了就不開臨時通道）")
        ln_form.addRow(QLabel("自訂公開網址"), self.input_line_url)
        self.spin_line_port = QSpinBox()
        self.spin_line_port.setRange(1024, 65535)
        self.spin_line_port.setValue(8766)
        ln_form.addRow(QLabel("本機連接埠"), self.spin_line_port)
        self.chk_line_security = QCheckBox("高風險操作的批准卡也推到 LINE")
        ln_form.addRow(self.chk_line_security)
        self.lbl_line_status = QLabel("")
        self.lbl_line_status.setWordWrap(True)
        ln_form.addRow(QLabel("狀態"), self.lbl_line_status)
        layout.addWidget(grp_line)

        # AI 連線（Grok Bot、Muse）
        grp_ai = QGroupBox("🤝 AI 連線（Grok Bot、Muse）")
        ai_lay = QVBoxLayout(grp_ai)
        ai_tip = QLabel("在手機的 Grok Bot 或 Muse 交代工作，由這台電腦的 Syntra 完成；Syntra 也能把工作交給它們。"
                        "要先看過說明並同意，才會啟動。")
        ai_tip.setWordWrap(True)
        ai_lay.addWidget(ai_tip)
        self.btn_ai_bridge = QPushButton("設定 AI 連線…")
        self.btn_ai_bridge.clicked.connect(self._open_ai_bridge)
        ai_lay.addWidget(self.btn_ai_bridge)
        layout.addWidget(grp_ai)

        # 通用 Webhook（HMAC 簽章）
        grp_wh = QGroupBox("🔗 通用 Webhook（讓其他系統觸發任務）")
        wh_form = QFormLayout(grp_wh)
        self.chk_wh_enabled = QCheckBox("啟用 Webhook（每個請求都要 HMAC-SHA256 簽章）")
        wh_form.addRow(self.chk_wh_enabled)
        self.input_wh_host = QLineEdit()
        self.input_wh_host.setPlaceholderText("127.0.0.1（只有這台電腦能呼叫；改 0.0.0.0 才開放區網）")
        wh_form.addRow(QLabel("監聽位址"), self.input_wh_host)
        self.spin_wh_port = QSpinBox()
        self.spin_wh_port.setRange(1024, 65535)
        self.spin_wh_port.setValue(8765)
        wh_form.addRow(QLabel("連接埠"), self.spin_wh_port)
        self.input_wh_instructions = QLineEdit()
        self.input_wh_instructions.setPlaceholderText("收到事件時要 AI 做什麼，例如：整理 GitHub 新 issue 的重點傳到 Telegram")
        wh_form.addRow(QLabel("收到事件時"), self.input_wh_instructions)
        self.chk_wh_task_field = QCheckBox("允許請求內文的 task 欄位直接當任務（只限 Syntra 簽章格式）")
        wh_form.addRow(self.chk_wh_task_field)
        wh_btns = QHBoxLayout()
        btn_copy_secret = QPushButton("複製密鑰")
        btn_regen_secret = QPushButton("重新產生密鑰")
        wh_btns.addWidget(btn_copy_secret)
        wh_btns.addWidget(btn_regen_secret)
        wh_form.addRow(wh_btns)

        def _copy_secret():
            sec = ((self.settings_manager.get_raw() or {}).get("webhook") or {}).get("secret") or ""
            if not sec:
                QMessageBox.information(self, "Webhook", "先勾選啟用並儲存設定，就會產生密鑰。")
                return
            from PySide6.QtWidgets import QApplication as _QApp
            _QApp.clipboard().setText(sec)
            QMessageBox.information(self, "Webhook", "密鑰已複製。請只貼到要呼叫 Syntra 的服務裡，不要公開。")

        def _regen_secret():
            if QMessageBox.question(self, "重新產生密鑰", "舊密鑰會立刻失效，用舊密鑰的服務都要更新。確定嗎？")                     != QMessageBox.Yes:
                return
            self.settings_manager.update_settings({"webhook": {"regenerate_secret": True}})
            _copy_secret()
        btn_copy_secret.clicked.connect(_copy_secret)
        btn_regen_secret.clicked.connect(_regen_secret)
        layout.addWidget(grp_wh)
        layout.addStretch()
        return widget

    def _create_security_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        self.grp_pin = QGroupBox(t("security_pin_group"))
        pin_layout = QVBoxLayout(self.grp_pin)
        pin_layout.setSpacing(10)

        lbl_desc = QLabel(t("security_pin_desc"))
        lbl_desc.setStyleSheet("color: #94a3b8; font-size: 12px;")
        lbl_desc.setWordWrap(True)
        pin_layout.addWidget(lbl_desc)

        form = QFormLayout()
        self.lbl_new_pin = QLabel(t("new_pin_label"))
        self.input_new_pin = QLineEdit()
        self.input_new_pin.setEchoMode(QLineEdit.Password)
        self.input_new_pin.setPlaceholderText("輸入新的 4~8 位數字 PIN 碼")
        form.addRow(self.lbl_new_pin, self.input_new_pin)
        pin_layout.addLayout(form)

        self.chk_redact_windows = QCheckBox(t("redact_windows_check"))
        pin_layout.addWidget(self.chk_redact_windows)

        self.chk_strict_transactions = QCheckBox(t("strict_transaction_check"))
        pin_layout.addWidget(self.chk_strict_transactions)

        self.chk_live_vision = QCheckBox("代理每做一個畫面動作，就把最新畫面附給模型（更快、更準）")
        self.chk_live_vision.setToolTip("點擊、打字、捲動之後，等畫面穩定就截一張圖給正在做事的模型看，"
                                        "不用另外叫截圖工具。截圖會照上面的設定遮住敏感視窗；"
                                        "前景是敏感視窗時整張不送。關掉就改成模型需要時才截圖。")
        pin_layout.addWidget(self.chk_live_vision)

        layout.addWidget(self.grp_pin)
        layout.addStretch()
        return widget

    def _create_dnd_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        self.grp_dnd = QGroupBox(t("dnd_group_title"))
        dnd_layout = QVBoxLayout(self.grp_dnd)
        dnd_layout.setSpacing(10)

        self.chk_dnd_game = QCheckBox(t("dnd_game_check"))
        dnd_layout.addWidget(self.chk_dnd_game)

        self.chk_dnd_video = QCheckBox(t("dnd_video_check"))
        dnd_layout.addWidget(self.chk_dnd_video)

        self.chk_dnd_homework = QCheckBox(t("dnd_protect_focus"))
        dnd_layout.addWidget(self.chk_dnd_homework)

        # 使用者正在用電腦、AI 又需要用到畫面時怎麼做（core/screen_yield）
        from core.screen_yield import LABELS as _SY_LABELS, MODES as _SY_MODES
        sy_row = QHBoxLayout()
        sy_row.addWidget(QLabel("我在用電腦時，AI 需要用到畫面："))
        self.combo_screen_yield = QComboBox()
        for _m in _SY_MODES:
            self.combo_screen_yield.addItem(_SY_LABELS[_m], _m)
        self.combo_screen_yield.setToolTip(
            "改在背景桌面做：在看不見的桌面操作，不動您的滑鼠和畫面（市集版程式、瀏覽器、您已開著的程式除外）。\n"
            "等我離開：等您一段時間沒碰鍵盤滑鼠再做。\n"
            "現在直接做：您暫時讓出電腦；途中您一碰鍵盤滑鼠，AI 仍會立刻停下。")
        sy_row.addWidget(self.combo_screen_yield, 1)
        dnd_layout.addLayout(sy_row)
        self.chk_takeover_glow = QCheckBox("AI 使用畫面時，螢幕四邊亮起彩虹邊框提示（您一碰滑鼠鍵盤就熄滅）")
        dnd_layout.addWidget(self.chk_takeover_glow)

        layout.addWidget(self.grp_dnd)
        layout.addStretch()
        return widget

    def _create_google_habit_tab(self) -> QWidget:
        widget = QWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(14)

        # 1. Google 帳戶與 Workspace 登入授權區塊
        grp_google = QGroupBox("🔑 Google 帳戶授權與雲端服務 (Google Workspace)")
        g_layout = QVBoxLayout(grp_google)
        g_layout.setSpacing(10)

        self.lbl_google_auth_status = QLabel("")
        self.lbl_google_auth_status.setStyleSheet("font-size: 13px; font-weight: 700;")
        g_layout.addWidget(self.lbl_google_auth_status)

        btn_row_auth = QHBoxLayout()
        self.btn_google_signin = GoogleSignInButton()
        self.btn_google_signin.clicked.connect(self._on_start_google_login)
        btn_row_auth.addWidget(self.btn_google_signin)
        btn_row_auth.addStretch(1)

        btn_import_creds = QPushButton("📂 匯入 credentials.json")
        btn_import_creds.setObjectName("secondaryBtn")
        btn_import_creds.setToolTip("第一次使用前，需匯入從 Google Cloud Console 下載的 OAuth 用戶端憑證")
        btn_import_creds.clicked.connect(self._on_import_google_credentials)
        btn_row_auth.addWidget(btn_import_creds)
        g_layout.addLayout(btn_row_auth)

        # 常用 Google 服務一鍵開啟
        lbl_quick_open = QLabel("快捷開啟 Google 雲端服務（使用本機登入態）：")
        lbl_quick_open.setStyleSheet("color: #94a3b8; font-size: 12px; margin-top: 6px;")
        g_layout.addWidget(lbl_quick_open)

        btn_row_services = QHBoxLayout()
        from ui import google_icons
        for svc_name, svc_key in [("Gmail", "gmail"), ("Google 雲端硬碟", "drive"), ("Google 日曆", "calendar"), ("Google 文件", "docs"), ("Google 試算表", "sheets")]:
            btn_svc = QPushButton(svc_name)
            google_icons.put(btn_svc, svc_key)
            btn_svc.setObjectName("secondaryBtn")
            btn_svc.clicked.connect(lambda checked, s=svc_key: webbrowser.open(google_suite.get_service_url(s)))
            btn_row_services.addWidget(btn_svc)
        g_layout.addLayout(btn_row_services)
        lbl_legal = QLabel(google_icons.LEGAL)
        lbl_legal.setWordWrap(True)
        lbl_legal.setStyleSheet("color: #94a3b8; font-size: 11px;")
        g_layout.addWidget(lbl_legal)

        layout.addWidget(grp_google)

        # 2. 個人習慣快速同步
        grp_habit = QGroupBox("⚡ 個人習慣與偏好快速同步 (Habits Sync)")
        h_layout = QVBoxLayout(grp_habit)
        h_layout.setSpacing(10)

        lbl_habit_desc = QLabel(
            "透過本機已登入的 Chrome / Edge 歷史快照或 Google 雲端記錄，零密碼提取你的常用工具、工作活躍時段與專案偏好，\n"
            "自動生成認知畫像注入 Agent 大腦，使助手回覆與操作完美貼合個人習慣。"
        )
        lbl_habit_desc.setStyleSheet("color: #cbd5e1; line-height: 1.4;")
        h_layout.addWidget(lbl_habit_desc)

        btn_row_sync = QHBoxLayout()
        btn_sync_local = QPushButton("⚡ 一鍵同步本機習慣 (Chrome / Edge 免密碼快照)")
        btn_sync_local.setStyleSheet("background-color: #059669; color: white; font-weight: 700; padding: 8px 14px;")
        btn_sync_local.clicked.connect(self._on_sync_local_habits)
        btn_row_sync.addWidget(btn_sync_local)

        btn_sync_cloud = QPushButton("☁️ 同步 Google 雲端專案與日曆")
        btn_sync_cloud.setObjectName("secondaryBtn")
        btn_sync_cloud.clicked.connect(self._on_sync_cloud_habits)
        btn_row_sync.addWidget(btn_sync_cloud)
        h_layout.addLayout(btn_row_sync)

        self.txt_habit_summary = QTextEdit()
        self.txt_habit_summary.setReadOnly(True)
        self.txt_habit_summary.setMaximumHeight(140)
        self.txt_habit_summary.setStyleSheet("""
            QTextEdit {
                background-color: #0b0d13;
                color: #38bdf8;
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 6px;
                font-family: Consolas, monospace;
                font-size: 12px;
                padding: 6px;
            }
        """)
        h_layout.addWidget(self.txt_habit_summary)

        layout.addWidget(grp_habit)

        # 3. 個人隱私資料夾與雲端漫遊 (User Profile Vault)
        grp_vault = QGroupBox("🔒 個人隱私資料夾與雲端漫遊 (User Profile Vault)")
        v_layout = QVBoxLayout(grp_vault)
        v_layout.setSpacing(10)

        lbl_vault_desc = QLabel(
            "您的個資、長期記憶、習慣畫像與偏好設定已單獨隔離存放於專屬資料夾（預設 <code>user_profile/</code>），"
            "受 <b>.gitignore</b> 與 <b>Agent 防外傳攔截器</b>雙重保護，絕不隨程式碼或一般指令上傳。<br>"
            "您可以將此資料夾放到個人雲端（或登入 Google 備份），登入時系統會先詢問您再將資料安全連回。"
        )
        lbl_vault_desc.setWordWrap(True)
        lbl_vault_desc.setStyleSheet("color: #cbd5e1; line-height: 1.4;")
        v_layout.addWidget(lbl_vault_desc)

        self.lbl_profile_dir_status = QLabel("")
        self.lbl_profile_dir_status.setWordWrap(True)
        self.lbl_profile_dir_status.setStyleSheet("color: #38bdf8; font-size: 12px; font-weight: 700;")
        v_layout.addWidget(self.lbl_profile_dir_status)

        form_persona = QFormLayout()
        form_persona.setLabelAlignment(Qt.AlignLeft)
        self.input_user_nickname = QLineEdit()
        self.input_user_nickname.setPlaceholderText("例如：Alex / 開發者（存於 user_profile/personal_info.json）")
        form_persona.addRow("您的稱呼：", self.input_user_nickname)

        self.input_user_role = QLineEdit()
        self.input_user_role.setPlaceholderText("例如：全端工程師 / 產品經理 / 創業者")
        form_persona.addRow("角色與專業：", self.input_user_role)

        self.input_user_instructions = QLineEdit()
        self.input_user_instructions.setPlaceholderText("例如：回答保持簡潔、優先給程式碼、使用繁體中文")
        form_persona.addRow("個人化偏好指示：", self.input_user_instructions)
        v_layout.addLayout(form_persona)

        self.chk_cloud_auto_prompt = QCheckBox("登入雲端帳號或掛載雲端資料夾時，自動詢問是否連回個人化資料")
        self.chk_cloud_auto_prompt.setChecked(True)
        v_layout.addWidget(self.chk_cloud_auto_prompt)

        row_vault_btns1 = QHBoxLayout()
        btn_save_persona = QPushButton("💾 儲存個人化資訊")
        btn_save_persona.setObjectName("primaryBtn")
        btn_save_persona.clicked.connect(self._on_save_personal_info)
        row_vault_btns1.addWidget(btn_save_persona)

        btn_open_vault = QPushButton("📂 開啟個資資料夾")
        btn_open_vault.setObjectName("secondaryBtn")
        btn_open_vault.clicked.connect(self._on_open_profile_dir)
        row_vault_btns1.addWidget(btn_open_vault)

        btn_mount_vault = QPushButton("🔗 變更/連結本機雲端資料夾")
        btn_mount_vault.setObjectName("secondaryBtn")
        btn_mount_vault.setToolTip("可選擇 Google Drive / OneDrive / Dropbox 在本機的同步資料夾，直接實現雲端漫遊")
        btn_mount_vault.clicked.connect(self._on_change_profile_dir)
        row_vault_btns1.addWidget(btn_mount_vault)
        v_layout.addLayout(row_vault_btns1)

        row_vault_btns2 = QHBoxLayout()
        btn_cloud_backup = QPushButton("☁️ 備份個人化資料至 Google 雲端")
        btn_cloud_backup.setStyleSheet("background-color: #2563eb; color: white; font-weight: 700; padding: 7px 12px;")
        btn_cloud_backup.clicked.connect(self._on_backup_profile_to_cloud)
        row_vault_btns2.addWidget(btn_cloud_backup)

        btn_cloud_restore = QPushButton("📥 檢查雲端並詢問連回個人資料")
        btn_cloud_restore.setObjectName("secondaryBtn")
        btn_cloud_restore.clicked.connect(self._on_restore_profile_from_cloud)
        row_vault_btns2.addWidget(btn_cloud_restore)
        v_layout.addLayout(row_vault_btns2)

        layout.addWidget(grp_vault)
        layout.addStretch()

        scroll.setWidget(content)
        top_widget = QWidget()
        top_layout = QVBoxLayout(top_widget)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.addWidget(scroll)

        self._refresh_google_and_habits_ui()
        return top_widget

    # ------------------------------------------------------------------
    # 🔐 權限與功能
    # ------------------------------------------------------------------
    def _create_permissions_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(14)
        hint_style = "color: #94a3b8; font-size: 12px; font-weight: 400;"

        # 1. Google 功能權限
        grp_g = QGroupBox("🌐 Google 功能權限")
        g_layout = QVBoxLayout(grp_g)
        g_hint = QLabel("勾選要開放給 Syntra 的 Google 功能。登入時只會向 Google 要求勾選的權限；"
                        "<b>變更後需按「套用並重新登入」才會生效</b>。")
        g_hint.setWordWrap(True)
        g_hint.setStyleSheet(hint_style)
        g_layout.addWidget(g_hint)
        self.perm_google_checks: Dict[str, QCheckBox] = {}
        for key, label, desc, _scope, _tools in GOOGLE_SCOPE_OPTIONS:
            chk = QCheckBox(f"{label}　—　{desc}")
            self.perm_google_checks[key] = chk
            g_layout.addWidget(chk)
        g_btns = QHBoxLayout()
        btn_relogin = QPushButton("套用並重新登入 Google")
        btn_relogin.setObjectName("primaryBtn")
        btn_relogin.clicked.connect(self._on_apply_google_scopes)
        btn_revoke = QPushButton("登出並撤銷 Google 授權")
        btn_revoke.setObjectName("secondaryBtn")
        btn_revoke.clicked.connect(self._on_revoke_google)
        g_btns.addWidget(btn_relogin)
        g_btns.addWidget(btn_revoke)
        g_btns.addStretch()
        g_layout.addLayout(g_btns)
        layout.addWidget(grp_g)

        # 3. AI 代理操作權限
        grp_a = QGroupBox("🤖 AI 代理操作權限")
        a_layout = QVBoxLayout(grp_a)
        a_hint = QLabel("決定 AI 每一類操作可以「允許」直接執行、「每次詢問」先跳出批准視窗，或「禁止」。")
        a_hint.setWordWrap(True)
        a_hint.setStyleSheet(hint_style)
        a_layout.addWidget(a_hint)
        a_form = QFormLayout()
        a_form.setLabelAlignment(Qt.AlignLeft)
        self.perm_agent_combos: Dict[str, QComboBox] = {}
        for key, label, desc, _default, _tools in AGENT_PERMISSION_CATEGORIES:
            lbl = QLabel(f"<b>{label}</b><br><span style='color:#94a3b8;'>{desc}</span>")
            lbl.setWordWrap(True)
            combo = QComboBox()
            for value in (ALLOW, ASK, DENY):
                combo.addItem(POLICY_LABELS[value], value)
            combo.setMinimumWidth(120)
            self.perm_agent_combos[key] = combo
            a_form.addRow(lbl, combo)
            if key == "active_defense":           # 只有載入資安防護 DLC 後才有這些動作，沒載入就不顯示
                self._perm_active_defense_row = (lbl, combo)
        a_layout.addLayout(a_form)
        self._sync_active_defense_row()
        # 依前例自動核准：同一件事親自批准過 2 次以上就不再問（極高風險、PIN 永遠要問）
        self.chk_precedent_auto = QCheckBox("依前例自動核准　—　同一件事你批准過 2 次以上就不再詢問"
                                            "（刪除、寄信、付款、帳密等極高風險操作仍每次詢問）")
        self.chk_precedent_auto.setToolTip("拒絕一次，同一件事就要重新累積；30 天沒再出現的前例會作廢。")
        a_layout.addWidget(self.chk_precedent_auto)
        btn_forget = QPushButton("清除所有核准前例")
        btn_forget.setToolTip("之後每件事都重新詢問你")

        def _forget_precedents():
            try:
                from core import approval_policy as _ap
                n = _ap.forget_all()
                QMessageBox.information(self, "已清除", f"已清除 {n} 筆核准前例，之後每件事都會重新詢問你。")
            except Exception as e:
                QMessageBox.warning(self, "清除失敗", str(e))
        btn_forget.clicked.connect(_forget_precedents)
        a_layout.addWidget(btn_forget)
        layout.addWidget(grp_a)

        # 治理模式總開關＋回答查證＋高難任務投票
        from core import governance as _gov
        grp_g = QGroupBox("⚖️ 治理模式（AI 的安全與謹慎程度）")
        g_form = QFormLayout(grp_g)
        self.combo_governance = QComboBox()
        for lv in _gov.LEVELS:
            self.combo_governance.addItem(f"{_gov.LEVEL_LABELS[lv]}　—　{_gov.LEVEL_HINTS[lv]}", lv)
        g_form.addRow(QLabel("<b>治理等級</b>"), self.combo_governance)
        self.combo_answer_verify = QComboBox()
        for val, text in (("", "跟著治理等級"), ("auto", "讀過外部資料才查證"),
                          ("always", "每個回答都查證"), ("off", "不查證")):
            self.combo_answer_verify.addItem(text, val)
        self.combo_answer_verify.setToolTip("回答送出前逐段對照這次讀到的原文：不符就依原文更正、沒來源就標出來。")
        g_form.addRow(QLabel("<b>回答來源查證</b>"), self.combo_answer_verify)
        self.combo_ensemble = QComboBox()
        for val, text in (("", "跟著治理等級"), ("auto", "最難的推理／分析任務自動多路投票"), ("off", "關閉")):
            self.combo_ensemble.addItem(text, val)
        self.combo_ensemble.setToolTip("最難（第 4 級）的推理／分析任務會同時請 3 個模型作答再比對，較準但多花錢。")
        g_form.addRow(QLabel("<b>高難任務投票</b>"), self.combo_ensemble)
        g_hint = QLabel("嚴格等級只會更謹慎：上面的單獨選項想放寬也不會生效。")
        g_hint.setWordWrap(True)
        g_hint.setStyleSheet(hint_style)
        g_form.addRow(g_hint)
        layout.addWidget(grp_g)

        # 4. 防護功能開關（僅在資安 DLC 已解鎖／啟用時顯示，未啟用時隱藏避免誤導）
        grp_f = QGroupBox("🛡️ 防護功能")
        self.grp_security_features = grp_f
        f_layout = QVBoxLayout(grp_f)
        f_hint = QLabel("關閉上層功能時，底下的選項都會一起停用。")
        f_hint.setWordWrap(True)
        f_hint.setStyleSheet(hint_style)
        f_layout.addWidget(f_hint)
        self.perm_feature_checks: Dict[str, QCheckBox] = {}
        for parent, p_label, p_desc, kids in FEATURE_TREE:
            p_chk = QCheckBox(f"{p_label}　—　{p_desc}")
            p_chk.setStyleSheet("font-weight: 700;")
            self.perm_feature_checks[parent] = p_chk
            f_layout.addWidget(p_chk)
            child_box = QWidget()
            c_layout = QVBoxLayout(child_box)
            c_layout.setContentsMargins(28, 0, 0, 6)
            c_layout.setSpacing(4)
            for key, k_label, k_desc, _tools in kids:
                c_chk = QCheckBox(f"{k_label}　—　{k_desc}")
                self.perm_feature_checks[f"{parent}.{key}"] = c_chk
                c_layout.addWidget(c_chk)
            p_chk.toggled.connect(child_box.setEnabled)
            f_layout.addWidget(child_box)
        grp_f.setVisible(bool(addon_module_manager.is_guardian_enabled(self.settings_manager)))
        layout.addWidget(grp_f)

        layout.addStretch()
        scroll.setWidget(content)
        return scroll

    # ------------------------------------------------------------------
    # 🧩 選配模組商店 (Mod / DLC Optional Add-ons)
    # ------------------------------------------------------------------
    def _create_apps_tab(self) -> QWidget:
        """📱 應用程式：讀到的每個程式一個開關。敏感類預設關、一般程式預設開；沒開的程式 AI 用任何方式都不能使用。"""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)
        hint_style = "color: #94a3b8; font-size: 12px; font-weight: 400;"

        apps_hint = QLabel(
            "系統已自動讀取電腦上安裝的應用程式（桌面捷徑、開始選單與系統安裝清單）。<br>"
            "• <b>預設規則：🔒 敏感程式預設關閉</b>（通訊／郵件、金融／付款、密碼／憑證、遠端控制、系統管理），"
            "<b>其他一般程式預設開啟</b>。<br>"
            "• <b>這裡是最高權限</b>：關閉的程式，不論輸入框選的是哪種執行模式（含 Turbo），"
            "AI 都不能用任何方式開啟、讀取或操作它（包括按鍵、點擊、指令列）。輸入框的模式只管「已允許的操作要不要再問」。"
        )
        apps_hint.setWordWrap(True)
        apps_hint.setStyleSheet(hint_style)
        layout.addWidget(apps_hint)

        self.chk_system_tools_auto_learn = QCheckBox("允許主動學習系統程式（驅動控制台、工作排程器、工作管理員等）")
        self.chk_system_tools_auto_learn.setToolTip(
            "預設關閉：會動到系統的程式，Syntra 不會在背景自己打開學習。\n"
            "打開後才會像一般軟體一樣在閒置時學習；安裝／解除安裝／修復／重置類要另外同意。\n"
            "不論這裡開不開，AI 做事時要用到這類程式，都會先請你批准，並只做任務需要的步驟、做完告訴你怎麼做。")
        _apps_raw = ((self.settings_manager.get_raw() or {}).get("permissions") or {}).get("apps") or {}
        self.chk_system_tools_auto_learn.setChecked(bool(_apps_raw.get("system_tools_auto_learn")))
        layout.addWidget(self.chk_system_tools_auto_learn)
        self.chk_games_learn = QCheckBox("允許學習遊戲")
        self.chk_games_learn.setToolTip("預設關閉。打開後，遊戲會像一般軟體一樣在你離開電腦時學習。\n"
                                        "有反作弊的遊戲要另外同意；你正在玩的遊戲不會碰。")
        self.chk_games_learn.setChecked(bool(_apps_raw.get("games_learn")))
        layout.addWidget(self.chk_games_learn)
        self.learn_extra_checks = {}
        for _key, _label, _tip in (
                ("games_anticheat_learn", "也允許學習有反作弊的遊戲",
                 "預設關閉。要同時打開「允許學習遊戲」才有效。\nAI 的操作可能被當成外掛，帳號有被停權的風險。"),
                ("installers_learn", "允許學習安裝、移除、修復類程式",
                 "預設關閉。這類程式打開就可能改動電腦。\n打開後仍會在每一步之前先問你。"),
                ("chat_pay_learn", "允許學習聊天和付款程式",
                 "預設關閉。學習時可能看到私人訊息或付款資料。\n打開後仍會在每一步之前先問你。")):
            _c = QCheckBox(_label)
            _c.setToolTip(_tip)
            _c.setChecked(bool(_apps_raw.get(_key)))
            self.learn_extra_checks[_key] = _c
            layout.addWidget(_c)
        _sys_hint = QLabel("系統程式不論開關，AI 做事要用到時都會先請你批准，只做任務需要的步驟，做完會告訴你怎麼做。")
        _sys_hint.setWordWrap(True)
        _sys_hint.setStyleSheet(hint_style)
        layout.addWidget(_sys_hint)

        filter_row = QHBoxLayout()
        self.input_search_apps = QLineEdit()
        self.input_search_apps.setPlaceholderText("🔍 搜尋應用程式（名稱、發行商、來源或類別）...")
        self.input_search_apps.textChanged.connect(self._on_filter_apps_list)
        filter_row.addWidget(self.input_search_apps, stretch=1)

        btn_rescan_apps = QPushButton("🔄 重新掃描本機程式")
        btn_rescan_apps.setObjectName("secondaryBtn")
        btn_rescan_apps.clicked.connect(lambda: self._rescan_and_populate_apps(force_refresh=True))
        filter_row.addWidget(btn_rescan_apps)

        btn_reset_defaults = QPushButton("↺ 恢復預設（敏感關、一般開）")
        btn_reset_defaults.setObjectName("secondaryBtn")
        btn_reset_defaults.setToolTip("清除手動設定：敏感程式關閉、一般程式開啟")
        btn_reset_defaults.clicked.connect(self._on_reset_apps_defaults)
        filter_row.addWidget(btn_reset_defaults)
        layout.addLayout(filter_row)

        self.lbl_apps_count_summary = QLabel("")
        self.lbl_apps_count_summary.setStyleSheet("color: #38bdf8; font-size: 12px; font-weight: 700;")
        layout.addWidget(self.lbl_apps_count_summary)

        self.list_allowed_apps = QListWidget()
        self.list_allowed_apps.setMinimumHeight(380)
        self.list_allowed_apps.setStyleSheet(
            "QListWidget { background: #1c202c; border: 1px solid rgba(255,255,255,0.12); border-radius: 6px; color: #f1f5f9; padding: 4px; }"
            "QListWidget::item { padding: 5px 6px; border-bottom: 1px solid rgba(255,255,255,0.05); }"
            "QListWidget::item:hover { background: rgba(56, 189, 248, 0.12); }"
        )
        self.list_allowed_apps.itemChanged.connect(self._on_app_switch_toggled)
        layout.addWidget(self.list_allowed_apps, stretch=1)

        apps_row = QHBoxLayout()
        self.combo_add_app = QComboBox()
        self.combo_add_app.setEditable(True)
        for key, (display, _words) in KNOWN_APPS.items():
            self.combo_add_app.addItem(display, key)
        self.combo_add_app.setCurrentIndex(-1)
        self.combo_add_app.lineEdit().setPlaceholderText("清單沒列出的免安裝程式：輸入名稱或 .exe 路徑手動加入並開啟")
        apps_row.addWidget(self.combo_add_app, stretch=1)
        btn_add_app = QPushButton("＋ 手動加入並開啟")
        btn_add_app.setObjectName("secondaryBtn")
        btn_add_app.clicked.connect(self._on_add_allowed_app)
        apps_row.addWidget(btn_add_app)
        layout.addLayout(apps_row)

        scroll.setWidget(content)
        return scroll

    def _create_addons_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        grp_builtin = QGroupBox("⚡ 主 Agent 已內建日常電腦助手功能（無須額外安裝）")
        b_layout = QVBoxLayout(grp_builtin)
        lbl_builtin = QLabel(
            "• <b>智慧桌面与下載區整理</b> (<code>daily_organize_files</code> / <code>daily_undo_organize</code>)：自動分類雜亂檔案並支援一鍵還原。<br>"
            "• <b>日常情境模式切換</b> (<code>daily_switch_scene</code>)：一鍵切換工作、會議簡報、下班追劇娛樂與休息模式。<br>"
            "• <b>數位健康與用機回顧</b> (<code>daily_wellbeing_report</code>)：統計各類應用程式使用時長與護眼建議。"
        )
        lbl_builtin.setWordWrap(True)
        lbl_builtin.setStyleSheet("color: #cbd5e1; line-height: 1.4;")
        b_layout.addWidget(lbl_builtin)
        layout.addWidget(grp_builtin)

        grp_dlc = QGroupBox("🧩 可選配專業模組（Mod / DLC 式：預設不強裝，要用才開）")
        d_layout = QVBoxLayout(grp_dlc)
        lbl_dlc_hint = QLabel(
            "就像防毒模組 (Guardian) 一樣，以下垂直領域模組（如<b>個人財務記帳報稅</b>、<b>學術研究文獻</b>、<b>健康打卡</b>）"
            "採選配設計。啟用前會先顯示 <code>module.json</code> 權限知情同意書，且模組產生的個資一律隔離存放於 <code>user_profile/</code>。"
        )
        lbl_dlc_hint.setWordWrap(True)
        lbl_dlc_hint.setStyleSheet("color: #94a3b8; font-size: 12px;")
        d_layout.addWidget(lbl_dlc_hint)

        self.addons_list_container = QWidget()
        self.addons_list_layout = QVBoxLayout(self.addons_list_container)
        self.addons_list_layout.setContentsMargins(0, 4, 0, 4)
        self.addons_list_layout.setSpacing(8)
        d_layout.addWidget(self.addons_list_container)

        row_dlc_btns = QHBoxLayout()
        btn_web_redeem = QPushButton("🌐 前往官網兌換 / 下載 DLC")
        btn_web_redeem.setObjectName("primaryBtn")
        btn_web_redeem.clicked.connect(self._on_open_dlc_redeem_page)
        row_dlc_btns.addWidget(btn_web_redeem)

        btn_online_redeem = QPushButton("🔑 輸入兌換碼線上解鎖")
        btn_online_redeem.setObjectName("primaryBtn")
        btn_online_redeem.clicked.connect(self._on_online_redeem_dlc)
        row_dlc_btns.addWidget(btn_online_redeem)

        btn_paste_token = QPushButton("📋 貼上授權碼（離線）")
        btn_paste_token.setToolTip("已經拿到官方授權碼（eyJ… 開頭的一長串）時，直接貼上解鎖，不用連網")
        btn_paste_token.clicked.connect(self._on_paste_license_token)
        row_dlc_btns.addWidget(btn_paste_token)

        btn_import_zip = QPushButton("📦 匯入 DLC 包 / 授權檔 (.zip / .json)")
        btn_import_zip.setObjectName("primaryBtn")
        btn_import_zip.clicked.connect(self._on_import_dlc_package_or_license)
        row_dlc_btns.addWidget(btn_import_zip)

        btn_scan_dl = QPushButton("🔍 掃描「下載」資料夾")
        btn_scan_dl.setObjectName("secondaryBtn")
        btn_scan_dl.clicked.connect(self._on_scan_downloads_for_dlc)
        row_dlc_btns.addWidget(btn_scan_dl)

        btn_import_dlc = QPushButton("➕ 從資料夾匯入")
        btn_import_dlc.setObjectName("secondaryBtn")
        btn_import_dlc.clicked.connect(self._on_import_external_addon)
        row_dlc_btns.addWidget(btn_import_dlc)

        btn_refresh_dlc = QPushButton("🔄 重新掃描")
        btn_refresh_dlc.setObjectName("secondaryBtn")
        btn_refresh_dlc.clicked.connect(self._refresh_addons_ui)
        row_dlc_btns.addWidget(btn_refresh_dlc)
        row_dlc_btns.addStretch()
        d_layout.addLayout(row_dlc_btns)
        try:
            from ui.voice_ui import feature_enabled as _voice_on
        except ImportError:                                 # 沒附語音功能的版本
            def _voice_on():
                return False
        if _voice_on():
            row_free = QHBoxLayout()
            btn_packs = QPushButton("下載辨識語言包（免費）…")
            btn_packs.setObjectName("secondaryBtn")
            btn_packs.clicked.connect(self._open_speech_packs)
            row_free.addWidget(btn_packs)
            row_free.addStretch()
            d_layout.addLayout(row_free)

        layout.addWidget(grp_dlc)
        layout.addStretch()
        scroll.setWidget(content)
        self._refresh_addons_ui()
        return scroll

    def _refresh_addons_ui(self):
        if not hasattr(self, "addons_list_layout"):
            return
        while self.addons_list_layout.count():
            item = self.addons_list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # 官方 Security Shield DLC 獨立卡片
        from core.licensing import has_valid_dlc_license
        shield_dir = Path(__file__).resolve().parent.parent / "dlc" / "official_security_shield"
        shield_installed = shield_dir.exists()
        shield_licensed, shield_reason = has_valid_dlc_license(self.settings_manager, "syntra.dlc.security_shield")
        s_card = QFrame()
        s_card.setStyleSheet(
            "QFrame { background: #142220; border: 1px solid rgba(16,185,129,0.35); border-radius: 8px; padding: 8px; }"
        )
        s_lay = QVBoxLayout(s_card)
        s_top = QHBoxLayout()
        shield_entry = addon_module_manager._load_state().get("enabled", {}).get("official_security_shield")
        shield_pref_on = bool(shield_entry.get("enabled", True)) if isinstance(shield_entry, dict) else True
        shield_effective_on = bool(shield_installed and shield_licensed and shield_pref_on)
        if shield_effective_on:
            s_badge = "<span style='color:#10b981;font-weight:700;'>🟢 已安裝並通過 Ed25519 授權</span>"
        elif shield_installed and shield_licensed:
            s_badge = "<span style='color:#94a3b8;font-weight:700;'>⚪ 已授權（目前已停用）</span>"
        elif shield_installed:
            s_badge = f"<span style='color:#f59e0b;font-weight:700;'>🔒 已安裝但未授權（{shield_reason}）</span>"
        else:
            s_badge = "<span style='color:#94a3b8;font-weight:700;'>⚪ 尚未安裝（主程式維持純淨開源）</span>"
        s_lbl = QLabel(
            f"<span style='font-weight:700;color:#f1f5f9'>🛡️ Security Shield DLC（進階防護套件）</span> — {s_badge}"
        )
        s_top.addWidget(s_lbl, stretch=1)
        if shield_installed and shield_licensed:
            btn_toggle_s = QPushButton("⏹️ 停用模組" if shield_effective_on else "🚀 啟用模組")
            btn_toggle_s.setObjectName("secondaryBtn" if shield_effective_on else "primaryBtn")
            btn_toggle_s.clicked.connect(
                lambda _chk=False, en=(not shield_effective_on): (
                    addon_module_manager.set_official_shield_enabled(en, settings_manager=self.settings_manager),
                    self._refresh_addons_ui(),
                    self.sig_dlc_changed.emit(),
                )
            )
            s_top.addWidget(btn_toggle_s)
        elif not shield_licensed:
            btn_go = QPushButton("🌐 前往官網兌換")
            btn_go.setObjectName("primaryBtn")
            btn_go.clicked.connect(self._on_open_dlc_redeem_page)
            s_top.addWidget(btn_go)
        if shield_installed:
            btn_rm_shield = QPushButton("🗑️ 刪除 Security DLC")
            btn_rm_shield.setObjectName("secondaryBtn")
            btn_rm_shield.clicked.connect(self._on_delete_official_security_dlc)
            s_top.addWidget(btn_rm_shield)
        s_lay.addLayout(s_top)
        self._append_addon_subfeatures_panel(
            s_lay,
            "official_security_shield",
            shield_effective_on,
            locked_hint=(
                "🔒 尚未解鎖授權：完成授權驗證並啟用後，才會展開獨立子功能開關。"
                if (shield_installed and not shield_licensed)
                else ("⚪ 尚未安裝套件。" if not shield_installed else "⚪ 模組目前已停用：啟用後即可單獨控制旗下子功能。")
            ),
        )
        self.addons_list_layout.addWidget(s_card)

        modules = addon_module_manager.discover_modules()
        for mod in modules:
            card = QFrame()
            card.setStyleSheet(
                "QFrame { background: #1c202c; border: 1px solid rgba(255,255,255,0.1); border-radius: 8px; padding: 8px; }"
            )
            c_lay = QVBoxLayout(card)
            c_lay.setSpacing(6)

            top_row = QHBoxLayout()
            is_en = bool(mod.get("enabled"))
            badge = "🟢 已啟用" if is_en else "⚪ 選配未啟用"
            badge_color = "#4ade80" if is_en else "#94a3b8"
            lbl_title = QLabel(
                f"<span style='font-weight:700;color:#f1f5f9'>{mod.get('name')}</span> "
                f"<span style='color:#94a3b8'>v{mod.get('version', '1.0.0')} [{mod.get('category', 'addon')}]</span> "
                f"<span style='font-size:12px;font-weight:700;color:{badge_color}'>— {badge}</span>"
            )
            top_row.addWidget(lbl_title, stretch=1)

            btn_info = QPushButton("📜 權限與範疇說明")
            btn_info.setObjectName("secondaryBtn")
            btn_info.clicked.connect(lambda _chk=False, m=mod: self._show_addon_consent_dialog(m, view_only=True))
            top_row.addWidget(btn_info)

            btn_toggle = QPushButton("⏹️ 停用模組" if is_en else "🚀 啟用模組")
            btn_toggle.setObjectName("secondaryBtn" if is_en else "primaryBtn")
            btn_toggle.clicked.connect(lambda _chk=False, m=mod: self._on_toggle_addon_module(m))
            top_row.addWidget(btn_toggle)

            btn_delete = QPushButton("🗑️ 刪除")
            btn_delete.setObjectName("secondaryBtn")
            btn_delete.clicked.connect(lambda _chk=False, m=mod: self._on_delete_addon_module(m))
            top_row.addWidget(btn_delete)
            c_lay.addLayout(top_row)

            lbl_sum = QLabel(str(mod.get("summary", "")))
            lbl_sum.setWordWrap(True)
            lbl_sum.setStyleSheet("color: #cbd5e1; font-size: 12px;")
            c_lay.addWidget(lbl_sum)

            self._append_addon_subfeatures_panel(c_lay, str(mod.get("id") or ""), is_en)

            self.addons_list_layout.addWidget(card)

        if hasattr(self, "grp_security_features"):
            self.grp_security_features.setVisible(bool(addon_module_manager.is_guardian_enabled(self.settings_manager)))
            self._sync_active_defense_row()
        QTimer.singleShot(0, self._fit_page_width)      # 重建出來的 DLC 卡片也要排得進視窗寬度

    def _append_addon_subfeatures_panel(
        self,
        parent_layout: QVBoxLayout,
        mod_id: str,
        is_enabled: bool,
        locked_hint: str = "",
    ):
        """僅在模組已解鎖且啟用時展開獨立子功能開關；未啟用／未授權時僅顯示簡短狀態提示，不展開勾選清單。"""
        if not mod_id:
            return
        raw_cfg = self.settings_manager.get_raw() if self.settings_manager else {}
        subfeatures = addon_module_manager.get_module_subfeatures(mod_id, settings_raw=raw_cfg)
        if not subfeatures:
            return

        if not is_enabled:
            msg = locked_hint or f"⚪ 模組目前未啟用（啟用後即可展開並獨立控制旗下 {len(subfeatures)} 項子功能）"
            lbl_locked = QLabel(f"<span style='color:#94a3b8;'>{msg}</span>")
            lbl_locked.setTextFormat(Qt.RichText)
            lbl_locked.setWordWrap(True)
            parent_layout.addWidget(lbl_locked)
            return

        sub_box = QFrame()
        sub_box.setStyleSheet(
            "QFrame { background: #101522; border: 1px solid rgba(148,163,184,0.2); border-radius: 6px; padding: 6px; }"
        )
        sub_lay = QVBoxLayout(sub_box)
        sub_lay.setContentsMargins(6, 4, 6, 4)
        sub_lay.setSpacing(4)

        hdr_row = QHBoxLayout()
        hdr = QLabel("<span style='color:#93c5fd; font-weight:700;'>⚙️ 獨立子功能開關</span>")
        hdr.setTextFormat(Qt.RichText)
        hdr_row.addWidget(hdr)
        hdr_row.addStretch()

        checkboxes = []
        btn_all_on = QPushButton("全開")
        btn_all_on.setObjectName("secondaryBtn")
        btn_all_on.setFixedHeight(22)
        btn_all_on.setToolTip("一次開啟此模組所有子功能")
        btn_all_off = QPushButton("全關")
        btn_all_off.setObjectName("secondaryBtn")
        btn_all_off.setFixedHeight(22)
        btn_all_off.setToolTip("一次關閉此模組所有子功能")
        btn_all_on.clicked.connect(lambda: [cb.setChecked(True) for cb in checkboxes])
        btn_all_off.clicked.connect(lambda: [cb.setChecked(False) for cb in checkboxes])
        hdr_row.addWidget(btn_all_on)
        hdr_row.addWidget(btn_all_off)
        sub_lay.addLayout(hdr_row)

        for sf in subfeatures:
            cb = QCheckBox(sf.get("label") or sf["key"])
            cb.setChecked(bool(sf.get("enabled", True)))
            if sf.get("description"):
                cb.setToolTip(str(sf["description"]))
            cb.setStyleSheet("QCheckBox { color: #e2e8f0; font-size: 12px; }")

            def _on_sub_toggled(checked, m=mod_id, item=sf):
                addon_module_manager.set_subfeature_enabled(m, item["key"], bool(checked))
                if m in ("guardian", "guardian-antimalware", "official_security_shield"):
                    for other in ("guardian", "guardian-antimalware", "official_security_shield"):
                        if other != m:
                            addon_module_manager.set_subfeature_enabled(other, item["key"], bool(checked))
                    if self.settings_manager and item.get("parent") and item.get("child"):
                        try:
                            cur = self.settings_manager.get_raw()
                            sm_cfg = cur.setdefault("security_modules", {})
                            sm_cfg.setdefault(item["parent"], {})[item["child"]] = bool(checked)
                            perms = cur.setdefault("permissions", {})
                            feats = perms.setdefault("features", {})
                            feats[f"{item['parent']}.{item['child']}"] = bool(checked)
                            self.settings_manager.save()
                        except Exception:
                            pass
                self.sig_dlc_changed.emit()

            cb.toggled.connect(_on_sub_toggled)
            checkboxes.append(cb)
            sub_lay.addWidget(cb)

        parent_layout.addWidget(sub_box)

    def _show_addon_consent_dialog(self, mod: Dict[str, Any], view_only: bool = False) -> bool:
        perms = mod.get("permissions") or []
        not_doing = mod.get("not_doing") or []
        perm_lines = []
        for p in perms:
            perm_lines.append(
                f"<li><b>{p.get('title', p.get('key'))}</b><br>"
                f"• 為什麼需要：{p.get('why', '')}<br>"
                f"• 作用位置：{p.get('where', '')}<br>"
                f"• 執行內容：{p.get('what', '')}</li>"
            )
        not_lines = [f"<li>❌ {n}</li>" for n in not_doing]

        html = (
            f"<h3>{mod.get('name')} (v{mod.get('version', '1.0.0')})</h3>"
            f"<p>{mod.get('summary', '')}</p>"
            f"<p><b>範疇聲明：</b>{mod.get('scope_statement', '')}</p>"
            f"<b>本模組請求的權限：</b><ul>{''.join(perm_lines) or '<li>無特殊系統權限</li>'}</ul>"
            f"<b>本模組保證不做：</b><ul>{''.join(not_lines)}</ul>"
        )
        box = QMessageBox(self)
        box.setWindowTitle("選配模組 — 權限與範疇知情同意")
        box.setTextFormat(Qt.RichText)
        box.setText(html)
        if view_only:
            box.addButton("關閉", QMessageBox.AcceptRole)
            box.exec()
            return False
        btn_agree = box.addButton("✅ 我已了解並同意啟用", QMessageBox.AcceptRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec()
        return box.clickedButton() is btn_agree

    def _save_update_pref(self, key: str, value) -> None:
        sm = getattr(self, "settings_manager", None)
        try:
            if sm is not None and hasattr(sm, "set"):
                sm.set(key, value)          # 用同一個設定物件寫，之後按「儲存」才不會蓋掉
            else:
                from core import app_updater as _up
                _up.set_pref(key, value)
        except Exception:
            pass

    def _on_check_update_now(self) -> None:
        try:
            from ui import update_ui
            c = update_ui.controller()
        except Exception:
            c = None
        if c is None:
            QMessageBox.information(self, "檢查更新", "更新功能還沒準備好，請稍後再試。")
            return
        if c.has_update():
            c.open_dialog()
            return
        c.check(force=True)
        from ui import busy
        busy.start(self.btn_check_update, "檢查中…")

        def done(st):
            try:
                from ui import busy
                busy.stop(self.btn_check_update, "立即檢查更新")
                status = (st or {}).get("status")
                if status == "latest":
                    self.lbl_update_version.setText(f"目前版本：{c.state.get('current') or ''}（已是最新）")
                elif status == "error":
                    QMessageBox.warning(self, "檢查更新", str(st.get("error") or "檢查失敗"))
                c.changed.disconnect(done)
            except Exception:
                pass
        c.changed.connect(done)

    def _on_toggle_addon_module(self, mod: Dict[str, Any]):
        mod_id = str(mod.get("id"))
        currently_enabled = bool(mod.get("enabled"))
        if not currently_enabled:
            if not self._show_addon_consent_dialog(mod, view_only=False):
                return
            res = addon_module_manager.set_module_enabled(mod_id, True)
            if not res.get("ok"):
                QMessageBox.warning(self, "無法啟用", f"🔒 {res.get('error', '請先解鎖授權')}")
                return
            self._refresh_addons_ui()
            self.sig_dlc_changed.emit()
            QMessageBox.information(
                self,
                "選配模組已啟用",
                f"🎉 已啟用「{mod.get('name')}」！\n專屬工具已動態掛載進主 Agent，相關個人資料將安全隔離於 user_profile/。",
            )
            rec_mcps = res.get("recommended_mcps") or []
            if rec_mcps:
                ans = QMessageBox.question(
                    self,
                    "推薦配套工具 (一鍵掛載)",
                    f"此模組推薦搭配：{', '.join(rec_mcps)}（含 Chrome DevTools MCP 進行網頁除錯與效能測試，Apache-2.0 授權）。\n是否立即為您一鍵自動啟用？",
                    QMessageBox.Yes | QMessageBox.No,
                )
                if ans == QMessageBox.Yes:
                    try:
                        from core.mcp_skill_manager import McpSkillManager
                        mcp_mgr = McpSkillManager()
                        for mid in rec_mcps:
                            mcp_mgr.ensure_recommended_mcp(mid, enable=True)
                        QMessageBox.information(self, "已自動啟用", f"✅ 已為您掛載並啟用推薦 MCP：{', '.join(rec_mcps)}")
                    except Exception as e:
                        QMessageBox.warning(self, "啟用失敗", f"無法自動啟用推薦 MCP：{e}")
        else:
            addon_module_manager.set_module_enabled(mod_id, False)
            self._refresh_addons_ui()
            self.sig_dlc_changed.emit()
            QMessageBox.information(self, "選配模組已停用", f"已停用「{mod.get('name')}」（您的歷史資料仍安全保留於 user_profile/）。")

    def _on_import_external_addon(self):
        chosen = QFileDialog.getExistingDirectory(self, "選擇含有 module.json 的外部選配模組資料夾", "")
        if not chosen:
            return
        res = addon_module_manager.install_external_module_folder(chosen)
        if res.get("ok"):
            self._refresh_addons_ui()
            QMessageBox.information(
                self,
                "模組包加裝成功",
                f"✅ 已成功匯入選配模組：{res.get('name')} ({res.get('id')})\n可於清單中檢視權限並勾選啟用！",
            )
        else:
            QMessageBox.warning(self, "模組匯入失敗", str(res.get("error", "未知錯誤")))

    def _on_open_dlc_redeem_page(self):
        import webbrowser
        webbrowser.open("https://syntraagent.keli260530.workers.dev/redeem")

    def _install_dlc_from_path(self, file_path: Path) -> tuple[bool, str]:
        import json
        import shutil
        import zipfile
        from core.licensing import save_dlc_license_token

        base_dir = Path(__file__).resolve().parent.parent
        suffix = file_path.suffix.lower()

        if suffix in (".json", ".lic", ".txt"):
            raw = file_path.read_text(encoding="utf-8").strip()
            token = raw
            dlc_id = "syntra.dlc.security_shield"
            if raw.startswith("{"):
                data = json.loads(raw)
                token = str(data.get("license_key") or data.get("token") or "").strip()
                dlc_id = str(data.get("dlc_id") or dlc_id).strip()
            ok, payload, msg = save_dlc_license_token(dlc_id, token, settings_manager=self.settings_manager)
            if not ok:
                return False, msg
            return True, f"授權驗章通過（模組：{payload.get('dlc_id', dlc_id)}）"

        if suffix == ".zip":
            with zipfile.ZipFile(file_path, "r") as zf:
                names = zf.namelist()
                # 安全檢查：防止 Zip Slip 路徑穿越
                for member in names:
                    if member.startswith("/") or ".." in Path(member).parts:
                        return False, f"壓縮包內含不安全路徑：{member}"

                # 1) 若壓縮包內附帶 license.json，先驗章
                lic_msg = ""
                if "license.json" in names:
                    lic_data = json.loads(zf.read("license.json").decode("utf-8"))
                    token = str(lic_data.get("license_key") or lic_data.get("token") or "").strip()
                    dlc_id = str(lic_data.get("dlc_id") or "syntra.dlc.security_shield").strip()
                    ok, payload, msg = save_dlc_license_token(dlc_id, token, settings_manager=self.settings_manager)
                    if not ok:
                        return False, f"壓縮包授權簽章無效：{msg}"
                    lic_msg = f"\n✅ 授權已驗章寫入（{payload.get('plan', 'pro')}）"

                # 2) 解壓安全檔案到專案目錄
                if any(n.startswith("dlc/") or n.startswith("core/") for n in names):
                    # 會寫進程式資料夾的官方包：一定要附有效授權（上面已驗章），而且只能放 dlc/ 底下的檔案，
                    # 加上官方包固定附帶的 core/self_defense_immortal.py；其他 core/*.py 一律拒絕，不能用 zip 蓋掉程式本體
                    if not lic_msg:
                        return False, "這個壓縮包沒有附官方授權（license.json），為了安全不安裝。"
                    allowed_core = {"core/self_defense_immortal.py"}
                    bad = [n for n in names if n != "license.json" and not n.endswith("/")
                           and not n.startswith("dlc/") and n not in allowed_core]
                    if bad:
                        return False, f"壓縮包含有不允許覆蓋的檔案：{bad[0]}"
                    for info in zf.infolist():
                        if info.is_dir() or info.filename == "license.json":
                            continue
                        target = (base_dir / info.filename).resolve()
                        if base_dir.resolve() not in target.parents:
                            return False, "偵測到越權解壓路徑"
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(info) as src, open(target, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                    return True, f"已成功安裝官方 DLC 壓縮包！{lic_msg}"

                if "module.json" in names or any(n.endswith("/module.json") for n in names):
                    import tempfile
                    with tempfile.TemporaryDirectory() as tmpdir:
                        zf.extractall(tmpdir)
                        tmp_root = Path(tmpdir)
                        mod_dir = tmp_root if (tmp_root / "module.json").exists() else next(tmp_root.glob("*/module.json")).parent
                        res = addon_module_manager.install_external_module_folder(str(mod_dir))
                        if not res.get("ok"):
                            return False, str(res.get("error", "模組格式錯誤"))
                        return True, f"已匯入擴充模組：{res.get('name')}{lic_msg}"
                return False, "壓縮包格式不符（找不到 dlc/ 或 module.json）"

        return False, f"不支援的檔案格式：{suffix}"

    def _on_online_redeem_dlc(self):
        import json
        import urllib.error
        import urllib.request
        from PySide6.QtWidgets import QInputDialog
        from core.licensing import save_dlc_license_token

        code, ok = QInputDialog.getText(
            self,
            "線上兌換解鎖 DLC",
            "請輸入從官網取得的 DLC 兌換碼（將直接送往後端驗證，一組碼限用一次）：",
        )
        if not ok or not code.strip():
            return

        try:
            from core.install_id import get_install_id as _anon_install_id
        except Exception:
            _anon_install_id = lambda: "syntra-desktop"  # noqa: E731
        endpoint = "https://syntraagent.onrender.com/api/redeem"
        payload = json.dumps({
            "code": code.strip(),
            "redeemed_to": _anon_install_id(),  # 匿名代號，不送電腦名稱
        }).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "Syntra-Desktop/1.0"},
            method="POST",
        )
        if self._redeem_busy:
            return
        self._redeem_busy = True
        if hasattr(self, "lbl_status"):
            from ui import busy
            busy.start(self.lbl_status, "正在連線授權伺服器驗證兌換碼…")
        import threading
        import weakref
        me = weakref.ref(self)

        def _work():   # 連網在背景做：網路慢時（最多 20 秒）設定視窗照常能操作，不會整個停住
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    result = ("ok", json.loads(resp.read().decode("utf-8")))
            except urllib.error.HTTPError as he:
                err_body = he.read().decode("utf-8", errors="ignore")
                try:
                    detail = json.loads(err_body).get("detail") or err_body
                except Exception:
                    detail = err_body or str(he)
                result = ("http", detail)
            except Exception as e:
                result = ("err", str(e))
            dlg = me()
            if dlg is not None:
                try:
                    dlg.sig_redeem_done.emit(result)
                except RuntimeError:
                    pass
        threading.Thread(target=_work, name="Syntra-DlcRedeem", daemon=True).start()

    def _on_paste_license_token(self):
        """離線貼上官方授權碼（原本只在獨立的 DLC 管理視窗有，合併到這裡）。"""
        from PySide6.QtWidgets import QInputDialog, QLineEdit
        from core.licensing import save_dlc_license_token, verify_license_token
        token, ok = QInputDialog.getText(
            self, "貼上 DLC 授權碼",
            "請貼上官方發給你的授權碼（例如：eyJhbGciOi...）：", QLineEdit.Normal, "")
        if not ok or not token.strip():
            return
        token_str = token.strip()
        ok_v, payload, msg = verify_license_token(token_str)
        if not ok_v:
            QMessageBox.warning(self, "解鎖失敗", f"❌ 授權碼無效或已過期：\n{msg}")
            return
        target_dlc = payload.get("dlc_id") or "syntra.dlc.security_shield"
        ok_save, _p, m_save = save_dlc_license_token(target_dlc, token_str, settings_manager=self.settings_manager)
        self._refresh_addons_ui()
        if ok_save:
            self.sig_dlc_changed.emit()
            QMessageBox.information(self, "解鎖成功", f"🎉 授權驗證成功，已解鎖：{target_dlc}")
        else:
            QMessageBox.warning(self, "儲存失敗", f"❌ 無法儲存授權：\n{m_save}")

    def _on_redeem_done(self, result) -> None:
        from core.licensing import save_dlc_license_token
        self._redeem_busy = False
        if hasattr(self, "lbl_status"):
            from ui import busy
            busy.stop(self.lbl_status, "")
        kind, data = result
        if kind == "http":
            QMessageBox.warning(self, "兌換失敗", f"❌ 後端拒絕核銷：\n{data}")
            return
        if kind != "ok":
            QMessageBox.warning(self, "連線失敗", f"❌ 無法連線至授權伺服器：\n{data}")
            return

        token = str(data.get("license_key") or data.get("token") or "").strip()
        dlc_id = str(data.get("dlc_id") or "syntra.dlc.project_architect").strip()
        if not token:
            QMessageBox.warning(self, "兌換失敗", "❌ 後端未回傳有效授權憑證。")
            return

        v_ok, v_payload, v_msg = save_dlc_license_token(dlc_id, token, settings_manager=self.settings_manager)
        ckey = str(data.get("content_key") or "").strip()
        if v_ok and ckey:
            from core.licensing import save_dlc_content_key
            save_dlc_content_key(dlc_id, ckey, settings_manager=self.settings_manager)
        self._refresh_addons_ui()
        if v_ok:
            self.sig_dlc_changed.emit()
            QMessageBox.information(self, "解鎖成功", f"🎉 已通過後端核銷並驗章解鎖模組：{v_payload.get('dlc_id', dlc_id)}")
        else:
            QMessageBox.warning(self, "驗章失敗", f"❌ {v_msg}")

    def _on_import_dlc_package_or_license(self):
        from core import runtime_paths as _rp
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "選擇官網下載的 DLC 壓縮包或授權檔",
            str(_rp.downloads_dir()),
            "DLC / 授權檔 (*.zip *.json *.lic *.txt);;All Files (*)",
        )
        if not chosen:
            return
        ok, msg = self._install_dlc_from_path(Path(chosen))
        self._refresh_addons_ui()
        if ok:
            self.sig_dlc_changed.emit()
            QMessageBox.information(self, "DLC 匯入成功", f"🎉 {msg}")
        else:
            QMessageBox.warning(self, "DLC 匯入失敗", f"❌ {msg}")

    def _on_scan_downloads_for_dlc(self):
        from core import runtime_paths as _rp
        dl_dir = _rp.downloads_dir()
        if not dl_dir.exists():
            QMessageBox.information(self, "掃描結果", "找不到使用者的「下載」資料夾。")
            return
        candidates = sorted(
            list(dl_dir.glob("syntra-dlc-*.zip")) + list(dl_dir.glob("syntra-license-*.json")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not candidates:
            QMessageBox.information(
                self,
                "未偵測到 DLC 檔案",
                "「下載」資料夾內尚未發現 syntra-dlc-*.zip 或 syntra-license-*.json。\n可點「🌐 前往官網兌換 / 下載 DLC」取得。",
            )
            return
        latest = candidates[0]
        reply = QMessageBox.question(
            self,
            "偵測到下載的 DLC 檔案",
            f"在「下載」資料夾發現最新檔案：\n{latest.name}\n\n要立即驗章並套用至 Syntra 嗎？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if reply == QMessageBox.Yes:
            ok, msg = self._install_dlc_from_path(latest)
            self._refresh_addons_ui()
            if ok:
                self.sig_dlc_changed.emit()
                QMessageBox.information(self, "套用成功", f"🎉 {msg}")
            else:
                QMessageBox.warning(self, "套用失敗", f"❌ {msg}")

    def _on_delete_addon_module(self, mod: Dict[str, Any]):
        import shutil
        mod_id = str(mod.get("id") or "")
        mod_name = str(mod.get("name") or mod_id)
        mod_dir = Path(str(mod.get("dir") or ""))
        reply = QMessageBox.question(
            self,
            "確認刪除模組",
            f"確定要停用並永久刪除選配模組「{mod_name}」嗎？\n資料夾：{mod_dir}",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        addon_module_manager.set_module_enabled(mod_id, False)
        if mod_dir.exists() and mod_dir.is_dir():
            shutil.rmtree(mod_dir, ignore_errors=True)
        self._refresh_addons_ui()
        self.sig_dlc_changed.emit()
        QMessageBox.information(self, "模組已移除", f"🗑️ 已刪除模組「{mod_name}」。")

    def _on_delete_official_security_dlc(self):
        import json
        import shutil
        base_dir = Path(__file__).resolve().parent.parent
        shield_dir = base_dir / "dlc" / "official_security_shield"
        reply = QMessageBox.question(
            self,
            "確認移除 Security Shield DLC",
            "確定要移除本機的 Security Shield DLC 防護套件與本機授權憑證嗎？\n（主程式本體將完整保留，日後可隨時重新匯入）",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        if shield_dir.exists():
            shutil.rmtree(shield_dir, ignore_errors=True)
        from core import runtime_paths as _rp_user  # DLC 授權屬於使用者資料
        lic_file = _rp_user.writable_data_dir() / "dlc_licenses.json"
        if lic_file.exists():
            try:
                data = json.loads(lic_file.read_text(encoding="utf-8"))
                data.pop("syntra.dlc.security_shield", None)
                safe_io.write_text(lic_file, json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass
        # 授權也存在設定檔的 dlc_licenses（讀取時還優先用這份），只刪檔案的話移除後授權仍然有效
        try:
            cur = dict(self.settings_manager.get_all(mask_secrets=False).get("dlc_licenses") or {})
            if cur.pop("syntra.dlc.security_shield", None) is not None:
                self.settings_manager.update_settings({"dlc_licenses": cur})
        except Exception:
            pass
        self._refresh_addons_ui()
        self.sig_dlc_changed.emit()
        QMessageBox.information(self, "已移除", "🗑️ 已刪除本機 Security Shield DLC。")

    def _load_permissions_to_ui(self):
        raw = self.settings_manager.get_raw()
        perms = default_permissions()
        for section in perms:
            saved = (raw.get("permissions") or {}).get(section)
            if isinstance(saved, dict):
                perms[section].update(saved)
        for key, chk in self.perm_google_checks.items():
            chk.setChecked(bool(perms["google_scopes"].get(key, True)))
        for key, combo in self.perm_agent_combos.items():
            idx = combo.findData(perms["agent"].get(key, ALLOW))
            combo.setCurrentIndex(max(idx, 0))
        self.chk_precedent_auto.setChecked(
            bool((raw.get("permissions") or {}).get("precedent_auto_approve", True)))
        for combo, key, dflt in ((self.combo_governance, "governance_level", "balanced"),
                                 (self.combo_answer_verify, "answer_verification", ""),
                                 (self.combo_ensemble, "ensemble_voting", "")):
            idx = combo.findData(str(raw.get(key) or dflt))
            combo.setCurrentIndex(max(idx, 0))
        for key, chk in self.perm_feature_checks.items():
            chk.setChecked(bool(perms["features"].get(key, True)))
        for parent, *_ in FEATURE_TREE:  # 父項關閉時讓子項呈現停用狀態
            p_chk = self.perm_feature_checks[parent]
            p_chk.toggled.emit(p_chk.isChecked())
        self._rescan_and_populate_apps(force_refresh=False, raw_settings=raw)

    def _format_app_switch_label(
        self,
        name: str,
        checked: bool,
        source: str = "",
        publisher: str = "",
        is_google: bool = False,
        sensitive: str = "",
    ) -> str:
        status = "🟢 [開啟]" if checked else "⚪ [關閉]"
        g_tag = " 🌐 Google" if is_google else ""
        g_tag += f" 🔒 敏感：{sensitive}" if sensitive else ""
        meta_parts = [p for p in (source, publisher) if p]
        meta_str = f"  —  {' · '.join(meta_parts)}" if meta_parts else ""
        return f"{status}{g_tag}  {name}{meta_str}"

    def _rescan_and_populate_apps(self, force_refresh: bool = False, raw_settings: Optional[Dict[str, Any]] = None):
        """掃描已安裝程式很慢（要讀捷徑、問 Windows 開始功能表），不能在介面執行緒做：
        有上次的結果就先秀出來，需要時在背景重掃，掃完再補上（使用者已經改的開關會保留）。"""
        raw = raw_settings if raw_settings is not None else self.settings_manager.get_raw()
        self._apps_raw = raw
        from core.app_discovery_and_launcher import peek_scan_cache
        cached = None if force_refresh else peek_scan_cache()
        if cached is not None:
            self._populate_apps_list(cached[0], raw)
            if cached[1]:
                return
        elif not getattr(self, "_apps_loaded", False) and hasattr(self, "lbl_apps_count_summary"):
            from ui import busy
            busy.start(self.lbl_apps_count_summary, "正在讀取這台電腦安裝的程式…")
            if hasattr(self, "list_allowed_apps"):
                busy.start(self.list_allowed_apps, "正在讀取這台電腦安裝的程式…")
        self._start_background_app_scan(force_refresh)

    def _start_background_app_scan(self, force_refresh: bool) -> None:
        if getattr(self, "_apps_scanning", False):
            return
        self._apps_scanning = True
        import threading
        import weakref
        ref = weakref.ref(self)

        def work():
            try:
                result = scan_all_local_apps(force_refresh=force_refresh)
            except Exception:
                result = None
            me = ref()
            if me is None:
                return
            try:
                me.sig_apps_scanned.emit(result)
            except RuntimeError:
                pass   # 視窗已經關了
        threading.Thread(target=work, name="settings-app-scan", daemon=True).start()

    def _adopt_new_dirty_widgets(self) -> None:
        if getattr(self, "_dirty", None) is not None:
            self._dirty.adopt()

    def _on_apps_scanned(self, scanned) -> None:
        self._apps_scanning = False
        from ui import busy
        busy.stop(getattr(self, "lbl_apps_count_summary", None))
        busy.stop(getattr(self, "list_allowed_apps", None))
        if scanned is None:
            if not getattr(self, "_apps_loaded", False) and hasattr(self, "lbl_apps_count_summary"):
                self.lbl_apps_count_summary.setText("⚠️ 讀取已安裝的程式失敗，可按「重新掃描」再試一次")
            return
        self._populate_apps_list(scanned, getattr(self, "_apps_raw", None) or self.settings_manager.get_raw())

    def _populate_apps_list(self, scanned, raw: Dict[str, Any]) -> None:
        denied_keys = perm_denied_apps(raw)
        _apps_sec = ((raw or {}).get("permissions") or {}).get("apps") or {}
        manual_allowed = {a.get("key") for a in (_apps_sec.get("allowed") or []) if isinstance(a, dict)}
        saved_custom = [a for a in (_apps_sec.get("allowed") or []) if isinstance(a, dict) and a.get("key")]
        # 已經顯示過、使用者可能改過的開關：重新整理時照目前畫面上的狀態
        current = {}
        if getattr(self, "_apps_loaded", False):
            for i in range(self.list_allowed_apps.count()):
                it = self.list_allowed_apps.item(i)
                k = it.data(Qt.UserRole)
                if k:
                    current[k] = (it.checkState() == Qt.Checked, it.data(Qt.UserRole + 2) or "")
        manual_rows = [(k, v) for k, v in current.items() if v[1] in ("手動加入", "自訂加入")]
        self.list_allowed_apps.setUpdatesEnabled(False)
        self.list_allowed_apps.blockSignals(True)
        try:
            self.list_allowed_apps.clear()
            seen_keys = set()
            for app in scanned:
                key = app["key"]
                seen_keys.add(key)
                name = app.get("name") or key
                source = app.get("source") or "本機應用程式"
                publisher = app.get("publisher") or ""
                is_g = bool(app.get("is_google"))
                sens = sensitive_category(key, name, publisher)
                if key in current:
                    is_checked = current[key][0]
                elif key in denied_keys:
                    is_checked = False
                elif key in manual_allowed:
                    is_checked = True
                else:
                    is_checked = sens is None
                self._insert_app_switch_item(
                    key=key,
                    name=name,
                    checked=is_checked,
                    source=source,
                    publisher=publisher,
                    is_google=is_g,
                    launch_target=app.get("launch_target", ""),
                    sensitive=sens[1] if sens else "",
                )

            # 若使用者曾手動加入過不在掃描清單中的自訂程式，也一併保留顯示
            for custom in saved_custom:
                ckey = str(custom.get("key", "")).strip()
                if ckey and ckey not in seen_keys and ckey not in denied_keys:
                    seen_keys.add(ckey)
                    cname = custom.get("name") or ckey
                    self._insert_app_switch_item(
                        key=ckey,
                        name=cname,
                        checked=current.get(ckey, (True, ""))[0],
                        source="自訂加入",
                        publisher="",
                        is_google=is_google_application(ckey, cname),
                    )
            # 這次開著視窗時才手動加入、還沒存的程式
            for ckey, (on, src) in manual_rows:
                if ckey not in seen_keys:
                    seen_keys.add(ckey)
                    self._insert_app_switch_item(key=ckey, name=ckey, checked=on, source=src, publisher="",
                                                 is_google=is_google_application(ckey, ckey))
        finally:
            self.list_allowed_apps.blockSignals(False)
            self.list_allowed_apps.setUpdatesEnabled(True)
        self._apps_loaded = True
        QTimer.singleShot(0, self._adopt_new_dirty_widgets)   # 程式清單掃完才出現：記下它的開關狀態

        self._update_apps_summary_label()
        if hasattr(self, "input_search_apps") and self.input_search_apps.text().strip():
            self._on_filter_apps_list(self.input_search_apps.text())

    def _insert_app_switch_item(
        self,
        key: str,
        name: str,
        checked: bool,
        source: str = "本機應用程式",
        publisher: str = "",
        is_google: bool = False,
        launch_target: str = "",
        sensitive: str = "",
    ):
        item = QListWidgetItem(
            self._format_app_switch_label(name, checked, source=source, publisher=publisher, is_google=is_google,
                                          sensitive=sensitive)
        )
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        item.setData(Qt.UserRole, key)
        item.setData(Qt.UserRole + 1, name)
        item.setData(Qt.UserRole + 2, source)
        item.setData(Qt.UserRole + 3, publisher)
        item.setData(Qt.UserRole + 4, bool(is_google))
        item.setData(Qt.UserRole + 5, sensitive)
        tip = f"應用程式：{name}\n識別碼：{key}"
        tip += f"\n類別：🔒 敏感（{sensitive}），預設關閉" if sensitive else "\n類別：一般程式，預設開啟"
        if launch_target:
            tip += f"\n執行目標：{launch_target}"
        item.setToolTip(tip)
        self.list_allowed_apps.addItem(item)

    def _on_app_switch_toggled(self, item: QListWidgetItem):
        checked = item.checkState() == Qt.Checked
        name = item.data(Qt.UserRole + 1) or item.data(Qt.UserRole) or ""
        source = item.data(Qt.UserRole + 2) or ""
        publisher = item.data(Qt.UserRole + 3) or ""
        is_g = bool(item.data(Qt.UserRole + 4))
        sens = item.data(Qt.UserRole + 5) or ""
        self.list_allowed_apps.blockSignals(True)
        try:
            item.setText(self._format_app_switch_label(name, checked, source=source, publisher=publisher,
                                                       is_google=is_g, sensitive=sens))
        finally:
            self.list_allowed_apps.blockSignals(False)
        self._update_apps_summary_label()

    def _update_apps_summary_label(self):
        if not hasattr(self, "lbl_apps_count_summary"):
            return
        total = self.list_allowed_apps.count()
        enabled_cnt = sum(
            1 for i in range(total) if self.list_allowed_apps.item(i).checkState() == Qt.Checked
        )
        sens_cnt = sum(1 for i in range(total) if self.list_allowed_apps.item(i).data(Qt.UserRole + 5))
        self.lbl_apps_count_summary.setText(
            f"📦 已自動讀取本機 {total} 款應用程式 ｜ 🟢 已開啟 {enabled_cnt} 款 ‧ ⚪ 已關閉 {total - enabled_cnt} 款"
            f"（其中 🔒 敏感 {sens_cnt} 款，預設關閉）"
        )

    def _on_filter_apps_list(self, text: str):
        q = (text or "").strip().lower()
        for i in range(self.list_allowed_apps.count()):
            it = self.list_allowed_apps.item(i)
            haystack = " ".join([
                str(it.data(Qt.UserRole) or ""),
                str(it.data(Qt.UserRole + 1) or ""),
                str(it.data(Qt.UserRole + 2) or ""),
                str(it.data(Qt.UserRole + 3) or ""),
                str(it.data(Qt.UserRole + 5) or ""),
                str(it.toolTip() or ""),
            ]).lower()
            it.setHidden(bool(q and q not in haystack))

    def _on_reset_apps_defaults(self):
        """恢復預設：敏感程式關閉、一般程式開啟。"""
        self.list_allowed_apps.blockSignals(True)
        try:
            for i in range(self.list_allowed_apps.count()):
                it = self.list_allowed_apps.item(i)
                is_g = bool(it.data(Qt.UserRole + 4))
                sens = it.data(Qt.UserRole + 5) or ""
                on = not sens
                it.setCheckState(Qt.Checked if on else Qt.Unchecked)
                name = it.data(Qt.UserRole + 1) or ""
                source = it.data(Qt.UserRole + 2) or ""
                publisher = it.data(Qt.UserRole + 3) or ""
                it.setText(self._format_app_switch_label(name, on, source=source, publisher=publisher,
                                                         is_google=is_g, sensitive=sens))
        finally:
            self.list_allowed_apps.blockSignals(False)
        self._update_apps_summary_label()

    def _add_app_item(self, key: str, name: str):
        for i in range(self.list_allowed_apps.count()):
            it = self.list_allowed_apps.item(i)
            if it.data(Qt.UserRole) == key:
                it.setCheckState(Qt.Checked)
                return
        is_g = is_google_application(key, name)
        self._insert_app_switch_item(
            key=key,
            name=name,
            checked=True,
            source="手動加入",
            publisher="",
            is_google=is_g,
        )
        self._update_apps_summary_label()

    def _on_add_allowed_app(self):
        text = self.combo_add_app.currentText().strip()
        if not text:
            return
        idx = self.combo_add_app.findText(text)
        key, name = (self.combo_add_app.itemData(idx), text) if idx >= 0 else identify_app(text)
        if key:
            self._add_app_item(key, name)
        self.combo_add_app.setCurrentIndex(-1)
        self.combo_add_app.clearEditText()

    def _on_remove_allowed_app(self):
        for item in self.list_allowed_apps.selectedItems():
            item.setCheckState(Qt.Unchecked)

    def _collect_permissions(self) -> Dict[str, Any]:
        # 只存「跟預設不同」的選擇：敏感程式被打開 → allowed；一般程式被關掉 → denied。
        # 這樣之後新安裝的程式仍會套用預設（敏感關、一般開）。手動加入的程式一律記在 allowed。
        allowed_list = []
        denied_list = []
        if not getattr(self, "_apps_loaded", False):
            _old = ((self.settings_manager.get_raw() or {}).get("permissions") or {}).get("apps") or {}
            allowed_list = list(_old.get("allowed") or [])
            denied_list = list(_old.get("denied") or [])
        for i in range(self.list_allowed_apps.count() if getattr(self, "_apps_loaded", False) else 0):
            item = self.list_allowed_apps.item(i)
            key = item.data(Qt.UserRole)
            name = item.data(Qt.UserRole + 1)
            if not key:
                continue
            on = item.checkState() == Qt.Checked
            default_on = not (item.data(Qt.UserRole + 5) or "")
            manual = (item.data(Qt.UserRole + 2) or "") in ("手動加入", "自訂加入")
            if on and (manual or not default_on):
                allowed_list.append({"key": key, "name": name})
            elif not on and (default_on or manual):
                denied_list.append(key)
        return {
            "google_scopes": {k: c.isChecked() for k, c in self.perm_google_checks.items()},
            "agent": {k: c.currentData() for k, c in self.perm_agent_combos.items()},
            "features": {k: c.isChecked() for k, c in self.perm_feature_checks.items()},
            "apps": {"allowed": allowed_list, "denied": denied_list,
                     "system_tools_auto_learn": bool(getattr(self, "chk_system_tools_auto_learn", None)
                                                     and self.chk_system_tools_auto_learn.isChecked()),
                     "games_learn": bool(getattr(self, "chk_games_learn", None) and self.chk_games_learn.isChecked()),
                     **{k: c.isChecked() for k, c in getattr(self, "learn_extra_checks", {}).items()}},
            "precedent_auto_approve": self.chk_precedent_auto.isChecked(),
        }

    def _on_apply_google_scopes(self):
        import copy as _copy
        before_raw = _copy.deepcopy(self.settings_manager.get_raw())
        self.settings_manager.update_settings({"permissions": self._collect_permissions()})
        self._note_newly_allowed_apps(before_raw)
        if not enabled_google_scopes(self.settings_manager.get_raw()):
            QMessageBox.warning(self, "Google 功能權限", "至少要勾選一項 Google 功能才能登入。")
            return
        self._on_start_google_login()

    def _on_revoke_google(self):
        ans = QMessageBox.question(
            self, "登出並撤銷 Google 授權",
            "會通知 Google 撤銷 Syntra 的所有存取權，並刪除本機的登入憑證。\n"
            "之後 Gmail、雲端硬碟、日曆等功能都要重新登入才能使用。確定嗎？")
        if ans != QMessageBox.Yes or self._revoke_busy:
            return
        self._revoke_busy = True
        if hasattr(self, "lbl_status"):
            from ui import busy
            busy.start(self.lbl_status, "正在通知 Google 撤銷授權…")
        import threading
        import weakref
        me = weakref.ref(self)

        def _work():   # 連 Google 在背景做：網路慢時（最多 15 秒）設定視窗不會停住
            try:
                result = revoke_google_access(google_suite)
            except Exception as e:
                result = (False, f"登出失敗：{e}")
            dlg = me()
            if dlg is not None:
                try:
                    dlg.sig_google_revoked.emit(result)
                except RuntimeError:
                    pass
        threading.Thread(target=_work, name="Syntra-GoogleRevoke", daemon=True).start()

    def _on_google_revoked(self, result) -> None:
        self._revoke_busy = False
        if hasattr(self, "lbl_status"):
            from ui import busy
            busy.stop(self.lbl_status, "")
        ok, msg = result
        (QMessageBox.information if ok else QMessageBox.warning)(self, "登出並撤銷 Google 授權", msg)
        self._refresh_google_and_habits_ui()

    def _refresh_google_and_habits_ui(self):
        if not hasattr(self, "lbl_google_auth_status"):
            return
        if hasattr(self, "btn_google_signin"):
            self.btn_google_signin.set_signed_in(google_suite.is_authenticated())
        if google_suite.is_authenticated():
            self.lbl_google_auth_status.setText("🟢 <b>Google 帳號狀態：</b>已完成授權 (Workspace 全套 API 啟用中)")
            self.lbl_google_auth_status.setStyleSheet("color: #4ade80; font-size: 13px;")
        elif os.path.exists(google_suite.creds_path):
            self.lbl_google_auth_status.setText("🟡 <b>Google 帳號狀態：</b>已配置憑證檔，請點擊「使用 Google 帳戶登入」完成一次性登入")
            self.lbl_google_auth_status.setStyleSheet("color: #fbbf24; font-size: 13px;")
        else:
            self.lbl_google_auth_status.setText("⚪ <b>Google 帳號狀態：</b>尚未配置憑證 (可點擊「匯入 credentials.json」或直接開啟服務)")
            self.lbl_google_auth_status.setStyleSheet("color: #94a3b8; font-size: 13px;")

        ctx = habit_sync_engine.load_prompt_context()
        if ctx:
            self.txt_habit_summary.setPlainText(ctx)
        else:
            self.txt_habit_summary.setPlainText("尚未同步個人習慣。點擊上方「一鍵同步本機習慣」即可 3 秒內自動提取！")

        if hasattr(self, "lbl_profile_dir_status"):
            st = user_profile_manager.get_status()
            self.lbl_profile_dir_status.setText(
                f"🛡️ <b>目前個資隔離路徑：</b><code>{st['profile_dir']}</code><br>"
                f"（長期記憶：{st['memory_count']} 筆 ｜ 習慣畫像：{'已建立' if st['has_habits'] else '未建立'} ｜ 排程：{st['schedules_count']} 項）"
            )
            info = st.get("personal_info", {})
            self.input_user_nickname.setText(str(info.get("nickname", "")))
            self.input_user_role.setText(str(info.get("role", "")))
            self.input_user_instructions.setText(str(info.get("custom_instructions", "")))
            self.chk_cloud_auto_prompt.setChecked(bool(info.get("cloud_auto_prompt_on_login", True)))

    def _on_import_google_credentials(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "選取從 Google Cloud 下載的 credentials.json",
            "",
            "JSON Files (*.json)"
        )
        if file_path:
            err = check_client_secrets(file_path)
            if err:
                QMessageBox.warning(self, "憑證格式不符", err)
                return
            target_dir = os.path.dirname(google_suite.creds_path)
            os.makedirs(target_dir, exist_ok=True)
            shutil.copyfile(file_path, google_suite.creds_path)
            self._refresh_google_and_habits_ui()
            self._start_google_browser_login()  # 匯入完直接跳出 Google 登入畫面

    def _on_start_google_login(self):
        # 已登入時再按 = 重新登入（例如換帳號）
        if not os.path.exists(google_suite.creds_path):
            self._show_google_setup_guide()
            return
        self._start_google_browser_login()

    def _show_google_setup_guide(self):
        box = QMessageBox(self)
        box.setWindowTitle("第一次使用 Google 登入")
        box.setIcon(QMessageBox.Information)
        box.setTextFormat(Qt.RichText)
        box.setTextInteractionFlags(Qt.TextBrowserInteraction)
        box.setText(SETUP_GUIDE_HTML)
        btn_console = box.addButton("開啟 Google Cloud Console", QMessageBox.ActionRole)
        btn_import = box.addButton("匯入 credentials.json", QMessageBox.AcceptRole)
        box.addButton("稍後再說", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is btn_console:
            webbrowser.open(CONSOLE_URL)
        elif box.clickedButton() is btn_import:
            self._on_import_google_credentials()

    def _start_google_browser_login(self):
        if getattr(self, "_google_login_worker", None) is not None and self._google_login_worker.isRunning():
            return
        scopes = enabled_google_scopes(self.settings_manager.get_raw())
        if not scopes:
            QMessageBox.warning(self, "Google 登入", "所有 Google 功能權限都已關閉，請先到「🔐 權限與功能」勾選至少一項。")
            return
        # 先在主執行緒確認 Google / requests 套件能載入，失敗時直接顯示根本原因（含 __cause__），
        # 不必等到瀏覽器登入流程中途才失敗。
        try:
            import requests  # noqa: F401
            import google.auth.transport.requests  # noqa: F401
            import google_auth_oauthlib.flow  # noqa: F401
        except Exception as e:
            QMessageBox.warning(self, "Google 登入未完成", describe_import_error(e))
            return
        self.btn_google_signin.set_waiting(True)
        self.lbl_google_auth_status.setText("🔵 <b>Google 帳號狀態：</b>已在瀏覽器開啟 Google 登入頁，請選擇帳戶並允許存取…")
        self.lbl_google_auth_status.setStyleSheet("color: #60a5fa; font-size: 13px;")
        self._google_login_worker = GoogleLoginWorker(google_suite, scopes, self)
        self._google_login_worker.done.connect(self._on_google_login_done)
        self._google_login_worker.start()

    def _on_google_login_done(self, ok: bool, err: str):
        self.btn_google_signin.setEnabled(True)
        self._refresh_google_and_habits_ui()
        if ok:
            prompt_cloud_profile_after_login(self, google_suite, self.settings_manager)
        else:
            QMessageBox.warning(self, "Google 登入未完成", err)
        self._refresh_google_and_habits_ui()

    def _on_save_personal_info(self):
        user_profile_manager.update_personal_info({
            "nickname": self.input_user_nickname.text().strip(),
            "role": self.input_user_role.text().strip(),
            "custom_instructions": self.input_user_instructions.text().strip(),
            "cloud_auto_prompt_on_login": self.chk_cloud_auto_prompt.isChecked(),
        })
        self._refresh_google_and_habits_ui()
        QMessageBox.information(
            self,
            "個人化資訊已儲存",
            f"✅ 您的個人化資訊已安全寫入隔離資料夾：\n{user_profile_manager.personal_info_path}\n（此資料夾受防上傳保護，不會隨專案外洩）",
        )

    def _on_open_profile_dir(self):
        path = str(user_profile_manager.profile_dir)
        os.makedirs(path, exist_ok=True)
        try:
            os.startfile(path)
        except Exception:
            webbrowser.open(path)

    def _on_change_profile_dir(self):
        chosen = QFileDialog.getExistingDirectory(
            self,
            "選擇個人化與個資存放資料夾（可選 Google Drive / OneDrive 本機同步資料夾）",
            str(user_profile_manager.profile_dir),
        )
        if not chosen:
            return
        target_path = Path(chosen)
        has_existing = (
            (target_path / "personal_info.json").exists()
            or (target_path / "long_term_memory.json").exists()
            or (target_path / "user_habit_profile.json").exists()
        )
        copy_local = True
        if has_existing:
            ans = QMessageBox.question(
                self,
                "偵測到既有個人化資料",
                f"在您選擇的雲端/目標資料夾中偵測到既有的個人化設定與記憶：\n{chosen}\n\n"
                "是否要直接連回並載入該資料夾內的個人化資料？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if ans == QMessageBox.Yes:
                copy_local = False
        res = user_profile_manager.set_custom_profile_dir(chosen, copy_existing=copy_local)
        self._refresh_google_and_habits_ui()
        if res.get("found_existing_profile") and not copy_local:
            QMessageBox.information(self, "已連回個人資料夾", f"🎉 已成功連回並載入位於以下路徑的個人化資料：\n{res['profile_dir']}")
        else:
            QMessageBox.information(self, "個資資料夾已更新", f"✅ 個資與個人化資料夾已切換至：\n{res['profile_dir']}")

    def _on_backup_profile_to_cloud(self):
        if not google_suite.is_authenticated():
            QMessageBox.warning(self, "尚未登入 Google", "請先點擊上方「使用 Google 帳戶登入」完成授權，才能將個人化資料備份至您的雲端。")
            return
        res = user_profile_manager.sync_to_cloud(google_suite, settings_manager=self.settings_manager)
        if res.get("success"):
            s = res.get("summary", {})
            QMessageBox.information(
                self,
                "雲端備份成功",
                f"☁️ 已將個人化資料（已剔除敏感金鑰）安全備份至您的 Google Drive `Syntra_User_Profile` 資料夾！\n"
                f"• 長期記憶：{s.get('memory_count', 0)} 筆\n"
                f"• 排程設定：{s.get('schedules_count', 0)} 項\n"
                f"• 永久保存對話：{s.get('saved_sessions_count', 0)} 筆",
            )
        else:
            QMessageBox.warning(self, "雲端備份未完成", str(res.get("error", "未知錯誤")))

    def _on_restore_profile_from_cloud(self):
        if not google_suite.is_authenticated():
            QMessageBox.warning(self, "尚未登入 Google", "請先點擊上方「使用 Google 帳戶登入」完成授權，才能從雲端連回個人資料。")
            return
        prompt_cloud_profile_after_login(self, google_suite, self.settings_manager)
        self._refresh_google_and_habits_ui()

    def _on_sync_local_habits(self):
        res = habit_sync_engine.sync_from_local_browser("chrome")
        if res.get("success"):
            QMessageBox.information(self, "習慣同步成功", "⚡ 已成功自本機 Chrome/Edge 提取高頻工具與工作作息！\n已更新注入 Agent 大腦。")
        else:
            QMessageBox.warning(self, "同步提示", f"同步未完成：{res.get('error')}")
        self._refresh_google_and_habits_ui()

    def _on_sync_cloud_habits(self):
        res = habit_sync_engine.sync_from_google_suite(google_suite)
        if res.get("success"):
            QMessageBox.information(self, "雲端同步成功", "☁️ 已成功自 Google 日曆與雲端硬碟提取專案偏好！")
        else:
            QMessageBox.warning(self, "同步提示", f"雲端同步未完成：{res.get('error')}")
        self._refresh_google_and_habits_ui()

    def select_tab(self, which=0) -> None:
        """切到某一頁：數字，或分頁名稱裡的字（例如 "DLC"、"API"，可用 | 分隔多個候選）"""
        if isinstance(which, str):
            words = [w for w in which.split("|") if w]
            which = next((i for i in range(self.tabs.count())
                          if any(w.lower() in self.tabs.tabText(i).lower() for w in words)), 0)
        self.tabs.setCurrentIndex(int(which or 0))

    def reveal(self, item: Dict[str, Any]) -> None:
        """切到某個設定、捲到看得見的位置並框起來（從「需要你打開設定」的通知過來）。"""
        self.ensure_built()
        self.select_tab(item["tab"])
        kind, _, key = item["id"].partition(":")
        if kind == "app":
            self.input_search_apps.setText(item["name"])
            target = self.list_allowed_apps
        else:
            target = {"agent": self.perm_agent_combos, "google": self.perm_google_checks,
                      "feature": self.perm_feature_checks, "learn": {"scope": self.chk_games_learn}}[kind].get(key)
        if target is None:
            return
        area = target.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area is not None:
            QTimer.singleShot(50, lambda: area.ensureWidgetVisible(target, 0, 120))
        old = target.styleSheet()
        cls = type(target).__name__
        target.setStyleSheet(old + f"\n{cls} {{ border: 2px solid #F59E0B; border-radius: 6px; padding: 4px; }}")
        QTimer.singleShot(6000, target, lambda: target.setStyleSheet(old))
        target.setFocus()

    def reopen(self, which=0) -> None:
        """重複使用同一個設定視窗：重新讀一次已存的設定（上次沒按儲存的修改不會留著）"""
        if not self._built:            # 開機預建還沒做完：剩下的一次建完就好（已經會載入設定）
            self._initial_tab = which
            self.ensure_built()
            return
        self._apps_loaded = False
        self._load_settings_to_ui()
        if getattr(self, "_dirty", None) is not None:
            QTimer.singleShot(0, self._dirty.snapshot)   # 重新讀了已存的設定：重新記基準
        for fn in ("_refresh_addons_ui",):
            try:
                getattr(self, fn)()
            except Exception:
                pass
        api = getattr(self, "embedded_api_panel", None)
        if api is not None:
            try:
                api.load_table_data(notify_main=False)
            except Exception:
                pass
        self.select_tab(which)

    def _load_settings_to_ui(self):
        """將目前持久化設定載入控制項中"""
        data = self.settings_manager.get_all(mask_secrets=True)

        # 語言
        current_lang = data.get("language") or self.settings_manager.get_language()
        idx = self.combo_lang.findData(current_lang)
        if idx >= 0:
            self.combo_lang.blockSignals(True)
            self.combo_lang.setCurrentIndex(idx)
            self.combo_lang.blockSignals(False)

        # 開機自啟動
        self.chk_autostart.setChecked(bool(data.get("autostart_enabled", True)))

        # 智慧路由最後手段
        from core.settings_manager import routing_settings
        rs = routing_settings(data)
        self.chk_short_budget.setChecked(bool(rs["short_budget_enabled"]))
        self.spin_short_budget.setValue(int(rs["short_budget_min_tokens"]))
        self.spin_short_budget.setEnabled(bool(rs["short_budget_enabled"]))

        # Discord
        disc = data.get("discord", {})
        self.chk_discord_enabled.setChecked(bool(disc.get("enabled", False)))
        self.input_dc_channel.setText(str(disc.get("channel_id", "")))
        self.input_dc_webhook.setText(str(disc.get("webhook_url", "")))
        _users = disc.get("allowed_user_ids") or []
        self.input_dc_users.setText(_users if isinstance(_users, str) else ", ".join(str(x) for x in _users))
        if disc.get("bot_token_masked"):
            self.input_dc_token.setPlaceholderText(f"已儲存 ({disc.get('bot_token_masked')})")

        # Telegram／Webhook
        tg = data.get("telegram") or {}
        self.chk_tg_enabled.setChecked(bool(tg.get("enabled", False)))
        self.input_tg_chats.setText(", ".join(str(x) for x in tg.get("allowed_chat_ids") or []))
        self.chk_tg_security.setChecked(bool(tg.get("notify_on_security", True)))
        if tg.get("has_bot_token"):
            self.input_tg_token.setPlaceholderText("已儲存（要換才重新貼上）")
        ln = data.get("line") or {}
        self.chk_line_enabled.setChecked(bool(ln.get("enabled", False)))
        self.input_line_users.setText(", ".join(str(x) for x in ln.get("allowed_user_ids") or []))
        self.chk_line_tunnel.setChecked(bool(ln.get("auto_tunnel", True)))
        self.input_line_url.setText(str(ln.get("public_url") or ""))
        self.spin_line_port.setValue(int(ln.get("port") or 8766))
        self.chk_line_security.setChecked(bool(ln.get("notify_on_security", True)))
        if ln.get("has_channel_secret"):
            self.input_line_secret.setPlaceholderText("已儲存（要換才重新貼上）")
        if ln.get("has_access_token"):
            self.input_line_token.setPlaceholderText("已儲存（要換才重新貼上）")
        try:
            from core import remote_channels as _rc
            _lb = _rc._BRIDGES.get("line")
            st = getattr(_lb, "status", None) or {}
            self.lbl_line_status.setText(str(st.get("detail") or "尚未啟用"))
        except Exception:
            pass
        wh = data.get("webhook") or {}
        self.chk_wh_enabled.setChecked(bool(wh.get("enabled", False)))
        self.input_wh_host.setText(str(wh.get("host") or "127.0.0.1"))
        self.spin_wh_port.setValue(int(wh.get("port") or 8765))
        self.input_wh_instructions.setText(str(wh.get("instructions") or ""))
        self.chk_wh_task_field.setChecked(bool(wh.get("allow_task_field", False)))

        # 安全 PIN
        sec = data.get("security", {})
        self.chk_redact_windows.setChecked(bool(sec.get("redact_sensitive_windows", True)))
        self.chk_strict_transactions.setChecked(bool(sec.get("strict_transaction_block", True)))
        self.chk_live_vision.setChecked(bool(data.get("live_vision", True)))

        # 勿擾
        dnd = data.get("dnd", {})
        self.chk_dnd_game.setChecked(bool(dnd.get("auto_detect_game", True)))
        self.chk_dnd_video.setChecked(bool(dnd.get("auto_detect_video", True)))
        self.chk_dnd_homework.setChecked(bool(dnd.get("protect_homework_focus", True)))
        _sy_idx = self.combo_screen_yield.findData(str(data.get("screen_yield_mode") or "ask"))
        self.combo_screen_yield.setCurrentIndex(max(_sy_idx, 0))
        self.chk_takeover_glow.setChecked(bool(data.get("screen_takeover_glow", True)))

        self._refresh_api_summary()
        self._refresh_google_and_habits_ui()
        self._load_permissions_to_ui()

    def _refresh_api_summary(self):
        if getattr(self, "embedded_api_panel", None) is not None:
            self.embedded_api_panel.refresh_table_metrics()
            return
        if self.api_manager and hasattr(self, "lbl_api_summary"):
            providers = self.api_manager.get_providers(mask_keys=True)
            active_count = len(providers)
            with_key = sum(1 for p in providers if p.get("has_key"))
            lines = [f"<b>當前已登記 Provider 數量：</b>{active_count} 個 (其中 {with_key} 個已填寫 Key)\n"]
            for p in providers:
                k_stat = "✅ 已配金鑰" if p.get("has_key") else "❌ 未配金鑰"
                lines.append(f"• <b>{p.get('name')}</b> ({p.get('id')}): {k_stat} | 模型數: {len(p.get('models', []))}")
            self.lbl_api_summary.setText("<br>".join(lines))

    def _open_embedded_api_manager(self):
        if hasattr(self.parent(), "open_api_manager_dialog"):
            self.parent().open_api_manager_dialog()
            self._refresh_api_summary()
        self._refresh_google_and_habits_ui()

    def _on_language_selection_changed(self, idx: int):
        """當使用者在下拉選單切換語言時，立即切換全域 i18n 並即時重繪對話框與全應用介面"""
        lang_code = self.combo_lang.currentData()
        if not lang_code:
            return
        def work():
            i18n.set_language(lang_code, notify=True)
            self.sig_language_changed.emit(lang_code)
            self.retranslate_ui()
        from ui import adjusting_pill
        adjusting_pill.run(self, "language", work)

    def _sync_section_combo(self):
        """下拉選單的項目跟分頁名稱保持一致（換語言後也會更新）。"""
        combo = getattr(self, "combo_section", None)
        if combo is None:
            return
        combo.blockSignals(True)
        combo.clear()
        for i in range(self.tabs.count()):
            combo.addItem(self.tabs.tabText(i))
        combo.setCurrentIndex(self.tabs.currentIndex())
        combo.blockSignals(False)

    def _on_section_chosen(self, index: int):
        if 0 <= index < self.tabs.count() and index != self.tabs.currentIndex():
            self.tabs.setCurrentIndex(index)

    def _on_tab_changed(self, index: int):
        QTimer.singleShot(0, self._fit_page_width)     # 換頁時新建的內容也要能換行
        if getattr(self, "_dirty", None) is not None:
            QTimer.singleShot(0, self._dirty.adopt)    # 這頁才建出來的選項：用目前的值當基準
        combo = getattr(self, "combo_section", None)
        if combo is not None and combo.currentIndex() != index:
            combo.blockSignals(True)
            combo.setCurrentIndex(index)
            combo.blockSignals(False)
        if index == 1 and getattr(self, "embedded_api_panel", None) is not None:
            self.embedded_api_panel.refresh_table_metrics()

    def retranslate_ui(self):
        """更新本對話框所有元件字串"""
        self.setWindowTitle(t("settings_title"))
        self.lbl_header_title.setText(f"<b>{t('settings_title')}</b>")
        self.tabs.setTabText(0, t("settings_tab_general"))
        self.tabs.setTabText(1, t("settings_tab_api"))
        self.tabs.setTabText(2, t("settings_tab_discord"))
        self.tabs.setTabText(3, t("settings_tab_security"))
        self.tabs.setTabText(4, t("settings_tab_dnd"))
        self._sync_section_combo()

        self.grp_lang.setTitle(t("lang_group_title"))
        self.lbl_lang.setText(t("lang_label"))
        self.lbl_lang_desc.setText(t("lang_desc"))

        self.grp_autostart.setTitle(t("autostart_group_title"))
        self.chk_autostart.setText(t("autostart_check"))

        self.chk_discord_enabled.setText(t("discord_enabled_check"))
        self.lbl_dc_token.setText(t("discord_token_label"))
        self.lbl_dc_channel.setText(t("discord_channel_label"))
        self.lbl_dc_webhook.setText(t("discord_webhook_label"))

        self.grp_pin.setTitle(t("security_pin_group"))
        self.lbl_new_pin.setText(t("new_pin_label"))
        self.chk_redact_windows.setText(t("redact_windows_check"))
        self.chk_strict_transactions.setText(t("strict_transaction_check"))

        self.grp_dnd.setTitle(t("dnd_group_title"))
        self.chk_dnd_game.setText(t("dnd_game_check"))
        self.chk_dnd_video.setText(t("dnd_video_check"))
        self.chk_dnd_homework.setText(t("dnd_protect_focus"))

        self.btn_cancel.setText(t("btn_cancel"))
        self.btn_save.setText(t("btn_save_settings"))

    def _note_newly_allowed_apps(self, before_raw: Dict[str, Any]) -> None:
        """原本沒開、這次才打開權限的程式：標成「待學習」，agent 第一次用它之前會先學會介面再實際操作。"""
        try:
            from core import app_auto_mapper
            apps = []
            for i in range(self.list_allowed_apps.count()):
                it = self.list_allowed_apps.item(i)
                if it.data(Qt.UserRole):
                    apps.append((it.data(Qt.UserRole), it.data(Qt.UserRole + 1) or it.data(Qt.UserRole),
                                 it.data(Qt.UserRole + 3) or ""))
            app_auto_mapper.note_newly_allowed_apps(before_raw, self.settings_manager.get_raw(), apps)
        except Exception:
            pass

    def save_settings(self):
        """收集設定並持久化寫入 settings.json"""
        selected_lang = self.combo_lang.currentData()
        autostart = self.chk_autostart.isChecked()

        payload: Dict[str, Any] = {
            "language": selected_lang,
            "autostart_enabled": autostart,
            "discord": {
                "enabled": self.chk_discord_enabled.isChecked(),
                "channel_id": self.input_dc_channel.text().strip(),
                "webhook_url": self.input_dc_webhook.text().strip(),
                "allowed_user_ids": self.input_dc_users.text().strip(),
            },
            "live_vision": self.chk_live_vision.isChecked(),
            "security": {
                "redact_sensitive_windows": self.chk_redact_windows.isChecked(),
                "strict_transaction_block": self.chk_strict_transactions.isChecked(),
            },
            "dnd": {
                "auto_detect_game": self.chk_dnd_game.isChecked(),
                "auto_detect_video": self.chk_dnd_video.isChecked(),
                "protect_homework_focus": self.chk_dnd_homework.isChecked(),
            },
            "permissions": self._collect_permissions(),
            "telegram": {
                "enabled": self.chk_tg_enabled.isChecked(),
                "bot_token": self.input_tg_token.text().strip(),
                "allowed_chat_ids": self.input_tg_chats.text(),
                "notify_on_security": self.chk_tg_security.isChecked(),
            },
            "line": {
                "enabled": self.chk_line_enabled.isChecked(),
                "channel_secret": self.input_line_secret.text().strip(),
                "access_token": self.input_line_token.text().strip(),
                "allowed_user_ids": self.input_line_users.text(),
                "auto_tunnel": self.chk_line_tunnel.isChecked(),
                "public_url": self.input_line_url.text().strip(),
                "port": int(self.spin_line_port.value()),
                "notify_on_security": self.chk_line_security.isChecked(),
            },
            "webhook": {
                "enabled": self.chk_wh_enabled.isChecked(),
                "host": self.input_wh_host.text().strip() or "127.0.0.1",
                "port": int(self.spin_wh_port.value()),
                "instructions": self.input_wh_instructions.text().strip(),
                "allow_task_field": self.chk_wh_task_field.isChecked(),
            },
            "governance_level": self.combo_governance.currentData() or "balanced",
            "answer_verification": self.combo_answer_verify.currentData() or "",
            "ensemble_voting": self.combo_ensemble.currentData() or "",
            "routing": {
                "short_budget_enabled": self.chk_short_budget.isChecked(),
                "short_budget_min_tokens": int(self.spin_short_budget.value()),
            },
        }

        # Discord Token
        dc_token = self.input_dc_token.text().strip()
        if dc_token:
            payload["discord"]["bot_token"] = dc_token

        # 新 PIN 碼
        new_pin = self.input_new_pin.text().strip()
        if new_pin:
            payload["security"]["new_pin"] = new_pin

        # 更新 settings_manager（先記下舊的應用程式權限，存完比對哪些程式是這次才打開的）
        import copy as _copy
        before_raw = _copy.deepcopy(self.settings_manager.get_raw())
        self.settings_manager.update_settings(payload)
        try:
            from core.screen_yield import screen_yield as _sy
            _sy.bind(self.settings_manager)
            _sy.set_policy(self.combo_screen_yield.currentData() or "ask")
            self.settings_manager.set("screen_takeover_glow", bool(self.chk_takeover_glow.isChecked()))
        except Exception:
            pass
        self._note_newly_allowed_apps(before_raw)

        # 設定開機自啟
        try:
            configure_windows_autostart(autostart)
        except Exception:
            pass

        # 確保語言切換並發送信號
        # （沒改語言就不要通知：整個介面重翻一次又慢又沒必要）
        i18n.set_language(selected_lang, notify=selected_lang != i18n.get_language())
        self.sig_settings_saved.emit(payload)

        QMessageBox.information(
            self,
            t("settings_title"),
            t("msg_settings_saved") + "\n" + t("msg_lang_changed", lang=SUPPORTED_LANGUAGES.get(selected_lang, selected_lang)),
        )
        if getattr(self, "_dirty", None) is not None:
            self._dirty.snapshot()
        self.accept()

    def reject(self):
        """按取消、✕、Esc：有沒存的修改就先問（列出是哪一頁、哪一項）。"""
        tr = getattr(self, "_dirty", None)
        items = tr.changes() if tr is not None else []
        if not items:
            return super().reject()
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("還有沒儲存的設定")
        pages = len({i for i, _l, _w in items})
        box.setText(f"你改了 {len(items)} 項設定（{pages} 個分頁）還沒儲存：")
        box.setInformativeText(tr.summary_text(items) + "\n\n分頁名稱前面有「●」的就是有改動的頁面。")
        b_save = box.addButton("儲存並套用", QMessageBox.AcceptRole)
        b_drop = box.addButton("放棄變更", QMessageBox.DestructiveRole)
        b_look = box.addButton("回去看", QMessageBox.RejectRole)
        box.setDefaultButton(b_look)
        box.setEscapeButton(b_look)
        box.exec()
        clicked = box.clickedButton()
        if clicked is b_save:
            self.save_settings()
        elif clicked is b_drop:
            super().reject()
        else:
            tr.go_to(items[0])
