# -*- coding: utf-8 -*-
"""啟動前檢查：下載原始碼版、還沒安裝套件就直接開啟時，說明原因並帶使用者安裝。

只能用 Python 內建模組（這時候什麼套件都還沒裝）。安裝檔版自帶所有套件，檢查一定會通過。
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent.parent
EXIT_MISSING = 3

# 少了就一定開不起來的模組（逐一擋掉實測過）；其他套件缺了只影響個別功能，不擋啟動
REQUIRED_HEADLESS = ("httpx", "websockets", "yaml")
REQUIRED_DESKTOP = REQUIRED_HEADLESS + ("PIL", "PySide6", "numpy", "psutil", "pynput", "win32gui")


def missing_modules(names) -> List[str]:
    out = []
    for n in names:
        try:
            ok = importlib.util.find_spec(n) is not None
        except Exception:
            ok = False
        if not ok:
            out.append(n)
    return out


def installer_path(root: Path = ROOT) -> Optional[Path]:
    for name in ("Install_Syntra.exe", "Install_Syntra.bat"):
        p = root / name
        if p.is_file():
            return p
    return None


def _is_chinese() -> bool:
    try:
        import ctypes
        return (ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF) == 0x04
    except Exception:
        return True


def message(missing: List[str], can_install: bool, zh: bool) -> str:
    names = "、".join(missing) if zh else ", ".join(missing)
    if zh:
        head = f"Syntra 還沒安裝完成，缺少必要的套件：{names}\n\n"
        if can_install:
            return head + ("你下載的是原始碼版，第一次使用要先安裝。\n"
                           "安裝需要網路，完成後會自動開啟 Syntra。")
        return head + "請在這個資料夾開啟命令列，執行：\npython -m pip install -r requirements.txt"
    head = f"Syntra is not installed yet. Missing packages: {names}\n\n"
    if can_install:
        return head + ("You downloaded the source package, which needs a one-time setup.\n"
                       "Setup needs an internet connection and opens Syntra when it finishes.")
    return head + "Open a command line in this folder and run:\npython -m pip install -r requirements.txt"


def _start_installer(path: Path) -> bool:
    """另開一個視窗安裝，讓使用者看得到進度。"""
    cmd = [str(path)]
    if path.suffix.lower() == ".bat":
        cmd = [os.environ.get("COMSPEC") or "cmd.exe", "/c", str(path)]
    try:
        subprocess.Popen(cmd, cwd=str(path.parent), creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        return True
    except OSError:
        return False


def _ask_window(text: str, can_install: bool, zh: bool) -> bool:
    import ctypes
    if can_install:
        text += "\n\n要現在安裝嗎？" if zh else "\n\nInstall now?"
    flags = (0x04 if can_install else 0x00) | 0x30 | 0x10000        # YESNO／OK｜警告圖示｜帶到前面
    return ctypes.windll.user32.MessageBoxW(None, text, "Syntra", flags) == 6


def _ask_console(text: str, can_install: bool, zh: bool) -> bool:
    print("\n" + text, file=sys.stderr, flush=True)
    if not can_install:
        return False
    if not (sys.stdin and sys.stdin.isatty()):                       # 排程／服務：不能停下來等人回答
        print("請先執行 Install_Syntra.exe。" if zh else "Run Install_Syntra.exe first.", file=sys.stderr, flush=True)
        return False
    try:
        ans = input("\n要現在安裝嗎？(Y/n) " if zh else "\nInstall now? (Y/n) ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return ans in ("", "y", "yes", "是", "好")


def ensure_ready(desktop: bool) -> None:
    """套件齊全就直接返回；不齊就說明、詢問是否安裝，然後結束程式。"""
    missing = missing_modules(REQUIRED_DESKTOP if desktop else REQUIRED_HEADLESS)
    if not missing:
        return
    zh, inst = _is_chinese(), installer_path()
    text = message(missing, inst is not None, zh)
    ask = _ask_window if desktop and os.name == "nt" else _ask_console
    if ask(text, inst is not None, zh) and inst is not None:
        if _start_installer(inst):
            if not desktop:
                print("已開啟安裝視窗。裝好後，再開啟一次這個程式就能使用伺服器模式。" if zh else
                      "Setup opened in a new window. Start this program again when it finishes.", file=sys.stderr)
            sys.exit(0)
        print(f"無法開啟 {inst.name}，請手動雙擊它。" if zh else f"Could not open {inst.name}. Please double-click it.",
              file=sys.stderr)
    sys.exit(EXIT_MISSING)
