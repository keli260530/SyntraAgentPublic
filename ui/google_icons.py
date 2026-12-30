# -*- coding: utf-8 -*-
"""Google 產品圖示（Google 官方原圖，未修改）。

依 Google 品牌規定：只用來表示「會開啟／連到哪個 Google 服務」，一定跟產品名稱一起出現，只能改大小，
不能改色、裁切或跟自己的標誌合在一起。商標聲明在 THIRD_PARTY_NOTICES.md 與設定頁。
"""
from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon

_DIR = Path(__file__).resolve().parent.parent / "assets" / "google_icons"
LEGAL = ("Gmail、Google 雲端硬碟、Google 日曆、Google 文件與 Google 試算表是 Google LLC 的商標。"
         "Syntra 不是 Google 的產品，也沒有經過 Google 背書。")


def icon(key: str) -> QIcon:
    ic = QIcon(str(_DIR / f"{key}.png"))
    return ic


def put(target, key: str, tip: str = "", size: int = 18) -> None:
    """放到按鈕或選單項目上；標記成原色，換主題時不改顏色。"""
    target.setProperty("_syntra_keep_icon", True)
    target.setIcon(icon(key))
    if hasattr(target, "setIconSize"):
        target.setIconSize(QSize(size, size))
    if tip:
        target.setToolTip(tip)
