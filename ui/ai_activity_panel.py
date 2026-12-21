# -*- coding: utf-8 -*-
"""右側下拉選單裡的「🛰️ AI 活動監控」面板。

一眼看到 AI 現在在做什麼，而且**每一列都能即時停止**：
- 🛑 一鍵全部停止：學軟體＋每個執行中的指令／腳本＋正在跑的對話回合（不關 AI 開的軟體視窗）
- 🧠 學軟體：正在學的那一項有「⏹ 停止」；待實測清單每一項有「移出」（這次不學）
- 🚫 永遠不掃：從左邊清單拖過去，或勾選後按「➡ 移到永遠不掃」；拖回左邊或勾選按「⬅ 移出名單」恢復
- 🖥️ AI 開啟的軟體：每個開著的視窗有「⏹ 關閉」（像按 ✕，有未存檔內容軟體會自己問）；雙擊切過去看
- ⚙️ 執行中的指令／腳本：每個指令有「⏹ 停止」，只停那一個；另有「中止全部」
- 🕘 最近結束的指令

資料來自 core.ai_activity（只在記憶體，不寫檔）；永遠不掃名單存在 mapper_state（重開也有效）。
面板看得到時每秒更新，看不到時不耗資源；每秒更新只改文字，按鈕與勾選不會被重建或清掉。
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Set

from PyQt5.QtCore import QMimeData, Qt, QTimer
from PyQt5.QtWidgets import (QAbstractItemView, QBoxLayout, QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                             QListWidget, QListWidgetItem, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem,
                             QVBoxLayout, QWidget)

REFRESH_MS = 1000
NARROW_W = 560          # 面板比這窄：次要欄位先藏起來
SIDE_BY_SIDE_W = 640    # 面板比這寬：「學軟體」和「永遠不掃」左右並排，否則上下排
_ROW_H = 26
MIME_LEARN = "application/x-syntra-learn-apps"     # 從「學軟體」清單拖出來的
MIME_NEVER = "application/x-syntra-never-apps"     # 從「永遠不掃」名單拖出來的
_BTN_QSS = ("QPushButton{background:#dc2626; color:white; border:none; border-radius:4px; padding:1px 6px;"
            " min-height:20px; max-height:20px;}"
            "QPushButton:hover{background:#b91c1c;} QPushButton:disabled{background:#64748b;}")
_BTN_SOFT_QSS = ("QPushButton{background:#475569; color:white; border:none; border-radius:4px; padding:1px 6px;"
                 " min-height:20px; max-height:20px;}"
                 "QPushButton:hover{background:#334155;} QPushButton:disabled{background:#64748b;}")
_BIG_STOP_QSS = ("QPushButton{background:#b91c1c; color:white; font-weight:bold; font-size:13px; border:none;"
                 " border-radius:6px; padding:7px 14px;} QPushButton:hover{background:#991b1b;}")


def _hms(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts)) if ts else ""


def _dur(sec: float) -> str:
    sec = max(0, int(sec))
    if sec < 60:
        return f"{sec} 秒"
    if sec < 3600:
        return f"{sec // 60} 分 {sec % 60} 秒"
    return f"{sec // 3600} 時 {sec % 3600 // 60} 分"


def _empty_label(text: str) -> QLabel:
    """表格沒資料時只顯示一行灰字，不留一大片空表格。"""
    lb = QLabel(text)
    lb.setStyleSheet("color:#64748b; font-size:11.5px; padding:4px 6px;"
                     " border:1px dashed #334155; border-radius:6px;")
    lb.setWordWrap(True)
    return lb


def _encode(items: List[Dict[str, str]], fmt: str) -> QMimeData:
    md = QMimeData()
    md.setData(fmt, json.dumps(items, ensure_ascii=False).encode("utf-8"))
    return md


def _decode(md: QMimeData, fmt: str) -> List[Dict[str, str]]:
    if md is None or not md.hasFormat(fmt):
        return []
    try:
        data = json.loads(bytes(md.data(fmt)).decode("utf-8"))
        return [d for d in data if isinstance(d, dict) and d.get("key")]
    except Exception:
        return []


class _RowTable(QTableWidget):
    """最後一欄放每列自己的按鈕；列的身分（key）沒變就只更新文字，不重建按鈕。
    checkable=True：第一欄有勾選框（勾選狀態依 key 記住，更新不會清掉）；
    drag_mime：可以把有 payload 的列拖出去；accept_mime＋on_drop：接受別處拖進來的。"""

    def __init__(self, headers: Sequence[str], stretch_col: int, action_header: str = "操作",
                 checkable: bool = False, drag_mime: str = "", accept_mime: str = "",
                 on_drop: Optional[Callable[[List[Dict[str, str]]], None]] = None,
                 samples: Optional[Sequence[str]] = None, narrow_hide: Sequence[int] = (),
                 max_rows: int = 6):
        """samples：每欄最寬大概長怎樣（用來一次算好固定欄寬；不用「依內容自動算寬」，拖動分隔線才不會卡）。
        narrow_hide：面板變窄時先藏起來的次要欄位。max_rows：最多顯示幾列高，超過就捲動。"""
        cols = list(headers) + ([action_header] if action_header else [])
        super().__init__(0, len(cols))
        self.has_action = bool(action_header)
        self.checkable = checkable
        self.drag_mime, self.accept_mime, self.on_drop = drag_mime, accept_mime, on_drop
        self.narrow_hide = tuple(narrow_hide)
        self.max_rows = max_rows
        self.setHorizontalHeaderLabels(cols)
        self.verticalHeader().setVisible(False)
        vh = self.verticalHeader()
        vh.setSectionResizeMode(QHeaderView.Fixed)
        vh.setDefaultSectionSize(_ROW_H)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.ElideMiddle)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        hh = self.horizontalHeader()
        hh.setStretchLastSection(False)
        hh.setMinimumSectionSize(24)
        fm = self.fontMetrics()
        samples = list(samples or [])
        for i, title in enumerate(cols):
            if i == stretch_col:
                hh.setSectionResizeMode(i, QHeaderView.Stretch)
                continue
            hh.setSectionResizeMode(i, QHeaderView.Fixed)
            sample = samples[i] if i < len(samples) and samples[i] else ""
            if i == len(cols) - 1 and self.has_action and not sample:
                sample = "⏹ 停止"
            w = max(fm.horizontalAdvance(title), fm.horizontalAdvance(sample)) + 22
            hh.resizeSection(i, w)
        self._keys: List[Any] = []
        self._payloads: List[Optional[Dict[str, str]]] = []
        self.buttons: List[Optional[QPushButton]] = []
        self.checked: Set[Any] = set()
        if drag_mime:
            self.setDragEnabled(True)
        if accept_mime:
            self.setAcceptDrops(True)
            self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDrop if (drag_mime or accept_mime)
                             else QAbstractItemView.NoDragDrop)
        self.setDropIndicatorShown(False)
        self.itemChanged.connect(self._on_item_changed)

    # ---------------------------------------------------- 版面
    def set_narrow(self, narrow: bool) -> None:
        for c in self.narrow_hide:
            if self.isColumnHidden(c) != narrow:
                self.setColumnHidden(c, narrow)

    def fit_height(self) -> None:
        """高度剛好容納資料列（最多 max_rows 列，再多就捲動），不留一大片空白。"""
        rows = max(1, min(self.rowCount(), self.max_rows))
        h = self.horizontalHeader().height() or _ROW_H
        want = h + rows * _ROW_H + 2 * self.frameWidth() + 2
        if self.height() != want or self.minimumHeight() != want:
            self.setFixedHeight(want)

    # ---------------------------------------------------- 勾選
    def _on_item_changed(self, it: QTableWidgetItem) -> None:
        if not self.checkable or it.column() != 0 or not (0 <= it.row() < len(self._keys)):
            return
        key = self._keys[it.row()]
        if it.checkState() == Qt.Checked:
            self.checked.add(key)
        else:
            self.checked.discard(key)

    def checked_payloads(self) -> List[Dict[str, str]]:
        return [p for k, p in zip(self._keys, self._payloads) if p and k in self.checked]

    def set_checked(self, row: int, on: bool) -> None:
        it = self.item(row, 0)
        if it is not None:
            it.setCheckState(Qt.Checked if on else Qt.Unchecked)

    # ---------------------------------------------------- 拖放
    def mimeData(self, items):
        rows = sorted({i.row() for i in items})
        payloads = [self._payloads[r] for r in rows if 0 <= r < len(self._payloads) and self._payloads[r]]
        return _encode(payloads, self.drag_mime or "application/x-empty")

    def mimeTypes(self):
        return [m for m in (self.drag_mime, self.accept_mime) if m]

    def supportedDropActions(self):
        return Qt.MoveAction | Qt.CopyAction

    def dragEnterEvent(self, ev):
        if self.accept_mime and ev.mimeData().hasFormat(self.accept_mime):
            ev.acceptProposedAction()
        else:
            ev.ignore()

    def dragMoveEvent(self, ev):
        if self.accept_mime and ev.mimeData().hasFormat(self.accept_mime):
            ev.acceptProposedAction()
        else:
            ev.ignore()

    def dropEvent(self, ev):
        items = _decode(ev.mimeData(), self.accept_mime) if self.accept_mime else []
        if items and self.on_drop is not None:
            ev.acceptProposedAction()
            QTimer.singleShot(0, lambda: self.on_drop(items))
        else:
            ev.ignore()

    # ---------------------------------------------------- 更新
    def update_rows(self, rows: Sequence[dict]) -> None:
        """rows: {key, cells: [...], button: (文字, 可按, 動作, 樣式) 或 None, payload: {key,name} 或 None}"""
        keys = [r["key"] for r in rows]
        rebuild = keys != self._keys
        self.blockSignals(True)
        try:
            if rebuild:
                self.setRowCount(len(rows))
                self.buttons = [None] * len(rows)
                self._keys = keys
                self.checked &= set(keys)
            self._payloads = [r.get("payload") for r in rows]
            for r, row in enumerate(rows):
                for c, val in enumerate(row["cells"]):
                    it = self.item(r, c)
                    txt = str(val)
                    if it is None:
                        it = QTableWidgetItem(txt)
                        self.setItem(r, c, it)
                    elif it.text() != txt:
                        it.setText(txt)
                    it.setToolTip(txt)
                    if c == 0 and self.checkable:
                        if row.get("payload"):
                            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                            want = Qt.Checked if row["key"] in self.checked else Qt.Unchecked
                            # 沒設定過勾選狀態時 Qt 不會畫出勾選框，所以第一次一定要設
                            if it.data(Qt.CheckStateRole) is None or it.checkState() != want:
                                it.setCheckState(want)
                        else:
                            it.setFlags(it.flags() & ~Qt.ItemIsUserCheckable)
                            it.setData(Qt.CheckStateRole, None)
                if not self.has_action:
                    continue
                spec = row.get("button")
                col = len(row["cells"])
                if spec is None:
                    if self.buttons[r] is not None:
                        self.removeCellWidget(r, col)
                        self.buttons[r] = None
                    continue
                text, enabled, action, qss = spec
                btn = self.buttons[r]
                if btn is None:
                    btn = QPushButton(text)
                    btn.setStyleSheet(qss)
                    btn.setCursor(Qt.PointingHandCursor)
                    holder = QWidget()             # 外面包一層留邊，按鈕不會貼滿整格
                    hl = QHBoxLayout(holder)
                    hl.setContentsMargins(3, 2, 3, 2)
                    hl.addWidget(btn)
                    self.setCellWidget(r, col, holder)
                    self.buttons[r] = btn
                else:
                    try:
                        btn.clicked.disconnect()
                    except Exception:
                        pass
                    if btn.text() != text:
                        btn.setText(text)
                btn.clicked.connect(lambda _=False, fn=action: fn())
                btn.setEnabled(enabled)
        finally:
            self.blockSignals(False)


class _NeverScanList(QListWidget):
    """「🚫 永遠不掃」名單：可勾選、可接受從學軟體清單拖進來，也可以拖回去。"""

    def __init__(self, on_drop_in: Callable[[List[Dict[str, str]]], None]):
        super().__init__()
        self.on_drop_in = on_drop_in
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDropIndicatorShown(False)
        self.setUniformItemSizes(True)
        self.setTextElideMode(Qt.ElideMiddle)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._keys: List[str] = []
        self.checked: Set[str] = set()
        self.itemChanged.connect(self._on_changed)
        self.setToolTip("把左邊的軟體拖到這裡＝永遠不掃描、不學它；拖回左邊＝移出名單")

    def _on_changed(self, it: QListWidgetItem) -> None:
        key = it.data(Qt.UserRole)
        if it.checkState() == Qt.Checked:
            self.checked.add(key)
        else:
            self.checked.discard(key)

    def set_items(self, items: List[Dict[str, str]]) -> None:
        keys = [i["key"] for i in items]
        if keys == self._keys:
            return
        self.blockSignals(True)
        try:
            self.clear()
            self._keys = keys
            self.checked &= set(keys)
            for i in items:
                it = QListWidgetItem(f"🚫 {i.get('name') or i['key']}")
                it.setToolTip(str(i.get("name") or i["key"]))
                it.setData(Qt.UserRole, i["key"])
                it.setData(Qt.UserRole + 1, i.get("name") or i["key"])
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if i["key"] in self.checked else Qt.Unchecked)
                self.addItem(it)
        finally:
            self.blockSignals(False)

    def checked_keys(self) -> List[str]:
        return [k for k in self._keys if k in self.checked]

    def fit_height(self, max_rows: int = 8) -> None:
        rows = max(1, min(self.count(), max_rows))
        rh = self.sizeHintForRow(0) if self.count() else _ROW_H
        want = rows * max(rh, 20) + 2 * self.frameWidth() + 4
        if self.height() != want:
            self.setFixedHeight(want)

    def mimeData(self, items):
        return _encode([{"key": i.data(Qt.UserRole), "name": i.data(Qt.UserRole + 1)} for i in items], MIME_NEVER)

    def mimeTypes(self):
        return [MIME_NEVER, MIME_LEARN]

    def supportedDropActions(self):
        return Qt.MoveAction | Qt.CopyAction

    def dragEnterEvent(self, ev):
        ev.acceptProposedAction() if ev.mimeData().hasFormat(MIME_LEARN) else ev.ignore()

    def dragMoveEvent(self, ev):
        ev.acceptProposedAction() if ev.mimeData().hasFormat(MIME_LEARN) else ev.ignore()

    def dropEvent(self, ev):
        items = _decode(ev.mimeData(), MIME_LEARN)
        if items:
            ev.acceptProposedAction()
            QTimer.singleShot(0, lambda: self.on_drop_in(items))
        else:
            ev.ignore()


class AiActivityPanel(QWidget):
    def __init__(self, main_window=None, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self._apps: List[dict] = []
        self._pending_msg = ""      # 背景工作回來的訊息，下次更新時顯示（不跨執行緒動介面）
        self._narrow: Optional[bool] = None
        self._side: Optional[bool] = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # 內容放在可上下捲動的區域：面板矮的時候往下捲，不會把每個表格擠扁；左右不捲（欄位自己縮）
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setMinimumWidth(300)
        self.scroll.setWidget(body)
        outer.addWidget(self.scroll)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        # 🛑 一鍵全部停止
        self.btn_stop_all = QPushButton("🛑 一鍵全部停止")
        self.btn_stop_all.setStyleSheet(_BIG_STOP_QSS)
        self.btn_stop_all.setToolTip("停止學軟體（並暫停之後的自動學習）、每一個執行中的指令／腳本、正在跑的對話回合。\n"
                                     "不會關掉 AI 開的軟體視窗（裡面可能有您沒存的東西）。")
        self.btn_stop_all.clicked.connect(self._stop_all)
        lay.addWidget(self.btn_stop_all)

        # 🧠 學軟體 ＋ 🚫 永遠不掃
        row = QHBoxLayout()
        row.addWidget(QLabel("<b>🧠 學軟體</b>"), stretch=1)
        self.btn_learning = QPushButton("⏸ 暫停自動學軟體")
        self.btn_learning.setToolTip("暫停：之後不再自動學軟體；繼續：恢復閒置時自動學")
        self.btn_learning.clicked.connect(self._toggle_auto_learning)
        row.addWidget(self.btn_learning)
        lay.addLayout(row)
        self.lbl_learning = QLabel("目前沒有在學軟體")
        self.lbl_learning.setWordWrap(True)
        lay.addWidget(self.lbl_learning)

        # 寬的時候左右並排，窄的時候上下排（拖動分隔線時自動切換）
        self.two = QBoxLayout(QBoxLayout.LeftToRight)
        self.two.setSpacing(8)
        left_w = QWidget()
        left = QVBoxLayout(left_w)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(4)
        self.table_learning = _RowTable(["軟體", "狀態"], 0, checkable=True,
                                        drag_mime=MIME_LEARN, accept_mime=MIME_NEVER,
                                        on_drop=lambda items: self._remove_never([i["key"] for i in items]),
                                        samples=["", "待實測", "⏹ 停止"], max_rows=8)
        self.table_learning.setToolTip("可勾選、可拖到「🚫 永遠不掃」")
        left.addWidget(self.table_learning)
        self.lbl_learning_empty = _empty_label("待實測清單是空的")
        left.addWidget(self.lbl_learning_empty)
        self.btn_to_never = QPushButton("➡ 移到永遠不掃")
        self.btn_to_never.setToolTip("把左邊勾選的軟體放進「永遠不掃」（也可以直接拖過去）")
        self.btn_to_never.clicked.connect(self._move_checked_to_never)
        left.addWidget(self.btn_to_never)
        left.addStretch(1)
        self.two.addWidget(left_w, 3)

        right_w = QWidget()
        right = QVBoxLayout(right_w)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(4)
        lbl_never = QLabel("<b>🚫 永遠不掃</b>")
        lbl_never.setToolTip("拖進來或勾選後按「➡」＝永遠不掃描、不學；拖回去或勾選按「⬅」＝移出")
        right.addWidget(lbl_never)
        self.list_never = _NeverScanList(self._add_never)
        right.addWidget(self.list_never)
        self.lbl_never_empty = _empty_label("還沒有。把軟體拖到這裡就永遠不學它")
        self.lbl_never_empty.setAcceptDrops(False)
        right.addWidget(self.lbl_never_empty)
        nrow = QHBoxLayout()
        nrow.setSpacing(4)
        self.btn_from_never = QPushButton("⬅ 移出")
        self.btn_from_never.setToolTip("把右邊勾選的軟體移出「永遠不掃」（也可以直接拖回左邊）")
        self.btn_from_never.clicked.connect(lambda: self._remove_never(self.list_never.checked_keys()))
        self.btn_learn_once = QPushButton("▶ 學一次")
        self.btn_learn_once.setToolTip("您親自要求：現在學一次勾選的軟體（會先問您同意）。\n"
                                       "學完它還是留在「永遠不掃」，背景不會自己再學。")
        self.btn_learn_once.clicked.connect(self._learn_checked_once)
        self.btn_add_other = QPushButton("＋ 加入…")
        self.btn_add_other.setToolTip("從 Syntra 認識的軟體裡挑一個放進永遠不掃")
        self.btn_add_other.clicked.connect(self._pick_other_app)
        nrow.addWidget(self.btn_from_never, 1)
        nrow.addWidget(self.btn_learn_once, 1)
        nrow.addWidget(self.btn_add_other, 1)
        right.addLayout(nrow)
        right.addStretch(1)          # 並排時靠上對齊，標題不會飄到中間
        self.two.addWidget(right_w, 2)
        lay.addLayout(self.two)

        # 🖥️ AI 開啟的軟體
        lbl_apps = QLabel("<b>🖥️ AI 開啟的軟體</b>")
        lbl_apps.setToolTip("本次執行期間 AI 開過的軟體；雙擊一列切到那個視窗")
        lay.addWidget(lbl_apps)
        self.table_apps = _RowTable(["軟體", "時間", "原因", "狀態"], 2,
                                    samples=["記事本 Notepad", "00:00:00", "", "已關閉", "⏹ 關閉"],
                                    narrow_hide=(1, 3))     # 窄時藏時間、狀態（有「關閉」鈕＝還開著）
        self.table_apps.cellDoubleClicked.connect(self._focus_app)
        lay.addWidget(self.table_apps)
        self.lbl_apps_empty = _empty_label("AI 還沒有開過軟體")
        lay.addWidget(self.lbl_apps_empty)

        # ⚙️ 執行中的指令／腳本
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("<b>⚙️ 執行中的指令／腳本</b>"), stretch=1)
        self.btn_kill_cmds = QPushButton("⏹ 中止全部")
        self.btn_kill_cmds.setObjectName("dangerBtn")
        self.btn_kill_cmds.clicked.connect(self._kill_commands)
        row2.addWidget(self.btn_kill_cmds)
        lay.addLayout(row2)
        self.table_running = _RowTable(["類型", "指令", "執行者", "已執行", "PID"], 1,
                                       samples=["代理終端", "", "主代理", "59 分 59 秒", "000000"],
                                       narrow_hide=(0, 2, 4))   # 窄時只留指令、已執行、停止
        lay.addWidget(self.table_running)
        self.lbl_running_empty = _empty_label("目前沒有執行中的指令")
        lay.addWidget(self.lbl_running_empty)

        # 🕘 最近結束
        lay.addWidget(QLabel("<b>🕘 最近結束的指令</b>"))
        self.table_recent = _RowTable(["結束", "類型", "指令", "結果", "花費"], 2, action_header="",
                                      samples=["00:00:00", "代理終端", "", "已由您停止", "59 分 59 秒"],
                                      narrow_hide=(1, 4), max_rows=5)
        lay.addWidget(self.table_recent)
        self.lbl_recent_empty = _empty_label("還沒有結束的指令")
        lay.addWidget(self.lbl_recent_empty)

        self.lbl_msg = QLabel("")
        self.lbl_msg.setWordWrap(True)
        self.lbl_msg.setStyleSheet("color:#38bdf8; font-size:11.5px;")
        lay.addWidget(self.lbl_msg)
        lay.addStretch(1)

        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self.refresh)

    # ------------------------------------------------------------ 更新
    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        self.refresh()
        self._timer.start()

    def hideEvent(self, ev) -> None:
        super().hideEvent(ev)
        self._timer.stop()

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._apply_width(self.width())

    def _apply_width(self, w: int) -> None:
        """只在跨過門檻時才改版面（拖動分隔線時不會每一下都重排）。"""
        side = w >= SIDE_BY_SIDE_W
        if side != self._side:
            self._side = side
            self.two.setDirection(QBoxLayout.LeftToRight if side else QBoxLayout.TopToBottom)
        narrow = w < NARROW_W
        if narrow != self._narrow:
            self._narrow = narrow
            for t in (self.table_apps, self.table_running, self.table_recent):
                t.set_narrow(narrow)

    @staticmethod
    def _show_table(table: "_RowTable", empty: QLabel) -> None:
        has = table.rowCount() > 0
        table.setVisible(has)
        empty.setVisible(not has)
        if has:
            table.fit_height()

    def refresh(self) -> None:
        try:
            from core import ai_activity
            snap = ai_activity.snapshot()
        except Exception as e:  # noqa: BLE001
            self.lbl_msg.setText(f"讀取 AI 活動失敗：{e}")
            return
        self.setUpdatesEnabled(False)       # 一次改完再畫，避免更新到一半閃爍
        try:
            self._refresh_all(snap)
        finally:
            self.setUpdatesEnabled(True)

    def _refresh_all(self, snap: dict) -> None:
        now = time.time()
        self._refresh_learning(snap.get("learning") or {}, now)

        self._apps = snap.get("apps") or []
        rows = []
        for i, a in enumerate(self._apps):
            alive = a.get("alive")
            state = "開著" if alive else ("已關閉" if alive is False else "—")
            btn = (("⏹ 關閉", True, self._mk(self._close_app, a), _BTN_QSS) if alive else None)
            rows.append({"key": (a.get("ts"), a.get("hwnd"), i),
                         "cells": [a.get("name"), _hms(a.get("ts")), a.get("source"), state], "button": btn})
        self.table_apps.update_rows(rows)

        running = snap.get("running") or []
        rows = []
        for c in running:
            stopping = bool(c.get("stopping"))
            btn = (("停止中…" if stopping else "⏹ 停止"), (not stopping) and bool(c.get("stoppable")),
                   self._mk(self._stop_command, c), _BTN_QSS)
            rows.append({"key": c.get("id"),
                         "cells": [c.get("kind"), c.get("command"), c.get("by") or "主代理",
                                   _dur(now - c.get("started", now)), c.get("pid") or ""], "button": btn})
        self.table_running.update_rows(rows)
        self.btn_kill_cmds.setEnabled(bool(running))

        rows = []
        for c in snap.get("recent") or []:
            if c.get("stopped_by_user"):
                result = "已由您停止"
            else:
                result = "成功" if c.get("exit_code") == 0 else f"結束碼 {c.get('exit_code')}"
            rows.append({"key": c.get("id"),
                         "cells": [_hms(c.get("ended")), c.get("kind"), c.get("command"), result,
                                   _dur((c.get("ended") or now) - c.get("started", now))]})
        self.table_recent.update_rows(rows)
        self._show_table(self.table_apps, self.lbl_apps_empty)
        self._show_table(self.table_running, self.lbl_running_empty)
        self._show_table(self.table_recent, self.lbl_recent_empty)

    def _refresh_learning(self, lr: dict, now: float) -> None:
        active, stopping, paused = bool(lr.get("active")), bool(lr.get("stopping")), bool(lr.get("auto_paused"))
        if active:
            step = lr.get("step") or ""
            self.lbl_learning.setText(f"已進行 {_dur(now - (lr.get('since') or now))}"
                                      + (f"｜正在：{step}" if step else "")
                                      + ("；自動學軟體已暫停" if paused else ""))
        else:
            self.lbl_learning.setText("⏸ 自動學軟體已暫停" if paused
                                      else (f"⏳ {lr['waiting']}" if lr.get("waiting") else "目前沒有在學軟體"))
        self.btn_learning.setText("▶ 繼續自動學軟體" if paused else "⏸ 暫停自動學軟體")
        rows = []
        if active:
            pay = {"key": lr["key"], "name": lr.get("name") or lr["key"]} if lr.get("key") else None
            rows.append({"key": "__active__", "payload": pay,
                         "cells": [f"🟢 {lr.get('name') or lr.get('what') or '學軟體'}",
                                   "停止中…" if stopping else ("實測中" if "實測" in (lr.get("what") or "") else "學習中")],
                         "button": ("停止中…" if stopping else "⏹ 停止", not stopping, self._stop_learning, _BTN_QSS)})
        for q in lr.get("queue") or []:
            name = q.get("name") if isinstance(q, dict) else str(q)
            key = q.get("key") if isinstance(q, dict) else str(q)
            rows.append({"key": ("q", key), "payload": {"key": key, "name": name},
                         "cells": [f"⏳ {name}", "待實測"],
                         "button": ("移出", True, self._mk(self._drop_queue_item, key, name), _BTN_SOFT_QSS)})
        self.table_learning.update_rows(rows)
        self._show_table(self.table_learning, self.lbl_learning_empty)
        never = lr.get("never_scan") or []
        self.list_never.set_items(never)
        self.list_never.setVisible(bool(never))
        self.lbl_never_empty.setVisible(not never)
        if never:
            self.list_never.fit_height()
        self.btn_to_never.setEnabled(any(p for p in self.table_learning._payloads))
        self.btn_from_never.setEnabled(bool(never))
        self.btn_learn_once.setEnabled(bool(never))
        if self._pending_msg:
            self.lbl_msg.setText(self._pending_msg)
            self._pending_msg = ""

    # ------------------------------------------------------------ 動作
    @staticmethod
    def _mk(fn: Callable, *args) -> Callable[[], None]:
        return lambda: fn(*args)

    def _say(self, msg: str) -> None:
        self.lbl_msg.setText(msg)
        # 等這次點擊處理完再更新：更新可能刪掉剛按的那顆按鈕，在它自己的點擊處理中刪會讓 Qt 當掉
        QTimer.singleShot(0, self.refresh)

    def _stop_all(self) -> None:
        from core import ai_activity
        res = ai_activity.stop_everything(pause_learning=True)
        msg = res.get("message", "")
        mw = self.main_window
        if mw is not None and hasattr(mw, "_abort_running_work"):
            try:
                n = int(mw._abort_running_work() or 0)
                if n:
                    msg += f"另中斷 {n} 個進行中的對話／背景指令。"
            except Exception:
                pass
        self._say(msg)

    def _stop_learning(self) -> None:
        try:
            from core import app_auto_mapper
            res = app_auto_mapper.request_learning_stop(pause_auto=True)
            self._say(res.get("message", ""))
        except Exception as e:  # noqa: BLE001
            self._say(f"停止失敗：{e}")

    def _toggle_auto_learning(self) -> None:
        try:
            from core import app_auto_mapper
            if app_auto_mapper.auto_learning_paused():
                res = app_auto_mapper.resume_auto_learning()
                mw = self.main_window
                if mw is not None and hasattr(mw, "_tick_idle_app_test"):
                    QTimer.singleShot(3000, mw._tick_idle_app_test)
            else:
                res = app_auto_mapper.request_learning_stop(pause_auto=True)
            self._say(res.get("message", ""))
        except Exception as e:  # noqa: BLE001
            self._say(f"操作失敗：{e}")

    def _drop_queue_item(self, key: str, name: str) -> None:
        try:
            from core import app_auto_mapper
            rem = app_auto_mapper._drop_from_test_queue(key)
            self._say(f"已把「{name}」移出待實測清單（還剩 {rem} 個）。這次不學；要永遠不學請移到右邊「永遠不掃」。")
        except Exception as e:  # noqa: BLE001
            self._say(f"移出失敗：{e}")

    def _add_never(self, items: List[Dict[str, str]]) -> None:
        from core import app_auto_mapper
        res = app_auto_mapper.add_never_scan(items)
        self.table_learning.checked -= {"__active__"} | {("q", i["key"]) for i in items}
        self._say(res.get("message", ""))

    def _move_checked_to_never(self) -> None:
        items = self.table_learning.checked_payloads()
        if not items:
            self._say("請先勾選左邊要永遠不掃的軟體（或直接拖到右邊）。")
            return
        self._add_never(items)

    def _remove_never(self, keys: List[str]) -> None:
        if not keys:
            self._say("請先勾選右邊名單裡要移出的軟體（或直接拖回左邊）。")
            return
        from core import app_auto_mapper
        res = app_auto_mapper.remove_never_scan(keys)
        self.list_never.checked -= set(keys)
        self._say(res.get("message", ""))

    def _learn_checked_once(self) -> None:
        """使用者親自要求學「永遠不掃」裡的軟體：走單一軟體流程（照樣先問同意），名單不變。"""
        keys = self.list_never.checked_keys()
        if not keys:
            self._say("請先勾選右邊名單裡要學的軟體。")
            return
        mw = self.main_window
        brain = getattr(mw, "agent_brain", None) or getattr(mw, "brain", None)
        worker = getattr(mw, "async_worker", None)
        if brain is None or worker is None:
            self._say("Syntra 還沒準備好，請稍後再試。")
            return
        from core import app_auto_mapper
        names = {i["key"]: i["name"] for i in app_auto_mapper.never_scan_list()}
        for k in keys[:3]:
            name = names.get(k) or k

            def _done(fut, name=name):
                try:
                    res = fut.result()
                    note = res.get("note") or res.get("message") or ("完成" if res.get("ok") else res.get("error", ""))
                    self._pending_msg = f"「{name}」：{note}"
                except Exception as e:  # noqa: BLE001
                    self._pending_msg = f"「{name}」學習失敗：{e}"
            fut = worker.submit(app_auto_mapper.run_discovery_and_mapping_flow(brain, mode="single", target_app=name))
            try:
                fut.add_done_callback(_done)
            except Exception:
                pass
        self.list_never.checked -= set(keys)
        self._say(f"已開始學：{'、'.join(names.get(k) or k for k in keys[:3])}"
                  + ("（一次最多 3 個）" if len(keys) > 3 else "") + "。學完仍留在永遠不掃。")

    def _pick_other_app(self) -> None:
        try:
            from core import app_auto_mapper
            never = {i["key"] for i in app_auto_mapper.never_scan_list()}
            profs = app_auto_mapper.load_profiles()
            choices = sorted(((str(p.get("name") or k), k) for k, p in profs.items() if k not in never),
                             key=lambda x: x[0].lower())
        except Exception as e:  # noqa: BLE001
            self._say(f"讀取軟體清單失敗：{e}")
            return
        if not choices:
            self._say("目前沒有其他 Syntra 認識的軟體可以加入。")
            return
        labels = [f"{n}（{k}）" for n, k in choices]
        label, ok = QInputDialog.getItem(self, "加入永遠不掃", "選擇要永遠不掃描、不學的軟體：", labels, 0, False)
        if ok and label in labels:
            n, k = choices[labels.index(label)]
            self._add_never([{"key": k, "name": n}])

    def _stop_command(self, cmd: dict) -> None:
        from core import ai_activity
        self._say(ai_activity.stop_command(int(cmd.get("id") or 0)).get("message", ""))

    def _close_app(self, app: dict) -> None:
        from core import ai_activity
        self._say(ai_activity.close_app_window(int(app.get("hwnd") or 0)).get("message", ""))

    def _kill_commands(self) -> None:
        n = 0
        dc = getattr(self.main_window, "desktop_controller", None)
        if dc is not None:
            try:
                n += int(dc.kill_running_commands() or 0)
            except Exception:
                pass
        try:
            from core.agent_terminal import terminal_manager
            terminal_manager.interrupt_all()
        except Exception:
            pass
        self._say(f"已送出中止：{n} 個背景指令，代理終端已中斷。" if n else "已送出中止給代理終端。")

    def _focus_app(self, row: int, _col: int) -> None:
        if not (0 <= row < len(self._apps)):
            return
        hwnd = int(self._apps[row].get("hwnd") or 0)
        if not hwnd:
            self.lbl_msg.setText("這個軟體沒有記到視窗，無法切換。")
            return
        try:
            import win32con
            import win32gui
            if not win32gui.IsWindow(hwnd):
                self.lbl_msg.setText("這個視窗已經關閉了。")
                return
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)
        except Exception as e:  # noqa: BLE001
            self.lbl_msg.setText(f"切換視窗失敗：{e}")
