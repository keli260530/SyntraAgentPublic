# -*- coding: utf-8 -*-
"""「電腦開不了機怎麼救」教學：放一份到使用者資料夾（文件\\Syntra），平常就在，
系統急救完成後也會更新一次。教學本體在 assets/boot_rescue_guide.html。"""

import shutil
from pathlib import Path

GUIDE_NAME = "開不了機怎麼救.html"
_SRC = Path(__file__).resolve().parent.parent / "assets" / "boot_rescue_guide.html"


def ensure_boot_rescue_guide() -> Path:
    """確保 文件\\Syntra\\開不了機怎麼救.html 存在且是最新版，回傳路徑。"""
    from core import runtime_paths
    dest = Path(runtime_paths.user_data_root()) / GUIDE_NAME
    try:
        if not dest.exists() or dest.read_bytes() != _SRC.read_bytes():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(_SRC, dest)
    except Exception:
        return _SRC
    return dest
