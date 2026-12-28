# -*- coding: utf-8 -*-
"""星樞 ↔ Guardian 共用位置（與 guardian/gpaths.py 的規則一致）。

Guardian 部署到 C:\\Program Files\\Guardian 後，資料在只有 SYSTEM / 系統管理員能讀寫的
C:\\ProgramData\\Guardian，只開放一個收件匣 C:\\ProgramData\\Guardian\\shared 給一般使用者：
  - 星樞 → Guardian：外來模擬輸入訊號（external_signals.json）、LLM 修補建議（proposals_inbox.jsonl）
  - Guardian → 星樞：正在被攻擊的事件通知（incident_latest.json）
沒部署（在專案資料夾直接跑）時沿用舊位置 guardian\\logs\\ 與 guardian\\incident_latest.json。
"""
from __future__ import annotations

import os
from typing import List, Optional

REPO_GUARDIAN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "guardian")


def deployed_code_dir() -> Optional[str]:
    from core import runtime_paths as _sysp
    pf = str(_sysp.program_files_dir())
    d = os.path.join(pf, "Guardian", "guardian")
    return d if os.path.isfile(os.path.join(d, "guardian.py")) else None


def shared_dir() -> str:
    from core import runtime_paths as _sysp
    pd = os.path.join(str(_sysp.program_data_dir()), "Guardian", "shared")
    if os.path.isdir(pd):
        return pd
    return os.path.join(REPO_GUARDIAN, "logs")


def guardian_installed() -> bool:
    return bool(deployed_code_dir()) or os.path.isdir(REPO_GUARDIAN)


def incident_marker_candidates() -> List[str]:
    """Guardian 寫「正在被攻擊」通知的位置（新的優先）。"""
    out = []
    from core import runtime_paths as _sysp
    pd = os.path.join(str(_sysp.program_data_dir()), "Guardian", "shared")
    if os.path.isdir(pd):
        out.append(os.path.join(pd, "incident_latest.json"))
    out.append(os.path.join(REPO_GUARDIAN, "incident_latest.json"))
    return out
