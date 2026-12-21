# -*- coding: utf-8 -*-
"""星樞 → Guardian 橋接：把 LLM 找到的漏洞修補「建議」送進 Guardian 的核准佇列。

- LLM 只能提建議，這裡不改任何系統設定。
- Guardian 收到後編號、傳到使用者手機；使用者用驗證器 App 的 6 位數碼核准才執行。
- 只接受白名單動作（目前：封鎖連接埠）。建議裡的說明文字一律當成參考，不是指令。
- 只往收件匣（guardian/logs/proposals_inbox.jsonl）追加一行；Guardian 是唯一改寫佇列的一方。
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict

GUARDIAN_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "guardian")
INBOX = os.path.join(GUARDIAN_DIR, "logs", "proposals_inbox.jsonl")   # 舊位置（沒部署時）


def _default_inbox() -> str:
    """Guardian 部署後收件匣在 ProgramData\\Guardian\\shared；沒部署時沿用 guardian\\logs。"""
    try:
        from core.guardian_shared import shared_dir
        return os.path.join(shared_dir(), "proposals_inbox.jsonl")
    except Exception:
        return INBOX
ALLOWED_ACTIONS = {"block_port"}


def _validate(action: str, port: Any, protocol: str, direction: str) -> str:
    if action not in ALLOWED_ACTIONS:
        return f"目前只支援這些修補動作：{', '.join(sorted(ALLOWED_ACTIONS))}"
    try:
        p = int(port)
    except (TypeError, ValueError):
        return "port 必須是 1–65535 的整數"
    if not 1 <= p <= 65535:
        return "port 必須是 1–65535 的整數"
    if protocol not in ("TCP", "UDP"):
        return "protocol 只能是 TCP 或 UDP"
    if direction not in ("Inbound", "Outbound"):
        return "direction 只能是 Inbound（擋連入）或 Outbound（擋連出）"
    return ""


def propose_fix(action: str = "block_port", port: Any = None, protocol: str = "TCP",
                direction: str = "Inbound", reason: str = "", inbox: str = "") -> Dict[str, Any]:
    action = str(action or "").strip()
    protocol = str(protocol or "TCP").strip().upper()
    direction = {"inbound": "Inbound", "outbound": "Outbound"}.get(str(direction or "").strip().lower(),
                                                                    str(direction or "").strip())
    err = _validate(action, port, protocol, direction)
    if err:
        return {"ok": False, "error": err}
    target = inbox or _default_inbox()
    try:
        from core.guardian_shared import guardian_installed
        installed = guardian_installed()
    except Exception:
        installed = os.path.isdir(GUARDIAN_DIR)
    if not inbox and not installed:
        return {"ok": False, "error": "這台電腦沒有安裝 Guardian 防毒模組，無法送出修補建議。"}
    rec = {"action": action, "port": int(port), "protocol": protocol, "direction": direction,
           "reason": str(reason or "")[:500], "source": "syntra_llm", "time": time.time()}
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as e:
        return {"ok": False, "error": f"寫入 Guardian 收件匣失敗：{e}"}
    phone = os.path.isfile(os.path.join(os.path.dirname(target), "secrets.json"))
    return {
        "ok": True,
        "applied": False,
        "message": ("已送出修補建議，目前**還沒有變更任何設定**。Guardian 會在幾秒內收件並編號，"
                    + ("傳到你的手機；你回「/approve 編號 驗證碼」才會執行。" if phone else
                       "請看 Guardian 日誌裡的編號，用 `python guardian\\guardian.py --emergency "
                       "\"approve 編號 驗證碼\"` 核准（建議先執行 --setup-phone 設定手機）。")),
        "proposal": {k: rec[k] for k in ("action", "port", "protocol", "direction")},
    }
