"""任務沒做完（額度用完、模型失敗）時留下交接紀錄：換模型、關掉重開之後，下一個模型知道做到哪、不會重做。

同一輪裡換模型本來就會把整份對話和工具結果交給下一個；這裡補的是「這一輪整個失敗了」之後的事。
只存工具名稱、重點參數和成敗，密碼／金鑰先遮掉；放在使用者資料夾，14 天後失效，任務做完就刪。
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from core import safe_io

KEEP_DAYS = 14
MAX_STEPS = 40
_SKIP = {"stall_recovery", "long_running", "syntax_error", "run_steps"}


def _path(session_id: str, data_dir: Optional[Path] = None) -> Path:
    if data_dir is None:
        from core import runtime_paths as _rp
        data_dir = _rp.writable_data_dir("handoff")
    return Path(data_dir) / (hashlib.sha1(str(session_id).encode("utf-8")).hexdigest()[:20] + ".json")


def _load(session_id: str, data_dir: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    try:
        d = json.loads(_path(session_id, data_dir).read_text(encoding="utf-8"))
        return d if time.time() - float(d["at"]) < KEEP_DAYS * 86400 else None
    except Exception:
        return None


_CONTINUE = re.compile(
    r"(好的?|那|請|嗯|ok|麻煩|幫我|你|就|再|把|剛剛|剛才|上次|沒做完的?|未完成的?|的|工作|任務|[，,\s])*"
    r"(繼續|继续|接著|接着|接下去|往下|再試一次|再试一次|重試|重试|做完|完成它|"
    r"continue|go on|keep going|resume|retry|try again|続けて|続き|계속|weiter|fortsetzen|continuer|continuez|"
    r"continua|continuar|continúa|sigue|doorgaan|ga door|продолжай|продолжи|продолжить)"
    r"(做|下去|完成|剛剛|剛才|上次|上一個|沒做完|未完成|的|工作|任務|它|那個|一下|吧|啊|喔|please|して|해줘|해|"
    r"[。.!！~～，,\s])*", re.I)


def is_continue(message: str) -> bool:
    """「繼續」「接著做」這類話＝接上一件事。只看長度會把「打開記事本」這種短的新要求也算進來。"""
    return bool(_CONTINUE.fullmatch(str(message or "").strip()))


def save(session_id: str, request: str, tool_steps: List[Dict[str, Any]], model: str, reason: str,
         clean: Callable[[str], str] = str, partial: str = "", data_dir: Optional[Path] = None) -> bool:
    """有做過事才存。使用者說「繼續」後又失敗時，保留最初的要求和先前的步驟。"""
    steps = []
    for st in tool_steps or []:
        if st.get("tool") in _SKIP or st.get("status") != "DONE":
            continue
        args = clean(json.dumps(st.get("args") or {}, ensure_ascii=False, default=str))[:200]
        steps.append({"tool": st["tool"], "args": args, "ok": not st.get("failed"),
                      "result": clean(str(st.get("result_preview") or ""))[:160]})
    old = _load(session_id, data_dir)
    if old and is_continue(request):
        steps = (old.get("steps") or []) + steps
        request = old.get("request") or request
        partial = partial or old.get("partial") or ""
    if not steps and not partial:
        return False
    d = {"at": time.time(), "request": clean(str(request))[:600], "model": model, "reason": clean(str(reason))[:200],
         "steps": steps[-MAX_STEPS:], "partial": clean(partial)[-1500:]}
    p = _path(session_id, data_dir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        safe_io.write_text(tmp, json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
        return True
    except OSError:
        return False


def clear(session_id: str, data_dir: Optional[Path] = None) -> None:
    try:
        _path(session_id, data_dir).unlink(missing_ok=True)
    except OSError:
        pass


def note(session_id: str, data_dir: Optional[Path] = None) -> str:
    d = _load(session_id, data_dir)
    if not d:
        return ""
    lines = [f"{'✅' if s['ok'] else '❌'} {s['tool']} {s['args']}" for s in d["steps"]]
    return ("【交接：這個對話上一件工作做到一半，前一個模型不能用了】\n原本的要求：" + d["request"]
            + ("\n已經做過的步驟（依順序）：\n" + "\n".join(lines) if lines else "")
            + (f"\n上次回答寫到一半的結尾：…{d['partial'][-400:]}" if d.get("partial") else "")
            + "\n使用者要你繼續時：打勾的不要重做；先確認目前畫面或檔案的實際狀態，再從沒完成的地方接著做。"
            "使用者這次講的是別的事，就不用管它。")
