# -*- coding: utf-8 -*-
"""平常電腦正常時，先替「開不了機的那一天」準備好救援資料。

- plan\\plan.json（一般使用者就能更新，每天最多一次）：
  好的驅動／服務清單、開機自動執行清單、Syntra 抓過的可疑檔、文件保險庫的位置。
  守護程式最近 24 小時內報過攻擊就不更新——免得把病毒當成「正常」記進去。
- app\\（要系統管理員，建立救援工具時才做）：救援工具＋一份可攜的 Python，權限設成只有系統能改。
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
PLAN_MIN_INTERVAL_SEC = 24 * 3600
INCIDENT_QUIET_SEC = 24 * 3600

# 複製 Python 時不帶的東西（用不到又很大）
_LIB_SKIP = {"site-packages", "test", "tests", "tkinter", "idlelib", "turtledemo", "ensurepip", "lib2to3",
             "pydoc_data", "__pycache__", "venv", "unittest", "distutils", "msilib", "curses", "dbm", "sqlite3",
             "xmlrpc", "wsgiref", "turtle.py", "idle_test"}
_DLL_SKIP = {"_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "_sqlite3.pyd", "sqlite3.dll", "_ssl.pyd",
             "libssl-3.dll", "_msi.pyd", "_test", "_testcapi.pyd", "_testbuffer.pyd", "_testinternalcapi.pyd",
             "_testimportmultiple.pyd", "_testmultiphase.pyd", "_testconsole.pyd", "_testclinic.pyd"}
APP_FILES = ("rescue_tool.py",)

SID_SYSTEM, SID_ADMINS, SID_USERS = "*S-1-5-18", "*S-1-5-32-544", "*S-1-5-32-545"


def rescue_root() -> Path:
    from core import runtime_paths
    return Path(runtime_paths.program_data_dir()) / "Syntra" / "Rescue"


def _silent(cmd, timeout=120):
    try:
        from core.process_utils import silent_run
        return silent_run(cmd, timeout=timeout)
    except ImportError:
        return subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# ---------------------------------------------------------------- plan.json

def _read_services() -> dict:
    import winreg
    out = {}
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services")
    except OSError:
        return out
    with root:
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            try:
                with winreg.OpenKey(root, name) as k:
                    image = winreg.QueryValueEx(k, "ImagePath")[0]
                    start = winreg.QueryValueEx(k, "Start")[0]
                    out[name] = {"image": str(image), "start": int(start)}
            except OSError:
                continue
    return out


def _read_run_entries() -> dict:
    import winreg
    out = {}
    for key in (r"Microsoft\Windows\CurrentVersion\Run", r"Microsoft\Windows\CurrentVersion\RunOnce",
                r"WOW6432Node\Microsoft\Windows\CurrentVersion\Run"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + key) as k:
                i = 0
                while True:
                    try:
                        n, v, _t = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    out[f"{key}\\{n}"] = v
                    i += 1
        except OSError:
            continue
    return out


def _flagged_paths() -> list:
    p = BASE_DIR / "guardian" / "logs" / "flagged_paths.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return [str(x) for x in data if isinstance(x, str)][:50000]
    except Exception:
        return []


def _recent_incident() -> bool:
    try:
        m = BASE_DIR / "guardian" / "incident_latest.json"
        return m.exists() and time.time() - m.stat().st_mtime < INCIDENT_QUIET_SEC
    except OSError:
        return False


def _ui_lang() -> str:
    try:
        import ctypes
        import locale
        lid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
        return (locale.windows_locale.get(lid) or "en_US").replace("_", "-")
    except Exception:
        return "en-US"


def build_plan() -> dict:
    flagged = _flagged_paths()
    flagged_low = {f.lower() for f in flagged}
    services = _read_services()
    # 被 Syntra 抓過的程式，不能被當成「正常」
    services = {n: s for n, s in services.items() if s["image"].strip('"').lower() not in flagged_low}
    from core import runtime_paths as _sysp
    return {
        "version": 1,
        "created": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "system_drive": _sysp.system_drive(),
        "computer": os.environ.get("COMPUTERNAME", ""),
        "windows_dir": str(_sysp.system_root()),
        "lang": _ui_lang(),
        "services": services,
        "run_entries": _read_run_entries(),
        "flagged_paths": flagged,
        "vault_db": str(BASE_DIR / "data" / "integrity_vault" / "baseline_db.json"),
        "syntra_dir": str(BASE_DIR),
    }


def refresh_plan(force: bool = False, root: Path = None) -> dict:
    """更新救援資料。電腦正常時才記（守護程式 24 小時內報過攻擊就不記），每天最多一次。"""
    root = Path(root) if root else rescue_root()
    plan_file = root / "plan" / "plan.json"
    try:
        if not force and plan_file.exists() and time.time() - plan_file.stat().st_mtime < PLAN_MIN_INTERVAL_SEC:
            return {"ok": True, "skipped": "fresh", "path": str(plan_file)}
    except OSError:
        pass
    if _recent_incident():
        return {"ok": False, "skipped": "recent_incident",
                "error": "守護程式最近偵測到攻擊，這時候的狀態不能當成「正常」，先不更新救援資料"}
    try:
        plan = build_plan()
        plan_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = plan_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, plan_file)
        return {"ok": True, "path": str(plan_file), "services": len(plan["services"])}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------- 可攜 Python＋救援工具

def _copy_tree(src: Path, dst: Path, skip: set):
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        if item.name in skip or item.name.lower() in skip:
            continue
        if item.is_dir():
            _copy_tree(item, dst / item.name, skip)
        elif item.suffix.lower() not in (".pyc", ".pyo"):
            shutil.copy2(item, dst / item.name)


def build_app(dest: Path) -> dict:
    """把救援工具和一份可攜 Python 放到 dest（例如 ...\\Rescue\\app 或 隨身碟\\SyntraRescue\\app）。"""
    dest = Path(dest)
    tmp = dest.with_name(dest.name + ".new")
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    py_src = Path(sys.base_prefix)
    py_dst = tmp / "py"
    py_dst.mkdir(parents=True)
    ver = f"{sys.version_info.major}{sys.version_info.minor}"
    for name in ("python.exe", f"python{ver}.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        f = py_src / name
        if f.exists():
            shutil.copy2(f, py_dst / name)
    _copy_tree(py_src / "DLLs", py_dst / "DLLs", _DLL_SKIP)
    _copy_tree(py_src / "Lib", py_dst / "Lib", _LIB_SKIP)
    # ._pth：只用這份 Python 自己的函式庫，不讀登錄、不讀環境變數
    (py_dst / f"python{ver}._pth").write_text("Lib\nDLLs\n..\n", encoding="utf-8")
    here = Path(__file__).resolve().parent
    for name in APP_FILES:
        shutil.copy2(here / name, tmp / name)
    shutil.copy2(BASE_DIR / "core" / "content_sniff.py", tmp / "content_sniff.py")
    ok, out = selftest(tmp)
    if not ok:
        shutil.rmtree(tmp, ignore_errors=True)
        return {"ok": False, "error": f"可攜 Python 自我測試失敗：{out[-400:]}"}
    if dest.exists():
        old = dest.with_name(dest.name + ".old")
        shutil.rmtree(old, ignore_errors=True)
        os.replace(dest, old)
        shutil.rmtree(old, ignore_errors=True)
    os.replace(tmp, dest)
    size = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file())
    return {"ok": True, "path": str(dest), "size_mb": round(size / 1048576, 1)}


def selftest(app_dir: Path):
    """在乾淨的環境變數下跑一次救援工具的自我測試，確認這份 Python 單獨就能跑。"""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
    from core import runtime_paths as _sysp
    env["PATH"] = str(_sysp.system_root()) + r"\System32"
    try:
        r = subprocess.run([str(Path(app_dir) / "py" / "python.exe"), "-I", "-B",
                            str(Path(app_dir) / "rescue_tool.py"), "--selftest"],
                           capture_output=True, text=True, errors="replace", timeout=60, env=env,
                           cwd=str(app_dir), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = (r.stdout or "") + (r.stderr or "")
        return ("SYNTRA_RESCUE_SELFTEST_OK" in out and r.returncode == 0), out
    except Exception as e:
        return False, str(e)


def harden_acl(root: Path) -> bool:
    """app\\ 只有系統和管理員能改（救援工具在修復環境裡是用最高權限跑，不能讓病毒偷改）；
    plan\\ 一般使用者可以更新。要系統管理員權限。"""
    ok = True
    for sub, grants in (("app", [f"{SID_SYSTEM}:(OI)(CI)F", f"{SID_ADMINS}:(OI)(CI)F", f"{SID_USERS}:(OI)(CI)RX"]),
                        ("plan", [f"{SID_SYSTEM}:(OI)(CI)F", f"{SID_ADMINS}:(OI)(CI)F", f"{SID_USERS}:(OI)(CI)M"])):
        d = Path(root) / sub
        d.mkdir(parents=True, exist_ok=True)
        cmd = ["icacls", str(d), "/inheritance:r"]
        for g in grants:
            cmd += ["/grant:r", g]
        r = _silent(cmd)
        ok = ok and r.returncode == 0
    return ok


def prepare_all(root: Path = None) -> dict:
    """建立救援工具（要系統管理員）：可攜 Python＋工具、權限、救援資料。"""
    root = Path(root) if root else rescue_root()
    res = {"root": str(root)}
    root.mkdir(parents=True, exist_ok=True)
    res["app"] = build_app(root / "app")
    if not res["app"].get("ok"):
        res["ok"] = False
        return res
    res["acl"] = harden_acl(root)
    res["plan"] = refresh_plan(force=True, root=root)
    res["ok"] = True
    return res


def status(root: Path = None) -> dict:
    root = Path(root) if root else rescue_root()
    plan = root / "plan" / "plan.json"
    try:
        when = datetime.datetime.fromtimestamp(plan.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        when = ""
    return {"root": str(root), "app_ready": (root / "app" / "rescue_tool.py").exists(), "plan_updated": when}
