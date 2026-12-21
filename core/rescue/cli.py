# -*- coding: utf-8 -*-
"""救援工具的系統管理員入口（介面按鈕會跳出 Windows 的權限詢問，使用者按「是」才執行）。

python -m core.rescue.cli prepare        --out result.json
python -m core.rescue.cli install-winre  --out result.json
python -m core.rescue.cli uninstall-winre --out result.json
python -m core.rescue.cli make-usb --disk 2 --confirmed --out result.json
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["prepare", "install-winre", "uninstall-winre", "make-usb", "list-usb"])
    ap.add_argument("--disk", type=int)
    ap.add_argument("--confirmed", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    from core.rescue import prepare, usb_maker, winre_install
    try:
        if a.action == "prepare":
            res = prepare.prepare_all()
        elif a.action == "install-winre":
            res = winre_install.install(dry_run=a.dry_run)
        elif a.action == "uninstall-winre":
            res = winre_install.install(dry_run=a.dry_run, uninstall=True)
        elif a.action == "list-usb":
            res = {"ok": True, "disks": usb_maker.list_usb_disks()}
        else:
            res = usb_maker.make_usb(a.disk, confirmed=a.confirmed, dry_run=a.dry_run)
    except Exception as e:
        res = {"ok": False, "error": str(e)}
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0 if res.get("ok") else 1


def run_elevated(args: list, timeout: float = 3600) -> dict:
    """用系統管理員身分跑上面的指令（會跳出 Windows 權限詢問），等它做完，回傳結果。"""
    out = Path(tempfile.mkdtemp(prefix="syntra_rescue_")) / "result.json"
    root = Path(__file__).resolve().parents[2]
    py = sys.executable
    if py.lower().endswith("pythonw.exe"):
        py = py[:-5] + ".exe" if os.path.exists(py[:-5] + ".exe") else py
    arglist = ["-m", "core.rescue.cli"] + [str(x) for x in args] + ["--out", str(out)]

    def q(s):
        return "'" + str(s).replace("'", "''") + "'"
    ps = (f"$p = Start-Process -FilePath {q(py)} -ArgumentList @({', '.join(q(x) for x in arglist)}) "
          f"-WorkingDirectory {q(root)} -Verb RunAs -WindowStyle Hidden -Wait -PassThru; exit $p.ExitCode")
    try:
        from core.process_utils import silent_run
        silent_run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "執行太久沒有完成"}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    try:
        return json.loads(out.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": False, "error": "沒有取得系統管理員權限（可能在權限詢問按了「否」）"}


if __name__ == "__main__":
    sys.exit(main())
