"""Qt 自己的選檔視窗：左邊補上常用位置（桌面、文件、下載、圖片、使用者資料夾、各個磁碟）。

程式不用 Windows 原生選檔視窗（會載入檔案總管外掛、可能讓程式閃退），
所以每個選檔／選資料夾視窗打開時，自動把常用位置放到左邊，跟原生視窗一樣好找。
"""
from __future__ import annotations

import os
import string

from PySide6.QtCore import QEvent, QObject, QStandardPaths, QUrl
from PySide6.QtWidgets import QApplication, QFileDialog

_LOCS = (QStandardPaths.DesktopLocation, QStandardPaths.DocumentsLocation, QStandardPaths.DownloadLocation,
         QStandardPaths.PicturesLocation, QStandardPaths.HomeLocation)


def sidebar_urls():
    urls, seen = [], set()
    for loc in _LOCS:
        p = QStandardPaths.writableLocation(loc)
        if p and os.path.isdir(p) and p.lower() not in seen:
            seen.add(p.lower())
            urls.append(QUrl.fromLocalFile(p))
    for letter in string.ascii_uppercase:
        root = f"{letter}:\\"
        if os.path.exists(root):
            urls.append(QUrl.fromLocalFile(root))
    return urls


class _Filter(QObject):
    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Show and isinstance(obj, QFileDialog) and not obj.property("_syntra_sidebar"):
            obj.setProperty("_syntra_sidebar", True)
            try:
                obj.setSidebarUrls(sidebar_urls())
                if obj.width() < 860 or obj.height() < 540:
                    obj.resize(max(obj.width(), 860), max(obj.height(), 540))
            except Exception:
                pass
        return False


_installed = None


def install(app: QApplication = None) -> None:
    global _installed
    app = app or QApplication.instance()
    if app is None or _installed is not None:
        return
    _installed = _Filter(app)
    app.installEventFilter(_installed)
