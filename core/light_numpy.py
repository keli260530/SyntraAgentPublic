# -*- coding: utf-8 -*-
"""先用比較省記憶體的設定載入 numpy（主程式啟動時最先 import 這個）。

numpy 內建的運算庫（OpenBLAS）一載入就替每個 CPU 核心預留約 30 MB：核心多的電腦會一口氣預留 600 MB 以上，
記憶體小的電腦光是開著 Syntra 就很吃緊。Syntra 只做小運算，4 條執行緒就夠。
載入後把環境變數拿掉，AI 幫使用者跑的程式不受影響；使用者自己設過的值則照用。
"""
import os
import sys

_KEY = "OPENBLAS_NUM_THREADS"

if "numpy" not in sys.modules:
    _mine = _KEY not in os.environ
    if _mine:
        os.environ[_KEY] = str(min(4, os.cpu_count() or 1))
    try:
        import numpy  # noqa: F401
    except Exception:       # 沒裝或壞掉時，讓真正用到的地方自己回報
        pass
    finally:
        if _mine:
            os.environ.pop(_KEY, None)
