# -*- coding: utf-8 -*-
"""
做事需要的設定沒打開時：跳通知說明原因，按鈕帶使用者到那個設定；使用者自己打開後，原本的工作接著做。

- AI 不能替使用者打開設定，這裡也沒有任何「幫忙打開」的程式，只會帶路和等待。
- 原因由程式依「現在要做的步驟」產生，不採用模型自己寫的話，免得被網頁或檔案裡的文字拿來騙人。
- 按「這次不要」或沒理它：30 分鐘內同一個設定不再問；按「不要再問」：之後都不問（設定打開後自動解除）。
"""
from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any, Callable, Dict, Optional

WAIT_SECONDS = 180           # 沒人理多久就先跳過
WAIT_OPENED_SECONDS = 600    # 已經去設定了，多給一點時間
QUIET_SECONDS = 30 * 60

NOTIFIER: Optional[Callable[[Dict[str, Any]], None]] = None     # 主視窗註冊：收到通知就顯示
PENDING: Dict[str, Dict[str, Any]] = {}
_quiet_until: Dict[str, float] = {}
_declined: set = set()       # 使用者按過「這次不要／不要再問」的設定：之後打開也不自動接著做


def for_tool(settings: Dict[str, Any], tool_name: str) -> Optional[Dict[str, Any]]:
    """這個工具是被哪個設定擋住的 → 設定的名稱與位置。不是設定擋的回 None。"""
    from core import permissions as p
    feat = p._TOOL_FEATURE.get(tool_name)
    if feat and not p.feature_enabled(settings, *feat):
        parent_off = not p.feature_enabled(settings, feat[0])
        return {"id": f"feature:{feat[0]}" if parent_off else f"feature:{feat[0]}.{feat[1]}",
                "name": p._FEATURE_LABEL[feat[1]], "tab": "權限與功能"}
    gkey = p._GOOGLE_TOOL_SCOPE.get(tool_name)
    if gkey and not p._section(settings, "google_scopes").get(gkey):
        return {"id": f"google:{gkey}", "name": p._GOOGLE_LABEL[gkey], "tab": "權限與功能"}
    cat = p._TOOL_CATEGORY.get(tool_name)
    if cat and p.agent_policy(settings, cat) == p.DENY:
        return {"id": f"agent:{cat}", "name": p._CATEGORY_LABEL[cat], "tab": "權限與功能"}
    return None


def for_app(name: str) -> Dict[str, Any]:
    return {"id": f"app:{name}", "name": name, "tab": "應用程式"}


LEARN_SCOPE = {"id": "learn:scope", "name": "可以自動學習的軟體類別", "tab": "應用程式"}


def still_off(settings: Dict[str, Any], item_id: str) -> bool:
    """「不要再問」的那個設定現在是不是還關著。"""
    from core import permissions as p
    kind, _, key = item_id.partition(":")
    if kind == "agent":
        return p.agent_policy(settings, key) == p.DENY
    if kind == "google":
        return not p._section(settings, "google_scopes").get(key)
    if kind == "feature":
        return not p.feature_enabled(settings, *key.split(".", 1))
    if kind == "app":
        return p.blocked_app(settings, key) is not None
    from core.app_auto_mapper import LEARN_FLAGS
    apps = (settings.get("permissions") or {}).get("apps") or {}
    return not any(apps.get(f) for f in LEARN_FLAGS.values())


# 原因的句子集中放這裡，才會被抽去翻譯
def reason_tool(what: str) -> str:
    return f"這一步要「{what}」，但這個設定目前是關閉的。"


def reason_app(what: str, app: str) -> str:
    return f"這一步要「{what}」，但「{app}」還沒開放給 AI 使用。"


_LEARN_REASON = {
    "games": "遊戲：AI 操作可能違反遊戲規定",
    "anticheat": "有反作弊的遊戲：帳號可能被停權",
    "system": "系統程式：操作錯誤可能影響電腦",
    "installer": "安裝、移除、修復程式：打開就可能改動電腦",
    "sensitive": "聊天和付款程式：可能碰到私人訊息或金錢",
}


def reason_learn(kinds: Dict[str, int]) -> str:
    """kinds：{類別: 幾個}。一類一行：為什麼預設不學、這批有幾個。"""
    return "\n".join(["這批軟體裡有預設不會學的，要你同意才學："]
                     + [f"• {_LEARN_REASON[k]}（{n}）" for k, n in kinds.items()])


def _muted(brain) -> list:
    try:
        return list((brain.settings_manager.get_raw() or {}).get("setting_notice_muted") or [])
    except Exception:
        return []


def _set_muted(brain, items: list) -> None:
    try:
        brain.settings_manager.set("setting_notice_muted", items)
    except Exception:
        pass


def respond(notice_id: str, answer: str) -> None:
    """介面回報：open（去設定了）／later（這次不要）／never（不要再問）。"""
    n = PENDING.get(notice_id)
    if n is not None:
        n["answer"] = answer
        if answer == "open":
            n["deadline"] = time.monotonic() + WAIT_OPENED_SECONDS


async def ask(brain, item: Optional[Dict[str, Any]], reason: str, is_on: Callable[[], bool]) -> bool:
    """跳通知並等使用者決定。真的打開了才回 True；沒有介面、不想開、逾時、停止都回 False。"""
    if item is None:
        return False
    from core import paused_task
    clean = getattr(getattr(brain, "security_guard", None), "sanitize_secrets", None) or str
    iid = item["id"]
    if NOTIFIER is None or iid in _muted(brain) or time.monotonic() < _quiet_until.get(iid, 0):
        paused_task.pause(item, reason, iid not in _declined, clean)
        return False
    from core import turn_cancel
    from core.ai_bridge import REMOTE_AI
    notice = next((n for n in PENDING.values() if n["item"]["id"] == iid), None)   # 同時好幾步都缺同一個設定：只跳一次
    mine = notice is None
    if mine:
        notice = {"id": uuid.uuid4().hex[:10], "item": dict(item), "reason": reason, "answer": "", "closed": False,
                  "remote_job": REMOTE_AI.get(), "deadline": time.monotonic() + WAIT_SECONDS}
        PENDING[notice["id"]] = notice
        try:
            NOTIFIER(notice)
        except Exception:
            PENDING.pop(notice["id"], None)
            return False
    ok = False
    try:
        while time.monotonic() < notice["deadline"] and not notice["closed"]:
            if is_on():
                ok = True
                break
            if notice["answer"] in ("later", "never") or turn_cancel.cancelled() \
                    or getattr(getattr(brain, "security_guard", None), "emergency_stop_triggered", False) is True:
                break
            await asyncio.sleep(0.3)
        ok = ok or is_on()
        if ok:
            _declined.discard(iid)
            paused_task.opened(item)
        elif not turn_cancel.cancelled():      # 使用者按了停止就是不做了，不用記
            refused = notice["answer"] in ("later", "never")
            (_declined.add if refused else _declined.discard)(iid)
            paused_task.pause(item, reason, not refused, clean)
        return ok
    finally:
        if mine:
            notice["closed"] = True
            PENDING.pop(notice["id"], None)
            if ok:
                _quiet_until.pop(iid, None)
            else:
                _quiet_until[iid] = time.monotonic() + QUIET_SECONDS
                if notice["answer"] == "never":
                    _set_muted(brain, sorted(set(_muted(brain)) | {iid}))
