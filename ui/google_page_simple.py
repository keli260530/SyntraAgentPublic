"""「Google 與習慣」頁精簡：只把 Google 帳號攤開，其他區塊收成一行一行的標題，點了才展開。

- 一次最多展開一個區塊（點別的會把前一個收起來），畫面不會一下子塞滿。
- 一排超過兩個按鈕就改成兩欄，窄面板裡也不會被切掉。
- 區塊裡原本的「▸ 展開」小按鈕拿掉，展開區塊就直接看到內容（不再兩層收合）。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractButton, QGridLayout, QGroupBox, QHBoxLayout, QLayout, QPushButton,
                               QToolButton, QVBoxLayout, QWidget)

# 原本標題 → 精簡標題與一句說明（標題裡含有左邊的字就套用）
_SECTIONS = [
    ("Google 帳號", "Google 帳號", None),
    ("習慣", "習慣同步", "讀取你在本機瀏覽器的書籤與常用網站，讓 AI 更懂你的習慣"),
    ("桌面助手", "桌面助手", "活動時間軸、快速輸入列、複製提示、錄製操作"),
    ("個資", "個人資料夾與雲端備份", "個人資料存放位置；登入 Google 後可備份或還原"),
    ("日常", "整理桌面與情境切換", "整理下載區／桌面、用機報告、工作／開會／娛樂／休息模式"),
]


def _match(title: str):
    for key, name, tip in _SECTIONS:
        if key in title:
            return name, tip
    return None, None


def _wrap_button_rows(lay: QLayout, cols: int = 2) -> None:
    """把一排 3 個以上的按鈕改成兩欄格子（遞迴處理巢狀排版）。"""
    i = 0
    while i < lay.count():
        it = lay.itemAt(i)
        sub = it.layout() if it is not None else None
        if isinstance(sub, QHBoxLayout):
            ws = [sub.itemAt(k).widget() for k in range(sub.count())]
            btns = [w for w in ws if isinstance(w, QAbstractButton)]
            others = [w for w in ws if w is not None and not isinstance(w, QAbstractButton)]
            if len(btns) >= 3 and not others:
                while sub.count():
                    sub.takeAt(0)
                grid = QGridLayout()
                grid.setHorizontalSpacing(6)
                grid.setVerticalSpacing(6)
                for n, b in enumerate(btns):
                    b.setMinimumWidth(0)
                    grid.addWidget(b, n // cols, n % cols)
                for c in range(cols):
                    grid.setColumnStretch(c, 1)
                if isinstance(lay, (QVBoxLayout, QHBoxLayout)):
                    lay.takeAt(i)
                    lay.insertLayout(i, grid)
                    sub.deleteLater()
        elif sub is not None:
            _wrap_button_rows(sub, cols)
        i += 1


def _flatten_inner_toggles(box: QGroupBox) -> None:
    """區塊內原本的「▸ 展開／查看同步到的內容」：先打開、再藏起來。"""
    for b in box.findChildren(QPushButton):
        t = b.text()
        if b.isCheckable() and (t.startswith("▸") or t.startswith("▾")):
            b.setChecked(True)
            b.hide()


def simplify(win) -> None:
    txt = getattr(win, "txt_main_habit_view", None)
    page = txt.parentWidget().parentWidget() if txt is not None and txt.parentWidget() is not None else None
    if page is None or page.layout() is None or getattr(page, "_syntra_simplified", False):
        return
    page._syntra_simplified = True
    lay = page.layout()
    boxes = [lay.itemAt(i).widget() for i in range(lay.count())]
    boxes = [b for b in boxes if isinstance(b, QGroupBox)]
    heads: list[tuple[QToolButton, QGroupBox]] = []

    def _open(target_box):
        for h, bx in heads:
            on = bx is target_box and not bx.isVisible()
            bx.setVisible(on)
            h.setChecked(on)
            h.setArrowType(Qt.DownArrow if on else Qt.RightArrow)

    for box in boxes:
        name, tip = _match(box.title())
        _wrap_button_rows(box.layout())
        if name == "Google 帳號" or name is None:
            if name:
                box.setTitle(name)
            continue
        _flatten_inner_toggles(box)
        box.setTitle("")
        head = QToolButton(page)
        head.setText(f"  {name}" + (f"\n  {tip}" if tip else ""))
        head.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        head.setArrowType(Qt.RightArrow)
        head.setCheckable(True)
        head.setCursor(Qt.PointingHandCursor)
        head.setSizePolicy(head.sizePolicy().horizontalPolicy().Expanding, head.sizePolicy().verticalPolicy())
        head.setStyleSheet(
            "QToolButton { text-align: left; background: #151821; color: #e6e8ec; border: 1px solid rgba(255,255,255,0.08);"
            " border-radius: 8px; padding: 8px 10px; font-weight: 600; }"
            "QToolButton:hover { border-color: #3b82f6; } QToolButton:checked { border-color: #3b82f6; }")
        head.setAccessibleName(name)
        lay.insertWidget(lay.indexOf(box), head)
        box.setVisible(False)
        head.clicked.connect(lambda _=False, bx=box: _open(bx))
        heads.append((head, box))
    page._syntra_section_heads = heads
