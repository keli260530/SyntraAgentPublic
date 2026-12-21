# -*- coding: utf-8 -*-
"""Syntra 離線救援：電腦開不了機時，在 Windows 修復畫面（WinRE）或救援隨身碟裡接手救。

- prepare.py      平常 Syntra 正常時：準備救援資料（好的驅動／服務清單、備份位置）和可攜 Python。
- rescue_tool.py  在修復環境裡跑的大字選單（只用標準函式庫，不用 AI）。
- winre_install.py 把救援工具放進 Windows 修復畫面的選單（先備份，失敗就還原）。
- usb_maker.py    製作救援隨身碟（不碰電腦的修復分割區）。
"""
