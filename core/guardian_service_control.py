# -*- coding: utf-8 -*-
"""星樞 ↔ Guardian 常駐服務：設定裡的模組開關真的會安裝 / 啟動 / 停止 Guardian。

- 開啟：服務沒裝 => 安裝（以 SYSTEM 常駐）；裝了但沒在跑 => 啟動並設成開機自動啟動。
- 關閉：停止服務並改成不隨開機啟動（服務保留，之後開啟不必重裝）。
- 安裝 / 啟動 / 停止 SYSTEM 服務都需要系統管理員，會跳出 UAC 讓使用者同意；不會繞過。
- 觀察模式：guardian/service.args 內含 --dry-run 時，Guardian 只偵測、記錄、通知，不凍結不隔離。
- 測試環境（pytest）一律不動作，避免跑測試時跳出 UAC。
"""
from __future__ import annotations

import os
from typing import Any, Dict

SERVICE = "GuardianWatchdog"
GUARDIAN_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "guardian")
ARGS_FILE = os.path.join(GUARDIAN_DIR, "service.args")


def _args_file() -> str:
    """部署後服務讀的是 Program Files 裡那份（只有系統管理員能改）。"""
    try:
        from core.guardian_shared import deployed_code_dir
        d = deployed_code_dir()
        if d:
            return os.path.join(d, "service.args")
    except Exception:
        pass
    return ARGS_FILE
INSTALLER = os.path.join(GUARDIAN_DIR, "install-service.ps1")


def _in_tests() -> bool:
    return bool(os.environ.get("PYTEST_CURRENT_TEST")) or os.environ.get("SYNTRA_GUARDIAN_SERVICE_CONTROL") == "0"


def observe_mode() -> bool:
    try:
        with open(_args_file(), "r", encoding="utf-8-sig") as f:
            return "--dry-run" in f.read().split()
    except OSError:
        return False


def set_observe_mode(on: bool) -> bool:
    """切換觀察模式（下次服務重啟生效）。"""
    try:
        args = []
        if os.path.isfile(ARGS_FILE):
            with open(ARGS_FILE, "r", encoding="utf-8-sig") as f:
                args = [a for a in f.read().split() if a != "--dry-run"]
        if on:
            args.insert(0, "--dry-run")
        with open(ARGS_FILE, "w", encoding="utf-8") as f:
            f.write(" ".join(args) + "\n")
        return True
    except OSError:
        return False


def status() -> Dict[str, Any]:
    out: Dict[str, Any] = {"installed": False, "running": False, "start_type": "",
                           "observe_mode": observe_mode(), "guardian_present": os.path.isdir(GUARDIAN_DIR)}
    try:
        import psutil
        info = psutil.win_service_get(SERVICE).as_dict()
        out.update(installed=True, running=info.get("status") == "running",
                   start_type=info.get("start_type", ""), status=info.get("status", ""))
    except Exception:
        pass
    return out


def _elevate(action: str) -> Dict[str, Any]:
    """以系統管理員執行 install-service.ps1 -Action <action>（跳 UAC）。不等待完成。"""
    if _in_tests():
        return {"launched": False, "skipped": "test"}
    if os.name != "nt" or not os.path.isfile(INSTALLER):
        return {"launched": False, "error": "找不到 Guardian 安裝腳本"}
    try:
        import ctypes
        params = f'-NoProfile -ExecutionPolicy Bypass -File "{INSTALLER}" -Action {action}'
        # 安裝顯示視窗讓你看進度；停止要輸入驗證碼（綁了手機時）也要顯示；啟動在背景
        show = 1 if action in ("Install", "Stop", "Uninstall") else 0
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", params, GUARDIAN_DIR, show)
        if rc <= 32:
            return {"launched": False, "error": "使用者取消了系統管理員授權，或無法啟動安裝程式", "code": int(rc)}
        return {"launched": True, "action": action}
    except Exception as e:
        return {"launched": False, "error": str(e)}


def apply(enabled: bool) -> Dict[str, Any]:
    """依模組開關狀態安裝 / 啟動 / 停止服務。回傳做了什麼（給介面顯示）。"""
    st = status()
    if not st["guardian_present"]:
        return {"action": "none", "reason": "沒有 Guardian 資料夾", "status": st}
    if enabled:
        if not st["installed"]:
            act = "Install"
        elif not st["running"] or st.get("start_type") != "automatic":
            act = "Start"
        else:
            return {"action": "none", "reason": "Guardian 服務已在執行", "status": st}
    else:
        if not st["installed"] or (not st["running"] and st.get("start_type") != "automatic"):
            return {"action": "none", "reason": "Guardian 服務沒有在執行", "status": st}
        act = "Stop"
    res = _elevate(act)
    res.update(action=act, status=st)
    return res
