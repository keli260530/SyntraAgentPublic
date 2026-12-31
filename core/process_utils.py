# -*- coding: utf-8 -*-
"""
Process Utilities for Silent Background Execution
落實 OOP 與模組化：集中管理所有 Windows 子進程之後台靜默執行。
確保所有後台進程（網路防禦、安全排查、日誌審計、系統修復等）100% 靜默運行，
絕不在前端彈出任何命令提示字元 (cmd.exe / powershell.exe / conhost) 黑色視窗。
"""

import os
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Union


def get_silent_windows_flags() -> tuple[int, Optional[subprocess.STARTUPINFO]]:
    """
    返回徹底壓制 Windows 命令提示字元黑框的雙重保險旗標：
    1. CREATE_NO_WINDOW (0x08000000)
    2. STARTUPINFO (STARTF_USESHOWWINDOW + SW_HIDE)
    """
    creationflags = 0
    startupinfo = None

    if sys.platform == "win32":
        creationflags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0x08000000
        startupinfo = subprocess.STARTUPINFO()
        # STARTF_USESHOWWINDOW + STARTF_FORCEOFFFEEDBACK (0x80)：壓制黑框並避免滑鼠游標出現「忙碌藍圈」
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW | 0x00000080
        startupinfo.wShowWindow = 0  # SW_HIDE

    return creationflags, startupinfo


def silent_run(
    cmd: Union[str, List[str]],
    timeout: Optional[float] = None,
    cwd: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    check: bool = False,
    input_text: Optional[str] = None,
) -> subprocess.CompletedProcess:
    """
    以完全靜默的背景模式執行命令，絕不彈出命令提示字元視窗。
    """
    c_flags, s_info = get_silent_windows_flags()

    # 如果傳入純字串且未顯式指定 shell，在 Windows 下使用列表避免多餘的 cmd 衍生
    kwargs: Dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "cwd": cwd,
        "env": env,
        "check": check,
        "input": input_text,
    }

    if sys.platform == "win32":
        kwargs["creationflags"] = c_flags
        kwargs["startupinfo"] = s_info

    return subprocess.run(cmd, **kwargs)


KEEP_HEAD = 1_000_000      # 輸出太多時，開頭與結尾各保留這麼多（位元組），中間丟掉
KEEP_TAIL = 1_000_000


class _CappedReader(threading.Thread):
    """把一條輸出管線讀到底，但記憶體有上限：指令一直狂印東西也不會把電腦的記憶體吃光。"""

    def __init__(self, stream, head: int = KEEP_HEAD, tail: int = KEEP_TAIL):
        super().__init__(daemon=True, name="capped-reader")
        self._stream = getattr(stream, "buffer", stream)     # 文字模式的管線改讀底下的位元組
        self._head_max, self._tail_max = head, tail
        self._head, self._tail = bytearray(), bytearray()
        self._lock = threading.Lock()
        self.total = 0
        self.start()

    def run(self) -> None:
        read = getattr(self._stream, "read1", None) or self._stream.read
        try:
            while True:
                chunk = read(65536)
                if not chunk:
                    break
                with self._lock:
                    self.total += len(chunk)
                    room = self._head_max - len(self._head)
                    if room > 0:
                        self._head += chunk[:room]
                        chunk = chunk[room:]
                    if chunk:
                        self._tail += chunk
                        if len(self._tail) > self._tail_max * 2:      # 滿兩倍才搬一次，不用每次都複製
                            del self._tail[:-self._tail_max]
        except (OSError, ValueError):
            pass
        finally:
            try:
                self._stream.close()
            except Exception:
                pass

    def data(self) -> bytes:
        with self._lock:
            tail = bytes(self._tail[-self._tail_max:])
            cut = self.total - len(self._head) - len(tail)
            mid = f"\n…（輸出太多，中間省略 {cut:,} 位元組）…\n".encode("utf-8") if cut > 0 else b""
            return bytes(self._head) + mid + tail


def kill_tree(pid: int) -> None:
    """終止行程與它開出來的所有子行程（powershell 底下跑的 python / node 等）。"""
    import psutil
    try:
        parent = psutil.Process(pid)
        procs = parent.children(recursive=True) + [parent]
    except psutil.Error:
        return
    for p in procs:
        try:
            p.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(procs, timeout=3)


class DieWithMe:
    """指令還在跑的時候，本程式一結束（正常關閉、被強制關閉、當掉都算）Windows 就把它連同子程式一起停掉，
    不會留在背景一直吃 CPU。指令正常跑完就 release()：它替使用者開好的東西（伺服器、軟體）照樣留著。"""

    def __init__(self, popen: subprocess.Popen):
        self._job = None
        try:
            import win32job
            job = win32job.CreateJobObject(None, "")
            win32job.AssignProcessToJobObject(job, int(popen._handle))
            self._job = job
            self.arm()
        except Exception:       # 不是 Windows、或這台電腦不允許：指令照跑，只是少這層保護
            self._job = None

    def _set(self, on: bool) -> None:
        if self._job is None:
            return
        try:
            import win32job
            kind = win32job.JobObjectExtendedLimitInformation
            info = win32job.QueryInformationJobObject(self._job, kind)
            flag = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            limits = info["BasicLimitInformation"]
            limits["LimitFlags"] = (limits["LimitFlags"] | flag) if on else (limits["LimitFlags"] & ~flag)
            win32job.SetInformationJobObject(self._job, kind, info)
        except Exception:
            pass

    def arm(self) -> None:
        self._set(True)

    def disarm(self) -> None:
        self._set(False)

    def release(self) -> None:
        self.disarm()
        self._job = None        # 控制代碼跟著關閉


def communicate_capped(popen: subprocess.Popen, timeout: Optional[float] = None) -> tuple[bytes, bytes]:
    """取代 Popen.communicate()，解決它會拖垮電腦或永遠卡住的兩種情況：
    1. 指令狂印輸出：communicate 全部留在記憶體；這裡只留開頭與結尾。
    2. 指令結束了、但留下還在跑的子程式（例如開伺服器）：communicate 會等子程式也結束，連逾時後都醒不來；
       這裡主程式一結束就回來。
    逾時會連子行程一起停掉，再丟 subprocess.TimeoutExpired。"""
    guard = DieWithMe(popen)
    readers = [_CappedReader(s) if s is not None else None for s in (popen.stdout, popen.stderr)]
    try:
        popen.wait(timeout)
    except BaseException:
        kill_tree(popen.pid)
        raise
    finally:
        guard.release()
    # 主程式結束了：把剩下的輸出讀完；1 秒內沒有新的東西就不等了（管線還被留下的子程式握著）
    live = [r for r in readers if r is not None]
    end, seen, quiet = time.monotonic() + 10, -1, time.monotonic()
    while any(r.is_alive() for r in live) and time.monotonic() < end:
        total = sum(r.total for r in live)
        if total != seen:
            seen, quiet = total, time.monotonic()
        elif time.monotonic() - quiet > 1.0:
            break
        time.sleep(0.02)
    out, err = (r.data() if r is not None else b"" for r in readers)
    return out, err


def decode_output(data: bytes, encoding: str = "utf-8") -> str:
    return data.decode(encoding, "replace").replace("\r\n", "\n")


def run_capped(cmd: Union[str, List[str]], timeout: Optional[float] = None, text: bool = False,
               **popen_kw: Any) -> subprocess.CompletedProcess:
    """subprocess.run(capture_output=True) 的安全版：輸出有上限、逾時連子行程一起停、不會被留下的子程式卡住。"""
    for k in ("capture_output", "encoding", "errors"):
        popen_kw.pop(k, None)
    popen_kw.setdefault("stdin", subprocess.DEVNULL)
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **popen_kw)
    out, err = communicate_capped(p, timeout)
    if text:
        return subprocess.CompletedProcess(cmd, p.returncode, decode_output(out), decode_output(err))
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def silent_popen(
    cmd: Union[str, List[str]],
    cwd: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    stdout: Any = subprocess.PIPE,
    stderr: Any = subprocess.PIPE,
    stdin: Any = None,
    text: bool = True,
    close_fds: bool = True,
) -> subprocess.Popen:
    """
    以完全靜默的背景模式啟動子進程。
    """
    c_flags, s_info = get_silent_windows_flags()

    kwargs: Dict[str, Any] = {
        "cwd": cwd,
        "env": env,
        "stdout": stdout,
        "stderr": stderr,
        "stdin": stdin,
        "close_fds": close_fds,
    }

    if text:
        kwargs["text"] = True
        kwargs["encoding"] = "utf-8"
        kwargs["errors"] = "replace"

    if sys.platform == "win32":
        kwargs["creationflags"] = c_flags
        kwargs["startupinfo"] = s_info

    return subprocess.Popen(cmd, **kwargs)


from contextlib import contextmanager


def ensure_dpi_aware() -> int:
    """宣告本程序「每個螢幕各自的 DPI 感知（Per-Monitor V2）」，讓多螢幕混合縮放截圖與點擊座標一致。
    若先前僅被設為 System-Aware (1) 且尚未建立視窗，仍會嘗試升級至 Per-Monitor V2 (2)。"""
    if sys.platform != "win32":
        return -1
    try:
        import ctypes
        shcore = ctypes.windll.shcore
        level = ctypes.c_int(0)
        shcore.GetProcessDpiAwareness(0, ctypes.byref(level))
        if level.value >= 2:
            return level.value
        try:  # Windows 10 1703+：Per-Monitor V2（最準，支援副螢幕混合縮放）
            if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                return 2
        except Exception:
            pass
        if level.value:
            return level.value
        try:  # Windows 8.1+
            shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()  # Windows 7/8
        shcore.GetProcessDpiAwareness(0, ctypes.byref(level))
        return level.value
    except Exception:
        return 0


@contextmanager
def per_monitor_dpi_context():
    """執行緒級別臨時切換為 Per-Monitor V2 DPI 座標系：
    即使宿主（如先啟動的 QApplication）將行程鎖在 System-Aware (1)，
    仍能確保當前執行緒內的 GetCursorPos / SetCursorPos / GetWindowRect 使用真實實體像素。"""
    if sys.platform != "win32":
        yield
        return
    prev = None
    set_fn = None
    try:
        import ctypes
        user32 = ctypes.windll.user32
        set_fn = getattr(user32, "SetThreadDpiAwarenessContext", None)
        if set_fn is not None:
            set_fn.argtypes = [ctypes.c_void_p]
            set_fn.restype = ctypes.c_void_p
            prev = set_fn(ctypes.c_void_p(-4))
    except Exception:
        prev = None
    try:
        yield
    finally:
        if prev and set_fn is not None:
            try:
                set_fn(ctypes.c_void_p(prev))
            except Exception:
                pass


def is_window_uipi_blocked(hwnd: int) -> bool:
    """偵測目標視窗是否以系統管理員權限執行而本程序為一般權限（Windows UIPI 會靜默丟棄 SendInput）。"""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32
        advapi32 = ctypes.windll.advapi32
        user32 = ctypes.windll.user32

        def _pid_elevated(pid: int) -> Optional[bool]:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            TOKEN_QUERY = 0x0008
            TokenElevation = 20
            h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h_proc:
                return True if kernel32.GetLastError() == 5 else None
            try:
                h_tok = wintypes.HANDLE()
                if not advapi32.OpenProcessToken(h_proc, TOKEN_QUERY, ctypes.byref(h_tok)):
                    return None
                try:
                    elev = wintypes.DWORD(0)
                    ret_len = wintypes.DWORD(0)
                    if advapi32.GetTokenInformation(
                        h_tok, TokenElevation, ctypes.byref(elev), ctypes.sizeof(elev), ctypes.byref(ret_len)
                    ):
                        return bool(elev.value)
                    return None
                finally:
                    kernel32.CloseHandle(h_tok)
            finally:
                kernel32.CloseHandle(h_proc)

        self_elev = _pid_elevated(os.getpid())
        if self_elev is True:
            return False
        target_pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(target_pid))
        if not target_pid.value or target_pid.value == os.getpid():
            return False
        return _pid_elevated(target_pid.value) is True
    except Exception:
        return False


# ---------------------------------------------------------------- 看門狗子行程
# 看門狗腳本自己正常結束時，會在輸出管道印出這一行。結束代碼不能當依據：
# 病毒用 TerminateProcess(h, 0) 強殺時可以自己指定代碼 0，但沒辦法替已經死掉的行程寫進它的輸出管道。
WATCHDOG_CLEAN_EXIT_MARK = "SYNTRA_WATCHDOG_CLEAN_EXIT"


def spawn_watchdog(cmd: List[str], creationflags: int = 0) -> subprocess.Popen:
    """啟動看門狗子行程，輸出接到管道，之後用 watchdog_exited_cleanly 判斷它是不是自己正常結束。"""
    return subprocess.Popen(cmd, creationflags=creationflags, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def watchdog_exited_cleanly(proc: Optional[subprocess.Popen]) -> bool:
    """行程已結束，而且有在輸出管道留下「正常結束」記號才算正常；被強殺（不管結束代碼）都回傳 False。"""
    if proc is None or proc.poll() is None:
        return False
    out = b""
    try:
        if proc.stdout is not None:
            out = proc.stdout.read() or b""
            proc.stdout.close()
    except Exception:
        out = b""
    if isinstance(out, bytes):
        out = out.decode("utf-8", "replace")
    return proc.returncode == 0 and WATCHDOG_CLEAN_EXIT_MARK in out
