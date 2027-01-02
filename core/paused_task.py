# -*- coding: utf-8 -*-
"""因為設定沒打開而停下來的任務：記住原本要做什麼、卡在哪個設定，使用者打開後接著做，不用重講一次。

- 還在等的時候打開：setting_gate 直接接著做，這裡只補一句「原本要做的是什麼」給模型。
- 這一輪已經結束才打開（等太久、Syntra 重開過）：存檔後由主視窗自動接著做；使用者自己回來講話，也會附上原本的要求。
- 使用者按過「這次不要／不要再問」的不自動接，只在他自己回來講話時告訴模型。
存在使用者資料夾，密碼和金鑰先遮掉，兩小時後失效，接手後就刪。
"""
from __future__ import annotations

import hashlib
import json
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from core import safe_io

KEEP_SECONDS = 2 * 3600
_RESUME = "需要的設定已經打開了，請接著做剛才的任務："
CURRENT: ContextVar[Optional[Tuple[str, str]]] = ContextVar("syntra_current_task", default=None)   # (對話, 使用者這次的要求)
_opened: Dict[str, str] = {}     # 對話 → 剛剛打開的設定名稱（下一個工具結果附上提醒）


def _path(session_id: str) -> Path:
    from core import runtime_paths
    name = hashlib.sha1(str(session_id).encode("utf-8")).hexdigest()[:20] + ".json"
    return Path(runtime_paths.writable_data_dir("paused_tasks")) / name


def load(session_id: str) -> Optional[Dict[str, Any]]:
    try:
        d = json.loads(_path(session_id).read_text(encoding="utf-8"))
        return d if d["items"] and time.time() - float(d["at"]) < KEEP_SECONDS else None
    except Exception:
        return None


def _write(session_id: str, d: Dict[str, Any]) -> None:
    p = _path(session_id)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        safe_io.write_text(tmp, json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except OSError:
        pass


def clear(session_id: str) -> None:
    try:
        _path(session_id).unlink(missing_ok=True)
    except OSError:
        pass


def pause(item: Dict[str, Any], reason: str, auto: bool, clean: Callable[[str], str] = str) -> None:
    """這一步因為設定沒開沒做成。背景學習之類不屬於任何對話的，不記。"""
    cur = CURRENT.get()
    if not cur or not cur[0]:
        return
    sid, request = cur
    d = load(sid)
    if not d or d["request"] != clean(request)[:2000]:
        d = {"request": clean(request)[:2000], "items": {}, "auto": True}
    d["items"][item["id"]] = {"name": item["name"], "reason": clean(reason)[:300]}
    d["auto"] = bool(d["auto"] and auto)
    d["at"] = time.time()
    _write(sid, d)


def opened(item: Dict[str, Any]) -> None:
    cur = CURRENT.get()
    if cur and cur[0]:
        _opened[cur[0]] = item["name"]


def take_reminder(session_id: str) -> str:
    """使用者剛打開設定、這一步繼續做了：提醒模型原本的目的，免得等了幾分鐘後只做完這一步就停。"""
    name = _opened.pop(session_id, "")
    cur = CURRENT.get()
    if not name or not cur:
        return ""
    return (f"（使用者剛打開了「{name}」，這一步已經可以做。原本的要求是：{cur[1][:600]}\n"
            "請接著把它做完，不要停在這裡，也不要請使用者重講一次。）")


def _still_off(d: Dict[str, Any], settings: Dict[str, Any]) -> list:
    from core.setting_gate import still_off
    return [v["name"] for k, v in d["items"].items() if still_off(settings, k)]


def begin_turn(session_id: str, request: str, settings: Dict[str, Any]) -> str:
    """每一輪開始呼叫：記下這次的要求；上次有任務卡在設定就回傳要附給模型的說明。"""
    d = load(session_id)
    goal = request
    if d:       # 「好了」「我打開了」這種短話不是新任務：之後又卡在另一個設定時，要記的仍是最初的要求
        if request.startswith(_RESUME):
            goal = d["request"]
        elif len(request) <= 20:
            goal = f"{d['request']}\n（使用者後來說：{request}）"
    CURRENT.set((session_id, goal))
    _opened.pop(session_id, None)
    if not d:
        return ""
    off = _still_off(d, settings)
    if not off:
        clear(session_id)           # 這一輪就會接手，不必再留
    elif d["auto"]:
        d["auto"] = False           # 使用者已經回來講話，之後不要再自動插進來做
        _write(session_id, d)
    names = "、".join(v["name"] for v in d["items"].values())
    state = (f"「{'、'.join(off)}」目前還是關閉的。" if off else "這些設定現在都已經打開了。")
    return ("【上一個任務因為設定沒打開而停下】\n原本的要求：" + d["request"]
            + f"\n缺的設定：{names}。{state}\n"
            "使用者這次如果是說打開了、好了、繼續，或就是同一件事：直接接著完成原本的要求，不要問他要做什麼，"
            "已經做過的步驟先確認結果、不要重做。使用者這次講的是別的事，就先做他現在要的。")


def ready(session_id: str, settings: Dict[str, Any]) -> str:
    """設定存檔後：可以自動接著做的話回傳原本的要求，否則空字串。"""
    d = load(session_id)
    return d["request"] if d and d["auto"] and not _still_off(d, settings) else ""


def resume_prompt(request: str) -> str:
    return _RESUME + request
