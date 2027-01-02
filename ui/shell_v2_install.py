# -*- coding: utf-8 -*-
"""把新版外殼（ui/shell_v2.py）裝到主視窗上。

只接線、不改原本功能：舊的元件與方法都還在，選單、右鍵、拖放、儲存都照舊。
- 最左側圖示列：對話、檔案、排程、快速執行、技能與 MCP、螢幕串流、設定、全部功能（☰）。
- 對話清單：依「釘選／今天／昨天／過去 7 天／更早」分組；可切回「永久／暫存」兩區。
- 代理卡片列：出錯、有新回覆的排最前面；放不下的收成「還有 N 個」，點了開總覽。
- 檢視方式：聚焦／並排／畫布／總覽／待處理（輪播）。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QObject, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QStackedWidget, QHBoxLayout, QLabel, QListWidget, QMenu, QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from ui import shell_v2 as sv


def _tab_index_containing(tabs, child) -> int:
    if child is None:
        return -1
    for i in range(tabs.count()):
        w = tabs.widget(i)
        if w is child or w.isAncestorOf(child):
            return i
    return -1


def _tab_index_by_text(tabs, *words: str) -> int:
    for i in range(tabs.count()):
        txt = tabs.tabText(i)
        if any(w.lower() in txt.lower() for w in words):
            return i
    return -1


def install_shell_v2(win) -> None:
    try:   # 全程式按鈕防連點（連點兩下不會做兩次）
        from PySide6.QtWidgets import QApplication
        from ui import click_guard
        click_guard.install(QApplication.instance())
    except Exception:
        pass
    if getattr(win, "_shell_v2_installed", False):
        return
    win._shell_v2_installed = True
    _install_merge_panels(win)
    _install_rail(win)
    _install_conversation_list(win)
    _install_views(win)
    _install_agent_strip(win)
    QTimer.singleShot(150, lambda: _install_plus_panel(win))   # 等「＋」原本的選單裝好再換掉
    _install_command_palette(win)
    _install_undo_close(win)
    _install_empty_state(win)
    try:   # 自動更新：背景檢查／下載，好了才在圖示列出現「更新」
        from ui import update_ui
        update_ui.install(win)
    except Exception:
        pass
    QTimer.singleShot(1500, lambda: _maybe_start_tour(win))


# ───────────── 圖示列 ─────────────

def _install_rail(win) -> None:
    st = win.sidebar_tabs
    win._shell_left_pages = {
        "chat": _tab_index_containing(st, getattr(win, "history_search", None)),
        "files": _tab_index_containing(st, getattr(win, "tree_workspace", None)),
        "schedule": _tab_index_containing(st, getattr(win, "list_schedules", None)),
        "quick": _tab_index_containing(st, getattr(win, "btn_q1", None)),
    }
    # 面板頁（原本藏在下拉選單裡）
    right = {}
    for key, words in (("stream", ("串流", "監督", "Stream")), ("skills", ("MCP", "Skill", "技能")),
                       ("web", ("上網", "通報")), ("security", ("沙箱", "安全", "Security")),
                       ("google", ("Google", "習慣")), ("activity", ("活動", "Activity"))):
        idx = _tab_index_by_text(win.tabs, *words)
        if idx >= 0 and idx not in right.values():
            right[key] = idx
    win._shell_right_pages = right
    L = win._shell_left_pages
    # 圖示列依用途合併：同一類的頁面放在同一顆按鈕，面板上方用小分頁切換（不再一頁一顆）
    groups = [
        ("chat", "chat", "對話", [("left", L.get("chat"), "對話")]),
        ("files", "folder", "檔案", [("left", L.get("files"), "檔案")]),
        ("auto", "clock", "自動化：排程、快速執行", [("left", L.get("schedule"), "排程"), ("left", L.get("quick"), "快速執行")]),
        ("watch", "monitor", "監看：螢幕、AI 活動、上網通報",
         [("right", right.get("stream"), "螢幕"), ("right", right.get("activity"), "AI 活動"), ("right", right.get("web"), "上網通報")]),
        ("connect", "puzzle", "連接：技能與 MCP、Google 與習慣",
         [("right", right.get("skills"), "技能與 MCP"), ("right", right.get("google"), "Google 與習慣")]),
        ("security", "shield", "安全與沙箱", [("right", right.get("security"), "安全與沙箱")]),
    ]
    win._shell_groups = {}
    top = []
    for key, icon, tip, pages in groups:
        pages = [pg for pg in pages if pg[1] is not None and pg[1] >= 0]
        if pages:
            win._shell_groups[key] = pages
            top.append((key, icon, tip))
    bottom = [("menu", "menu", "更多（Ctrl+K 搜尋任何功能）"), ("settings", "settings", "設定")]
    rail = sv.IconRail(top, bottom)
    win.icon_rail = rail
    rail.clicked.connect(lambda key: _on_rail(win, key))

    old = win.takeCentralWidget()
    host = QWidget()
    lay = QHBoxLayout(host)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)
    lay.addWidget(rail)
    lay.addWidget(old, 1)
    win.setCentralWidget(host)

    # 圖示列取代：側欄的標誌列、頁面下拉選單、左下角重複的按鈕、頂端的 ☰ 與「側欄」開關
    sel = getattr(st, "selector", None)
    if sel is not None:
        sel.hide()
    for name in ("btn_sidebar_settings", "btn_manage_api", "btn_manage_dlc", "btn_hamburger", "btn_toggle_left"):
        w = getattr(win, name, None)
        if w is not None:
            w.hide()
    try:  # 品牌列（第一個 layout item）
        sb_lay = getattr(win, "_sidebar_page", win.sidebar_widget).layout()
        from ui.layout_tools import sub_layouts, widgets_in
        first = next((x for x in sub_layouts(sb_lay) if sb_lay.indexOf(x) == 0), None)
        for w in (widgets_in(first) if first is not None else []):
            w.hide()
    except Exception:
        pass
    _install_panel_header(win)
    _clean_old_controls(win)
    _sync_rail(win)
    st.currentChanged.connect(lambda *_: _sync_rail(win))
    win.tabs.currentChanged.connect(lambda *_: _sync_rail(win))


def _strip_emoji(text: str) -> str:
    """去掉開頭的 emoji／符號；任何語言的文字（中日韓、拉丁…）都保留"""
    i = 0
    while i < len(text) and not text[i].isalnum() and text[i] not in "(（[":
        i += 1
    return text[i:].strip() or text


def _install_panel_header(win) -> None:
    """面板頂端：「群組標題＋小分頁＋收起」；同一類的頁面在這裡切換（取代原本的下拉選單）"""
    sel = getattr(win.tabs, "selector", None)
    if sel is not None:
        sel.hide()
    win._shell_segbars = []
    titles = {"chat": "對話", "files": "檔案", "auto": "自動化", "watch": "監看", "connect": "連接", "security": "安全"}
    for side, host_w in (("left", getattr(win, "_sidebar_page", win.sidebar_widget)), ("right", win.right_widget)):
        lay = host_w.layout()
        if lay is None:
            continue
        head = QWidget()
        hv = QVBoxLayout(head)
        hv.setContentsMargins(2, 0, 0, 6)
        hv.setSpacing(6)
        row = QHBoxLayout()
        title = QLabel()
        title.setStyleSheet(f"color: {sv.TEXT}; font-size: 15px; font-weight: 600; background: transparent;")
        row.addWidget(title, 1)
        close = QPushButton(" 收起")
        close.setIcon(sv.make_icon("chev-left", sv.TEXT2, 18))
        close.setIconSize(QSize(18, 18))
        close.setFixedHeight(32)
        close.setToolTip("收起這一欄（Ctrl+B）；要再打開就點左邊圖示列")
        close.setAccessibleName("收起面板")
        close.setCursor(Qt.PointingHandCursor)
        close.setStyleSheet(f"QPushButton {{ background: {sv.SURF2}; color: {sv.TEXT2}; border: 1px solid {sv.HAIR};"
                            f" border-radius: 8px; font-size: 13px; padding: 0 10px 0 6px; }}"
                            f"QPushButton:hover {{ background: {sv.SURF}; color: {sv.TEXT}; border-color: {sv.ACCENT}; }}")
        close.clicked.connect(lambda _=False, sd=side: (win._set_side_panel_visible(sd, False), _sync_rail(win)))
        row.addWidget(close)
        hv.addLayout(row)
        segw = QWidget()
        seg = QHBoxLayout(segw)
        seg.setContentsMargins(0, 0, 0, 0)
        seg.setSpacing(4)
        hv.addWidget(segw)
        insert_at = lay.indexOf(sel) if (side == "right" and sel is not None and lay.indexOf(sel) >= 0) else 0
        lay.insertWidget(insert_at, head)

        def update(key, cur, side=side, head=head, title=title, seg=seg, segw=segw):
            if cur is None or cur[0] != side or not key:
                return
            title.setText(titles.get(key, ""))
            while seg.count():
                it = seg.takeAt(0)
                if it.widget():
                    it.widget().hide()      # 刪除會晚一點才發生，先藏起來才不會留下一條藍底
                    it.widget().deleteLater()
            pages = win._shell_groups.get(key, [])
            segw.setVisible(len(pages) > 1)
            if len(pages) > 1:
                for s_, i_, label in pages:
                    b = QPushButton(label)
                    b.setCheckable(True)
                    b.setChecked((s_, i_) == cur)
                    b.setCursor(Qt.PointingHandCursor)
                    b.setStyleSheet(
                        f"QPushButton {{ background: transparent; color: {sv.TEXT2}; border: 1px solid rgba(255,255,255,0.10);"
                        f" border-radius: 11px; padding: 4px 12px; font-size: 12px; }}"
                        f"QPushButton:hover {{ background: {sv.SURF2}; }}"
                        f"QPushButton:checked {{ background: {sv.ACCENT}; border-color: {sv.ACCENT}; color: white; }}")
                    b.clicked.connect(lambda _=False, a=s_, b2=i_: (_open_page(win, a, b2), _sync_rail(win)))
                    seg.addWidget(b)
                seg.addStretch(1)
        win._shell_segbars.append(update)


def _left_open(win) -> bool:
    return win.sidebar_widget.isVisibleTo(win) and win.main_splitter.sizes()[0] > 0


def _sidebar_on(win) -> bool:
    host = getattr(win, "_left_host", None)
    page = getattr(win, "_sidebar_page", win.sidebar_widget)
    return _left_open(win) and (host is None or host.currentWidget() is page)


def _sync_rail(win) -> None:
    cur = _current_page(win)
    key = _group_of(win, cur)
    if key:
        win.__dict__.setdefault("_shell_group_last", {})[key] = cur
    win.icon_rail.set_checked(key)
    if key:
        win._shell_last_group = key          # Ctrl+B 重新打開時回到這一類
    for seg in getattr(win, "_shell_segbars", []):
        seg(key, cur)


def _right_on(win) -> bool:
    host = getattr(win, "_left_host", None)
    if host is not None:
        return _left_open(win) and host.currentWidget() is win.right_widget
    return win.right_widget.isVisibleTo(win) and win.main_splitter.sizes()[2] > 0


def _current_page(win):
    """目前打開的面板頁：("left"|"right", index) 或 None"""
    if _sidebar_on(win):
        return ("left", win.sidebar_tabs.currentIndex())
    if _right_on(win):
        return ("right", win.tabs.currentIndex())
    return None


def _group_of(win, page):
    if page is None:
        return None
    for key, pages in getattr(win, "_shell_groups", {}).items():
        if any((side, idx) == page for side, idx, _ in pages):
            return key
    return None


def _open_page(win, side: str, idx: int) -> None:
    if side == "left":
        win.open_left_panel_page(idx)
    else:
        win.open_right_panel_page(idx)


def _on_rail(win, key: str) -> None:
    if key == "settings":
        win.open_settings_dialog(0)
    elif key == "menu":
        btn = win.icon_rail.buttons["menu"]
        win._hamburger_menu.exec(btn.mapToGlobal(btn.rect().topRight()))
    elif key in getattr(win, "_shell_groups", {}):
        cur = _current_page(win)
        if _group_of(win, cur) == key:                  # 再點一次同一顆：收起
            win._set_side_panel_visible("left" if cur[0] == "left" else "right", False)
        else:
            pages = win._shell_groups[key]
            last = getattr(win, "_shell_group_last", {}).get(key)
            side, idx = next(((s_, i_) for s_, i_, _ in pages if (s_, i_) == last), (pages[0][0], pages[0][1]))
            _open_page(win, side, idx)
    _sync_rail(win)


# ───────────── 對話清單 ─────────────

def _install_conversation_list(win) -> None:
    search = getattr(win, "history_search", None)
    if search is None:
        return
    page = search.parentWidget()
    lay = page.layout()
    search.setPlaceholderText("搜尋對話")
    conv = sv.ConversationList()
    win.conversation_list = conv
    conv.itemClicked.connect(lambda it: it.data(sv.ROLE_ID) and win.load_history_session(it.data(sv.ROLE_ID)))
    conv.setContextMenuPolicy(Qt.CustomContextMenu)

    def ctx(pos):
        it = conv.itemAt(pos)
        if it is None or not it.data(sv.ROLE_ID):
            return
        win._show_history_context_menu(pos, conv, it.data(sv.ROLE_CAT) or "temp")
    conv.customContextMenuRequested.connect(ctx)

    # 舊的「永久／暫存」兩區：收起來，用切換鈕叫出（拖曳到永久區要在這個檢視）
    old_widgets = []
    from ui.layout_tools import widgets_in
    for w in widgets_in(lay):
        if w is not search:
            old_widgets.append(w)
    toggle = QPushButton("依保存區顯示")
    toggle.setCheckable(True)
    toggle.setCursor(Qt.PointingHandCursor)
    toggle.setToolTip("切換：依日期分組 ↔ 永久保存區／暫存區（可拖曳保存）")
    toggle.setStyleSheet(f"QPushButton {{ background: transparent; color: {sv.MUTED}; border: none; text-align: right;"
                         f" padding: 2px 4px; font-size: 12px; }} QPushButton:hover {{ color: {sv.TEXT}; }}"
                         f"QPushButton:checked {{ color: {sv.ACCENT}; }}")

    def apply_mode(on: bool):
        conv.setVisible(not on)
        for w in old_widgets:
            w.setVisible(on)
        toggle.setText("依日期分組" if on else "依保存區顯示")
    toggle.toggled.connect(apply_mode)
    idx = lay.indexOf(search)
    lay.insertWidget(idx + 1, toggle, 0, Qt.AlignRight)
    lay.insertWidget(idx + 2, conv, 1)
    apply_mode(False)

    orig_reload = win.reload_history_lists
    finder = _ConversationFinder(win, conv, search)
    win.conversation_finder = finder
    search.setPlaceholderText("搜尋對話（標題或內容）")
    search.setToolTip("輸入關鍵字搜尋所有對話的標題和內容；多個關鍵字用空白隔開")

    def reload_all():
        orig_reload()
        try:
            if search.text().strip():
                finder.run_now()
            else:
                conv.populate(sv.group_sessions(win.history_manager.list_sessions()),
                              getattr(win, "current_session_id", None))
        except Exception as e:
            print(f"[shell_v2] 對話清單更新失敗：{e}")
    win.reload_history_lists = reload_all
    finder.show_all = lambda: conv.populate(sv.group_sessions(win.history_manager.list_sessions()),
                                            getattr(win, "current_session_id", None))
    search.textChanged.connect(finder.on_text)
    reload_all()


class _ConversationFinder(QObject):
    """打字後 0.25 秒在背景搜尋標題和內容；結果回到介面執行緒顯示。打新字會取消舊的搜尋。"""

    done = Signal(int, str, list)

    def __init__(self, win, conv, search):
        super().__init__(conv)
        self.win, self.conv, self.search = win, conv, search
        self.show_all = lambda: None
        self._gen = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.run_now)
        self.done.connect(self._on_done)
        from ui.busy import Spinner
        self.spinner = Spinner(14, parent=search)       # 在搜尋框右邊轉：內容還在找
        self.spinner.setToolTip("正在搜尋對話內容…")
        self.spinner.hide()
        search.installEventFilter(self)

    def eventFilter(self, obj, ev):  # noqa: N802
        from PySide6.QtCore import QEvent
        if obj is self.search and ev.type() == QEvent.Resize:
            self._place_spinner()
        return False

    def _place_spinner(self):
        s = self.search
        self.spinner.move(s.width() - 46, max(0, (s.height() - self.spinner.height()) // 2))

    def _busy(self, on: bool):
        if on:
            self._place_spinner()
            self.spinner.show()
            self.spinner.raise_()
        else:
            self.spinner.hide()

    def on_text(self, text: str) -> None:
        self._gen += 1
        if not (text or "").strip():
            self._timer.stop()
            self._busy(False)
            self.show_all()
            return
        self.conv.apply_filter(text)          # 先用標題立刻過濾，內容結果稍後補上
        self._busy(True)
        self._timer.start()

    def run_now(self) -> None:
        import threading
        from core import conversation_search as cs
        q = self.search.text()
        if not q.strip():
            self._busy(False)
            self.show_all()
            return
        self._busy(True)
        self._gen += 1
        gen = self._gen
        hm = self.win.history_manager
        try:
            data = hm.list_sessions()
        except Exception:
            data = {}
        sessions = [s for k in ("permanent", "temp") for s in (data.get(k) or [])]

        def work():
            try:
                res = cs.search(q, sessions, hm.storage_dir, should_stop=lambda: gen != self._gen,
                                path_for=getattr(hm, "_get_session_path", None))
            except Exception as e:
                print(f"[shell_v2] 對話搜尋失敗：{e}")
                res = []
            if gen == self._gen:
                self.done.emit(gen, q, res)
        threading.Thread(target=work, daemon=True, name="conv-search").start()

    def _on_done(self, gen: int, q: str, res: list) -> None:
        if gen != self._gen or q != self.search.text():
            return
        self._busy(False)
        self.conv.show_results(q, res, getattr(self.win, "current_session_id", None))


# ───────────── 檢視：總覽、待處理輪播 ─────────────

def _visible_slots(win) -> Dict[str, Any]:
    return {a: s for a, s in win.agent_slots.items() if not getattr(s, "pending_close", False)}


def _agent_rows(win) -> List[Dict[str, Any]]:
    rows = []
    slots = _visible_slots(win)
    for aid in sv.order_by_attention(list(slots), slots):
        slot = slots[aid]
        try:
            model = win._team_model_label(aid) if hasattr(win, "_team_model_label") else ""
        except Exception:
            model = ""
        state = sv.agent_state(slot)
        rows.append({"id": aid, "name": win._agent_display_name(aid), "state": state,
                     "preview": sv.last_preview(slot), "model": model or "跟隨全域設定",
                     "inbox": bool(getattr(slot, "in_inbox", False)) or state in ("err", "quota", "wait")})
    return rows


def _install_views(win) -> None:
    stack = win.agent_stack
    av_layout = stack.parentWidget().layout()
    win.agent_overview = sv.AgentOverview(lambda: _agent_rows(win), lambda aid: _open_agent(win, aid))
    win.agent_overview.hide()
    av_layout.addWidget(win.agent_overview)

    win.attention_carousel = sv.AttentionCarousel()
    win.attention_carousel.hide()
    av_layout.insertWidget(0, win.attention_carousel)
    win.attention_carousel.picked.connect(lambda aid: aid in win.agent_slots and win.switch_to_agent(aid))
    win.attention_carousel.open_overview.connect(lambda: win.set_agent_view("overview"))

    # 檢視切換鈕：改成沒有 emoji 的文字，加「總覽」「待處理」
    btns = getattr(win, "_view_switch_btns", None) or {}
    labels = {"tab": "聚焦", "split": "並排", "canvas": "畫布"}
    for m, b in btns.items():
        if m in labels:
            b.setText(labels[m])
    box_lay = btns["tab"].parentWidget().layout() if "tab" in btns else None
    if box_lay is not None:
        proto = btns["tab"]
        for mode, text, tip in (("overview", "總覽", "很多代理同時跑：看數字、篩選、搜尋"),
                                ("inbox", "待處理", "只看出錯和有新回覆的代理（輪播，左右切換）")):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(proto.styleSheet())
            b.setSizePolicy(proto.sizePolicy())
            b.setMinimumHeight(proto.minimumHeight())
            b.clicked.connect(lambda _=False, m=mode: win.set_agent_view(m))
            box_lay.addWidget(b)
            btns[mode] = b

    orig_set = win.set_agent_view

    def set_view(mode: str):
        if mode in ("overview", "inbox"):
            orig_set("tab")
            win.agent_view_mode = mode
            if mode == "overview":
                win.agent_stack.hide()
                win.agent_overview.show()
                win.agent_overview.refresh(force=True)
                card = getattr(win, "chat_input_card", None)
                if card is not None:
                    card.show()
            else:
                win.agent_overview.hide()
                win.agent_stack.show()
            win.attention_carousel.setVisible(mode == "inbox")
            win.agent_bar_widget.setVisible(mode != "inbox")
            if mode == "inbox":
                _refresh_carousel(win)
        else:
            win.agent_overview.hide()
            win.attention_carousel.hide()
            win.agent_bar_widget.show()
            card = getattr(win, "chat_input_card", None)
            if card is not None:
                card.show()                    # 從「待處理」切回來：輸入框要回來
            orig_set(mode)
        for m, b in btns.items():
            if b.isChecked() != (m == mode):
                b.blockSignals(True)
                b.setChecked(m == mode)
                b.blockSignals(False)
        _refresh_empty_state(win)
    win.set_agent_view = set_view


def _open_agent(win, aid: str) -> None:
    if aid in win.agent_slots:
        win.set_agent_view("tab")
        win.switch_to_agent(aid)


def _refresh_carousel(win) -> None:
    rows = _agent_rows(win)
    items = [r for r in rows if r["inbox"]]
    background = sum(1 for r in rows if r["state"] == "run")
    inbox = getattr(win, "agent_view_mode", "") == "inbox"
    if inbox and items and getattr(win, "active_agent_id", None) not in {r["id"] for r in items} \
            and not getattr(win, "_inbox_switching", False):
        # 目前選的代理不需要處理：換到清單第一個，下方才會是「待處理」的那個代理
        win._inbox_switching = True
        try:
            win.switch_to_agent(items[0]["id"])
        finally:
            win._inbox_switching = False
    win.attention_carousel.set_items(items, background, getattr(win, "active_agent_id", None))
    if inbox:
        # 沒有待處理的代理：下方對話和輸入框都收起來，不要露出上一個看的代理
        win.agent_stack.setVisible(bool(items))
        card = getattr(win, "chat_input_card", None)
        if card is not None:
            card.setVisible(bool(items))


# ───────────── 代理卡片列 ─────────────

def _install_agent_strip(win) -> None:
    bar = win.agent_bar_widget
    bar.setFixedHeight(76)
    bar.setStyleSheet(f"background: {sv.BG}; border-bottom: 1px solid {sv.HAIR};")
    win.agent_bar_layout.setContentsMargins(16, 8, 16, 8)
    win.agent_bar_layout.setSpacing(10)
    win._shell_strip_sig = None
    win._prev_status: Dict[str, str] = {}

    orig_switch = win.switch_to_agent

    def switch(agent_id: str, *a, **kw):
        r = orig_switch(agent_id, *a, **kw)
        slot = win.agent_slots.get(agent_id)
        if slot is not None:
            slot.needs_user = False        # 看過了：不再標「有新回覆」，但留在待處理直到你回覆
        _refresh_strip(win)
        _refresh_empty_state(win)
        return r
    win.switch_to_agent = switch
    win._refresh_agent_tab_bar = lambda: _refresh_strip(win, force=True)

    t = QTimer(win)
    t.timeout.connect(lambda: _tick(win))
    t.start(1000)
    win._shell_tick_timer = t
    _refresh_strip(win, force=True)


def _tick(win) -> None:
    """每秒：偵測代理跑完（背景的標成「有新回覆」）、更新卡片列／總覽／輪播（沒變就不重畫）"""
    active = getattr(win, "active_agent_id", None)
    finished = []
    for aid, slot in list(win.agent_slots.items()):
        st = str(getattr(slot, "status", "IDLE")).upper()
        prev = win._prev_status.get(aid)
        if prev == "RUNNING" and st != "RUNNING":
            if aid != active or win.agent_view_mode == "overview":
                slot.needs_user = True
            slot.in_inbox = True
            if st != "ERROR" and not getattr(slot, "pending_close", False):
                finished.append(aid)
        if st == "RUNNING":
            slot.in_inbox = False          # 你回覆後它又開始跑：回到背景
            slot.needs_user = False
        win._prev_status[aid] = st
    _refresh_strip(win)
    _refresh_empty_state(win)
    if win.agent_overview.isVisible():
        win.agent_overview.refresh()
    if win.attention_carousel.isVisible():
        _refresh_carousel(win)
    if finished:                               # 做完：對話框和上面頁籤的邊緣閃一圈彩色，只閃一次
        from ui.done_flash import flash
        for aid in finished:
            slot = win.agent_slots.get(aid)
            flash(getattr(win, "_shell_strip_cards", {}).get(aid))
            flash(getattr(slot, "panel_widget", None) if win.agent_view_mode == "split"
                  else getattr(slot, "container", None), 8.0)


def _refresh_strip(win, force: bool = False) -> None:
    bar_lay = win.agent_bar_layout
    slots = _visible_slots(win)
    ids = sv.order_by_attention(list(slots), slots)
    active = getattr(win, "active_agent_id", None)
    width = max(300, win.agent_bar_widget.width() - 32)
    card_w = 176
    fit = max(1, (width - 46 - 110) // (card_w + 10))
    shown = ids if len(ids) <= fit + 1 else ids[:fit]
    if active in ids and active not in shown:
        shown = shown[:-1] + [active]
    rest = len(ids) - len(shown)
    sig = (tuple((a, win._agent_display_name(a), sv.agent_state(slots[a]),
                  sv.elide(sv.last_preview(slots[a], 40), 26)) for a in shown), active, rest, fit)
    if not force and sig == win._shell_strip_sig:
        return
    win._shell_strip_sig = sig
    # 卡片的組成沒變（同樣幾張、同樣順序）：只更新每張卡的文字和顏色，不拆掉重建
    layout_sig = (tuple(shown), rest, fit)
    cards = getattr(win, "_shell_strip_cards", {})
    if layout_sig == getattr(win, "_shell_strip_layout", None) and all(a in cards for a in shown):
        try:
            for aid in shown:
                slot = slots[aid]
                cards[aid].update_card(sv.elide(win._agent_display_name(aid), 14), sv.agent_state(slot),
                                       sv.elide(sv.last_preview(slot, 40), 26), aid == active)
            return
        except RuntimeError:      # 卡片已被別處刪掉：整排重建
            pass
    win._shell_strip_layout = layout_sig
    win._shell_strip_cards = cards = {}
    while bar_lay.count():
        it = bar_lay.takeAt(0)
        w = it.widget()
        if w is not None:
            w.deleteLater()
    for aid in shown:
        slot = slots[aid]
        state = sv.agent_state(slot)
        card = sv.AgentCard(sv.elide(win._agent_display_name(aid), 14), state,
                            sv.elide(sv.last_preview(slot, 40), 26), aid == active, card_w)
        cards[aid] = card
        card.clicked.connect(lambda _=False, a=aid: win.switch_to_agent(a))
        card.closeRequested.connect(lambda a=aid: QTimer.singleShot(0, lambda: win.close_agent_slot(a)))
        card.setContextMenuPolicy(Qt.CustomContextMenu)
        menu_fn = getattr(win, "_team_tab_menu", None) or getattr(win, "_on_agent_tab_context_menu", None)
        if menu_fn is not None:
            card.customContextMenuRequested.connect(lambda pos, a=aid, w=card: menu_fn(a, w, pos))
        bar_lay.addWidget(card)
    if rest > 0:
        more = QPushButton(f"還有 {rest} 個")
        more.setFixedSize(104, 58)
        more.setCursor(Qt.PointingHandCursor)
        more.setToolTip("打開代理總覽")
        more.setStyleSheet(f"QPushButton {{ background: transparent; color: {sv.TEXT2}; border: 1px dashed rgba(255,255,255,0.18);"
                           f" border-radius: 12px; font-size: 12.5px; }} QPushButton:hover {{ background: {sv.SURF}; }}")
        more.clicked.connect(lambda: win.set_agent_view("overview"))
        bar_lay.addWidget(more)
    add = QPushButton()
    add.setIcon(sv.make_icon("plus", sv.TEXT2))
    add.setFixedSize(40, 58)
    add.setCursor(Qt.PointingHandCursor)
    add.setToolTip("新增代理（在這一列空白處按右鍵也可以）")
    add.setAccessibleName("新增代理")
    add.setStyleSheet(f"QPushButton {{ background: transparent; border: 1px dashed rgba(255,255,255,0.18); border-radius: 12px; }}"
                      f"QPushButton:hover {{ background: {sv.SURF}; }}")
    add.clicked.connect(lambda: win._new_agent_from_bar())
    bar_lay.addWidget(add)
    bar_lay.addStretch()


# ───────────── ＋ 面板 ─────────────

def _install_plus_panel(win) -> None:
    card = getattr(win, "chat_input_card", None)
    if card is None or not hasattr(card, "btn_context"):
        return

    def emit(name):
        sig = getattr(card, name, None)
        return (lambda: sig.emit()) if sig is not None else None

    def open_skills():
        idx = getattr(win, "_shell_right_pages", {}).get("skills", -1)
        if idx >= 0:
            win.open_right_panel_page(idx)

    def new_sub():
        aid = getattr(win, "active_agent_id", None)
        if aid and hasattr(win, "create_sub_agent"):
            win.create_sub_agent(aid)

    def show():
        attach = [(i, n, t, f) for i, n, t, f in (
            ("file", "檔案", "附加一個或多個檔案", emit("sig_request_files")),
            ("folder", "工作資料夾", "AI 在這個資料夾裡找檔案、存檔", emit("sig_request_folder")),
            ("shot", "截圖", "附上目前右側選的畫面", emit("sig_request_snap")),
            ("snip", "框選畫面", "拉一個框，只附上那一塊", getattr(win, "_on_hotkey_snip", None)),
            ("monitor", "分享螢幕", "每則訊息自動附上當下畫面", emit("sig_request_share")),
            ("at", "提到視窗", "用 @ 指定要 AI 看的程式視窗", emit("sig_request_mentions")),
        ) if f is not None]
        tools = [(i, n, t, f) for i, n, t, f in (
            ("globe", "網頁瀏覽與分析", "輸入網址或要查的東西", emit("sig_request_browser")),
            ("agent", "新增子代理", "分工同時做", new_sub),
            ("slash", "終端機", "自己下指令", lambda: _open_terminal(win)),
            ("clock", "排程這個任務", "定時自動執行", getattr(win, "open_add_schedule_dialog", None)),
            ("puzzle", "技能與 MCP 工具", "看有哪些可以用", open_skills),
        ) if f is not None]
        cmds = []
        for item in getattr(card, "_all_commands", []) or []:
            c = item.get("cmd", "")
            if c:
                cmds.append((c, item.get("title", ""), item.get("desc", ""),
                             lambda c=c: card.text_edit.replace_slash_command(c)))
        panel = sv.PlusPanel(attach, tools, cmds, win)
        win._plus_panel = panel          # 留住參照，避免被回收
        panel.popup_above(card.btn_context)

    card._show_add_context_menu = show
    try:
        card.btn_context.clicked.disconnect()
    except Exception:
        pass
    card.btn_context.clicked.connect(show)
    card.btn_context.setToolTip("加入檔案、截圖、分享螢幕，或叫出功能與指令")


# ───────────── Ctrl+K：找任何功能 ─────────────

# 舊選單裡和上面重複、或太細的項目（字級一格一格、偏好設定、API、上網通報、多開…）不列
_MENU_SKIP = ("偏好設定", "API Key", "API 金鑰", "DLC 與擴充", "多開", "上網通報", "免打擾", "勿擾", "關於",
              "結束", "Exit", "Quit", "緊急停止")


def _tidy_menu_name(path: str) -> str:
    parts = [p.strip() for p in path.split("›") if p.strip()]
    if parts and parts[0] in ("系統", "檔案", "設定", "File", "Settings"):
        parts = parts[1:]
    if not parts or any(k in parts[-1] for k in _MENU_SKIP):
        return ""
    head = re.sub(r"\s*[(（].*?[)）]\s*", "", parts[0]).strip()       # 「文字大小 (Word 字級與縮放)」→「文字大小」
    leaf = parts[-1]
    if head.startswith("文字大小"):
        if re.match(r"^\d+(\.\d+)?\s*pt", leaf):                      # 一格一格的字級不列（放大／縮小／重設就夠）
            return ""
        leaf = re.sub(r"^A[▲▼]\s*", "", leaf)
    if head.startswith("語言"):
        head = "語言"
        leaf = re.sub(r"\s*\(.*?\)", "", leaf).strip() or leaf
    return f"{head}：{leaf}" if len(parts) > 1 else head


def _palette_entries(win):
    tools = []
    # 頁面：名稱和左邊圖示列一致（例如「監看 › 螢幕」），右邊寫它在哪顆圖示裡
    group_names = {"chat": "對話", "files": "檔案", "auto": "自動化", "watch": "監看", "connect": "連接", "security": "安全"}
    group_icons = {"chat": "chat", "files": "folder", "auto": "clock", "watch": "monitor", "connect": "puzzle", "security": "shield"}
    for key, pages in getattr(win, "_shell_groups", {}).items():
        g = group_names.get(key, key)
        for side, idx, label in pages:
            name = label if (len(pages) == 1 and label == g) else (g if len(pages) == 1 else f"{g} › {label}")
            tools.append((group_icons.get(key, "menu"), name, "左邊圖示列",
                          lambda sd=side, i=idx: (_open_page(win, sd, i), _sync_rail(win))))
    for mode, name in (("tab", "檢視：聚焦一個代理"), ("split", "檢視：並排看多個代理"), ("canvas", "檢視：代理畫布"),
                       ("overview", "檢視：代理總覽"), ("inbox", "檢視：待處理輪播")):
        tools.append(("grid", name, "頂端切換鈕", lambda m=mode: win.set_agent_view(m)))
    extra = (
        ("plus", "新增代理", "", getattr(win, "_new_agent_from_bar", None)),
        ("slash", "打開終端機（自己下指令）", "", lambda: _open_terminal(win)),
        ("chat", "開啟新對話", "", getattr(win, "new_chat_session", None)),
        ("settings", "設定", "", lambda: win.open_settings_dialog(0)),
        ("settings", "設定 › API 金鑰與模型", "", getattr(win, "open_api_manager_dialog", None)),
        ("puzzle", "設定 › 選配模組（DLC）", "", getattr(win, "open_dlc_manager_dialog", None)),
        ("clock", "新增排程", "", getattr(win, "open_add_schedule_dialog", None)),
        ("bolt", "緊急停止所有代理", "Ctrl+Alt+Q", getattr(win, "trigger_kill_switch", None)),
        ("menu", "重看新介面導覽", "", lambda: _start_tour(win)),
        ("bolt", "勿擾：開／關", "", getattr(win, "toggle_dnd", None)),
        ("power", "結束 Syntra", "", getattr(win, "_safe_quit", None)),
    )
    tools.extend(e for e in extra if e[3] is not None)
    # 原本選單列、⚙ 選單裡的每一項也都搜得到
    seen = {t[1] for t in tools}

    def walk(menu, prefix):
        for act in menu.actions():
            if act.isSeparator() or not act.isVisible():
                continue
            text = _strip_emoji(act.text().replace("&&", "\0").replace("&", "").replace("\0", "&")).strip()
            if act.menu() is not None:
                walk(act.menu(), f"{prefix}{text} › ")
            elif text and act.isEnabled():
                name = _tidy_menu_name(prefix + text)
                if name and name not in seen:
                    seen.add(name)
                    tools.append(("settings", name, "", act.trigger))
    sysbtn = getattr(win, "btn_system_menu", None)
    if sysbtn is not None and sysbtn.menu() is not None:
        walk(sysbtn.menu(), "系統 › ")
    for title, menu in getattr(win, "_shell_menubar_menus", []):
        walk(menu, (title.split("(")[0].strip() or title) + " › ")
    def _check_update():
        from ui import update_ui
        c = update_ui.controller()
        if c is None:
            return
        if c.has_update():
            c.open_dialog()
        else:
            c.check(force=True)
            c._toast("正在檢查更新，有新版本會通知你")
    tools.append(("download", "檢查軟體更新", "", _check_update))
    try:
        from ui.theme import manager
        for mode, name in (("system", "外觀：跟隨系統"), ("light", "外觀：淺色"), ("dark", "外觀：深色")):
            tools.append(("settings", name, "", lambda m=mode: manager().set_mode(m)))
    except Exception:
        pass
    return tools


def _install_command_palette(win) -> None:
    def open_palette():
        card = getattr(win, "chat_input_card", None)
        cmds = []
        for item in (getattr(card, "_all_commands", []) or []) if card is not None else []:
            c = item.get("cmd", "")
            if c:
                cmds.append((c, item.get("title", ""), item.get("desc", ""),
                             lambda c=c: card.text_edit.replace_slash_command(c)))
        panel = sv.PlusPanel([], _palette_entries(win), cmds, win)
        panel.search.setPlaceholderText("找任何功能：打幾個字，按 Enter 執行")
        for lb in panel.findChildren(QLabel):
            if lb.text() == "叫出功能":
                lb.setText("功能與頁面")
            elif lb.text() == "加入內容":
                lb.hide()
        win._palette = panel
        panel.adjustSize()
        g = win.mapToGlobal(win.rect().center())
        panel.move(g.x() - panel.width() // 2, win.mapToGlobal(win.rect().topLeft()).y() + 90)
        panel.show()
        panel.search.setFocus()
    sc = QShortcut(QKeySequence("Ctrl+K"), win)
    sc.setContext(Qt.ApplicationShortcut)
    sc.activated.connect(open_palette)
    win._palette_shortcut = sc
    win.open_command_palette = open_palette

    def toggle_left():
        cur = _current_page(win)
        if cur is not None:
            win._set_side_panel_visible("left" if cur[0] == "left" else "right", False)
        else:
            _on_rail(win, (getattr(win, "_shell_last_group", None) or "chat"))
        _sync_rail(win)
    sb = QShortcut(QKeySequence("Ctrl+B"), win)
    sb.setContext(Qt.WindowShortcut)
    sb.activated.connect(toggle_left)
    win._toggle_left_shortcut = sb
    win.toggle_left_column = toggle_left


# ───────────── 關閉代理：6 秒內可以復原 ─────────────

def _install_undo_close(win) -> None:
    orig_close = win.close_agent_slot

    def close(agent_id: str, confirm: bool = True):
        slot = win.agent_slots.get(agent_id)
        if slot is None or getattr(slot, "pending_close", False):
            return False
        live = [a for a, s in win.agent_slots.items() if not getattr(s, "pending_close", False)]
        if len(live) <= 1:
            return orig_close(agent_id, confirm)          # 最後一個：照原本的提示
        if confirm and slot.status == "RUNNING":
            from PySide6.QtWidgets import QMessageBox
            ans = QMessageBox.question(win, "關閉代理", f"{slot.name} 還在執行中，確定要關閉嗎？\n（6 秒內可以按「復原」）",
                                       QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                return False
        slot.pending_close = True
        if win.active_agent_id == agent_id:
            nxt = next((a for a in live if a != agent_id), None)
            if nxt:
                win.switch_to_agent(nxt)
        _refresh_strip(win, force=True)

        def undo():
            slot.pending_close = False
            win.switch_to_agent(agent_id)
            _refresh_strip(win, force=True)

        def really_close():
            if getattr(slot, "pending_close", False) and agent_id in win.agent_slots:
                slot.pending_close = False
                orig_close(agent_id, False)
                _refresh_strip(win, force=True)
        sv.show_toast(win.centralWidget(), f"已關閉「{sv.elide(slot.name, 18)}」", "復原", undo, 6000, really_close)
        return True
    win.close_agent_slot = close


# ───────────── 空白對話的引導 ─────────────

# 點一下就直接執行，所以每一張都要任何人點了都有用；需要補資料的由 AI 先問，不要寫死特定商品、網站或軟體
_EXAMPLES = [
    ("整理桌面上的檔案", "幫我整理桌面上的檔案，依類型分資料夾，有個資的先問我"),
    ("比較網站價格", "幫我比較一個商品在不同網站的價格，含運費。先問我要比哪個商品，再開始查"),
    ("把這週的會議記錄寫成週報", "把文件資料夾裡這週的會議記錄整理成一份 Word 週報"),
    ("教我使用一個軟體", "教我使用一個軟體。先問我是哪個軟體、想完成什麼事，再一步一步帶我做"),
]


def _install_empty_state(win) -> None:
    av_layout = win.agent_stack.parentWidget().layout()

    def pick(prompt):
        # 點一下就直接開始做（不用再按發送）。輸入框裡打到一半的字先留著，送出後放回去
        draft = win.input_text.toPlainText()
        win.send_current_prompt(prompt_text=prompt)
        if draft.strip() and not win.input_text.toPlainText().strip():
            win.input_text.setPlainText(draft)
    win.empty_state = sv.EmptyState(_EXAMPLES, pick)
    win.empty_state.hide()
    av_layout.insertWidget(av_layout.indexOf(win.agent_stack) + 1, win.empty_state, 1)
    _refresh_empty_state(win)


def _refresh_empty_state(win) -> None:
    es = getattr(win, "empty_state", None)
    if es is None:
        return
    slot = win.agent_slots.get(getattr(win, "active_agent_id", None))
    mode = getattr(win, "agent_view_mode", "tab")
    if mode == "inbox":
        # 「待處理」自己決定下方要不要顯示對話（見 _refresh_carousel），這裡不要把它叫回來
        if es.isVisible():
            es.hide()
        return
    empty = (slot is not None and not slot.messages and str(slot.status).upper() != "RUNNING"
             and mode == "tab")
    if empty:
        if win.agent_stack.isVisible():
            win.agent_stack.hide()
        if not es.isVisible():
            es.show()
    else:
        if es.isVisible():
            es.hide()
        if mode in ("tab", "inbox") and not win.agent_stack.isVisible():
            win.agent_stack.show()


# ───────────── 第一次使用新介面的導覽 ─────────────

def _maybe_start_tour(win) -> None:
    try:
        st = win._layout_settings() if hasattr(win, "_layout_settings") else None
        if st is None:
            from PySide6.QtCore import QSettings
            st = QSettings("Syntra", "SyntraDesktop")
        if str(st.value("shell_v2/tour_done", "0")) == "1":
            return
        from PySide6.QtWidgets import QApplication
        if getattr(win, "_onboarding_open", False) or QApplication.activeModalWidget() is not None:
            QTimer.singleShot(800, lambda: _maybe_start_tour(win))   # 新手引導或其他視窗還開著：等它關掉，不要疊在一起
            return
        if not win.isVisible() or win.isMinimized():
            QTimer.singleShot(5000, lambda: _maybe_start_tour(win))
            return
        _start_tour(win, st)
    except Exception as e:
        print(f"[shell_v2] 導覽啟動失敗：{e}")


def _start_tour(win, st=None) -> None:
    if st is None:
        from PySide6.QtCore import QSettings
        st = QSettings("Syntra", "SyntraDesktop")
    rail = win.icon_rail
    btns = getattr(win, "_view_switch_btns", {}) or {}
    card = getattr(win, "chat_input_card", None)
    steps = [
        (rail.buttons.get("chat"), "左邊這排是所有功能",
         "對話、檔案、自動化（排程）、監看（螢幕、AI 活動）、連接（技能、Google）、安全。"
         "合在一起的功能在面板上方用小分頁切換；再點一次同一顆就收起來。"),
        (getattr(win, "history_search", None), "搜尋對話",
         "標題和對話內容都找得到。多個關鍵字用空白隔開；右邊在轉代表還在找內容。"),
        (win.agent_bar_widget, "代理卡片",
         "每張卡片是一個代理。黃色＝執行中，紅色＝出錯或額度用完，藍色＝等你回覆，綠色＝待命或完成。"
         "要你處理的會排到最前面；滑鼠移上去按 ✕ 或按中鍵可以關閉，6 秒內能復原。"),
        (btns.get("tab"), "換檢視方式",
         "聚焦看一個；並排在 3 個以上代理時變成輪播，中間的看得清楚，左右拖、點兩側或 Ctrl+Shift+←／→ 換頁；"
         "畫布看串接關係；代理很多用「總覽」，只想處理要你回的用「待處理」。"),
        (getattr(card, "btn_context", None), "＋ 加入內容、叫出功能",
         "附檔案、工作資料夾、截圖、分享螢幕、終端機，或叫出網頁瀏覽、子代理、排程。"),
        (rail.buttons.get("menu"), "更多與 Ctrl+K",
         "設定、API 金鑰、勿擾、防護等級、說明、結束 Syntra 都在這裡。任何時候按 Ctrl+K 都能搜尋全部功能。"
         "有新版本時，這上面會出現下載圖示。"),
    ]

    def done():
        st.setValue("shell_v2/tour_done", "1")
    win._tour = sv.Tour(win.centralWidget(), steps, done)


# ───────────── 右側面板併入左側欄 ─────────────

def _install_merge_panels(win) -> None:
    """左欄變成兩頁：原本的側欄、原本右側面板的內容（串流、技能、上網通報…）。
    主畫面只剩左右兩欄，右邊留一個看不見的佔位，讓原本依「第 3 欄」寫的程式照樣運作。"""
    sp = win.main_splitter
    sidebar, right = win.sidebar_widget, win.right_widget
    sizes = sp.sizes()
    host = QStackedWidget()
    host.setObjectName("leftHost")
    host.setMinimumWidth(1)
    placeholder = QWidget()
    placeholder.setMinimumWidth(0)
    placeholder.setMaximumWidth(0)
    sp.replaceWidget(0, host)
    sp.replaceWidget(2, placeholder)
    placeholder.hide()
    host.addWidget(sidebar)
    host.addWidget(right)
    sidebar.show()
    right.show()
    host.setCurrentWidget(sidebar)
    win._left_host = host
    win._sidebar_page = sidebar
    win.sidebar_widget = host                    # 「左欄顯示／收起」改成整個左欄
    saved_left = getattr(win, "_saved_left_w", None)
    want_left = saved_left if saved_left is not None else DEFAULT_LEFT_W
    win._left_narrow_w = max(240, want_left or DEFAULT_LEFT_W)
    sp.setSizes([want_left, max(1, sizes[1] + sizes[2]), 0])

    def _apply_first_width():
        # 視窗還沒顯示時，分隔線會照比例縮放，寬度不準；等視窗真的出現再設一次
        if win.isVisible() and sp.width() > 0:
            if want_left > 0:
                _set_left_width(win, want_left)
        else:
            QTimer.singleShot(120, _apply_first_width)
    QTimer.singleShot(0, _apply_first_width)

    orig_vis = win._set_side_panel_visible

    def set_visible(kind: str, visible: bool):
        if kind == "right":
            if visible:
                host.setCurrentWidget(right)
                orig_vis("left", True)
            elif host.currentWidget() is right:
                # 收起面板頁＝整欄收起（換頁一律從左邊圖示列點）；下次打開對話等頁仍是原本的寬度
                host.setCurrentWidget(sidebar)
                _set_left_width(win, win._left_narrow_w)
                orig_vis("left", False)
            return
        orig_vis("left", visible)
    win._set_side_panel_visible = set_visible

    def open_right(index: int):
        if host.currentWidget() is sidebar and _left_open(win):
            win._left_narrow_w = max(240, sp.sizes()[0])
        host.setCurrentWidget(right)
        orig_vis("left", True)
        win.tabs.setCurrentIndex(index)
        total = sum(sp.sizes())
        _set_left_width(win, min(640, max(480, int(total * 0.35))), grow_only=True)
        _sync_rail(win) if hasattr(win, "icon_rail") else None
    win.open_right_panel_page = open_right

    def open_left(index: int):
        was_right = host.currentWidget() is right
        host.setCurrentWidget(sidebar)
        orig_vis("left", True)
        win.sidebar_tabs.setCurrentIndex(index)
        if was_right:
            _set_left_width(win, win._left_narrow_w)
        _sync_rail(win) if hasattr(win, "icon_rail") else None
    win.open_left_panel_page = open_left
    host.currentChanged.connect(lambda *_: hasattr(win, "icon_rail") and _sync_rail(win))


DEFAULT_LEFT_W = 330      # 左欄（對話清單等）預設寬度；使用者拖過就記住拖的寬度


def _set_left_width(win, want: int, grow_only: bool = False) -> None:
    sp = win.main_splitter
    sizes = sp.sizes()
    if grow_only and sizes[0] >= want:
        return
    total = sizes[0] + sizes[1]
    want = max(200, min(want, total - 360))
    sp.setSizes([want, total - want, 0])


# ───────────── 清掉舊的重複按鈕；功能全部收進「全部功能」 ─────────────

def _clean_old_controls(win) -> None:
    """頂端「N 個代理在線 ▾」、⚙、視窗選單列（檔案／設定／說明）都和新介面重複：
    收起來，但裡面每一項都搬進左下角「全部功能」（以及 Ctrl+K），一個都不少。"""
    for name in ("lbl_agent_summary", "btn_system_menu"):
        w = getattr(win, name, None)
        if w is not None:
            w.hide()
    mb = win.menuBar() if hasattr(win, "menuBar") else None
    menubar_menus = []
    if mb is not None:
        for act in mb.actions():
            m = act.menu()
            if m is not None:
                menubar_menus.append((act.text().replace("&", ""), m))
        mb.hide()
    win._shell_menubar_menus = menubar_menus

    def populate():
        """全部功能：只放圖示列上沒有的東西；每個設定只有一個位置（都開到設定視窗的同一頁）"""
        m = win._hamburger_menu
        m.clear()

        def header(text):
            a = m.addAction(text)
            a.setEnabled(False)

        m.addAction("找任何功能…（Ctrl+K）", lambda: getattr(win, "open_command_palette", lambda: None)())
        m.addSeparator()
        m.addAction("設定", lambda: win.open_settings_dialog(0))
        m.addAction("API 金鑰", lambda: win.open_settings_dialog("API"))
        m.addSeparator()
        if hasattr(win, "toggle_dnd"):
            m.addAction("勿擾：" + ("開（點一下關閉）" if getattr(win, "manual_dnd", False) else "關（點一下開啟）"),
                        win.toggle_dnd)
        sysbtn = getattr(win, "btn_system_menu", None)
        if sysbtn is not None and sysbtn.menu() is not None:
            for act in sysbtn.menu().actions():
                if act.menu() is not None and "防護等級" in act.text():
                    sub = m.addMenu("防護等級")
                    sub.addActions(act.menu().actions())
        help_menus = [mm for title, mm in menubar_menus if "說明" in title or "Help" in title]
        if help_menus:
            m.addSeparator()
            sub = m.addMenu("說明")
            sub.addActions(help_menus[0].actions())
        if hasattr(win, "_safe_quit"):
            m.addSeparator()
            m.addAction("結束 Syntra", win._safe_quit)   # 關視窗只會縮到系統列；這裡才是真的結束
    win._populate_hamburger_menu = populate
    try:
        win._hamburger_menu.aboutToShow.disconnect()
    except Exception:
        pass
    win._hamburger_menu.aboutToShow.connect(populate)


def _open_terminal(win) -> None:
    slot = win.agent_slots.get(getattr(win, "active_agent_id", None))
    term = getattr(slot, "terminal_widget", None) if slot else None
    if term is not None:
        term.open_for_user()
