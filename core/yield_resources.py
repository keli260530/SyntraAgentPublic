# -*- coding: utf-8 -*-
"""使用者優先：電腦吃緊時 Syntra 讓出資源。

主視窗每 5 秒呼叫一次 tick()：
- 正在玩遊戲、CPU 很忙、或記憶體快滿，而且使用者不是在看 Syntra：把 Syntra 的優先順序調低；
  使用者切回 Syntra 或電腦空下來就恢復，介面不會變慢。
- 記憶體快滿或正在玩遊戲、又沒有代理在做事：釋放 Syntra 叫起來的本機模型，並把自己暫時用不到的記憶體還給系統。
- 沒有代理在做事、本機模型閒置一分鐘：釋放它。電腦要睡眠之前也會馬上釋放（watch_sleep）。
- 背景自動做的事（學軟體、掃描）看 under_pressure() 決定要不要先等。使用者親自交代的工作照做，只是讓路。
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict

import psutil

CPU_BUSY, CPU_CALM = 80.0, 60.0          # 進入和離開用不同門檻，才不會在邊緣一直切換
MEMORY_FULL, MEMORY_CALM = 88.0, 82.0
_TRIM_EVERY = 300.0

_state: Dict[str, Any] = {"cpu": False, "memory": False, "gaming": False, "trim": 0.0}
_me = psutil.Process(os.getpid())


def under_pressure() -> bool:
    return bool(_state["cpu"] or _state["memory"] or _state["gaming"])


def set_low_priority(low: bool) -> None:
    """看實際的優先順序再決定要不要改，不靠自己記的旗標。"""
    if os.name != "nt":
        return
    want = psutil.BELOW_NORMAL_PRIORITY_CLASS if low else psutil.NORMAL_PRIORITY_CLASS
    try:
        now = _me.nice()
        if now != want and now in (psutil.BELOW_NORMAL_PRIORITY_CLASS, psutil.NORMAL_PRIORITY_CLASS):
            _me.nice(want)          # 使用者自己在工作管理員改成別的等級就不動它
    except Exception:
        pass


def _foreground_is_me() -> bool:
    try:
        import win32gui
        import win32process
        return win32process.GetWindowThreadProcessId(win32gui.GetForegroundWindow())[1] == os.getpid()
    except Exception:
        return False


def _give_back_memory() -> None:
    """把暫時沒在用的分頁交還系統；之後要用會自動拿回來，資料不會不見。"""
    import gc
    gc.collect()
    if os.name == "nt":
        import ctypes
        k32 = ctypes.WinDLL("kernel32")
        k32.SetProcessWorkingSetSize.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.SetProcessWorkingSetSize(k32.GetCurrentProcess(), ctypes.c_size_t(-1).value, ctypes.c_size_t(-1).value)


def _measure() -> None:
    from .process_event_hub import process_hub
    cpu, mem = psutil.cpu_percent(None), psutil.virtual_memory().percent
    _state["cpu"] = cpu > (CPU_CALM if _state["cpu"] else CPU_BUSY)
    _state["memory"] = mem > (MEMORY_CALM if _state["memory"] else MEMORY_FULL)
    _state["gaming"] = bool(process_hub.is_gaming())
    now = (_state["cpu"], _state["memory"], _state["gaming"])
    if now != _state.get("seen") or time.time() - _state.get("logged", 0.0) > 600:    # 有變化，或每 10 分鐘記一次
        _state["seen"], _state["logged"] = now, time.time()
        from . import error_reports
        error_reports.step("系統狀態", CPU=round(cpu), 記憶體=round(mem), Syntra記憶體MB=_me.memory_info().rss >> 20, 玩遊戲中=now[2])


def tick(working: bool) -> None:
    """working：有代理正在做使用者交代的事。很輕，可以在介面執行緒呼叫。"""
    from . import local_model_release as release
    try:
        _measure()
        mine = _foreground_is_me()
        set_low_priority(under_pressure() and not mine)
        if working:
            return
        if not (_state["memory"] or _state["gaming"]):
            if release.is_idle():
                threading.Thread(target=release.release_all, name="release-idle-model", daemon=True).start()
            return
        trim = not mine and time.time() - _state["trim"] > _TRIM_EVERY
        if trim:
            _state["trim"] = time.time()
        if trim or release.has_work():
            threading.Thread(target=_relieve, args=(trim,), name="yield-resources", daemon=True).start()
    except Exception:
        pass


_sleep_watch: Any = None          # 回呼和參數要一直留著，被回收的話 Windows 一呼叫就會當掉


def _on_power_event(event: int) -> None:
    PBT_APMSUSPEND = 0x0004
    if event == PBT_APMSUSPEND:
        from . import local_model_release as release
        try:
            release.release_now()
        except Exception:
            pass


def watch_sleep() -> bool:
    """請 Windows 在睡眠前通知我們（大約有兩秒可以收尾）。不需要視窗，也不會阻止電腦睡眠。"""
    global _sleep_watch
    if os.name != "nt" or _sleep_watch is not None:
        return _sleep_watch is not None
    import ctypes
    from ctypes import wintypes
    proto = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p)

    class Params(ctypes.Structure):
        _fields_ = [("callback", proto), ("context", ctypes.c_void_p)]

    def called(_context, event, _setting):
        _on_power_event(int(event))
        return 0
    try:
        params, handle = Params(proto(called), None), ctypes.c_void_p()
        reg = ctypes.WinDLL("powrprof").PowerRegisterSuspendResumeNotification
        reg.argtypes = [wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        if reg(2, ctypes.byref(params), ctypes.byref(handle)) != 0:      # 2＝用回呼函式通知
            return False
        _sleep_watch = (params, handle)
        return True
    except Exception:
        return False


def _relieve(trim: bool) -> None:
    from . import local_model_release as release
    try:
        release.release_all()
        if trim:
            _give_back_memory()
    except Exception:
        pass
