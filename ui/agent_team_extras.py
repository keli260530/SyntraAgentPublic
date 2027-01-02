# -*- coding: utf-8 -*-
"""
多代理團隊 v2 的介面功能（由 AgentTeamMixin 繼承使用）：

- 畫布工具列＋工具節點（便利貼 / 圖片 / 連結 / 讀取電腦）的新增、編輯、刪除。
- 拖線放開時的選單：串接、開始對話、掛為子代理；代理 ↔ 工具直接連上。
- 兩個代理互相對話（每輪回覆自動轉給對方，達到輪數或出現「[結束對話]」就停）。
- 每個代理可以選不同模型。
- 工作區記憶：代理、子代理關係、模型、對話、串線、工具、畫布位置、終端目錄、用量都存到
  data/agent_workspace.json，關掉重開或重新開機後自動還原。
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QCursor, QDrag
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QMenu, QMessageBox, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget
)

from ui.agent_canvas import CANVAS_ITEM_MIME, CARD_H, CARD_W, TOOL_H, TOOL_W

from core.agent_team import team
from core.agent_terminal import terminal_manager

try:  # 舊版核心沒有工具節點時，畫布工具功能自動停用（不影響其他功能）
    from core.agent_team import TOOL_KINDS, ToolNode
except ImportError:  # pragma: no cover
    TOOL_KINDS, ToolNode = {}, None

from core.user_profile_manager import user_profile_manager

WORKSPACE_FILE = user_profile_manager.workspace_path
MAX_SAVED_MESSAGES = 200
END_MARK = "[結束對話]"

_BAR_STYLE = """
#canvasBar { background: #10141d; border-bottom: 1px solid rgba(255,255,255,0.07); }
#canvasBar QPushButton { background: #1a2030; color: #cbd5e1; border: 1px solid rgba(255,255,255,0.08);
    border-radius: 6px; padding: 3px 10px; font-size: 12px; }
#canvasBar QPushButton:hover { background: #24304a; color: #38bdf8; border-color: #38bdf8; }
#canvasBar QLabel { color: #94a3b8; font-size: 11px; }
"""


class _DragButton(QPushButton):
    """畫布工具列按鈕：點一下照舊新增在畫面中央；按住拖到畫布上放開，就新增在放開的位置。"""

    def __init__(self, text: str, drag_kind: str, parent=None):
        super().__init__(text, parent)
        self.drag_kind = drag_kind
        self._press_pos: Optional[QPoint] = None
        self.setCursor(Qt.OpenHandCursor)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press_pos = e.position().toPoint()  # Qt 6：QMouseEvent.pos() 已棄用
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if (self._press_pos is None or not (e.buttons() & Qt.LeftButton)
                or (e.position().toPoint() - self._press_pos).manhattanLength() < QApplication.startDragDistance()):
            return super().mouseMoveEvent(e)
        self._press_pos = None
        self.setDown(False)          # 拖曳就不算點擊，放開後不會再觸發 clicked
        md = QMimeData()
        md.setData(CANVAS_ITEM_MIME, self.drag_kind.encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(md)
        pm = self.grab()
        drag.setPixmap(pm)
        drag.setHotSpot(QPoint(pm.width() // 2, pm.height() // 2))
        drag.exec(Qt.CopyAction)

    def mouseReleaseEvent(self, e):
        self._press_pos = None
        super().mouseReleaseEvent(e)


class AgentTeamExtrasMixin:
    # ================================================================ 畫布外框＋工具列
    def _team_build_canvas_box(self, canvas) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("canvasBar")
        bar.setStyleSheet(_BAR_STYLE)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(8, 4, 8, 4)
        bl.setSpacing(6)

        def btn(text, tip, fn, drag_kind):
            b = _DragButton(text, drag_kind)
            b.setToolTip(tip + "\n（也可以按住拖到畫布上，放在想要的位置）")
            b.clicked.connect(lambda _: fn())
            bl.addWidget(b)
            return b

        btn("＋ 主代理", "新增一個主代理", lambda: self._new_agent_from_bar(), "agent")
        if ToolNode is not None:
            for kind, (icon, label) in TOOL_KINDS.items():
                btn(f"{icon} {label}", f"在畫布上新增「{label}」工具，拖線連給代理就能使用",
                    lambda k=kind: self._team_add_tool(k, None), kind)
        btn("🔍 全部顯示", "把所有卡片縮放到畫面內",
            lambda: canvas.fit_all(), "fit")
        self.btn_canvas_arrange = b_tidy = QPushButton("▦ 自動排列")
        b_tidy.setToolTip("把所有卡片排整齊：子代理放在主代理下面，一排放不下就換行。\n（在畫布空白處按右鍵可以復原）")
        b_tidy.clicked.connect(lambda _=False: canvas.arrange())
        bl.addWidget(b_tidy)
        bl.addStretch(1)
        hint = QLabel()
        hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)   # 視窗窄時不要把按鈕擠掉
        hint.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        bl.addWidget(hint, 4)

        def on_messy(messy: bool) -> None:
            hint.setText("卡片排得太長或疊在一起，按「自動排列」就會排整齊" if messy
                         else "按鈕可拖到畫布上 · 從卡片四邊的 ● 拖線連接 · 線上按右鍵可斷開")
            b_tidy.setStyleSheet("background: #0284c7; color: white; border-color: #38bdf8;" if messy else "")
        canvas.messyChanged.connect(on_messy)
        on_messy(canvas.messy)
        lay.addWidget(bar)
        lay.addWidget(canvas, 1)
        return box

    def _team_canvas_drop(self, kind: str, scene_pos: QPointF):
        """工具列按鈕拖到畫布放開：在放開的位置（卡片中心對齊游標）新增。"""
        canvas = self.agent_canvas
        if kind == "agent":
            slot = self._new_agent_from_bar()
            aid = getattr(slot, "agent_id", None)
            if not aid:
                return
            card = canvas.cards.get(aid)
            if card is not None:
                r = card.boundingRect()
                w, h = r.width(), r.height()
            else:
                w, h = CARD_W, CARD_H
            pos = scene_pos - QPointF(w / 2, h / 2)
            canvas.positions[aid] = pos
            if card is not None:
                card.setPos(pos)
            canvas.refresh()
            self._team_schedule_save()
        elif kind == "fit":
            canvas.fit_all()
        elif ToolNode is not None and kind in TOOL_KINDS:
            self._team_add_tool(kind, scene_pos - QPointF(TOOL_W / 2, TOOL_H / 2))

    # ================================================================ 工具節點
    def _team_tool_nodes(self) -> List[dict]:
        out = []
        for t in list(getattr(team, "tools", {}).values()):
            icon, label = TOOL_KINDS.get(t.kind, ("•", t.kind))
            content = t.content
            if t.kind == "image" and t.extracted:
                content = f"{t.content}\n{t.extracted[:120]}"
            if t.kind == "computer" and not t.content:
                content = "允許代理讀取目前畫面文字（ocr_screen）"
            item = {"id": t.node_id, "kind": t.kind, "icon": icon, "label": label, "title": t.title,
                    "content": content}
            if t.kind == "image":
                item["path"] = t.content                     # 縮圖用原始路徑（content 可能附上辨識出的文字）
            elif t.kind == "link" and t.content:
                from core import link_preview
                pv = link_preview.cached(t.content)
                if pv is None:
                    link_preview.request(t.content, lambda _r: self._team_bridge.team_event.emit("changed"))
                    item["preview"] = {"loading": True}
                else:
                    item["preview"] = {k: pv.get(k, "") for k in ("title", "desc", "site", "image", "error")}
            out.append(item)
        return out

    def _team_tool_links(self):
        return sorted(getattr(team, "tool_links", set()))

    def _team_add_tool(self, kind: str, pos: Optional[QPointF]):
        if ToolNode is None:
            return
        node = ToolNode(node_id=f"tool_{uuid.uuid4().hex[:10]}", kind=kind)
        if not self._team_edit_tool_node(node, creating=True):
            return
        team.add_tool(node)
        canvas = self.agent_canvas
        canvas.positions[node.node_id] = pos if pos is not None else canvas.visible_center() - QPointF(100, 50)
        canvas.refresh()
        self._team_notify("工具已加到畫布：從它邊上的 ● 拖一條線到代理，代理就能使用")
        self._team_schedule_save()

    def _team_notify(self, text: str, level: str = "info", global_pos=None, ms: int = 0) -> None:
        """畫布上的提示：浮在畫布上（錯誤＝紅框＋⚠，跳在滑鼠旁邊），同時留在狀態列。"""
        ms = ms or (7000 if level in ("warn", "error") else 4500)
        self.statusBar().showMessage(text, ms)
        host = getattr(self, "agent_canvas", None)
        if host is None or not host.isVisible():
            host = self.centralWidget() or self
        at = host.mapFromGlobal(global_pos) if global_pos is not None else None
        try:
            from ui.shell_v2 import show_toast
            show_toast(host, text, ms=ms, level=level, at=at)
        except Exception:
            pass

    def _team_edit_tool(self, node_id: str):
        node = getattr(team, "tools", {}).get(node_id)
        if node is not None and self._team_edit_tool_node(node, creating=False):
            team._emit("changed")
            self._team_schedule_save()

    def _team_edit_tool_node(self, node, creating: bool) -> bool:
        if node.kind == "note":
            from ui.note_dialog import NoteDialog
            dlg = NoteDialog(self, node.content)
            if dlg.exec() != QDialog.Accepted:
                return False
            node.content = dlg.text().strip()
            node.title = (node.content.splitlines() or [""])[0][:16]
        elif node.kind == "link":
            url, ok = QInputDialog.getText(self, "連結", "網址：", text=node.content or "https://")
            if not ok or not url.strip():
                return False
            from core import link_preview
            if node.content and link_preview.normalize(node.content) != link_preview.normalize(url):
                link_preview.forget(node.content)            # 換了網址：舊預覽不要了
            node.content = link_preview.normalize(url)
            title, ok2 = QInputDialog.getText(self, "連結", "名稱（可留空，留空就用網頁標題）：", text=node.title)
            node.title = title.strip() if ok2 else node.title
        elif node.kind == "image":
            path, _ = QFileDialog.getOpenFileName(self, "選擇圖片", os.path.dirname(node.content) if node.content else "",
                                                  "圖片 (*.png *.jpg *.jpeg *.bmp *.gif *.webp)")
            if not path:
                return False
            node.content, node.title, node.extracted = path, Path(path).name, ""
            self._team_ocr_image(node)
        elif node.kind == "computer":
            box = QMessageBox(self)
            box.setWindowTitle("讀取電腦")
            box.setText("要讓連到的代理讀取什麼？")
            b_folder = box.addButton("指定一個資料夾", QMessageBox.AcceptRole)
            b_screen = box.addButton("只讀目前畫面文字", QMessageBox.ActionRole)
            box.addButton("取消", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is b_folder:
                folder = QFileDialog.getExistingDirectory(self, "選擇允許代理查閱的資料夾", node.content or str(Path.home()))
                if not folder:
                    return False
                node.content, node.title = folder, Path(folder).name or folder
            elif box.clickedButton() is b_screen:
                node.content, node.title = "", "目前畫面"
            else:
                return False
        return True

    def _team_ocr_image(self, node):
        def work():
            try:
                from core.local_tools import ocr_image_file
                node.extracted = ocr_image_file(node.content)[:4000]
            except Exception as e:  # noqa: BLE001
                node.extracted = ""
                print(f"[canvas] 圖片文字辨識失敗：{e}")
            self._team_bridge.team_event.emit("changed")
        threading.Thread(target=work, daemon=True).start()

    def _team_run_note(self, node_id: str):
        """便利貼「▶ 交給團隊執行」：連著它的代理（含串在一起的隊友）組成團隊，由組長（⭐ 主控）分工完成。"""
        team.set_leader_preference(getattr(self, "_main_agent_id", None))
        brain = getattr(self, "agent_brain", None)

        def picker(agent_id: str, role: str, busy):
            slot = self.agent_slots.get(agent_id)
            if slot is None or getattr(slot, "model_id", None) or brain is None:
                return None          # 使用者替這個代理指定了模型：尊重使用者
            from core import team_roster
            if not team_roster.global_is_auto(brain):
                return None
            pick = team_roster.pick_model(brain, role, busy=busy)
            return pick.get("full_id") if pick else None

        def ranker(agent_id: str) -> float:
            """推選組長用：這個代理會用的模型（自己指定的、團隊分派的或全域）實力分數。"""
            slot = self.agent_slots.get(agent_id)
            mid = (getattr(slot, "model_id", None) if slot else None) or team.members[agent_id].model
            router = getattr(brain, "model_router", None)
            if not mid or router is None:
                return 0.0
            vec = router.inspect_capability_vector(mid.split(":", 1)[-1], full_id=mid)
            return min(vec.strength(), vec.reasoning)

        def run():
            res = team.start_team_task(node_id, picker=picker, ranker=ranker)
            msg = (f"👥 已交給團隊：組長「{self._team_name_of(res['leader'])}」（{res.get('how') or '單人'}）開始分工（{len(res['team'])} 位）"
                   if res.get("ok") else f"⚠️ {res.get('error') or '交給團隊失敗'}")
            # 在背景執行緒：帶 context（self＝主視窗）才會排到 UI 執行緒執行，不帶的話計時器永遠不會觸發
            QTimer.singleShot(0, self, lambda: (self._team_notify(msg, "ok" if res.get("ok") else "error"),
                                                 self.agent_canvas.refresh()))

        threading.Thread(target=run, daemon=True, name="team-run-note").start()

    def _team_remove_tool(self, node_id: str):
        team.remove_tool(node_id)
        self.agent_canvas.positions.pop(node_id, None)
        self.agent_canvas.refresh()
        self._team_schedule_save()

    def _team_unlink_tool(self, node_id: str, agent_id: str):
        team.unlink_tool(node_id, agent_id)
        self._team_schedule_save()

    # ================================================================ 拖線放開
    def _team_connect(self, src: str, dst: str, global_pos: QPoint):
        is_tool = lambda x: x in getattr(team, "tools", {})  # noqa: E731
        if is_tool(src) and is_tool(dst):
            self._team_notify("工具之間不能互連。請把這條線拉到代理卡片上（工具要連給代理才能用）", "error", global_pos)
            return
        if is_tool(src) or is_tool(dst):
            tool, agent = (src, dst) if is_tool(src) else (dst, src)
            if team.link_tool(tool, agent):
                self._team_notify(f"已把工具連給 {self._team_name_of(agent)}", "ok", global_pos)
                self._team_schedule_save()
            return
        if src not in self.agent_slots or dst not in self.agent_slots:
            return
        menu = QMenu(self)
        a_link = menu.addAction("🔗 串接（共用終端＋互傳訊息）")
        a_chat = menu.addAction("💬 讓它們開始對話…")
        a_attach = a_attach_rev = None
        if self._team_can_attach(src, dst):
            a_attach = menu.addAction(f"📎 把「{self._team_name_of(src)}」掛到「{self._team_name_of(dst)}」底下（變子代理）")
        if self._team_can_attach(dst, src):
            a_attach_rev = menu.addAction(f"📎 把「{self._team_name_of(dst)}」掛到「{self._team_name_of(src)}」底下（變子代理）")
        chosen = menu.exec(global_pos)
        if chosen is a_link:
            self._team_link(src, dst)
        elif chosen is a_chat:
            self.start_agent_chat(src, dst)
        elif a_attach is not None and chosen is a_attach:
            self.attach_agent(src, dst)
        elif a_attach_rev is not None and chosen is a_attach_rev:
            self.attach_agent(dst, src)
        self._team_schedule_save()

    # ================================================================ 掛載子代理
    def _team_can_attach(self, child: str, parent: Optional[str]) -> bool:
        c, p = self.agent_slots.get(child), self.agent_slots.get(parent) if parent else None
        if c is None or child == parent:
            return False
        if parent is None:
            return bool(getattr(c, "parent_id", None))
        if p is None or getattr(p, "parent_id", None):
            return False
        has_children = any(getattr(s, "parent_id", None) == child for s in self.agent_slots.values())
        return not has_children and getattr(c, "parent_id", None) != parent

    def attach_agent(self, child: str, parent: Optional[str]):
        if not self._team_can_attach(child, parent):
            return False
        setter = getattr(team, "set_parent", None)
        if setter is not None:
            setter(child, parent)
        elif child in team.members:
            team.members[child].parent_id = parent
        self.agent_slots[child].parent_id = parent
        if parent:
            self.statusBar().showMessage(f"📎 {self._team_name_of(child)} 現在是 {self._team_name_of(parent)} 的子代理", 4000)
        else:
            self.statusBar().showMessage(f"↩ {self._team_name_of(child)} 已變回主代理", 4000)
        self._refresh_agent_tab_bar()
        if getattr(self, "agent_view_mode", "") == "canvas":
            self.agent_canvas.refresh()
        self._team_schedule_save()
        return True

    # ================================================================ 代理互相對話
    def start_agent_chat(self, a: str, b: str, topic: Optional[str] = None, rounds: Optional[int] = None):
        if a not in self.agent_slots or b not in self.agent_slots or a == b:
            return
        if topic is None:
            topic, ok = QInputDialog.getMultiLineText(
                self, "代理對話", f"讓「{self._team_name_of(a)}」和「{self._team_name_of(b)}」討論什麼？", "")
            if not ok or not topic.strip():
                return
        if rounds is None:
            rounds, ok = QInputDialog.getInt(self, "代理對話", "最多來回幾次？（每人各說一次算一次）", 4, 1, 30)
            if not ok:
                return
        conv = {"a": a, "b": b, "topic": topic.strip(), "left": int(rounds) * 2 - 1, "intro": {a}}
        self._team_chats[a] = conv
        self._team_chats[b] = conv
        name_b = self._team_name_of(b)
        self._team_host_ask(a, (
            f"[你正在和代理「{name_b}」對話，主題：{conv['topic']}]\n"
            f"請你先開口。你的每次回覆都會直接轉給「{name_b}」，對方的回覆也會轉給你。"
            f"請用繁體中文、每次簡短（3～6 句），聚焦主題、推進討論；需要時可以使用工具。"
            f"當你們已經得出結論，請在回覆最後加上「{END_MARK}」。對話期間不需要使用 send_to_agent。"))
        self.statusBar().showMessage(f"💬 {self._team_name_of(a)} 和 {name_b} 開始對話（最多 {rounds} 個來回）", 5000)

    def stop_agent_chat(self, agent_id: str):
        conv = self._team_chats.pop(agent_id, None)
        if conv:
            self._team_chats.pop(conv["a"] if conv["b"] == agent_id else conv["b"], None)

    def _team_chat_after_reply(self, agent_id: str):
        conv = self._team_chats.get(agent_id)
        if not conv:
            return
        slot = self.agent_slots.get(agent_id)
        reply = ""
        for m in reversed(slot.messages if slot else []):
            if m.get("role") == "agent":
                reply = m.get("text") or ""
                break
        other = conv["b"] if agent_id == conv["a"] else conv["a"]
        done = (not reply.strip() or END_MARK in reply or conv["left"] <= 0 or other not in self.agent_slots
                or reply.startswith("⏹") or reply.startswith("🛑"))
        if done:
            self.stop_agent_chat(agent_id)
            self.statusBar().showMessage(
                f"💬 {self._team_name_of(conv['a'])} 與 {self._team_name_of(conv['b'])} 的對話已結束", 6000)
            return
        conv["left"] -= 1
        me = self._team_name_of(agent_id)
        if other not in conv["intro"]:
            conv["intro"].add(other)
            text = (f"[你正在和代理「{me}」對話，主題：{conv['topic']}]\n"
                    f"你的每次回覆都會直接轉給「{me}」。請用繁體中文、每次簡短（3～6 句）；"
                    f"得出結論時在回覆最後加上「{END_MARK}」。對話期間不需要使用 send_to_agent。\n\n"
                    f"「{me}」說：\n{reply}")
        else:
            text = f"「{me}」說：\n{reply}"
        self._team_host_ask(other, text)

    # ================================================================ 每個代理的模型
    def _team_models(self) -> List[tuple]:
        combo = getattr(self, "combo_models", None)
        out = []
        if combo is None:
            return out
        for i in range(combo.count()):
            data = combo.itemData(i)
            if data and not str(data).startswith("--"):
                out.append((str(data), combo.itemText(i)))
        return out

    def _team_model_label(self, agent_id: str) -> str:
        slot = self.agent_slots.get(agent_id)
        mid = getattr(slot, "model_id", None) if slot else None
        if not mid:
            return ""
        for full, text in self._team_models():
            if full == mid:
                return text.split("·")[-1].strip()[:28]
        return mid.split(":", 1)[-1][:28]

    def _team_model_display(self, agent_id: str) -> str:
        """卡片上顯示的模型：自己選的模型，或「全域：目前全域模型」。"""
        own = self._team_model_label(agent_id)
        if own:
            return own
        try:  # 組長分派的模型（智慧路由時依角色挑、分散廠商；失敗會自動換下一個）
            from core.agent_team import team as _tm
            from core.team_roster import role_label
            mem = _tm.members.get(agent_id)
            if mem is not None and mem.model:
                return f"👥 {role_label(mem.role)}：{mem.model.split(':', 1)[-1][:24]}"
        except Exception:
            pass
        combo = getattr(self, "combo_models", None)
        cur = combo.currentText().split("·")[-1].strip() if combo is not None and combo.count() else ""
        return f"全域：{cur}" if cur else "跟隨全域設定"

    def _team_pick_model(self, agent_id: str, global_pos):
        """畫布卡片上點模型標籤：跳出尺寸受限、支援模糊搜尋與能力提示的模型選擇彈窗。"""
        from ui.model_selector_popup import ModelSelectorPopup

        slot = self.agent_slots.get(agent_id)
        if slot is None:
            return
        cur = getattr(slot, "model_id", None)
        api_mgr = getattr(self, "api_manager", None)
        if api_mgr is not None and hasattr(api_mgr, "get_models_catalog"):
            catalog = [m for m in api_mgr.get_models_catalog() if m.get("has_key", True)]
        else:
            catalog = []
            for full, text in self._team_models():
                if full == "auto_router":
                    continue
                prov, _, mod = full.partition(":")
                catalog.append({
                    "full_id": full,
                    "provider_id": prov or "provider",
                    "provider_name": text.split("·")[0].replace("🟢", "").replace("⚪", "").strip() or prov,
                    "model_id": mod or full,
                    "display_name": text.replace("🟢 ", "").replace("⚪ ", ""),
                    "has_key": "⚪" not in text,
                    "base_url": "",
                })

        combo = getattr(self, "combo_models", None)
        cur_global_txt = combo.currentText().split("·")[-1].strip() if combo is not None and combo.count() else "智慧自動路由"
        self._team_picking_agent_id = agent_id

        popup = getattr(self, "_team_model_popup", None)
        if popup is None:
            popup = ModelSelectorPopup(
                self,
                title_text="代理專用模型選擇",
                show_api_settings_button=hasattr(self, "open_api_manager_dialog"),
            )
            popup.sig_model_selected.connect(self._on_team_popup_model_selected)
            if hasattr(self, "open_api_manager_dialog"):
                popup.sig_open_api_manager.connect(self.open_api_manager_dialog)
            self._team_model_popup = popup

        popup.lbl_title.setText(f"「{slot.name}」要用的模型")
        popup.set_catalog(
            catalog,
            cur or "__follow_global__",
            include_auto_router=True,
            follow_global_label=f"目前全域設定：{cur_global_txt}",
        )
        popup.popup_at_global_pos(global_pos)

    def _on_team_popup_model_selected(self, chosen_id: str, _display_name: str = ""):
        aid = getattr(self, "_team_picking_agent_id", None)
        if not aid:
            return
        self.set_agent_model(aid, None if chosen_id == "__follow_global__" else chosen_id)
        if getattr(self, "agent_view_mode", "") == "canvas":
            self.agent_canvas.update_cards()

    def _team_model_for_active(self) -> Optional[str]:
        slot = self.agent_slots.get(getattr(self, "active_agent_id", None))
        return getattr(slot, "model_id", None) if slot else None

    def set_agent_quick_model(self, agent_id: str, model_id: Optional[str]):
        """這個代理做事中「簡單的先回答」用哪個模型（None＝不另外選：只有智慧模式才會先回答）。"""
        slot = self.agent_slots.get(agent_id)
        if slot is None:
            return
        slot.quick_model_id = model_id or None
        self.statusBar().showMessage(
            f"⚡ {slot.name} 先回答用：{model_id}" if model_id else f"⚡ {slot.name} 不另外選先回答的模型", 4000)
        self._team_schedule_save()

    def set_agent_model(self, agent_id: str, model_id: Optional[str]):
        slot = self.agent_slots.get(agent_id)
        if slot is None:
            return
        slot.model_id = model_id or None
        label = self._team_model_label(agent_id) or "跟隨全域設定"
        self.statusBar().showMessage(f"🧠 {slot.name} 改用：{label}", 4000)
        self._refresh_agent_tab_bar()
        self._team_schedule_save()

    # ================================================================ 代理右鍵選單（畫布與分頁共用）
    _SCROLL_MENU_STYLE = "QMenu { menu-scrollable: 1; }"

    def _team_fill_model_menu(self, agent_id: str, cur: Optional[str], m_model: QMenu,
                              handlers: Dict[Any, Callable[[], None]], setter=None, none_label: str = "跟隨全域設定",
                              with_search: bool = True):
        setter = setter or self.set_agent_model
        m_model.setStyleSheet(self._SCROLL_MENU_STYLE)
        a = m_model.addAction(("✓ " if not cur else "") + none_label)
        handlers[a] = lambda: setter(agent_id, None)

        groups: Dict[str, List[tuple]] = {}
        for full, text in self._team_models():
            if full == "auto_router":
                act = m_model.addAction(("✓ " if full == cur else "") + text)
                handlers[act] = (lambda f=full: setter(agent_id, f))
                continue
            prov, sep, name = text.rpartition("·")
            prov = prov.strip() if sep else "其他"
            prov = prov.lstrip("🟢⚪🔴🟡 ").strip() or "其他"
            groups.setdefault(prov, []).append((full, (name if sep else text).strip(), text))

        if groups:
            m_model.addSeparator()
        for prov, items in groups.items():
            has_cur = any(f == cur for f, _, _ in items)
            dot = "⚪ " if all("⚪" in t for _, _, t in items) else "🟢 "
            sub = m_model.addMenu(("✓ " if has_cur else dot) + f"{prov}（{len(items)}）")
            sub.setStyleSheet(self._SCROLL_MENU_STYLE)
            for full, name, _t in items:
                act = sub.addAction(("✓ " if full == cur else "") + name)
                handlers[act] = (lambda f=full: setter(agent_id, f))

        if not with_search:
            return
        m_model.addSeparator()
        a = m_model.addAction("🔍 搜尋全部模型…")

        # 等右鍵選單完全關掉再開（兩個都是 Qt.Popup，同時開會讓新彈窗一出現就被關掉）
        def _open_picker():
            pos = QCursor.pos()
            QTimer.singleShot(80, lambda: self._team_pick_model(agent_id, pos))
        handlers[a] = _open_picker

    def _team_agent_menu_extra(self, agent_id: str, menu: QMenu) -> Callable[[Any], bool]:
        handlers: Dict[Any, Callable[[], None]] = {}
        slot = self.agent_slots.get(agent_id)
        cur = getattr(slot, "model_id", None) if slot else None

        # 模型可能有上百個：子選單照供應商分一層，每層可捲動（menu-scrollable），
        # 不會像以前一樣攤成整個螢幕寬、超出畫面。最下面另有「搜尋全部模型…」。
        m_model = menu.addMenu("🧠 模型")
        self._team_fill_model_menu(agent_id, cur, m_model, handlers)
        # 同一個代理可以再選一個「先回答用」的快模型：做事中問簡單問題時由它馬上回答（主模型照常做事）
        qcur = getattr(slot, "quick_model_id", None) if slot else None
        m_quick = menu.addMenu("⚡ 先回答用的模型" + ("" if not qcur else "（已選）"))
        self._team_fill_model_menu(agent_id, qcur, m_quick, handlers, setter=self.set_agent_quick_model,
                                   none_label="不另外選（智慧模式才先回答）", with_search=False)

        if team.peer_team(agent_id):   # 畫布團隊：使用者指定組長（優先於 ⭐ 主控）
            lead, how = team.team_leader_info(agent_id)
            if lead == agent_id and how == "使用者指定":
                act = menu.addAction("👑 取消指定組長")
                handlers[act] = lambda: (team.clear_designated_leader(agent_id), self.agent_canvas.refresh())
            else:
                act = menu.addAction(f"👑 設為這個團隊的組長（目前：{self._team_name_of(lead)}，{how}）")
                handlers[act] = lambda: (team.designate_leader(agent_id), self.agent_canvas.refresh())

        others = [x for x in self.agent_slots if x != agent_id]
        if others:
            m_chat = menu.addMenu("💬 和…對話")
            for o in others:
                act = m_chat.addAction(self._team_name_of(o))
                handlers[act] = (lambda o=o: self.start_agent_chat(agent_id, o))
        if agent_id in self._team_chats:
            act = menu.addAction("⏹ 結束目前的代理對話")
            handlers[act] = lambda: self.stop_agent_chat(agent_id)

        parents = [x for x in self.agent_slots if self._team_can_attach(agent_id, x)]
        if parents:
            m_att = menu.addMenu("📎 掛到主代理底下")
            for p in parents:
                act = m_att.addAction(self._team_name_of(p))
                handlers[act] = (lambda p=p: self.attach_agent(agent_id, p))
        if self._team_can_attach(agent_id, None):
            act = menu.addAction("↩ 解除掛載（變回主代理）")
            handlers[act] = lambda: self.attach_agent(agent_id, None)

        def handle(action) -> bool:
            fn = handlers.get(action)
            if fn is None:
                return False
            fn()
            return True
        return handle

    # ================================================================ 工作區記憶
    def _team_schedule_save(self):
        if getattr(self, "_team_restoring", False) or not hasattr(self, "_team_save_timer"):
            return
        self._team_save_timer.start(800)

    def _team_workspace_state(self) -> Dict[str, Any]:
        agents = []
        for aid in self._team_ordered_ids():
            s = self.agent_slots[aid]
            own = getattr(terminal_manager, "_own", {}).get(aid)
            u = team.usage_of(aid)
            msgs = [{"role": m.get("role"), "text": (m.get("text") or "")[:20000]}
                    for m in s.messages if m.get("role") in ("user", "agent") and m.get("text")]
            agents.append({
                "agent_id": aid, "name": s.name, "parent_id": getattr(s, "parent_id", None),
                "session_id": s.session_id, "model_id": getattr(s, "model_id", None),
                "quick_model_id": getattr(s, "quick_model_id", None),
                "cwd": own.cwd if own else None, "usage": u.as_dict() if u else None,
                "messages": msgs[-MAX_SAVED_MESSAGES:],
            })
        pos = {k: [v.x(), v.y()] for k, v in self.agent_canvas.positions.items()}
        sizes = {k: [float(v[0]), float(v[1])] for k, v in getattr(self.agent_canvas, "sizes", {}).items()}
        return {
            "version": 1, "saved_at": time.time(), "agents": agents,
            "master": getattr(self, "_main_agent_id", None), "active": getattr(self, "active_agent_id", None),
            "links": [list(p) for p in terminal_manager.links()],
            "tools": [t.as_dict() for t in getattr(team, "tools", {}).values()],
            "tool_links": [list(p) for p in self._team_tool_links()],
            "positions": pos, "sizes": sizes, "view": getattr(self, "agent_view_mode", "tab"),
        }

    def save_workspace(self):
        try:
            state = self._team_workspace_state()
            WORKSPACE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = WORKSPACE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, WORKSPACE_FILE)
        except Exception as e:  # noqa: BLE001
            print(f"[workspace] 儲存失敗：{e}")

    def _team_restore_workspace(self):
        """啟動時還原上次的代理工作區；沒有存檔時回傳 None（由呼叫端建立預設代理）。"""
        try:
            state = json.loads(WORKSPACE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return None
        agents = state.get("agents") or []
        if not agents:
            return None
        self._team_restoring = True
        if not hasattr(self, "active_agent_id"):
            self.active_agent_id = None  # 啟動時還沒有任何代理
        idmap: Dict[str, str] = {}
        try:
            roots = [a for a in agents if not a.get("parent_id")]
            subs = [a for a in agents if a.get("parent_id")]
            for a in roots + subs:
                parent = idmap.get(a.get("parent_id")) if a.get("parent_id") else None
                slot = self.create_agent_slot(a.get("name") or None, parent_id=parent, focus=False)
                idmap[a["agent_id"]] = slot.agent_id
                self._team_restore_slot(slot, a)
            master = idmap.get(state.get("master"))
            if master:
                self._main_agent_id = master
            for x, y in state.get("links") or []:
                if x in idmap and y in idmap:
                    terminal_manager.link(idmap[x], idmap[y])
            if ToolNode is not None:
                for t in state.get("tools") or []:
                    try:
                        team.add_tool(ToolNode(**t))
                    except TypeError:
                        continue
                for t, a in state.get("tool_links") or []:
                    if a in idmap:
                        team.link_tool(t, idmap[a])
            for k, (x, y) in (state.get("positions") or {}).items():
                key = idmap.get(k, k)
                self.agent_canvas.positions[key] = QPointF(float(x), float(y))
            for k, wh in (state.get("sizes") or {}).items():
                if isinstance(wh, (list, tuple)) and len(wh) == 2:
                    key = idmap.get(k, k)
                    self.agent_canvas.sizes[key] = (float(wh[0]), float(wh[1]))
            active = idmap.get(state.get("active")) or next(iter(idmap.values()))
            self._update_agent_panel_names()
            self.switch_to_agent(active)
            if hasattr(self, "_refresh_nav_dots"):
                self._refresh_nav_dots()
            if hasattr(self, "_scroll_chat_to_bottom"):
                self._scroll_chat_to_bottom()
            view = state.get("view") or "tab"
            if view in ("split", "canvas"):
                QTimer.singleShot(0, lambda: self.set_agent_view(view))
            return self.agent_slots.get(active)
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            print(f"[workspace] 還原失敗：{e}")
            return self.agent_slots.get(next(iter(idmap.values()))) if idmap else None
        finally:
            self._team_restoring = False

    def _team_restore_slot(self, slot, a: Dict[str, Any]):
        slot.model_id = a.get("model_id")
        slot.quick_model_id = a.get("quick_model_id")
        session_id = a.get("session_id") or slot.session_id
        messages = None
        try:
            sess = self.history_manager.get_session(session_id)
            messages = (sess or {}).get("messages")
        except Exception:
            messages = None
        if not messages:  # 對話紀錄被清掉時，用工作區裡備份的文字還原
            messages = [{"role": m.get("role"), "text": m.get("text"), "img_b64": None} for m in a.get("messages") or []]
        slot.session_id = session_id
        slot.messages = list(messages)
        set_session = getattr(team, "set_session", None)
        if set_session:
            set_session(slot.agent_id, session_id)
        if slot.messages:
            slot.chat_browser.append("<div style='font-size:11px;color:#94a3b8;margin:8px 0;text-align:center;'>"
                                     "── 已還原上次的對話 ──</div>")
            for idx, m in enumerate(slot.messages):
                try:
                    self._render_bubble_html_for_slot(slot, m.get("role", "user"), m.get("text", ""),
                                                      m.get("img_b64"), msg_idx=idx)
                except Exception:
                    continue
            # 讓模型接得上之前的內容（之後太長會自動摘要）
            conv = [{"role": "system", "content": self.agent_brain.SYSTEM_PROMPT}]
            for m in slot.messages:
                conv.append({"role": "user" if m.get("role") == "user" else "assistant", "content": m.get("text", "")})
            self.agent_brain.conversations[session_id] = conv
            if hasattr(self, "_scroll_chat_to_bottom"):
                self._scroll_chat_to_bottom(slot.chat_browser)
        cwd = a.get("cwd")
        if cwd and os.path.isdir(cwd):
            terminal_manager._own_session(slot.agent_id).cwd = cwd
        u = a.get("usage") or {}
        usage = team.usage_of(slot.agent_id)
        if usage is not None and u:
            for k in ("context_tokens", "context_limit", "input_total", "output_total", "calls", "estimated", "model"):
                if k in u:
                    setattr(usage, k, u[k])
