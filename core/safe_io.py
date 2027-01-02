# -*- coding: utf-8 -*-
"""安全寫檔：程式在任何一刻被強制關閉、當掉或斷電，資料檔都只會是「舊的完整內容」或「新的完整內容」。

直接覆寫（Path.write_text）會先把檔案清空再寫，寫到一半被關掉就剩半個檔案；設定與金鑰檔讀不懂時，
舊程式還會用預設值蓋掉它，使用者的東西就全沒了。這裡一律先寫到旁邊的暫存檔，再一次換過去。
重要的檔案另外留一份 .bak；本體壞掉時自動用它救回，壞掉的那份改名保留，不會直接丟掉。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional, Union

PathLike = Union[str, Path]
_TMP_RE = re.compile(r"\.(\d+)-\d+\.tmp$")


def _bak(path: Path) -> Path:
    return path.with_name(path.name + ".bak")


def _replace(tmp: Path, path: Path) -> None:
    """防毒或別的執行緒剛好開著目標檔時 Windows 會拒絕，稍等再試。"""
    for i in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.01 + 0.002 * i)


def write_bytes(path: PathLike, data: bytes, backup: bool = False) -> None:
    """backup=True：重要檔案。確實寫進硬碟才換過去（斷電也安全），並另存一份 .bak。"""
    path = Path(path)
    for target in ([path, _bak(path)] if backup else [path]):
        tmp = target.with_name(f"{target.name}.{os.getpid()}-{threading.get_ident()}.tmp")
        try:
            with open(tmp, "wb") as f:
                f.write(data)
                if backup:
                    f.flush()
                    os.fsync(f.fileno())
            _replace(tmp, target)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            if target is path:
                raise          # 本體沒寫成要讓呼叫端知道；備份沒寫成不影響使用


def write_text(path: PathLike, text: str, encoding: str = "utf-8", backup: bool = False,
               newline: Optional[str] = None) -> None:
    """取代 Path.write_text；換行規則與它相同。"""
    nl = os.linesep if newline is None else newline
    if nl not in ("", "\n"):
        text = text.replace("\n", nl)
    write_bytes(path, text.encode(encoding), backup=backup)


def write_json(path: PathLike, data: Any, indent: Optional[int] = 2, backup: bool = False) -> None:
    write_text(path, json.dumps(data, ensure_ascii=False, indent=indent), backup=backup)


def load_json(path: PathLike, valid: Callable[[Any], bool] = lambda d: True) -> Any:
    """讀 JSON；壞掉就用 .bak 救回。檔案不存在或救不回來時回傳 None（壞掉的那份會改名留著）。"""
    path = Path(path)

    def read(p: Path) -> Any:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if valid(data) else None
        except (ValueError, FileNotFoundError):     # 讀不懂（含編碼錯誤）；被占用等錯誤往外丟，不能當成壞檔
            return None

    if not path.exists():
        return None
    data = _read_patiently(read, path)
    if data is not None:
        return data
    saved = None
    try:
        saved = read(_bak(path))
    except OSError:
        pass
    try:
        _replace(path, path.with_name(f"{path.name}.broken-{time.strftime('%Y%m%d%H%M%S')}"))
    except OSError:
        pass
    if saved is not None:
        write_json(path, saved, backup=True)
    return saved


def _read_patiently(read: Callable[[Path], Any], path: Path) -> Any:
    for i in range(10):
        try:
            return read(path)
        except OSError:
            if i == 9:
                raise
            time.sleep(0.03)


def sweep_leftovers(root: PathLike, max_depth: int = 3) -> int:
    """清掉上次被強制關閉時留下的暫存檔（只清自己的格式，而且寫它的程式已經不在）。"""
    import psutil
    root, n = str(root), 0
    for cur, dirs, files in os.walk(root):
        if cur[len(root):].count(os.sep) >= max_depth:
            dirs[:] = []
        for name in files:
            m = _TMP_RE.search(name)
            if m and int(m.group(1)) != os.getpid() and not psutil.pid_exists(int(m.group(1))):
                try:
                    os.unlink(os.path.join(cur, name))
                    n += 1
                except OSError:
                    pass
    return n
