"""單一對話的「■ 停止」：讓正在背景執行緒裡做的工具（打字、拖曳、等畫面…）也知道要停。

asyncio 的取消只能中斷「等待」，已經在執行緒裡跑的動作會繼續做完；全域的緊急停止又會連別的代理一起停。
這裡用 ContextVar 帶著這一輪自己的停止旗標：asyncio.to_thread 會把它一起帶進執行緒。
"""
from __future__ import annotations

import threading
from contextvars import ContextVar
from typing import Optional

CURRENT: ContextVar[Optional[threading.Event]] = ContextVar("syntra_turn_stop", default=None)


def cancelled() -> bool:
    e = CURRENT.get()
    return e is not None and e.is_set()
