# -*- coding: utf-8 -*-
"""Syntra 離線救援工具：電腦開不了機時，在 Windows 修復畫面（WinRE）或救援隨身碟裡執行。

只用 Python 標準函式庫，不用 AI、不用網路。原則：
- 是來救的，不是來傷的：不刪任何檔案；停用驅動／服務只改「啟動方式」；可疑檔只搬進隔離資料夾；
  每一個修改都先寫進「復原紀錄」，選單裡可以一鍵全部改回去。
- 每一步都先列出要做什麼，使用者輸入 Y 才做。
- 救援資料（plan.json）是 Syntra 平常寫的，視為「建議」：只拿來比對、列給使用者看，不會照著它自動執行。

用法：python rescue_tool.py [--root D:\\] [--dry-run] [--selftest]
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:
    from core import content_sniff  # 在 Syntra 程式資料夾裡跑（測試）
except Exception:  # 在救援資料夾裡跑：content_sniff.py 就在旁邊
    import content_sniff  # type: ignore

RESCUE_REL = Path("ProgramData") / "Syntra" / "Rescue"
VERSION = 1

# 一定要正常的程式：被設了「偵錯器」就等於被劫持（開工作管理員其實是開病毒）
CRITICAL_IFEO = ["taskmgr.exe", "regedit.exe", "cmd.exe", "explorer.exe", "msconfig.exe", "sethc.exe",
                 "utilman.exe", "osk.exe", "magnify.exe", "narrator.exe", "mmc.exe", "rstrui.exe",
                 "powershell.exe", "msmpeng.exe", "mrt.exe", "userinit.exe", "winlogon.exe", "logonui.exe"]
# 病毒常放的位置（使用者可寫）
SUSPICIOUS_DIRS = ("\\users\\", "\\temp\\", "\\appdata\\", "\\programdata\\", "\\$recycle.bin\\", "\\perflogs\\")

LANG = "zh"


def T(zh: str, en: str) -> str:
    return zh if LANG == "zh" else en


# ---------------------------------------------------------------- 登錄（離線）

class OfflineRegistry:
    """把離線 Windows 的登錄檔掛起來讀寫（reg load）。用完一定要 unload_all()。"""

    def __init__(self, windows_dir: Path, dry_run: bool = False):
        self.windows_dir = Path(windows_dir)
        self.dry_run = dry_run
        self.mounted = {}

    def _mount(self, hive: str) -> str:
        if hive in self.mounted:
            return self.mounted[hive]
        name = f"SYNTRA_OFF_{hive}"
        path = self.windows_dir / "System32" / "config" / hive
        r = subprocess.run(["reg", "load", f"HKLM\\{name}", str(path)], capture_output=True)
        if r.returncode != 0:
            raise OSError(T(f"打不開離線登錄檔 {path}", f"cannot load offline hive {path}"))
        self.mounted[hive] = name
        return name

    def _key(self, hive, path, write=False):
        import winreg
        name = self._mount(hive)
        access = winreg.KEY_READ | (winreg.KEY_SET_VALUE if write else 0)
        return winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{name}\\{path}" if path else name, 0, access)

    def subkeys(self, hive, path):
        import winreg
        out = []
        try:
            with self._key(hive, path) as k:
                i = 0
                while True:
                    try:
                        out.append(winreg.EnumKey(k, i))
                    except OSError:
                        break
                    i += 1
        except OSError:
            pass
        return out

    def values(self, hive, path):
        import winreg
        out = {}
        try:
            with self._key(hive, path) as k:
                i = 0
                while True:
                    try:
                        n, v, t = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    out[n] = (v, t)
                    i += 1
        except OSError:
            pass
        return out

    def get(self, hive, path, name):
        import winreg
        try:
            with self._key(hive, path) as k:
                return winreg.QueryValueEx(k, name)
        except OSError:
            return None

    def set(self, hive, path, name, value, vtype):
        if self.dry_run:
            return
        import winreg
        with self._key(hive, path, write=True) as k:
            winreg.SetValueEx(k, name, 0, vtype, value)

    def delete(self, hive, path, name):
        if self.dry_run:
            return
        import winreg
        with self._key(hive, path, write=True) as k:
            winreg.DeleteValue(k, name)

    def unload_all(self):
        import gc
        gc.collect()
        for hive, name in list(self.mounted.items()):
            for _ in range(5):
                r = subprocess.run(["reg", "unload", f"HKLM\\{name}"], capture_output=True)
                if r.returncode == 0:
                    break
                time.sleep(0.5)
            self.mounted.pop(hive, None)


# ---------------------------------------------------------------- 救援工作階段

class Rescue:
    def __init__(self, root: Path, reg=None, dry_run: bool = False, runner=None):
        self.root = Path(root)                      # 離線 Windows 所在的磁碟，例如 D:\
        self.windows_dir = self.root / "Windows"
        self.dry_run = dry_run
        self.reg = reg if reg is not None else OfflineRegistry(self.windows_dir, dry_run)
        self.run = runner or (lambda cmd, **k: subprocess.run(cmd, **k))
        self.rescue_dir = self.root / RESCUE_REL
        self.plan = self._load_plan()
        self.undo = []                              # 這次做的修改（寫進復原紀錄）
        self.undo_file = None

    # ---------- 救援資料 ----------
    def _load_plan(self) -> dict:
        """先用電腦硬碟上的（比較新），沒有再用救援隨身碟上一起帶的。"""
        for p in (self.rescue_dir / "plan" / "plan.json", HERE.parent / "plan" / "plan.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    data["_source"] = str(p)
                    return data
            except Exception:
                continue
        return {}

    def check_plan_matches(self) -> bool:
        """救援資料是不是這台電腦的（隨身碟拿到別台電腦用時，不能拿別人的清單來比）。"""
        want = str(self.plan.get("computer") or "")
        if not want:
            return True
        got = self.reg.get("SYSTEM", f"{self.control_set()}\\Control\\ComputerName\\ComputerName", "ComputerName")
        if got and str(got[0]).lower() != want.lower():
            self.plan = {"_mismatch": str(got[0])}
            return False
        return True

    def online_windows_dir(self) -> str:
        """這台電腦「正常開機時」的 Windows 路徑：先看平常記下的，沒有就讀離線登錄檔自己記的 SystemRoot。"""
        wd = str(self.plan.get("windows_dir") or "").rstrip("\\")
        if len(wd) >= 2 and wd[1] == ":":
            return wd
        try:
            got = self.reg.get("SOFTWARE", r"Microsoft\Windows NT\CurrentVersion", "SystemRoot")
        except Exception:
            got = None
        wd = str(got[0]).rstrip("\\") if got and got[0] else ""
        if len(wd) >= 2 and wd[1] == ":":
            return wd
        return "C:\\Windows"  # 登錄檔也讀不到時的最後備援（Windows 預設位置）

    def online_drive(self) -> str:
        """正常開機時的系統磁碟代號（例如 C: 或 D:），不假設一定是 C:。"""
        d = str(self.plan.get("system_drive") or "").rstrip("\\")
        if len(d) == 2 and d[1] == ":":
            return d
        return self.online_windows_dir()[:2]

    def map_path(self, p: str) -> Path:
        """把平常記下的路徑（開頭是正常開機時的磁碟，例如 C:）換成修復環境裡的磁碟代號（例如 D:）。"""
        p = str(p or "")
        old = self.online_drive().lower()
        if p.lower().startswith(old + "\\"):
            return self.root / p[len(old) + 1:]
        return Path(p)

    def expand_image(self, image: str) -> str:
        """把服務的 ImagePath 換成實際檔案路徑。"""
        s = (image or "").strip().strip('"')
        m = re.match(r'^"?([^"]+?\.(exe|sys|dll))', s, re.I)
        if m:
            s = m.group(1)
        low = s.lower()
        if low.startswith("\\systemroot\\"):
            return str(self.windows_dir / s[12:])
        if low.startswith("system32\\"):
            return str(self.windows_dir / s)
        if low.startswith("\\??\\"):
            s = s[4:]
        if low.startswith("%systemroot%\\"):
            return str(self.windows_dir / s[13:])
        if re.match(r"^[a-z]:\\", s, re.I):
            return str(self.map_path(s))
        return s

    def in_suspicious_dir(self, path: str) -> bool:
        """放在病毒常放的位置（使用者資料夾、暫存…）。只看 Windows 磁碟底下的那一段路徑。"""
        low = str(path).lower()
        r = str(self.root).lower().rstrip("\\")
        rel = low[len(r):] if low.startswith(r + "\\") else low[2:] if re.match(r"^[a-z]:\\", low) else low
        return any(d in rel for d in SUSPICIOUS_DIRS)

    # ---------- 復原紀錄 ----------
    def _record(self, entry: dict):
        self.undo.append(entry)
        if self.dry_run:
            return
        d = self.rescue_dir / "undo"
        d.mkdir(parents=True, exist_ok=True)
        if self.undo_file is None:
            self.undo_file = d / f"undo_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        self.undo_file.write_text(json.dumps(self.undo, ensure_ascii=False, indent=1), encoding="utf-8")

    def _set_value(self, hive, path, name, value, vtype, why):
        old = self.reg.get(hive, path, name)
        self._record({"kind": "reg", "hive": hive, "path": path, "name": name,
                      "old": None if old is None else old[0], "old_type": None if old is None else old[1],
                      "why": why})
        self.reg.set(hive, path, name, value, vtype)

    def _delete_value(self, hive, path, name, why):
        old = self.reg.get(hive, path, name)
        if old is None:
            return
        self._record({"kind": "reg", "hive": hive, "path": path, "name": name, "old": old[0],
                      "old_type": old[1], "why": why})
        self.reg.delete(hive, path, name)

    # ---------- 檢查 ----------
    def control_set(self) -> str:
        cur = self.reg.get("SYSTEM", "Select", "Current")
        n = cur[0] if cur else 1
        return f"ControlSet{int(n):03d}"

    def scan_services(self) -> list:
        """跟「上次電腦正常時」的清單比：新冒出來的驅動／服務、或啟動程式被換掉的。"""
        base = self.plan.get("services") if isinstance(self.plan.get("services"), dict) else {}
        flagged = {str(self.map_path(f)).lower() for f in (self.plan.get("flagged_paths") or []) if isinstance(f, str)}
        cs = self.control_set()
        out = []
        for name in self.reg.subkeys("SYSTEM", f"{cs}\\Services"):
            vals = self.reg.values("SYSTEM", f"{cs}\\Services\\{name}")
            image = vals.get("ImagePath", ("", 0))[0]
            start = vals.get("Start", (None, 0))[0]
            if not image or start is None or start == 4:
                continue
            known = base.get(name)
            if known and str(known.get("image", "")).lower() == str(image).lower():
                continue
            path = self.expand_image(str(image))
            low = path.lower()
            in_windows = low.startswith(str(self.windows_dir).lower() + "\\")
            is_flagged = low in flagged
            suspicious = is_flagged or (not in_windows) or self.in_suspicious_dir(path)
            try:
                mtime = datetime.datetime.fromtimestamp(os.stat(path).st_mtime).strftime("%Y-%m-%d %H:%M")
            except OSError:
                mtime = T("檔案不見了", "file missing")
            out.append({"name": name, "image": str(image), "path": path, "start": start,
                        "changed": bool(known), "flagged": is_flagged, "in_windows": in_windows,
                        "boot_critical": start in (0, 1) and not is_flagged,
                        "recommended": suspicious and not (start in (0, 1) and not is_flagged),
                        "mtime": mtime})
        out.sort(key=lambda s: (not s["flagged"], not s["recommended"], s["name"].lower()))
        return out

    def scan_winlogon(self) -> list:
        path = r"Microsoft\Windows NT\CurrentVersion\Winlogon"
        bad = []
        shell = self.reg.get("SOFTWARE", path, "Shell")
        if shell and str(shell[0]).strip().lower() not in ("explorer.exe", ""):
            bad.append({"name": "Shell", "now": shell[0], "fix": "explorer.exe", "type": shell[1]})
        ui = self.reg.get("SOFTWARE", path, "Userinit")
        if ui:
            parts = [x.strip().lower() for x in str(ui[0]).split(",") if x.strip()]
            if len(parts) != 1 or not parts[0].endswith("\\system32\\userinit.exe"):
                bad.append({"name": "Userinit", "now": ui[0],
                            "fix": f"{self.online_windows_dir()}\\system32\\userinit.exe,",
                            "type": ui[1]})
        return bad

    def scan_ifeo(self) -> list:
        base = r"Microsoft\Windows NT\CurrentVersion\Image File Execution Options"
        out = []
        subs = {s.lower(): s for s in self.reg.subkeys("SOFTWARE", base)}
        for exe in CRITICAL_IFEO:
            real = subs.get(exe)
            if not real:
                continue
            dbg = self.reg.get("SOFTWARE", f"{base}\\{real}", "Debugger")
            if dbg and str(dbg[0]).strip():
                out.append({"exe": real, "debugger": dbg[0], "path": f"{base}\\{real}"})
        return out

    def scan_autoruns(self) -> list:
        """開機自動執行（全機 Run／RunOnce）：比上次正常時多出來、而且放在病毒常放的位置的。"""
        base_runs = self.plan.get("run_entries") if isinstance(self.plan.get("run_entries"), dict) else {}
        flagged = {str(self.map_path(f)).lower() for f in (self.plan.get("flagged_paths") or []) if isinstance(f, str)}
        out = []
        for key in (r"Microsoft\Windows\CurrentVersion\Run", r"Microsoft\Windows\CurrentVersion\RunOnce",
                    r"WOW6432Node\Microsoft\Windows\CurrentVersion\Run"):
            for name, (val, vtype) in self.reg.values("SOFTWARE", key).items():
                if base_runs.get(f"{key}\\{name}") == val:
                    continue
                path = self.expand_image(str(val))
                is_flagged = path.lower() in flagged
                if is_flagged or self.in_suspicious_dir(path):
                    out.append({"key": key, "name": name, "value": val, "flagged": is_flagged})
        return out

    def scan_flagged_files(self) -> list:
        """Syntra 抓過的可疑檔：又出現在原位的。"""
        out = []
        for f in (self.plan.get("flagged_paths") or [])[:20000]:
            if not isinstance(f, str):
                continue
            p = self.map_path(f)
            try:
                if p.is_file():
                    out.append(p)
            except OSError:
                pass
        return out

    def scan_documents(self) -> dict:
        """保險庫裡的文件：被加密的、被改名成 .locked 的。"""
        db_path = self.plan.get("vault_db")
        res = {"encrypted": [], "renamed": [], "unsure": 0, "total": 0}
        if not db_path:
            return res
        try:
            db = json.loads(self.map_path(db_path).read_text(encoding="utf-8"))
        except Exception:
            return res
        for orig, rec in (db.get("files") or {}).items():
            res["total"] += 1
            cur = self.map_path(orig)
            clean = self._clean_copy(rec)
            if clean is None:
                continue
            try:
                st = cur.stat()
            except OSError:
                ren = content_sniff.find_ransom_renamed(cur)
                if ren:
                    res["renamed"].append((cur, clean, ren))
                continue
            if st.st_size == rec.get("size") and st.st_mtime_ns == rec.get("mtime_ns"):
                continue
            verdict, _ = content_sniff.classify(cur, clean)
            if verdict == "virus":
                res["encrypted"].append((cur, clean))
            elif verdict == "unsure":
                res["unsure"] += 1
        return res

    def _clean_copy(self, rec):
        for v in [rec.get("vault_path")] + list(rec.get("versions") or []):
            if not v:
                continue
            p = self.map_path(v)
            if p.exists() and content_sniff.content_state(p) != "broken":
                return p
        return None

    # ---------- 動作（每一個都可以復原） ----------
    def disable_service(self, svc: dict):
        cs = self.control_set()
        self._set_value("SYSTEM", f"{cs}\\Services\\{svc['name']}", "Start", 4, 4,
                        T(f"停用 {svc['name']}", f"disable {svc['name']}"))

    def fix_winlogon(self, item: dict):
        self._set_value("SOFTWARE", r"Microsoft\Windows NT\CurrentVersion\Winlogon", item["name"], item["fix"],
                        item.get("type") or 1, T(f"校正 {item['name']}", f"fix {item['name']}"))

    def clear_ifeo(self, item: dict):
        self._delete_value("SOFTWARE", item["path"], "Debugger", T(f"清除 {item['exe']} 的劫持", f"clear {item['exe']}"))

    def remove_autorun(self, item: dict):
        self._delete_value("SOFTWARE", item["key"], item["name"], T(f"移除開機自動執行 {item['name']}",
                                                                   f"remove autorun {item['name']}"))

    def quarantine_file(self, p: Path):
        """可疑檔不刪：搬進救援隔離資料夾，記下原位，可以復原。"""
        qdir = self.rescue_dir / "quarantine"
        dest = qdir / f"{datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_{p.name}.syntra-quarantine"
        self._record({"kind": "move", "from": str(p), "to": str(dest), "why": T("隔離可疑檔", "quarantine")})
        if not self.dry_run:
            qdir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), str(dest))

    def restore_document(self, cur: Path, clean: Path):
        """被加密的文件：先把現在那份另存，再放回乾淨版。"""
        keep = None
        if cur.exists():
            kd = self.rescue_dir / "before_restore"
            keep = kd / f"{datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_{cur.name}"
            if not self.dry_run:
                kd.mkdir(parents=True, exist_ok=True)
                shutil.copy2(cur, keep)
        self._record({"kind": "restore", "file": str(cur), "kept": str(keep) if keep else "",
                      "why": T("救回被加密的文件", "restore encrypted document")})
        if not self.dry_run:
            shutil.copy2(clean, cur)

    def undo_all(self, undo_file: Path) -> int:
        entries = json.loads(Path(undo_file).read_text(encoding="utf-8"))
        n = 0
        for e in reversed(entries):
            try:
                if e["kind"] == "reg":
                    if e.get("old") is None:
                        if not self.dry_run:
                            self.reg.delete(e["hive"], e["path"], e["name"])
                    else:
                        self.reg.set(e["hive"], e["path"], e["name"], e["old"], e["old_type"])
                elif e["kind"] == "move":
                    if not self.dry_run and Path(e["to"]).exists() and not Path(e["from"]).exists():
                        Path(e["from"]).parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(e["to"], e["from"])
                elif e["kind"] == "restore":
                    if e.get("kept") and not self.dry_run and Path(e["kept"]).exists():
                        shutil.copy2(e["kept"], e["file"])
                n += 1
            except Exception:
                pass
        if not self.dry_run:
            Path(undo_file).rename(Path(str(undo_file) + ".undone"))
        return n

    def list_undo_files(self):
        d = self.rescue_dir / "undo"
        try:
            return sorted(d.glob("undo_*.json"), reverse=True)
        except OSError:
            return []

    def backup_bcd(self):
        d = self.rescue_dir / "undo"
        dest = d / f"bcd_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.bcd"
        if self.dry_run:
            return dest
        d.mkdir(parents=True, exist_ok=True)
        r = self.run(["bcdedit", "/export", str(dest)], capture_output=True)
        return dest if r.returncode == 0 and dest.exists() else None


# ---------------------------------------------------------------- 找 Windows、BitLocker

def find_windows_roots():
    roots = []
    for c in "CDEFGHIJKLMNOPQRSTUVWYZ":          # 跳過 X:（修復環境自己）
        r = Path(f"{c}:\\")
        try:
            if (r / "Windows" / "System32" / "ntoskrnl.exe").is_file():
                roots.append(r)
        except OSError:
            pass
    return roots


def locked_drives():
    """存在但讀不到的磁碟：多半是被 BitLocker 鎖住。"""
    out = []
    for c in "CDEFGHIJKLMNOPQRSTUVWYZ":
        r = f"{c}:\\"
        if not os.path.exists(r):
            try:
                os.listdir(r)
            except PermissionError:
                out.append(f"{c}:")
            except OSError as e:
                if getattr(e, "winerror", 0) in (5, 21, 0x80310000, -2144272384):
                    out.append(f"{c}:")
    return out


def running_in_winpe() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\MiniNT"):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------- 大字選單

def _big_font():
    try:
        import ctypes
        from ctypes import wintypes

        class COORD(ctypes.Structure):
            _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

        class FONT(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.ULONG), ("nFont", wintypes.DWORD), ("dwFontSize", COORD),
                        ("FontFamily", wintypes.UINT), ("FontWeight", wintypes.UINT),
                        ("FaceName", wintypes.WCHAR * 32)]
        h = ctypes.windll.kernel32.GetStdHandle(-11)
        f = FONT()
        f.cbSize = ctypes.sizeof(FONT)
        ctypes.windll.kernel32.GetCurrentConsoleFontEx(h, False, ctypes.byref(f))
        f.dwFontSize.Y = 26
        f.dwFontSize.X = 0
        ctypes.windll.kernel32.SetCurrentConsoleFontEx(h, False, ctypes.byref(f))
    except Exception:
        pass


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return "0"


def confirm(lines) -> bool:
    print()
    for ln in lines:
        print("  " + ln)
    a = ask(T("\n  確定要做嗎？輸入 Y 再按 Enter（其他鍵取消）：", "\n  Proceed? Type Y and Enter (anything else cancels): "))
    return a.lower() == "y"


def pick(items, label, default_all_recommended=True):
    """列出項目讓使用者選：Enter＝建議的那些；A＝全部；或輸入編號（例如 1 3 5）；0＝取消。"""
    for i, it in enumerate(items, 1):
        print(f"  {i:>2}. {label(it)}")
    a = ask(T("\n  直接按 Enter＝只處理標 ★ 的建議項目；A＝全部；或輸入編號（例如 1 3）；0＝取消：",
              "\n  Enter = recommended (★) only; A = all; or numbers (e.g. 1 3); 0 = cancel: "))
    if a == "0":
        return []
    if a == "":
        return [it for it in items if it.get("recommended", True)] if default_all_recommended else []
    if a.lower() == "a":
        return list(items)
    chosen = []
    for tok in re.split(r"[\s,]+", a):
        if tok.isdigit() and 1 <= int(tok) <= len(items):
            chosen.append(items[int(tok) - 1])
    return chosen


def header(rs: Rescue):
    os.system("cls")
    print("=" * 60)
    print(T("   🛟 Syntra 救援工具（不用網路、不用 AI）", "   Syntra Rescue (offline)"))
    print("=" * 60)
    print(T(f"   Windows 在：{rs.windows_dir}", f"   Windows at: {rs.windows_dir}"))
    when = rs.plan.get("created")
    print(T(f"   上次電腦正常時的紀錄：{when or '沒有（只能做一般修復）'}",
            f"   Last healthy snapshot: {when or 'none (generic repairs only)'}"))
    if rs.dry_run:
        print(T("   ※ 預覽模式：只列出、不修改", "   * PREVIEW: nothing will be changed"))
    print("-" * 60)


def menu(rs: Rescue):
    while True:
        header(rs)
        print(T("""   1. 🔍 檢查哪裡被病毒改壞了（只看，不改）
   2. ⭐ 建議修復（停用可疑驅動／服務、修好登入、清除劫持）
   3. 🧱 停用可疑的驅動程式／服務（自己選）
   4. 📂 隔離 Syntra 抓過、又跑回來的可疑檔
   5. 📄 救回被勒索病毒加密的文件
   6. 🥾 重建開機檔（開機畫面就卡住、找不到系統時）
   7. 🩺 修復 Windows 系統檔（需要 10～40 分鐘）
   8. ⏪ 系統還原（退回到出問題前的還原點）
   9. ↩️  把救援工具做過的修改全部改回去
   0. 🚪 離開（回到修復選單，可以選「繼續使用 Windows」）""",
              """   1. Check what was damaged (read only)
   2. Recommended repair
   3. Disable suspicious drivers/services
   4. Quarantine files Syntra caught before
   5. Restore ransomware-encrypted documents
   6. Rebuild boot files
   7. Repair Windows system files (10-40 min)
   8. System Restore
   9. Undo everything this tool changed
   0. Exit"""))
        c = ask(T("\n   請輸入數字再按 Enter：", "\n   Choose a number and press Enter: "))
        try:
            if c == "0":
                return
            {"1": do_check, "2": do_recommended, "3": do_services, "4": do_flagged, "5": do_documents,
             "6": do_bcdboot, "7": do_sfc, "8": do_restore_point, "9": do_undo}.get(c, lambda r: None)(rs)
        except Exception as e:
            print(T(f"\n   出了點問題：{e}（沒有做的修改都不會發生）", f"\n   Error: {e}"))
        if c in "123456789" and c:
            ask(T("\n   按 Enter 回到選單…", "\n   Press Enter to return…"))


def do_check(rs: Rescue):
    print(T("\n   檢查中…", "\n   Checking…"))
    svcs = rs.scan_services()
    wl = rs.scan_winlogon()
    ifeo = rs.scan_ifeo()
    runs = rs.scan_autoruns()
    flagged = rs.scan_flagged_files()
    print(T(f"\n   • 上次正常後新出現的驅動／服務：{len(svcs)} 個（★ 可疑 {sum(s['recommended'] for s in svcs)} 個）",
            f"\n   • New drivers/services since last healthy: {len(svcs)}"))
    for s in svcs[:15]:
        print(f"       {'★' if s['recommended'] else ' '} {s['name']}  {s['path']}  ({s['mtime']})")
    print(T(f"   • 登入殼層被改：{len(wl)} 項", f"   • Winlogon tampered: {len(wl)}"))
    for w in wl:
        print(f"       {w['name']} = {w['now']}")
    print(T(f"   • 程式被劫持：{len(ifeo)} 個", f"   • Hijacked programs: {len(ifeo)}"))
    for i in ifeo:
        print(f"       {i['exe']} → {i['debugger']}")
    print(T(f"   • 可疑的開機自動執行：{len(runs)} 個", f"   • Suspicious autoruns: {len(runs)}"))
    print(T(f"   • Syntra 抓過又跑回來的檔案：{len(flagged)} 個", f"   • Flagged files back: {len(flagged)}"))


def do_recommended(rs: Rescue):
    svcs = [s for s in rs.scan_services() if s["recommended"]]
    wl, ifeo = rs.scan_winlogon(), rs.scan_ifeo()
    runs = rs.scan_autoruns()
    lines = [T("會做這些（全部可以用選單 9 改回去，不刪任何檔案）：", "Will do (all undoable):")]
    lines += [T(f"停用：{s['name']}（{s['path']}）", f"disable {s['name']}") for s in svcs]
    lines += [T(f"校正 {w['name']}：{w['now']} → {w['fix']}", f"fix {w['name']}") for w in wl]
    lines += [T(f"清除劫持：{i['exe']}", f"clear hijack {i['exe']}") for i in ifeo]
    lines += [T(f"移除開機自動執行：{r['name']} = {r['value']}", f"remove autorun {r['name']}") for r in runs]
    if len(lines) == 1:
        print(T("\n   沒有找到需要修的地方。可以試試 6（重建開機檔）或 8（系統還原）。",
                "\n   Nothing to fix found. Try 6 or 8."))
        return
    if not confirm(lines):
        return
    for s in svcs:
        rs.disable_service(s)
    for w in wl:
        rs.fix_winlogon(w)
    for i in ifeo:
        rs.clear_ifeo(i)
    for r in runs:
        rs.remove_autorun(r)
    print(T(f"\n   ✅ 完成 {len(rs.undo)} 項。復原紀錄：{rs.undo_file}", f"\n   Done: {len(rs.undo)} changes."))
    print(T("   接下來選 0 離開，再選「繼續使用 Windows」試開機。", "   Choose 0, then 'Continue to Windows'."))


def do_services(rs: Rescue):
    svcs = rs.scan_services()
    if not svcs:
        print(T("\n   跟上次正常時比，沒有新出現的驅動或服務。", "\n   No new drivers/services."))
        return
    print(T("\n   ★＝建議停用；⚠＝開機必要的驅動（停用可能更開不了機）\n",
            "\n   ★ = recommended; ⚠ = boot-critical\n"))
    chosen = pick(svcs, lambda s: f"{'★' if s['recommended'] else ('⚠' if s['boot_critical'] else ' ')} "
                                  f"{s['name']}  {s['path']}  ({s['mtime']})")
    if chosen and confirm([T(f"停用：{s['name']}", f"disable {s['name']}") for s in chosen]):
        for s in chosen:
            rs.disable_service(s)
        print(T(f"\n   ✅ 已停用 {len(chosen)} 個（只改成不啟動，檔案都還在，可以改回去）",
                f"\n   Disabled {len(chosen)}."))


def do_flagged(rs: Rescue):
    files = rs.scan_flagged_files()
    if not files:
        print(T("\n   Syntra 抓過的可疑檔都沒有跑回來。", "\n   None found."))
        return
    if confirm([T("搬進救援隔離資料夾（不刪，可以改回去）：", "Move to quarantine (undoable):")] + [str(f) for f in files[:30]]
               + ([f"… +{len(files) - 30}"] if len(files) > 30 else [])):
        for f in files:
            rs.quarantine_file(f)
        print(T(f"\n   ✅ 已隔離 {len(files)} 個", f"\n   Quarantined {len(files)}."))


def do_documents(rs: Rescue):
    print(T("\n   檢查保險庫裡的文件…", "\n   Checking vault…"))
    res = rs.scan_documents()
    todo = res["encrypted"] + [(c, clean) for c, clean, _ in res["renamed"]]
    if not res["total"]:
        print(T("   沒有找到 Syntra 的文件保險庫（可能沒開文件保護）。", "   No vault found."))
        return
    if not todo:
        print(T(f"   {res['total']} 份受保護文件都沒有被加密。", f"   {res['total']} files OK."))
        return
    lines = [T(f"救回 {len(todo)} 份被加密的文件（現在那份會先另外存起來）：", f"Restore {len(todo)} files:")]
    lines += [str(c) for c, _ in todo[:30]]
    if res["unsure"]:
        lines.append(T(f"（另有 {res['unsure']} 份看不出是不是被加密，不動，開機後再用 Syntra 決定）",
                       f"({res['unsure']} unsure files left alone)"))
    if confirm(lines):
        for c, clean in todo:
            rs.restore_document(c, clean)
        print(T(f"\n   ✅ 已救回 {len(todo)} 份", f"\n   Restored {len(todo)}."))


def do_bcdboot(rs: Rescue):
    if not confirm([T("會先備份現在的開機設定，再用 Windows 內建的 bcdboot 重建開機檔：", "Back up BCD, then run bcdboot:"),
                    f"bcdboot {rs.windows_dir}"]):
        return
    if rs.backup_bcd() is None:
        print(T("\n   開機設定備份失敗，為了安全不重建。", "\n   BCD backup failed; not rebuilding."))
        return
    if not rs.dry_run:
        rs.run(["bcdboot", str(rs.windows_dir)])
    print(T("\n   完成。選 0 離開後試著開機。", "\n   Done."))


def do_sfc(rs: Rescue):
    root = str(rs.root).rstrip("\\") + "\\"
    if not confirm([T("用 Windows 內建的系統檔檢查修復（不會動到你的文件）：", "Run offline SFC:"),
                    f"sfc /scannow /offbootdir={root} /offwindir={rs.windows_dir}"]):
        return
    if not rs.dry_run:
        rs.run(["sfc", "/scannow", f"/offbootdir={root}", f"/offwindir={rs.windows_dir}"])


def do_restore_point(rs: Rescue):
    print(T("\n   會打開 Windows 的「系統還原」。請選出問題前的還原點（例如「Syntra 系統急救前」）。",
            "\n   Opening System Restore."))
    if confirm([T("系統還原不會刪掉你的文件，只會退回系統設定、驅動和最近安裝的程式。", "Documents are not affected.")]):
        if not rs.dry_run:
            rs.run(["rstrui.exe", f"/offline:{rs.windows_dir}=active"])


def do_undo(rs: Rescue):
    files = rs.list_undo_files()
    if not files:
        print(T("\n   救援工具還沒有做過任何修改。", "\n   Nothing to undo."))
        return
    for i, f in enumerate(files, 1):
        try:
            n = len(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            n = "?"
        print(f"   {i}. {f.name}（{n} " + T("項）", "changes)"))
    a = ask(T("\n   要改回哪一次？輸入編號（0 取消）：", "\n   Which one? number (0 cancels): "))
    if a.isdigit() and 1 <= int(a) <= len(files):
        n = rs.undo_all(files[int(a) - 1])
        print(T(f"\n   ✅ 已改回 {n} 項", f"\n   Undid {n}."))


def unlock_bitlocker(drive: str) -> bool:
    print(T(f"\n   磁碟 {drive} 被 BitLocker 鎖住了。", f"\n   Drive {drive} is BitLocker-locked."))
    print(T("   用手機打開 aka.ms/myrecoverykey，登入 Microsoft 帳戶，就能看到 48 位數的修復金鑰。",
            "   Get the 48-digit key at aka.ms/myrecoverykey."))
    key = ask(T("   輸入修復金鑰（含 - 也可以），直接按 Enter 跳過：", "   Recovery key (Enter to skip): "))
    if not key:
        return False
    r = subprocess.run(["manage-bde", "-unlock", drive, "-RecoveryPassword", key], capture_output=True)
    return r.returncode == 0


def main(argv=None):
    global LANG
    ap = argparse.ArgumentParser()
    ap.add_argument("--root")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--lang")
    a = ap.parse_args(argv)
    if a.selftest:
        # 確認可攜 Python 跑得動：標準函式庫、登錄模組、判斷模組都在
        import winreg, zipfile, hashlib  # noqa: F401
        assert content_sniff.entropy(b"ab") == 1.0
        print("SYNTRA_RESCUE_SELFTEST_OK")
        return 0
    LANG = (a.lang or "zh")[:2]
    _big_font()
    dry = a.dry_run or not running_in_winpe()
    roots = [Path(a.root)] if a.root else find_windows_roots()
    if not roots:
        for d in locked_drives():
            if unlock_bitlocker(d):
                roots = find_windows_roots()
                break
    if not roots:
        print(T("\n   找不到 Windows。可能是磁碟被 BitLocker 鎖住或硬碟故障。", "\n   Windows not found."))
        print(T("   請選 0 離開，用修復選單的「系統還原」或「啟動修復」。", "   Use System Restore or Startup Repair."))
        ask(T("\n   按 Enter 離開…", "\n   Press Enter…"))
        return 1
    root = roots[0]
    if len(roots) > 1:
        for i, r in enumerate(roots, 1):
            print(f"   {i}. {r}Windows")
        c = ask(T("   找到不只一個 Windows，要救哪一個？輸入編號：", "   Which Windows? "))
        if c.isdigit() and 1 <= int(c) <= len(roots):
            root = roots[int(c) - 1]
    rs = Rescue(root, dry_run=dry)
    try:
        if not rs.check_plan_matches():
            print(T("\n   ※ 救援資料不是這台電腦的，改用一般修復（不比對驅動清單）。",
                    "\n   * Rescue data is from another PC; generic mode."))
            time.sleep(3)
    except Exception:
        pass
    if rs.plan.get("lang"):
        LANG = "zh" if str(rs.plan["lang"]).lower().startswith("zh") else "en"
    try:
        menu(rs)
    finally:
        if isinstance(rs.reg, OfflineRegistry):
            rs.reg.unload_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
