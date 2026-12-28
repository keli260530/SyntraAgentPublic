# -*- coding: utf-8 -*-
"""製作 Syntra 救援隨身碟：不碰電腦的修復分割區，連修復畫面都進不去時也能用。

做法（不需要另外下載任何東西，用這台電腦自己的 Windows 修復環境當底）：
1. 從修復分割區複製一份 winre.wim（只讀，不動原本那份）。
2. 在「複製出來的那份」裡：放進救援啟動器，並設成開機後先打開 Syntra 救援，關掉後再回到一般修復選單。
3. 隨身碟格式化成 FAT32（電腦傳統 BIOS 和 UEFI 都能開），用 bcdboot 放開機檔，再把開機項目改成從 boot.wim 開。
4. 放進救援工具＋可攜 Python＋這台電腦目前的救援資料。

會清除隨身碟上所有資料：呼叫端一定要先讓使用者確認（顯示名稱、大小）。要系統管理員權限。
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from core.rescue import prepare, winre_install

FAT32_MAX = 32 * 1024 ** 3

WINPESHL = """[LaunchApps]
%SYSTEMDRIVE%\\sources\\recovery\\tools\\SyntraRescue.exe
%SYSTEMDRIVE%\\sources\\recovery\\recenv.exe
"""


def _ps(script: str, timeout=300):
    return winre_install._run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=timeout)


def list_usb_disks() -> list:
    """接在電腦上的 USB 隨身碟／外接硬碟（不含系統碟）。"""
    rc, out = _ps("Get-Disk | Where-Object { $_.BusType -eq 'USB' -and -not $_.IsSystem -and -not $_.IsBoot } | "
                  "Select-Object Number, FriendlyName, Size | ConvertTo-Json -Compress")
    try:
        data = json.loads(out.strip() or "[]")
    except Exception:
        return []
    if isinstance(data, dict):
        data = [data]
    return [{"number": int(d["Number"]), "name": str(d.get("FriendlyName") or "USB"),
             "size_gb": round(int(d.get("Size") or 0) / 1024 ** 3, 1)} for d in data]


def make_usb(disk_number: int, confirmed: bool, dry_run: bool = False) -> dict:
    res = {"ok": False}
    step = winre_install.Step(dry_run)
    res["steps"] = step.log
    if not confirmed:
        res["error"] = "製作救援隨身碟會清除隨身碟上所有資料，需要使用者確認。"
        return res
    disks = {d["number"]: d for d in list_usb_disks()} if not dry_run else {disk_number: {"size_gb": 16}}
    if disk_number not in disks:
        res["error"] = "找不到這支 USB 隨身碟（或它是系統碟），為了安全不動。"
        return res
    if not dry_run and disks[disk_number]["size_gb"] < 2:
        res["error"] = "隨身碟太小，至少要 2 GB。"
        return res
    info = winre_install.winre_info()
    if not dry_run and not info["enabled"]:
        res["error"] = "這台電腦的 Windows 修復環境是關著的，沒有可以拿來做隨身碟的映像。"
        return res
    work = Path(tempfile.mkdtemp(prefix="syntra_usb_"))
    wim = work / "boot.wim"
    mount = work / "mount"
    mount.mkdir()
    mounted = False
    try:
        # 1. 複製一份修復環境映像（不動原本那份）
        if not dry_run:
            shutil.copyfile(info["location"].rstrip("\\") + "\\winre.wim", wim)
        # 2. 在複製出來的那份裡放救援啟動器、開機先跑 Syntra 救援
        rc, out = step(["dism", "/Mount-Image", f"/ImageFile:{wim}", "/Index:1", f"/MountDir:{mount}"])
        if rc != 0:
            raise RuntimeError("掛載映像失敗：" + out[-300:])
        mounted = True
        if not dry_run:
            tools = mount / "Sources" / "Recovery" / "Tools"
            tools.mkdir(parents=True, exist_ok=True)
            shutil.copy2(winre_install.ASSETS / winre_install.TOOL_EXE, tools / winre_install.TOOL_EXE)
            (mount / "Windows" / "System32" / "winpeshl.ini").write_text(WINPESHL, encoding="ascii")
        # 3. 格式化隨身碟（FAT32，上限 32 GB 的分割）
        size_part = "-Size 32GB" if disks[disk_number]["size_gb"] > 32 else "-UseMaximumSize"
        fmt = (f"$ErrorActionPreference='Stop';"
               f"$d = Get-Disk -Number {disk_number}; if ($d.BusType -ne 'USB' -or $d.IsSystem -or $d.IsBoot) {{ throw 'not usb' }};"
               f"Clear-Disk -Number {disk_number} -RemoveData -RemoveOEM -Confirm:$false;"
               f"Initialize-Disk -Number {disk_number} -PartitionStyle MBR -ErrorAction SilentlyContinue;"
               f"$p = New-Partition -DiskNumber {disk_number} {size_part} -IsActive -AssignDriveLetter;"
               f"Format-Volume -Partition $p -FileSystem FAT32 -NewFileSystemLabel SYNTRA_SOS -Confirm:$false | Out-Null;"
               f"(Get-Partition -DiskNumber {disk_number} -PartitionNumber $p.PartitionNumber).DriveLetter")
        if dry_run:
            step(["powershell", "<format usb>", str(disk_number)])
            letter = "U"
        else:
            rc, out = _ps(fmt, timeout=900)
            m = re.search(r"^([A-Z])\s*$", out.strip().splitlines()[-1] if out.strip() else "", re.M)
            if rc != 0 or not m:
                raise RuntimeError("格式化隨身碟失敗：" + out[-300:])
            letter = m.group(1)
        usb = Path(f"{letter}:\\")
        res["drive"] = f"{letter}:"
        # 4. 開機檔（從映像裡的 Windows 取，跟映像同一版）
        rc, out = step(["bcdboot", str(mount / "Windows"), "/s", f"{letter}:", "/f", "ALL"])
        if rc != 0:
            raise RuntimeError("放開機檔失敗：" + out[-300:])
        rc, out = step(["dism", "/Unmount-Image", f"/MountDir:{mount}", "/Commit"])
        if rc != 0:
            raise RuntimeError("寫回映像失敗：" + out[-300:])
        mounted = False
        if not dry_run:
            (usb / "sources").mkdir(exist_ok=True)
            shutil.copyfile(wim, usb / "sources" / "boot.wim")
            sdi = _find_boot_sdi()
            if not sdi:
                raise RuntimeError("找不到 boot.sdi")
            (usb / "Boot").mkdir(exist_ok=True)
            shutil.copyfile(sdi, usb / "Boot" / "boot.sdi")
        # 5. 開機項目改成從 boot.wim 開（傳統 BIOS 與 UEFI 兩份 BCD 都改）
        for store in (usb / "Boot" / "BCD", usb / "EFI" / "Microsoft" / "Boot" / "BCD"):
            if not dry_run and not store.exists():
                continue
            for cmd in _ramdisk_bcd_cmds(store):
                rc, out = step(cmd)
                if rc != 0:
                    raise RuntimeError("設定開機項目失敗：" + out[-300:])
        # 6. 救援工具＋可攜 Python＋目前的救援資料
        if not dry_run:
            app = prepare.build_app(usb / "SyntraRescue" / "app")
            if not app.get("ok"):
                raise RuntimeError(app.get("error"))
            plan = prepare.refresh_plan(force=True, root=usb / "SyntraRescue")
            res["plan"] = plan
            guide = prepare.BASE_DIR / "assets" / "boot_rescue_guide.html"
            if guide.exists():
                shutil.copyfile(guide, usb / "開不了機怎麼救.html")
        res["ok"] = True
        return res
    except Exception as e:
        res["error"] = str(e)
        return res
    finally:
        if mounted:
            step(["dism", "/Unmount-Image", f"/MountDir:{mount}", "/Discard"])
        shutil.rmtree(work, ignore_errors=True)


def _find_boot_sdi():
    from core import runtime_paths as _sysp
    win = Path(str(_sysp.system_root()))
    for p in (win / "Boot" / "DVD" / "EFI" / "boot.sdi", win / "Boot" / "DVD" / "PCAT" / "boot.sdi"):
        if p.exists():
            return p
    return None


def _ramdisk_bcd_cmds(store: Path) -> list:
    s = ["bcdedit", "/store", str(store)]
    dev = r"ramdisk=[boot]\sources\boot.wim,{7619dcc8-fafe-11d9-b411-000476eba25f}"
    return [
        s + ["/create", "{7619dcc8-fafe-11d9-b411-000476eba25f}", "/d", "Syntra Rescue", "/device"],
        s + ["/set", "{7619dcc8-fafe-11d9-b411-000476eba25f}", "ramdisksdidevice", "boot"],
        s + ["/set", "{7619dcc8-fafe-11d9-b411-000476eba25f}", "ramdisksdipath", r"\Boot\boot.sdi"],
        s + ["/set", "{default}", "device", dev],
        s + ["/set", "{default}", "osdevice", dev],
        s + ["/set", "{default}", "winpe", "yes"],
        s + ["/set", "{default}", "detecthal", "yes"],
        s + ["/set", "{default}", "description", "Syntra Rescue"],
        s + ["/set", "{bootmgr}", "timeout", "3"],
    ]
