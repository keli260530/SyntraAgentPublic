# -*- coding: utf-8 -*-
"""緊急模式後端：星樞主程式掛掉時，讓「星樞安全中心（緊急模式）」呼叫和主程式「同一套」資安功能。

- 用 SecurityGuard(headless=True) 載入同一批資安引擎：不啟動常駐哨兵、不鎖檔、不啟動無限復活看門狗，
  只在你按按鈕時執行對應功能（和主程式資安分頁的按鈕呼叫的是同一個函式）。
- 通訊：一行一個 JSON。輸入 {"id", "action", "args"}；輸出 {"id", "ok", "result"} 或 {"id", "ok": false, "error"}。
  action="catalog" 會回傳所有頁面與按鈕，介面依此自動產生，不用兩邊各寫一份。
- 不提供「粉碎隔離檔」：抓到的檔案只隔離、不銷毀（確認安全才放回）。
執行：python -m core.security_emergency   （由緊急模式安全中心啟動）
"""
import asyncio
import inspect
import json
import os
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# 頁面與按鈕：(頁面, [(按鈕文字, 動作代號, 呼叫路徑, 參數種類, 需要確認)])
# 參數種類：None / "file" / "dir" / "path"(檔案或資料夾) / "text:提示文字"
CATALOG = [
    ("1. CDR 內容威脅消除與重構", [
        ("清洗一個檔案（輸出乾淨副本）", "cdr", "cdr_disarm_file", "file", False)]),
    ("2. 電腦防毒掃描中心", [
        ("啟發式掃描一個檔案", "av_heur", "antivirus_scanner.scan_file_heuristics", "file", False),
        ("用 Windows Defender 掃描", "av_defender", "antivirus_scanner.scan_with_windows_defender", "path", False),
        ("完整掃描資料夾（可疑的自動隔離）", "av_full", "scan_antivirus", "dir+quarantine", False)]),
    ("3. 安全隔離庫", [
        ("列出隔離的檔案", "q_list", "antivirus_scanner.list_quarantine", None, False),
        ("確認安全，放回原位", "q_restore", "antivirus_scanner.restore_quarantined_file", "text:隔離編號", True)]),
    ("4. 受限沙箱執行環境", [
        ("在沙箱執行一個指令", "sandbox_run", "run_in_sandbox", "text:要執行的指令", True),
        ("產生 Windows 沙箱設定檔", "sandbox_wsb", "sandbox_executor.generate_windows_sandbox_profile", None, False)]),
    ("5. 系統啟動項與持久化後門稽核", [
        ("稽核開機啟動項", "startup", "antivirus_scanner.audit_startup_and_persistence", None, False)]),
    ("6. 主動網路防禦與網域白名單", [
        ("檢查目前的網路連線", "net_conn", "network_guard.inspect_active_system_connections", None, False),
        ("列出網域白名單", "net_wl", "network_guard.get_whitelist", None, False),
        ("加入白名單網域", "net_wl_add", "add_whitelist_domain", "text:網域，例如 example.com", False),
        ("移除白名單網域", "net_wl_del", "remove_whitelist_domain", "text:網域", True),
        ("封鎖一個 IP", "net_block", "block_network_ip", "text:IP 位址", True)]),
    ("7. 微秒級主動防禦哨兵 (Hyper-Sentinel)", [
        ("哨兵狀態", "hs_status", "hyper_sentinel.get_status_overview", None, False),
        ("檢查勒索誘餌", "hs_canary", "hyper_sentinel.check_canary_integrity", None, False),
        ("掃描被濫用的系統工具", "hs_lolbin", "hyper_sentinel.scan_active_processes_for_lolbins", None, False)]),
    ("8. 檔案防篡改與自我修復", [
        ("鎖住一個檔案（防篡改）", "tamper_lock", "lock_file_anti_tamper", "path", True),
        ("解除檔案鎖定", "tamper_unlock", "unlock_file_anti_tamper", "path", True),
        ("自我修復受損檔案", "self_heal", "auto_self_heal_files", None, False),
        ("受控資料夾存取狀態", "cfa_status", "integrity_guard.get_cfa_status", None, False),
        ("開啟受控資料夾存取", "cfa_on", "integrity_guard.enable_cfa_powershell", None, True)]),
    ("9. 防奪取控制權 · 自我防衛 · 千毒風暴", [
        ("掃描未授權的遠端控制", "to_remote", "anti_takeover.scan_for_unauthorized_remote_control", None, False),
        ("稽核並撤銷未授權的系統管理員", "to_admins", "anti_takeover.audit_and_revert_unauthorized_admins", None, True),
        ("自我防衛狀態", "sd_status", "self_defense.get_status", None, False),
        ("千毒風暴減壓閥狀態", "storm_status", "storm_shield.get_status", None, False)]),
    ("10. 記憶體注入防禦", [
        ("記憶體防護狀態", "mem_status", "memory_sentinel.get_status", None, False),
        ("掃描可疑程式的記憶體", "mem_scan", "memory_sentinel.scan_all_untrusted_processes", None, False)]),
    ("11. AI 預測熱修補與溯源", [
        ("主動防禦狀態", "pi_status", "predictive_immune.get_active_defense_status", None, False),
        ("溯源紀錄", "hunter_log", "threat_hunter.hunter_log", None, False)]),
    ("12. 末日資料要塞 · 自身修補", [
        ("資料要塞狀態", "citadel", "citadel.get_citadel_status", None, False),
        ("自我修補狀態", "heal_status", "self_healing.get_healing_status", None, False),
        ("檢查並補回缺損檔案", "heal_run", "self_healing.inspect_and_regenerate", None, False),
        ("反制紀錄", "cs_log", "counter_strike.strike_audit_log", None, False)]),
    ("13. 作業系統急救 (OS CPR)", [
        ("急救狀態", "cpr_status", "os_cpr.get_cpr_status", None, False),
        ("執行系統急救", "cpr_run", "os_cpr.execute_full_system_cpr", None, True)]),
    ("14. 驅動提權防護 · 開機時間差審查", [
        ("驅動防護狀態", "byovd_status", "byovd_sentinel.get_status", None, False),
        ("掃描有漏洞的驅動（只檢查）", "byovd_scan", "byovd_sentinel.scan_and_block_byovd_drivers", None, False),
        ("審查早期開機的驅動與服務", "totou", "byovd_sentinel.audit_boot_services_totou", None, False)]),
    ("15. 身分驗證器 · 共生與無限復活", [
        ("共生守護狀態", "sym_status", "symbiotic_guardian.get_status", None, False),
        ("同步共生基因膠囊", "sym_pack", "symbiotic_guardian.pack_and_distribute_gene_capsules", None, False),
        ("從基因膠囊檢查並修復", "sym_heal", "symbiotic_guardian.verify_and_self_heal_from_capsules", None, False)]),
]

ACTIONS = {code: (path, kind) for _page, items in CATALOG for (_l, code, path, kind, _c) in items}


def catalog():
    return [{"page": page, "actions": [{"label": l, "action": c, "arg": k, "confirm": cf}
                                        for (l, c, _p, k, cf) in items]} for page, items in CATALOG]


def _jsonable(x, depth=0):
    if depth > 6:
        return str(x)
    if isinstance(x, (str, int, float, bool)) or x is None:
        return x
    if isinstance(x, dict):
        return {str(k): _jsonable(v, depth + 1) for k, v in list(x.items())[:500]}
    if isinstance(x, (list, tuple, set)):
        return [_jsonable(v, depth + 1) for v in list(x)[:500]]
    return str(x)


class Backend:
    def __init__(self, sg=None):
        self.sg = sg
        self.loop = asyncio.new_event_loop()

    def _guard(self):
        if self.sg is None:
            from core.settings_manager import SettingsManager
            from core.security_guard import SecurityGuard
            self.sg = SecurityGuard(SettingsManager(), headless=True)
        return self.sg

    def _resolve(self, path):
        obj = self._guard()
        for part in path.split("."):
            if obj is None:
                return None
            obj = getattr(obj, part)
        return obj

    def call(self, action, args=None):
        if action == "catalog":
            return catalog()
        if action == "ping":
            sg = self._guard()
            return {"dlc_enabled": bool(getattr(sg, "guardian_dlc_enabled", False)),
                    "disabled": list(getattr(sg, "disabled_features", []) or [])}
        if action not in ACTIONS:
            raise ValueError("不認識的功能")
        path, kind = ACTIONS[action]
        try:
            target = self._resolve(path)
        except AttributeError:
            target = None
        if target is None:
            return {"ok": False, "message": "這個功能目前沒有啟用（資安模組或它的子功能在設定裡是關閉的）"}
        if not callable(target):                     # 例如溯源紀錄是清單屬性
            return _jsonable(target)
        args = args or {}
        a = args.get("value")
        if kind is None:
            res = target()
        elif kind == "dir+quarantine":
            res = target(a, auto_quarantine=True)
        else:
            if not a:
                raise ValueError("缺少輸入")
            res = target(a)
        if inspect.isawaitable(res):
            res = self.loop.run_until_complete(res)
        return _jsonable(res)


def serve(stdin=None, stdout=None, backend=None):
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    be = backend or Backend()
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            rid = req.get("id")
            out = {"id": rid, "ok": True, "result": be.call(str(req.get("action") or ""), req.get("args"))}
        except Exception as e:
            out = {"id": locals().get("rid"), "ok": False, "error": f"{type(e).__name__}: {e}",
                   "trace": traceback.format_exc(limit=3)}
        stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        stdout.flush()


if __name__ == "__main__":
    try:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    serve()
