"""一次規劃好幾步（run_steps）：有把握的連續動作一次送出，程式一步一步做、每步都檢查，不如預期立刻停。

以前每一步都要問一次模型；開程式 → 按選單 → 打字 → 存檔就要問四次。現在模型一次把這幾步講好，
程式照順序做，每一步仍走原本同一套關卡（應用程式授權、權限詢問、不覆蓋使用者的檔案、緊急停止、逐步確認）。
這些情況會馬上停下，把目前畫面交回給模型重新決定：
- 這一步失敗、被擋下、被使用者打斷；
- 畫面沒有任何變化，或等不到模型自己說好的「做完應該看到什麼」；
- 使用者中途插話。
畫面一變，舊的座標和元件編號就不準了，所以只有第一步可以用座標或 #編號，後面的要用名稱。
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable, Dict, List, Tuple

from .live_vision import ACTION_TOOLS, SLOW_TOOLS

TOOL_NAME = "run_steps"
ALLOWED = ACTION_TOOLS | {"computer_wait"}
MAX_STEPS = 8
EXPECT_WAIT_S = 3.0
_COORD_KEYS = ("x", "y", "x1", "y1", "x2", "y2", "start_x", "start_y", "end_x", "end_y")
_ID_KEYS = ("element_id", "element", "target", "node_id", "element_id_or_name")

TOOL_SPEC: Dict[str, Any] = {
    "name": TOOL_NAME,
    "description": (
        "把接下來 2～8 個你有把握的連續畫面動作一次送出，系統會依序執行並逐步檢查；任何一步失敗、畫面沒變化、"
        "或等不到 expect 就立刻停下，並附上當時的畫面讓你重新決定。比一步一步呼叫快很多。"
        "適合流程固定的操作（開程式→按選單→輸入→存檔）；不確定下一個畫面長怎樣時，不要硬猜，一次一步就好。"
        "可用的動作：" + "、".join(sorted(ALLOWED)) + "。只有第一步能用座標或 #編號，後面的步驟請用元件名稱。"),
    "parameters": {"type": "object", "properties": {
        "goal": {"type": "string", "description": "這幾步做完要達成什麼"},
        "steps": {"type": "array", "items": {"type": "object", "properties": {
            "tool": {"type": "string", "description": "動作工具名稱"},
            "args": {"type": "object", "description": "該工具的參數"},
            "expect": {"type": "object", "description": "這一步做完應該看到什麼（盡量填）", "properties": {
                "window": {"type": "string", "description": "會出現標題包含這段字的視窗"},
                "text": {"type": "string", "description": "目前視窗裡會出現這段字"},
                "gone": {"type": "string", "description": "標題包含這段字的視窗會消失"}}}},
            "required": ["tool", "args"]}}},
        "required": ["goal", "steps"]},
}


def volatile_target(args: Dict[str, Any], tool: str = "") -> bool:
    """用的是座標、視窗代號或 #編號（畫面一變就不準）。開程式的名稱可以就是數字（例如 2048），不算編號。"""
    if tool in SLOW_TOOLS:
        return False
    if any(args.get(k) is not None for k in _COORD_KEYS):
        return True
    return any(re.fullmatch(r"#?\d+", str(args.get(k) or "").strip()) for k in _ID_KEYS)


def validate(args: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    """回傳 (整理好的步驟, 錯誤)。整份計畫先檢查完才開始做，不會做到一半才發現寫錯。"""
    raw = args.get("steps")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    if not isinstance(raw, list) or not raw:
        return [], "steps 要是一個動作清單"
    if len(raw) > MAX_STEPS:
        return [], f"一次最多 {MAX_STEPS} 步，請先送前幾步，看到結果再繼續"
    out = []
    for i, s in enumerate(raw, 1):
        if not isinstance(s, dict) or not isinstance(s.get("args", {}), dict):
            return [], f"第 {i} 步格式不對，要有 tool 和 args"
        name = str(s.get("tool") or "")
        if name not in ALLOWED:
            return [], f"第 {i} 步的 {name or '（沒寫工具）'} 不能放在 run_steps 裡，請單獨呼叫"
        a = dict(s.get("args") or {})
        if i > 1 and volatile_target(a, name):
            return [], f"第 {i} 步用了座標或 #編號：前面的步驟會改變畫面，到時就不準了。請改用元件名稱，或把它留到下一次"
        exp = s.get("expect") if isinstance(s.get("expect"), dict) else {}
        exp = {k: str(v).strip() for k, v in exp.items() if k in ("window", "text", "gone") and str(v or "").strip()}
        out.append({"tool": name, "args": a, "expect": exp})
    return out, ""


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def missing(expect: Dict[str, str]) -> str:
    """還沒看到的預期（空字串＝都符合）。只在本機比對，不送出任何內容。"""
    from . import app_live_watch as _w
    wins = _w._list_top_windows()
    titles = [_norm(w.get("title")) for w in wins]
    if expect.get("window") and not any(_norm(expect["window"]) in t for t in titles):
        return f"沒有出現標題含「{expect['window']}」的視窗"
    if expect.get("gone") and any(_norm(expect["gone"]) in t for t in titles):
        return f"「{expect['gone']}」視窗還在"
    if expect.get("text"):
        try:
            import win32gui
            hwnd = win32gui.GetForegroundWindow()
        except Exception:
            hwnd = 0
        texts, buttons = _w._read_window_text(hwnd, max_nodes=300) if hwnd else ([], [])
        if _norm(expect["text"]) not in _norm(" ".join([*texts, *buttons])):
            return f"目前視窗裡沒看到「{expect['text']}」"
    return ""


def wait_expect(expect: Dict[str, str], stop: Callable[[], bool] = lambda: False, timeout: float = EXPECT_WAIT_S,
                check=None, sleep=time.sleep, clock=time.monotonic) -> str:
    check, t0 = check or missing, clock()
    while True:
        why = check(expect)
        if not why or stop() or clock() - t0 >= timeout:
            return why
        sleep(0.2)


def report(goal: str, steps: List[Dict[str, Any]], done: int, why: str, last_out: str) -> str:
    """給模型看的結果。why 空字串＝全部做完。"""
    lines = [f"{'✅' if i < done else '⛔' if i == done else '⏭️'} {i + 1}. {s['tool']}"
             + ("" if i <= done else "（還沒做）") for i, s in enumerate(steps)]
    d = {"ok": not why, "goal": goal, "steps_done": done, "steps_total": len(steps), "progress": lines}
    if why:
        d["stopped_because"] = why
        d["next"] = "前面打勾的已經做完，不要重做；請看目前畫面，從停下的那一步重新決定怎麼做。"
    if last_out:
        d["last_step_result"] = last_out[:1500]
    return json.dumps(d, ensure_ascii=False)


# ─────────────────────────── 流程重用 ───────────────────────────

def replayable(steps: List[Dict[str, Any]]) -> bool:
    """成功做法能不能整串重用：2～8 步、都是可用的動作、沒有座標／編號／視窗代號、參數沒被截短。"""
    if not 2 <= len(steps) <= MAX_STEPS or any(s.get("tool") not in ALLOWED for s in steps):
        return False
    for s in steps:
        a = s.get("args") or {}
        if volatile_target(a, s.get("tool")) or a.get("hwnd") or any(isinstance(v, str) and v.endswith("…") for v in a.values()):
            return False
    return True


