# -*- coding: utf-8 -*-
"""點排程卡片：看這個排程到底在做什麼、什麼時候做、怎麼做、做得怎樣。

內容全部從排程本身讀（使用者原本的要求、交給 AI 的指令、週期、完成標準、重試、執行紀錄），
不寫死任何排程。指令如果是工具呼叫（例如 launch_application --target ...），拆成看得懂的欄位。
"""
from __future__ import annotations

import datetime
import shlex
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

# 常見工具名稱的白話說明；沒列到的照原名顯示（不影響功能）
_TOOL_WORDS = {
    "launch_application": "打開應用程式",
    "open_url": "打開網址",
    "web_search": "上網搜尋",
    "run_shell": "執行指令",
    "send_to_phone": "傳到手機",
}
_ARG_WORDS = {"target": "目標", "purpose": "目的", "plan": "做法", "url": "網址", "query": "搜尋內容",
              "command": "指令", "path": "路徑", "text": "內容"}


def _fmt(ts: Any) -> str:
    try:
        ts = float(ts or 0)
    except Exception:
        return "—"
    if ts <= 0:
        return "—"
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def parse_tool_prompt(prompt: str) -> Optional[Tuple[str, List[Tuple[str, str]]]]:
    """「工具名 --參數 值 …」拆成 (工具, [(參數, 值)…])；一般的文字指令回傳 None"""
    text = (prompt or "").strip()
    if not text or " --" not in text:
        return None
    head = text.split(None, 1)[0]
    if not head.replace("_", "").isalnum() or not head.islower():
        return None
    try:
        parts = shlex.split(text, posix=False)
    except ValueError:
        return None
    args: List[Tuple[str, str]] = []
    key = None
    for p in parts[1:]:
        if p.startswith("--"):
            if key is not None:
                args.append((key, ""))
            key = p[2:]
        elif key is not None:
            args.append((key, p.strip('"')))
            key = None
    if key is not None:
        args.append((key, ""))
    return (head, args) if args else None


def schedule_facts(task: Dict[str, Any]) -> Dict[str, Any]:
    """整理成要顯示的段落（純資料，方便測試）"""
    from core import schedule_recurrence as rec
    from core.schedule_runner import status_label

    if task.get("status") == "running":
        state = ("run", "執行中")
    elif not task.get("enabled"):
        state = ("off", "已停用")
    elif task.get("status") == "waiting":
        state = ("wait", f"等待中（{task.get('wait_reason') or '忙碌'}）")
    else:
        state = ("on", "已啟用")

    when = [("多久做一次", rec.describe(task))]
    when.append(("類型", "只做一次" if task.get("one_shot") else "重複執行"))
    if task.get("enabled"):
        when.append(("下次執行", _fmt(task.get("next_run"))))
    if task.get("end_at"):
        when.append(("結束時間", _fmt(task.get("end_at"))))
    if task.get("max_runs"):
        when.append(("最多執行", f"{task['max_runs']} 次"))
    when.append(("已經執行", f"{int(task.get('run_count') or 0)} 次"))
    if task.get("catch_up"):
        when.append(("電腦關著錯過時", {"once": "開機後補做一次", "all": "每次都補做", "skip": "不補做"}
                     .get(str(task["catch_up"]), str(task["catch_up"]))))

    how = []
    if task.get("done_when"):
        how.append(("做到什麼算完成", task["done_when"]))
    how.append(("失敗時", f"重試最多 {int(task.get('max_retries') or 0)} 次，每次間隔 "
                         f"{float(task.get('retry_delay_minutes') or 0):g} 分鐘"))
    how.append(("最長執行時間", f"{float(task.get('run_timeout_minutes') or 0):g} 分鐘，超過就停止"))

    history = []
    for h in reversed(task.get("history") or []):
        mark = "" if h.get("verified", True) else "（AI 沒有回報，依回覆推定）"
        history.append({"when": _fmt(h.get("finished") or h.get("started")), "status": h.get("status") or "",
                        "label": status_label(h.get("status")) + mark, "summary": h.get("summary") or ""})
    if not history and task.get("last_status"):
        history.append({"when": _fmt(task.get("last_run")), "status": task["last_status"],
                        "label": status_label(task["last_status"]), "summary": task.get("last_summary") or ""})
    ok = sum(1 for h in history if h["status"] == "success")
    return {"name": task.get("name") or task.get("id") or "排程", "state": state,
            "request": task.get("request") or "", "prompt": task.get("prompt") or "",
            "tool": parse_tool_prompt(task.get("prompt") or ""),
            "when": when, "how": how, "history": history, "ok": ok, "fail": len(history) - ok}


_CSS = """
QDialog { background: #0B0C0F; }
QLabel { color: #E6E8EC; background: transparent; }
QLabel#muted { color: #8A919E; font-size: 12px; }
QLabel#h { color: #B7BDC8; font-size: 12px; font-weight: 600; letter-spacing: 0.5px; }
QFrame#card { background: #14161B; border: 1px solid rgba(255,255,255,0.08); border-radius: 10px; }
QPushButton { background: #1A1C22; color: #E6E8EC; border: 1px solid rgba(255,255,255,0.10);
              border-radius: 8px; padding: 7px 14px; }
QPushButton:hover { background: #23262F; }
QPushButton#primary { background: #5B8CFF; border-color: #5B8CFF; color: white; }
QPushButton#danger { color: #FF8A8A; }
QScrollArea { border: none; background: transparent; }
"""
_STATE_COLOR = {"on": "#7FE0AE", "run": "#FFC979", "wait": "#8FB3FF", "off": "#8A919E"}
_RESULT_COLOR = {"success": "#7FE0AE", "failed": "#FF8A8A", "error": "#FF8A8A", "timeout": "#FF8A8A"}


class ScheduleDetailDialog(QDialog):
    def __init__(self, task: Dict[str, Any], parent=None, on_run: Optional[Callable[[], None]] = None,
                 on_toggle: Optional[Callable[[], None]] = None, on_delete: Optional[Callable[[], None]] = None):
        super().__init__(parent)
        f = self.facts = schedule_facts(task)
        self.setWindowTitle(f"排程：{f['name']}")
        self.resize(560, 640)
        self.setStyleSheet(_CSS)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        top = QHBoxLayout()
        title = QLabel(f["name"])
        title.setStyleSheet("font-size: 18px; font-weight: 600;")
        title.setWordWrap(True)
        top.addWidget(title, 1)
        key, text = f["state"]
        chip = QLabel(f"● {text}")
        chip.setStyleSheet(f"color: {_STATE_COLOR.get(key, '#8A919E')}; font-size: 12px;")
        top.addWidget(chip, 0, Qt.AlignTop)
        root.addLayout(top)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(12)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        # 它要做什麼
        what = self._section(lay, "它要做什麼")
        if f["request"]:
            self._para(what, "你當時說的", f["request"])
        if f["tool"]:
            tool, args = f["tool"]
            self._para(what, "AI 會用的工具", f"{_TOOL_WORDS.get(tool, tool)}（{tool}）")
            grid = QGridLayout()
            grid.setHorizontalSpacing(12)
            for r, (k, v) in enumerate(args):
                kl = QLabel(_ARG_WORDS.get(k, k))
                kl.setObjectName("muted")
                vl = QLabel(v or "—")
                vl.setWordWrap(True)
                vl.setTextInteractionFlags(Qt.TextSelectableByMouse)
                grid.addWidget(kl, r, 0, Qt.AlignTop)
                grid.addWidget(vl, r, 1)
            grid.setColumnStretch(1, 1)
            what.addLayout(grid)
        else:
            self._para(what, "交給 AI 的指令", f["prompt"] or "（沒有內容）")

        # 什麼時候做
        self._rows(self._section(lay, "什麼時候做"), f["when"])
        # 怎麼做
        self._rows(self._section(lay, "怎麼做"), f["how"])

        # 做得怎樣
        hist = self._section(lay, f"執行紀錄（成功 {f['ok']}，失敗 {f['fail']}）" if f["history"] else "執行紀錄")
        if not f["history"]:
            empty = QLabel("還沒有執行過。按下方「立即執行」可以先試一次。")
            empty.setObjectName("muted")
            hist.addWidget(empty)
        for h in f["history"][:30]:
            row = QVBoxLayout()
            row.setSpacing(2)
            head = QLabel(f"<span style='color:{_RESULT_COLOR.get(h['status'], '#B7BDC8')}'>●</span> "
                          f"{h['label']}　<span style='color:#8A919E'>{h['when']}</span>")
            row.addWidget(head)
            if h["summary"]:
                s = QLabel(h["summary"])
                s.setWordWrap(True)
                s.setObjectName("muted")
                s.setTextInteractionFlags(Qt.TextSelectableByMouse)
                row.addWidget(s)
            hist.addLayout(row)
        lay.addStretch(1)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        if on_delete:
            b = QPushButton("刪除")
            b.setObjectName("danger")
            b.clicked.connect(lambda: (self.accept(), on_delete()))
            btns.addWidget(b)
        btns.addStretch(1)
        if on_toggle:
            b = QPushButton("停用" if key in ("on", "run", "wait") else "啟用")
            b.clicked.connect(lambda: (self.accept(), on_toggle()))
            btns.addWidget(b)
        if on_run:
            b = QPushButton("立即執行")
            b.setObjectName("primary")
            b.clicked.connect(lambda: (self.accept(), on_run()))
            btns.addWidget(b)
        close = QPushButton("關閉")
        close.clicked.connect(self.reject)
        btns.addWidget(close)
        root.addLayout(btns)

    @staticmethod
    def _section(parent_lay, title: str) -> QVBoxLayout:
        h = QLabel(title)
        h.setObjectName("h")
        parent_lay.addWidget(h)
        card = QFrame()
        card.setObjectName("card")
        inner = QVBoxLayout(card)
        inner.setContentsMargins(14, 12, 14, 12)
        inner.setSpacing(8)
        parent_lay.addWidget(card)
        return inner

    @staticmethod
    def _para(lay, label: str, text: str) -> None:
        k = QLabel(label)
        k.setObjectName("muted")
        v = QLabel(text)
        v.setWordWrap(True)
        v.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(k)
        lay.addWidget(v)

    @staticmethod
    def _rows(lay, rows) -> None:
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        for r, (k, v) in enumerate(rows):
            kl = QLabel(k)
            kl.setObjectName("muted")
            vl = QLabel(str(v))
            vl.setWordWrap(True)
            grid.addWidget(kl, r, 0, Qt.AlignTop)
            grid.addWidget(vl, r, 1)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
