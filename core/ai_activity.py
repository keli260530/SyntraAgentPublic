# -*- coding: utf-8 -*-
"""AI 活動紀錄：給「AI 活動監控」面板看 AI 現在開了哪些軟體、在學什麼、有哪些指令／腳本正在跑。

只存在記憶體（重開 Syntra 就清空），不寫檔、不含指令輸出內容；指令文字會先遮掉金鑰。
各處呼叫：
- 開軟體成功：record_app_launch(...)（app_discovery_and_launcher.smart_launch_application）
- 跑指令：token = command_started(...)；結束時 command_finished(token, exit_code)
  （desktop_controller 背景指令、agent_terminal 代理終端）
"""
from __future__ import annotations

import itertools
import re
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional

_LOCK = threading.Lock()
_APPS: Deque[Dict[str, Any]] = deque(maxlen=60)
_RUNNING: Dict[int, Dict[str, Any]] = {}
_FINISHED: Deque[Dict[str, Any]] = deque(maxlen=30)
_IDS = itertools.count(1)

_SECRET_RE = re.compile(
    r"(?i)((?:api[_-]?key|token|secret|password|passwd|pwd|authorization)\s*[=:]\s*(?:bearer\s+|basic\s+)?"
    r"|bearer\s+)([^\s'\"]+)"
    r"|\b(sk-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z_\-]{20,}|AQ\.[0-9A-Za-z_\-]{30,}|gh[pousr]_[A-Za-z0-9]{20,})")


def _mask(cmd: str, limit: int = 300) -> str:
    def rep(m):
        if m.group(1):
            return m.group(1) + "••••"
        return "••••"
    s = _SECRET_RE.sub(rep, str(cmd or "")).strip()
    return s if len(s) <= limit else s[:limit] + "…"


def _learning_source() -> str:
    try:
        from core import app_auto_mapper
        st = app_auto_mapper.learning_status()
        if st.get("active"):
            return "學軟體：" + (st.get("what") or "")
    except Exception:
        pass
    return "對話任務"


# ---------------------------------------------------------------- 軟體
def record_app_launch(name: str, process_name: str = "", hwnd: int = 0, path: str = "",
                      source: str = "") -> None:
    try:
        entry = {"name": str(name or process_name or "?"), "process_name": str(process_name or ""),
                 "hwnd": int(hwnd or 0), "path": str(path or ""), "source": source or _learning_source(),
                 "ts": time.time()}
        with _LOCK:
            _APPS.appendleft(entry)
    except Exception:
        pass


def _window_alive(hwnd: int) -> Optional[bool]:
    if not hwnd:
        return None
    try:
        import win32gui
        return bool(win32gui.IsWindow(hwnd))
    except Exception:
        return None


def close_app_window(hwnd: int) -> Dict[str, Any]:
    """使用者在監控面板按「關閉」：像按視窗右上角 ✕ 一樣請它關閉（有未存檔內容時軟體會自己問要不要存）。"""
    if not hwnd:
        return {"ok": False, "message": "這個軟體沒有記到視窗，無法關閉。"}
    try:
        import win32con
        import win32gui
        if not win32gui.IsWindow(hwnd):
            return {"ok": False, "message": "這個視窗已經關閉了。"}
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        return {"ok": True, "message": "已請它關閉（若有未儲存的內容，軟體會跳出詢問）。"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": f"關閉失敗：{e}"}


def opened_apps(limit: int = 30) -> List[Dict[str, Any]]:
    with _LOCK:
        items = [dict(a) for a in list(_APPS)[:limit]]
    for a in items:
        a["alive"] = _window_alive(a.get("hwnd") or 0)
    return items


# ---------------------------------------------------------------- 指令／腳本
_STOPPERS: Dict[int, Callable[[], Any]] = {}


def command_started(command: str, kind: str = "指令", by: str = "", pid: int = 0,
                    stop_fn: Optional[Callable[[], Any]] = None) -> int:
    """stop_fn：面板上按這一列的「停止」時呼叫，只終止這一個指令。"""
    try:
        token = next(_IDS)
        with _LOCK:
            _RUNNING[token] = {"id": token, "command": _mask(command), "kind": kind, "by": by or "",
                               "pid": int(pid or 0), "started": time.time(), "stoppable": stop_fn is not None}
            if stop_fn is not None:
                _STOPPERS[token] = stop_fn
        return token
    except Exception:
        return 0


def stop_command(token: int) -> Dict[str, Any]:
    """只停這一個執行中的指令（使用者在監控面板按的）。"""
    with _LOCK:
        item = _RUNNING.get(token)
        fn = _STOPPERS.get(token)
        if item is not None:
            item["stopping"] = True
    if item is None:
        return {"ok": False, "message": "這個指令已經結束了。"}
    if fn is None:
        return {"ok": False, "message": "這個指令沒辦法單獨停止，請用「中止全部執行中指令」。"}
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": f"停止失敗：{e}"}
    return {"ok": True, "message": f"已停止：{item.get('command', '')[:60]}"}


def command_set_pid(token: int, pid: int) -> None:
    with _LOCK:
        if token in _RUNNING:
            _RUNNING[token]["pid"] = int(pid or 0)


def command_finished(token: int, exit_code: Any = None) -> None:
    if not token:
        return
    with _LOCK:
        item = _RUNNING.pop(token, None)
        _STOPPERS.pop(token, None)
        if item is not None:
            if item.pop("stopping", False):
                item["stopped_by_user"] = True
            item["ended"] = time.time()
            item["exit_code"] = exit_code
            _FINISHED.appendleft(item)


def running_commands() -> List[Dict[str, Any]]:
    with _LOCK:
        return sorted((dict(v) for v in _RUNNING.values()), key=lambda x: x["started"])


def recent_commands(limit: int = 15) -> List[Dict[str, Any]]:
    with _LOCK:
        return [dict(v) for v in list(_FINISHED)[:limit]]


def stop_everything(pause_learning: bool = True) -> Dict[str, Any]:
    """一鍵停止：停掉學軟體（並暫停之後的自動學習）＋每一個執行中的指令／腳本。
    不會關掉 AI 開的軟體視窗（裡面可能有使用者沒存的東西）。"""
    learning_msg = ""
    try:
        from core import app_auto_mapper
        res = app_auto_mapper.request_learning_stop(pause_auto=pause_learning)
        learning_msg = "學軟體已停止" if res.get("was_running") else ""
    except Exception:
        pass
    with _LOCK:
        tokens = list(_RUNNING.keys())
    stopped = sum(1 for t in tokens if stop_command(t).get("ok"))
    parts = [p for p in (learning_msg, f"停止 {stopped} 個執行中的指令" if stopped else "") if p]
    msg = "已一鍵停止：" + "、".join(parts) + "。" if parts else "目前沒有正在進行的學習或指令。"
    if pause_learning:
        msg += "自動學軟體已暫停，要恢復請按「▶ 繼續自動學軟體」。"
    return {"ok": True, "commands_stopped": stopped, "learning_stopped": bool(learning_msg), "message": msg}


# ---------------------------------------------------------------- 整體快照
def snapshot() -> Dict[str, Any]:
    learning: Dict[str, Any] = {}
    try:
        from core import app_auto_mapper
        learning = app_auto_mapper.learning_status()
        learning["queue"] = [{"key": q.get("key"), "name": q.get("name") or q.get("key")}
                             for q in app_auto_mapper.load_test_queue()][:30]
        learning["never_scan"] = app_auto_mapper.never_scan_list()
    except Exception:
        pass
    return {"apps": opened_apps(), "learning": learning, "running": running_commands(),
            "recent": recent_commands(), "ts": time.time()}


def _reset_for_tests() -> None:
    with _LOCK:
        _APPS.clear()
        _RUNNING.clear()
        _STOPPERS.clear()
        _FINISHED.clear()
