"""Qt 自己的選檔視窗：左邊補上常用位置（桌面、文件、下載、圖片、使用者資料夾、各個磁碟）。

程式不用 Windows 原生選檔視窗（會載入檔案總管外掛、可能讓程式閃退），
所以每個選檔／選資料夾視窗打開時，自動把常用位置放到左邊，跟原生視窗一樣好找。
"""
from __future__ import annotations

import os
import string

from PySide6.QtCore import QEvent, QObject, QStandardPaths, Qt, QUrl
from PySide6.QtWidgets import QApplication, QFileDialog, QListView, QSplitter, QStyledItemDelegate, QToolButton, QTreeView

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


# Qt 內建的繁體中文翻譯不完整（Look in、Files of type 還是英文），左邊資料夾也只顯示磁碟上的英文名稱；這裡統一補上
_NAMES = dict(zip(_LOCS, ("桌面", "文件", "下載", "圖片", "我的資料夾")))


def _tr(s: str) -> str:
    try:
        from ui.ui_translate import tr
        return tr(s)
    except Exception:
        return s


def localize(dlg: QFileDialog) -> None:
    dlg.setLabelText(QFileDialog.LookIn, _tr("位置："))
    dlg.setLabelText(QFileDialog.FileType, _tr("檔案類型："))
    folder = dlg.fileMode() == QFileDialog.Directory
    dlg.setLabelText(QFileDialog.FileName, _tr("資料夾：") if folder else _tr("檔案名稱："))
    dlg.setLabelText(QFileDialog.Reject, _tr("取消"))
    if folder:
        dlg.setLabelText(QFileDialog.Accept, _tr("選擇"))
    elif dlg.acceptMode() == QFileDialog.AcceptOpen:
        dlg.setLabelText(QFileDialog.Accept, _tr("開啟"))
    else:
        dlg.setLabelText(QFileDialog.Accept, _tr("儲存"))
    tree = dlg.findChild(QTreeView, "treeView")
    if tree is not None and tree.header().count() >= 4:   # 預設欄寬太窄，種類和日期會被切掉
        cw = tree.fontMetrics().horizontalAdvance("0")
        for col, chars in ((0, 34), (1, 11), (2, 13), (3, 20)):
            tree.header().resizeSection(col, cw * chars)
        tree.setItemDelegateForColumn(2, _KindNames(tree))
    side = dlg.findChild(QListView, "sidebar")
    if side is None:
        return
    side.setItemDelegate(_SidebarNames(side))
    for b in dlg.findChildren(QToolButton):             # Qt 內建的箭頭是黑色，深色主題看不到
        icon = _TOOL_ICONS.get(b.objectName())
        if icon:
            from ui.shell_v2 import TEXT2, make_icon
            b.setIcon(make_icon(icon, TEXT2, 18))
    sp = dlg.findChild(QSplitter, "splitter")
    if sp is not None:                                  # 左欄太窄時資料夾名稱會被切掉
        need = max(170, side.sizeHintForColumn(0) + 24)
        sp.setSizes([need, max(300, dlg.width() - need)])


_TOOL_ICONS = {"backButton": "chev-left", "forwardButton": "chev-right", "toParentButton": "chev-up"}


class _SidebarNames(QStyledItemDelegate):
    """Qt 每次重新整理都會把名稱改回磁碟上的英文，所以在畫的時候才換成介面語言的名稱。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._names = {QStandardPaths.writableLocation(loc).lower(): n for loc, n in _NAMES.items()}

    def initStyleOption(self, opt, index):  # noqa: N802
        super().initStyleOption(opt, index)
        url = index.data(Qt.UserRole + 1)
        name = self._names.get(url.toLocalFile().lower()) if isinstance(url, QUrl) else None
        if name:
            opt.text = _tr(name)


class _KindNames(QStyledItemDelegate):
    """「種類」欄：Qt 只會寫英文的 File Folder／Drive／txt File。"""

    def initStyleOption(self, opt, index):  # noqa: N802
        super().initStyleOption(opt, index)
        if opt.text in ("File Folder", "Folder"):
            opt.text = _tr("資料夾")
        elif opt.text == "Drive":
            opt.text = _tr("磁碟")
        elif opt.text.endswith(" File"):
            opt.text = f"{opt.text[:-5].upper()} {_tr('檔案')}"


class _Filter(QObject):
    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Show and isinstance(obj, QFileDialog) and not obj.property("_syntra_sidebar"):
            obj.setProperty("_syntra_sidebar", True)
            try:
                obj.setSidebarUrls(sidebar_urls())
                if obj.width() < 860 or obj.height() < 540:
                    obj.resize(max(obj.width(), 860), max(obj.height(), 540))
                localize(obj)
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
