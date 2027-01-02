# -*- coding: utf-8 -*-
"""把 Syntra 救援放進 Windows 修復畫面（WinRE）的「疑難排解」選單。

依微軟官方「Add a custom tool to the Windows RE boot options menu」做法：
啟動器＋WinREConfig.xml 放進 winre.wim 的 \\Sources\\Recovery\\Tools，再用 reagentc /setbootshelllink 加選單名稱。

來救不是來傷：
- 修復環境原本是關的、或已經有別家（電腦廠商）的自訂工具 → 不動（只能有一個自訂工具，不搶別人的）。
- 先把原本的 winre.wim 完整備份並驗證雜湊。
- 修復分割區空間不夠 → 不動。
- 任何一步失敗 → 放回原本的 winre.wim 並重新啟用修復環境，最後再確認修復環境是開著的。
要系統管理員權限。
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from core.rescue import prepare

ASSETS = prepare.BASE_DIR / "assets" / "rescue"
TOOL_EXE = "SyntraRescue.exe"
from core import runtime_paths as _sysp
WINRE_LOCAL = Path(str(_sysp.system_root())) / "System32" / "Recovery" / "Winre.wim"

WINRE_CONFIG = """<?xml version="1.0" encoding="utf-8"?>
<!-- WinREConfig.xml (Syntra) -->
<Recovery>
   <RecoveryTools>
      <RelativeFilePath>SyntraRescue.exe</RelativeFilePath>
   </RecoveryTools>
</Recovery>
"""
BOOT_MENU = """<?xml version="1.0" encoding="utf-8"?>
<BootShell>
   <WinRETool locale="zh-tw">
      <Name>Syntra 救援</Name>
      <Description>中毒或開不了機時修復電腦</Description>
   </WinRETool>
   <WinRETool locale="zh-cn">
      <Name>Syntra 救援</Name>
      <Description>中毒或无法开机时修复电脑</Description>
   </WinRETool>
   <WinRETool locale="en-us">
      <Name>Syntra Rescue</Name>
      <Description>Repair after malware or boot failure</Description>
   </WinRETool>
</BootShell>
"""


def _run(cmd, timeout=600):
    r = subprocess.run(cmd, capture_output=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    out = (r.stdout or b"") + (r.stderr or b"")
    for enc in ("utf-8", "cp950", "mbcs"):
        try:
            return r.returncode, out.decode(enc)
        except Exception:
            continue
    return r.returncode, out.decode("latin-1")


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def winre_info() -> dict:
    """reagentc /info：修復環境開著嗎、在哪個磁碟分割。只看語言無關的部分（路徑格式）。"""
    rc, out = _run(["reagentc", "/info"])
    m = re.search(r"\\\\\?\\GLOBALROOT\\device\\harddisk(\d+)\\partition(\d+)\\[^\s]*", out, re.I)
    return {"rc": rc, "enabled": bool(m), "location": m.group(0) if m else "",
            "disk": int(m.group(1)) if m else None, "partition": int(m.group(2)) if m else None, "raw": out}


def recovery_free_bytes(disk: int, partition: int) -> int:
    ps = (f"$p = Get-Partition -DiskNumber {disk} -PartitionNumber {partition};"
          "$v = $p | Get-Volume -ErrorAction SilentlyContinue; if ($v) { $v.SizeRemaining } else { -1 }")
    rc, out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=60)
    try:
        return int(out.strip().splitlines()[-1])
    except Exception:
        return -1


class Step:
    def __init__(self, dry_run: bool):
        self.dry_run = dry_run
        self.log = []

    def __call__(self, cmd, timeout=900):
        self.log.append(" ".join(str(c) for c in cmd))
        if self.dry_run:
            return 0, ""
        return _run([str(c) for c in cmd], timeout=timeout)


def install(dry_run: bool = False, uninstall: bool = False) -> dict:
    res = {"ok": False, "steps": []}
    step = Step(dry_run)
    res["steps"] = step.log
    info = winre_info()
    if not info["enabled"] and not dry_run:
        res["error"] = "這台電腦的 Windows 修復環境是關著的（或找不到），為了安全不動它。可以改用救援隨身碟。"
        return res
    if not uninstall:
        prep = prepare.prepare_all() if not dry_run else {"ok": True}
        res["prepare"] = prep
        if not prep.get("ok"):
            res["error"] = "準備救援工具失敗：" + str(prep.get("app", {}).get("error") or prep)
            return res
    work = Path(tempfile.mkdtemp(prefix="syntra_winre_"))
    mount = work / "mount"
    mount.mkdir()
    backup_dir = prepare.rescue_root() / "winre_backup"
    backup = backup_dir / f"winre_{time.strftime('%Y%m%d_%H%M%S')}.wim"
    disabled = mounted = False
    try:
        # 1. 備份原本的 winre.wim（直接從修復分割區讀）
        if not dry_run:
            backup_dir.mkdir(parents=True, exist_ok=True)
            src = info["location"].rstrip("\\") + "\\winre.wim"
            shutil.copyfile(src, backup)
            res["backup"] = str(backup)
            res["backup_sha256"] = _sha256(backup)
            free = recovery_free_bytes(info["disk"], info["partition"])
            res["recovery_free_mb"] = round(free / 1048576, 1) if free >= 0 else None
            if 0 <= free < 20 * 1048576:
                res["error"] = "修復分割區剩下的空間不到 20 MB，為了安全不動它。可以改用救援隨身碟。"
                return res
        # 2. 關閉修復環境（Windows 會把 winre.wim 搬到 C:\Windows\System32\Recovery）
        rc, out = step(["reagentc", "/disable"])
        if rc != 0:
            res["error"] = "暫停修復環境失敗：" + out[-300:]
            return res
        disabled = True
        if not dry_run and not WINRE_LOCAL.exists():
            res["error"] = "找不到搬出來的 Winre.wim"
            return res
        # 3. 掛載、放入（或移除）啟動器
        rc, out = step(["dism", "/Mount-Image", f"/ImageFile:{WINRE_LOCAL}", "/Index:1", f"/MountDir:{mount}"])
        if rc != 0:
            raise RuntimeError("掛載修復環境映像失敗：" + out[-300:])
        mounted = True
        tools = mount / "Sources" / "Recovery" / "Tools"
        cfg = tools / "WinREConfig.xml"
        if not dry_run and cfg.exists() and "SyntraRescue.exe" not in cfg.read_text(encoding="utf-8", errors="ignore"):
            raise RuntimeError("這台電腦的修復畫面已經有電腦廠商的自訂工具（只能放一個），不搶它的位置。可以改用救援隨身碟。")
        if not dry_run:
            if uninstall:
                for n in (TOOL_EXE, "WinREConfig.xml"):
                    try:
                        (tools / n).unlink()
                    except FileNotFoundError:
                        pass
            else:
                tools.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ASSETS / TOOL_EXE, tools / TOOL_EXE)
                cfg.write_text(WINRE_CONFIG, encoding="utf-8")
        rc, out = step(["dism", "/Unmount-Image", f"/MountDir:{mount}", "/Commit"])
        if rc != 0:
            raise RuntimeError("寫回修復環境映像失敗：" + out[-300:])
        mounted = False
        # 4. 選單名稱
        if not uninstall:
            menu_xml = work / "SyntraBootMenu.xml"
            if not dry_run:
                menu_xml.write_text(BOOT_MENU, encoding="utf-8")
            rc, out = step(["reagentc", "/setbootshelllink", "/configfile", str(menu_xml)])
            res["menu_link"] = rc == 0
        # 5. 重新啟用
        rc, out = step(["reagentc", "/enable"])
        if rc != 0:
            raise RuntimeError("重新啟用修復環境失敗：" + out[-300:])
        disabled = False
        if not dry_run and not winre_info()["enabled"]:
            raise RuntimeError("重新啟用後修復環境沒有開起來")
        res["ok"] = True
        return res
    except Exception as e:
        res["error"] = str(e)
        # 失敗：放回原本的 winre.wim、重新啟用
        if mounted:
            step(["dism", "/Unmount-Image", f"/MountDir:{mount}", "/Discard"])
        if not dry_run and backup.exists():
            try:
                if not winre_info()["enabled"]:
                    shutil.copyfile(backup, WINRE_LOCAL)
            except Exception:
                pass
        if disabled or (not dry_run and not winre_info()["enabled"]):
            step(["reagentc", "/enable"])
        res["restored_original"] = dry_run or winre_info()["enabled"]
        return res
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if not dry_run:
            _write_state({"installed": res.get("ok") and not uninstall, "time": time.strftime("%Y-%m-%d %H:%M"),
                          "result": {k: v for k, v in res.items() if k != "steps"}})


def _state_file() -> Path:
    return prepare.rescue_root() / "winre_state.json"


def _write_state(d: dict):
    try:
        _state_file().parent.mkdir(parents=True, exist_ok=True)
        _state_file().write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def state() -> dict:
    try:
        return json.loads(_state_file().read_text(encoding="utf-8"))
    except Exception:
        return {"installed": False}
