"""長任務分段驗收：先講好分幾段、每段怎樣才算完成；做完一段由程式檢查，沒過只重做那一段。

- 檢查由程式做，不是模型自己說好就好：檔案有沒有真的產生（而且是這件工作開始之後才改的）、裡面有沒有該有的字、
  指定的視窗／文字有沒有出現。沒辦法用程式檢查的段落可以自評，但會明講「未經程式確認」。
- 進度跟著對話存在使用者資料夾：中斷、關掉重開後說「繼續」，會先重新檢查做完的段落，再從沒過的那段接著做。
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from core import safe_io

TOOL_NAME = "task_segments"
MAX_NUDGES = 2
KEEP_DAYS = 14
TOOL_SPEC: Dict[str, Any] = {
    "name": TOOL_NAME,
    "description": (
        "工作有好幾個階段（例如蒐集資料→整理成表→做成報告→寄出前檢查）時使用，簡單的工作不要用。"
        "action=plan：開始前把工作分成 2～8 段。action=finish：做完一段時呼叫，附上 checks 讓系統檢查；"
        "沒通過就只重做那一段，已通過的不要動。action=status：看進度。"
        "寫程式、有明確對錯可以驗證的工作：先把驗收測試寫好，用 action=lock_tests 上鎖，再開始寫成品（不用先 plan）；"
        "上鎖後不能改測試，系統會自己執行它。測試本身寫錯才用 action=unlock_tests 請使用者決定。"),
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["plan", "finish", "status", "lock_tests", "unlock_tests"]},
        "tests": {"type": "array", "items": {"type": "string"},
                  "description": "lock_tests 用：驗收測試檔的完整路徑（Python）。要涵蓋每一條要求與邊界情況"},
        "reason": {"type": "string", "description": "unlock_tests 用：測試哪裡寫錯、應該是什麼（會給使用者看）"},
        "segments": {"type": "array", "items": {"type": "string"}, "description": "plan 用：每段要完成什麼，依順序"},
        "segment": {"type": "integer", "description": "finish 用：第幾段（從 1 開始）"},
        "checks": {"type": "array", "description": "finish 用：怎麼確認這段真的完成", "items": {
            "type": "object", "properties": {
                "type": {"type": "string", "enum": ["file", "window", "text", "self"],
                         "description": "file＝檔案有產生；window＝視窗標題；text＝目前視窗裡的字；self＝沒辦法用程式檢查，自己評估"},
                "path": {"type": "string", "description": "file 用：檔案完整路徑"},
                "contains": {"type": "string", "description": "file／window／text 用：要有的字；self 用：你怎麼確認的"}},
            "required": ["type"]}}},
        "required": ["action"]},
}


def _path(session_id: str, data_dir: Optional[Path] = None) -> Path:
    if data_dir is None:
        from core import runtime_paths as _rp
        data_dir = _rp.writable_data_dir("task_segments")
    return Path(data_dir) / (hashlib.sha1(str(session_id).encode("utf-8")).hexdigest()[:20] + ".json")


def load(session_id: str, data_dir: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    p = _path(session_id, data_dir)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if time.time() - float(d["updated"]) < KEEP_DAYS * 86400 else None
    except Exception:
        return None


def _save(session_id: str, d: Dict[str, Any], data_dir: Optional[Path] = None) -> None:
    d["updated"] = time.time()
    p = _path(session_id, data_dir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        safe_io.write_text(tmp, json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except OSError:
        pass


def _file_text(p: Path) -> str:
    try:
        if p.suffix.lower() in (".docx", ".pptx", ".xlsx", ".xlsm", ".pdf"):
            from . import doc_extract
            return doc_extract.extract_text(p, max_chars=500_000) or ""
        return p.read_bytes()[:2_000_000].decode("utf-8", "replace")
    except Exception:
        return ""


def check(c: Dict[str, Any], since: float) -> str:
    """這項檢查沒過的原因；空字串＝通過。since>0 時檔案必須是那之後改的（擋掉拿舊檔案交差）。"""
    from .action_plan import _norm, missing
    kind, want = c.get("type"), str(c.get("contains") or "").strip()
    if kind == "file":
        p = Path(str(c.get("path") or ""))
        if not p.is_absolute() or not p.is_file():
            return f"找不到檔案：{c.get('path')}"
        st = p.stat()
        if st.st_size == 0:
            return f"{p.name} 是空的"
        if since and st.st_mtime < since - 2:
            return f"{p.name} 是這件工作開始之前就有的舊檔案，這次沒有更新"
        if want and _norm(want) not in _norm(_file_text(p)):
            return f"{p.name} 裡沒有「{want}」"
        return ""
    if kind in ("window", "text"):
        return missing({kind: want}) if want else f"{kind} 檢查要填 contains"
    if kind == "self":
        return "" if len(want) >= 4 else "自己評估的話，contains 要寫清楚你怎麼確認的"
    return f"不認得的檢查方式：{kind}"


def _key(c: Dict[str, Any]) -> str:
    return str(Path(str(c.get("path") or ""))).lower()


def _unchanged(c: Dict[str, Any], d: Dict[str, Any], n: int) -> str:
    """前面的段落已經拿這個檔案驗收過、之後又沒改過：有寫 contains 就以內容為準，沒寫就不算完成。"""
    if c.get("type") != "file" or str(c.get("contains") or "").strip():
        return ""
    old = (d.get("seen") or {}).get(_key(c))
    if not old or old[0] == n or Path(str(c["path"])).stat().st_mtime != old[1]:
        return ""
    return (f"{Path(str(c['path'])).name} 從第 {old[0]} 段驗收之後就沒有更新；"
            "如果裡面已經有這段的內容，請用 contains 寫出可以確認的字")


def _render(d: Dict[str, Any]) -> List[str]:
    icon = {"done": "✅", "failed": "❌", "todo": "⬜"}
    return [f"{icon[s['state']]} {i}. {s['name']}" + ("（自評，未經程式確認）" if s.get("self_only") else "")
            + (f"：{s['why']}" if s["state"] == "failed" else "") for i, s in enumerate(d["segments"], 1)]


def run(args: Dict[str, Any], session_id: str, turn_state: Optional[Dict[str, Any]] = None,
        data_dir: Optional[Path] = None) -> str:
    def reply(ok: bool, msg: str, d=None) -> str:
        return json.dumps({"ok": ok, "message": msg, **({"progress": _render(d)} if d else {})}, ensure_ascii=False)
    act = args.get("action")
    d = load(session_id, data_dir)
    if act == "plan":
        names = [str(s).strip() for s in (args.get("segments") or []) if str(s).strip()]
        if not 2 <= len(names) <= 8:
            return reply(False, "要分成 2～8 段；只有一段的工作直接做就好")
        d = {"request": str((turn_state or {}).get("user_message") or "")[:300],
             "segments": [{"name": n[:200], "state": "todo", "why": "", "checks": []} for n in names],
             "since": time.time()}
        _save(session_id, d, data_dir)
        if turn_state is not None:
            turn_state["segments"] = d
        return reply(True, "分段記好了，從第 1 段開始。每做完一段就用 action=finish 附上 checks。", d)
    if d is None:
        return reply(False, "這個對話還沒有分段，請先用 action=plan")
    if turn_state is not None:
        turn_state["segments"] = d
    if act == "status":
        return reply(True, "目前進度", d)
    if act != "finish":
        return reply(False, "action 只能是 plan／finish／status")
    try:
        n = int(args.get("segment"))
        seg = d["segments"][n - 1] if n >= 1 else None
    except (TypeError, ValueError, IndexError):
        seg = None
    if seg is None:
        return reply(False, f"segment 要填 1～{len(d['segments'])}", d)
    before = [i for i, s in enumerate(d["segments"][:n - 1], 1) if s["state"] != "done"]
    if before:
        return reply(False, f"第 {before[0]} 段還沒通過，先完成它再驗收第 {n} 段", d)
    checks = [c for c in (args.get("checks") or []) if isinstance(c, dict)]
    if not checks:
        return reply(False, "checks 不能空白：請說明怎麼確認這段真的完成", d)
    whys = [w for w in (check(c, float(d.get("since") or 0)) or _unchanged(c, d, n) for c in checks) if w]
    seg["checks"], seg["why"] = checks, "；".join(whys)
    seg["state"] = "failed" if whys else "done"
    seg["self_only"] = not whys and all(c.get("type") == "self" for c in checks)
    if not whys:
        for c in checks:                    # 記下驗收當時的檔案時間：後面的段落不能拿同一份沒動過的檔案交差
            if c.get("type") == "file":
                d.setdefault("seen", {})[_key(c)] = [n, Path(str(c["path"])).stat().st_mtime]
    _save(session_id, d, data_dir)
    if whys:
        return reply(False, f"第 {n} 段沒有通過：{seg['why']}。只要重做第 {n} 段，前面通過的不要動。", d)
    left = next((i for i, s in enumerate(d["segments"], 1) if s["state"] != "done"), None)
    return reply(True, f"第 {n} 段通過。" + (f"接著做第 {left} 段。" if left else "全部完成，可以回覆使用者了。"), d)


def nudge(turn_state: Optional[Dict[str, Any]]) -> str:
    """要交最後回答了，但還有段落沒過：提醒回去做（最多兩次，不會卡死）。"""
    d = (turn_state or {}).get("segments")
    if not d or (turn_state or {}).get("denied_ops"):
        return ""
    left = [i for i, s in enumerate(d["segments"], 1) if s["state"] != "done"]
    if not left or turn_state.get("seg_nudges", 0) >= MAX_NUDGES:
        return ""
    turn_state["seg_nudges"] = turn_state.get("seg_nudges", 0) + 1
    return ("（系統檢查：分段還沒全部通過）\n" + "\n".join(_render(d)) +
            f"\n請從第 {left[0]} 段接著做並驗收；如果真的做不下去，或需要使用者先回答，就如實說明做到哪一段、卡在哪裡。")


def resume_note(session_id: str, data_dir: Optional[Path] = None) -> str:
    """新的一輪開始時：這個對話有沒做完的分段，就先重新檢查做完的檔案還在不在，再告訴模型從哪裡接。"""
    d = load(session_id, data_dir)
    if not d or all(s["state"] == "done" for s in d["segments"]):
        return ""
    changed = False
    for s in d["segments"]:
        if s["state"] == "done":
            whys = [w for w in (check(c, 0) for c in s["checks"] if c.get("type") == "file") if w]
            if whys:
                s.update(state="failed", why="之前通過，但現在" + "；".join(whys))
                changed = True
    if changed:
        _save(session_id, d, data_dir)
    return ("【這個對話有一件分段工作還沒做完】原本的要求：" + d.get("request", "") + "\n" + "\n".join(_render(d)) +
            f"\n使用者要你繼續時，從第一個沒打勾的段落接著做，用 {TOOL_NAME} 驗收；打勾的不要重做。"
            "使用者這次講的是別的事，就不用管它。")
