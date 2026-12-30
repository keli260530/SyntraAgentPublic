# -*- coding: utf-8 -*-
"""下拉選單與數字框的箭頭。

Qt 樣式表一旦設了邊框或內距，數字框（QSpinBox）的上下鈕就不再畫箭頭，只剩兩條直線；
這裡統一補上。箭頭用中間灰，深色、淺色底都看得清楚。"""
from __future__ import annotations

from pathlib import Path

ARROW = "#7b8698"
ARROW_ON = "#3b82f6"


def write_arrows() -> dict:
    """產生箭頭圖檔（Qt 樣式表只能用圖片畫箭頭）；寫不進暫存資料夾時回傳空的，畫面照樣能用"""
    import tempfile
    out = {}
    try:
        d = Path(tempfile.gettempdir()) / "syntra_ui"
        d.mkdir(parents=True, exist_ok=True)
        for name, path, color in (("arrow", "M0 0 L10 0 L5 6 Z", ARROW), ("arrow_on", "M0 0 L10 0 L5 6 Z", ARROW_ON),
                                  ("arrow_up", "M0 6 L10 6 L5 0 Z", ARROW)):
            f = d / f"{name}_{color[1:]}.svg"
            f.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="6" viewBox="0 0 10 6">'
                         f'<path d="{path}" fill="{color}"/></svg>', encoding="utf-8")
            out[name] = f.as_posix()
    except Exception:
        pass
    return out


ARROWS = write_arrows()

SPIN_QSS = """
QAbstractSpinBox { padding-right: 28px; }
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {
    subcontrol-origin: border; width: 24px; background: transparent;
    border: none; border-left: 1px solid rgba(123, 134, 152, 0.35);
}
QAbstractSpinBox::up-button { subcontrol-position: top right; }
QAbstractSpinBox::down-button { subcontrol-position: bottom right; }
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover { background: rgba(123, 134, 152, 0.22); }
QAbstractSpinBox::up-arrow { image: url("%s"); width: 10px; height: 6px; }
QAbstractSpinBox::down-arrow { image: url("%s"); width: 10px; height: 6px; }
""" % (ARROWS.get("arrow_up", ""), ARROWS.get("arrow", ""))

COMBO_QSS = """
QComboBox { padding-right: 30px; }
QComboBox::drop-down {
    subcontrol-origin: border; subcontrol-position: center right; width: 26px;
    border: none; border-left: 1px solid rgba(123, 134, 152, 0.35);
}
QComboBox::drop-down:hover { background: rgba(123, 134, 152, 0.22); }
QComboBox::down-arrow { image: url("%s"); width: 10px; height: 6px; }
""" % ARROWS.get("arrow", "")

CONTROL_QSS = SPIN_QSS + COMBO_QSS
