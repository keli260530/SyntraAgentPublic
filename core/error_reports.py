# -*- coding: utf-8 -*-
"""錯誤紀錄與回報。

- 出錯時在「文件\\Syntra\\error_reports」記一份：錯在哪一行程式、錯誤類型、當時的電腦環境。
- 平常另外記「步驟」：啟動到哪一步、找到幾個模型、選了哪個、呼叫花多久、用了什麼工具、成功或失敗；
  出錯時附上出錯前的步驟，才看得出是做什麼事時壞掉的。步驟裡只有動作名稱和數字，沒有內容。
- 不記對話、檔案名稱、網址內容、金鑰、帳號與電腦名稱；寫進檔案之前就先去掉，不是傳送前才去。
- 本機的紀錄 30 天後自動刪除，最多留 60 份。
- 只有使用者同意過才會傳給開發者；沒表示過意見＝不傳。取消同意後立刻停止，還沒送的也不送。
"""
from __future__ import annotations

import collections
import contextlib
import datetime as dt
import functools
import hashlib
import json
import os
import re
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import safe_io

ENDPOINT = "https://syntraagent.onrender.com/api/error-reports"
NOTICE_VERSION = "2027-01-02"       # 告知內容改了就換日期，會重新詢問
KEEP_DAYS, KEEP_FILES, SEND_PER_DAY = 30, 60, 10
STEPS_IN_REPORT, STEPS_FILE_MAX = 60, 5_000_000
SESSION = uuid.uuid4().hex[:8]
_ROOT = Path(__file__).resolve().parents[1]
_lock = threading.RLock()
_sending = threading.Lock()
_steps: "collections.deque[str]" = collections.deque(maxlen=STEPS_IN_REPORT)


def folder() -> Path:
    from core.runtime_paths import user_data_root
    return Path(user_data_root()) / "error_reports"


# ------------------------------------------------------------------ 同意
def _consent_file() -> Path:
    return folder() / "consent.json"


def consent() -> Optional[bool]:
    """True／False＝使用者的選擇；None＝還沒看過這一版的告知。"""
    d = safe_io.load_json(_consent_file(), lambda x: isinstance(x, dict)) or {}
    return bool(d.get("agreed")) if d.get("notice") == NOTICE_VERSION else None


def set_consent(agreed: bool, where: str = "app") -> None:
    folder().mkdir(parents=True, exist_ok=True)
    safe_io.write_json(_consent_file(), {"agreed": bool(agreed), "notice": NOTICE_VERSION, "where": where,
                                         "at": dt.datetime.now().isoformat(timespec="seconds")}, backup=True)


def adopt_installer_choice(install_dir: Path = _ROOT) -> None:
    """安裝程式把使用者勾選的結果放在安裝資料夾；開啟時收進使用者資料，只收一次。"""
    p = Path(install_dir) / "data" / "error_report_choice.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8-sig"))
        if d.get("notice") == NOTICE_VERSION and isinstance(d.get("agreed"), bool):
            set_consent(d["agreed"], "installer")
        p.unlink()
    except (OSError, ValueError, AttributeError):
        pass


# ------------------------------------------------------------------ 去除個資
_RULES = [
    (re.compile(r"-----BEGIN[\s\S]*?(-----END[^\n]*|$)"), "<金鑰>"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[\w.+/=~-]{6,}"), r"\1 <金鑰>"),
    (re.compile(r"(?i)\b([\w-]*(?:api[_-]?key|token|secret|passw(?:or)?d|authorization|cookie)[\w-]*)(\s*[=:]\s*)\S+"), r"\1\2<金鑰>"),
    (re.compile(r"(?i)\bhttps?://\S+"), "<網址>"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<信箱>"),
    (re.compile(r"(?i)(?:\\\\\?\\)?\b[a-z]:[\\/][^\n\"'<>|*?]*|\\\\[\w.$-]+\\[^\n\"'<>|*?]*|(?<![\w/])/(?:home|Users|mnt)/[^\n\"'<>|]*"), "<路徑>"),
    (re.compile(r"(?i)[^\s\\/:*?\"'<>|，。、：「」]+\.(?:docx?|xlsx?|pptx?|pdf|txt|csv|md|rtf|od[tsp]|jpe?g|png|gif|webp|heic|mp[34]|mov|wav|m4a|zip|rar|7z|eml|msg|ics)\b"), "<檔名>"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"), "<IP>"),
    (re.compile(r"(?i)\b(?:[0-9a-f]{1,4}:){3,7}[0-9a-f]{0,4}\b"), "<IP>"),
    (re.compile(r"\b(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{20,}\b"), "<代碼>"),
    (re.compile(r"(?<!\w)\+?\d[\d -]{6,}\d(?!\w)"), "<號碼>"),
]
# 單引號要看前後：can't 的撇號不是開頭，'it's mine' 中間的也不是結尾
_QUOTED = re.compile(r"(?<!\w)'([^\n]*?)'(?!\w)|\"([^\"\n]*)\"|「([^」\n]*)」")
_IDENT = re.compile(r"[A-Za-z_][\w.]{0,60}")


def scrub(text: str) -> str:
    """去掉訊息裡可能是個人資料的部分。引號裡只留像程式名稱的字（查錯要用），其他一律遮掉。"""
    text = str(text)
    for rx, to in _RULES:
        text = rx.sub(to, text)
    for name in filter(None, {os.environ.get("USERNAME", ""), os.environ.get("COMPUTERNAME", ""), Path.home().name}):
        if len(name) > 1:
            text = re.sub(rf"(?<![A-Za-z]){re.escape(name)}(?![A-Za-z])", "<帳號>", text, flags=re.I)

    def quoted(m):
        s = next(x for x in m.groups() if x is not None)
        return m.group(0) if _IDENT.fullmatch(s) or re.fullmatch(r"<\w+>", s) else m.group(0)[0] + "…" + m.group(0)[-1]
    return _QUOTED.sub(quoted, text)


def _where(filename: str) -> str:
    """Syntra 自己的程式給相對路徑，其他套件只給最後兩層；絕不帶使用者資料夾。"""
    p = Path(filename)
    try:
        return p.resolve().relative_to(_ROOT).as_posix()
    except (ValueError, OSError):
        parts = p.parts
        return "/".join(parts[parts.index("site-packages") + 1:]) if "site-packages" in parts else p.name


# ------------------------------------------------------------------ 環境
def environment() -> Dict[str, Any]:
    import platform
    env: Dict[str, Any] = {"os": platform.platform()[:80], "python": platform.python_version(),
                           "cpu_cores": os.cpu_count() or 0}
    try:
        env["version"] = (_ROOT / "VERSION").read_text(encoding="utf-8").strip()[:20]
    except OSError:
        env["version"] = "?"
    try:
        import psutil
        vm, me = psutil.virtual_memory(), psutil.Process()
        env.update(memory_gb=round(vm.total / 2 ** 30), memory_used_percent=round(vm.percent),
                   syntra_memory_mb=me.memory_info().rss >> 20, syntra_threads=me.num_threads(),
                   running_minutes=round((time.time() - me.create_time()) / 60))
        env["cpu_percent"] = round(psutil.cpu_percent(None))
        from core.yield_resources import _state
        env["playing_game"] = bool(_state.get("gaming"))
    except Exception:
        pass
    try:
        import locale
        env["language"] = (locale.getlocale()[0] or "")[:30]
    except Exception:
        pass
    return env


# ------------------------------------------------------------------ 步驟
_MODEL = re.compile(r"[\w./:@ +()-]{1,90}")


def model_name(name: Any) -> str:
    """模型名稱要看得懂（查錯一定要知道是哪個），只擋掉金鑰和本機路徑。"""
    s = str(name or "")
    return s if _MODEL.fullmatch(s) and not re.search(r"(?i)\bsk-|^[a-z]:|AIza", s) else scrub(s)[:60]


def step(what: str, **info: Any) -> None:
    """記一個步驟。只能放動作名稱、數字、是否成功、模型名稱；不要放使用者的內容。"""
    try:
        bits = []
        for k, v in info.items():
            if v is None or v == "":
                continue
            bits.append(f"{k}={model_name(v) if k == '模型' else v if isinstance(v, (int, float, bool)) else scrub(v)[:160]}")
        now = dt.datetime.now()
        line = f"{now:%H:%M:%S} {what}" + ("｜" + "｜".join(bits) if bits else "")
        line = line.replace("\n", " ").replace("\r", " ")
        with _lock:
            _steps.append(line)
            d = folder()
            d.mkdir(parents=True, exist_ok=True)
            p = d / f"steps-{now:%Y%m%d}.log"
            if not p.exists() or p.stat().st_size < STEPS_FILE_MAX:
                with p.open("a", encoding="utf-8") as f:
                    f.write(f"{SESSION} {line}\n")
    except Exception:
        pass


@contextlib.contextmanager
def timed(what: str, **info: Any):
    """記一段工作花多久、有沒有出錯。with timed(...) as more: more["結果"] = ..."""
    t, more = time.monotonic(), {}
    try:
        yield more
    except BaseException as e:
        more["結果"] = "取消" if type(e).__name__ in ("CancelledError", "GeneratorExit", "KeyboardInterrupt") else f"出錯 {type(e).__name__}"
        raise
    finally:
        step(what, **{**info, **more, "秒": round(time.monotonic() - t, 2)})


def traced(what: str, result=None):
    """給 async 函式用的裝飾器；result(回傳值) 給一個 dict，說明結果。"""
    def deco(fn):
        @functools.wraps(fn)
        async def run(*a, **k):
            with timed(what) as more:
                out = await fn(*a, **k)
                try:
                    more.update(result(out) if result else {})
                except Exception:
                    pass
                return out
        return run
    return deco


def _steps_of(session: str) -> List[str]:
    out: List[str] = []
    for p in sorted(folder().glob("steps-*.log"))[-2:]:
        try:
            out += [x[9:] for x in p.read_text(encoding="utf-8", errors="replace").splitlines() if x.startswith(session + " ")]
        except OSError:
            pass
    return out[-STEPS_IN_REPORT:]


def task_finished(res: Any) -> None:
    """一個任務做完。整個任務失敗（不是使用者按停止、也不是還沒接模型）也留一份錯誤紀錄。"""
    if not isinstance(res, dict):
        return
    err = str(res.get("error") or "")
    step("任務結束", 結果="取消" if res.get("cancelled") else "失敗" if err else "完成", 模型=res.get("model_used"),
         工具次數=len(res.get("tool_steps") or []))
    if err and not res.get("cancelled") and "no_model" not in err and "還沒接" not in err:
        _save("task", "TaskFailed " + re.sub(r"\W*\d[\d.,]*", "", scrub(err))[:60], err, [])


# ------------------------------------------------------------------ 記錄
def _save(kind: str, error: str, message: str, frames: List[str], steps: Optional[List[str]] = None) -> Optional[Path]:
    d = folder()
    mark = hashlib.sha256("\n".join([error, *[re.sub(r":\d+ ", " ", f) for f in frames[-6:]]]).encode()).hexdigest()[:16]
    with _lock:
        d.mkdir(parents=True, exist_ok=True)
        now = time.time()
        for p in _files():          # 同一個錯誤一天只記一份，次數往上加（定時器出錯可能一秒好幾次）
            if mark in p.name and now - p.stat().st_mtime < 86400:
                old = _read(p)
                if old:
                    old["times"] = int(old.get("times", 1)) + 1
                    if old["times"] <= 20 or old["times"] % 100 == 0:
                        _write(p, old)
                    return p
        p = d / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{mark}.json"
        _write(p, {"id": uuid.uuid4().hex, "mark": mark, "at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                   "kind": kind, "error": scrub(error)[:120], "message": scrub(message)[:500], "frames": frames[-40:],
                   "times": 1, "sent": False,
                   "steps": list(_steps) if steps is None else steps, "environment": environment()})
        return p


def _write(p: Path, d: Dict[str, Any]) -> None:
    keep = p.stat().st_mtime if p.exists() else None
    safe_io.write_json(p, d)
    if keep:                        # 更新次數不算新的一份，才會準時到期
        os.utime(p, (keep, keep))


def _files() -> List[Path]:
    return sorted(folder().glob("2*-*.json"))


def _read(p: Path) -> Optional[Dict[str, Any]]:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def record(exc_type, exc, tb, kind: str = "error") -> Optional[Path]:
    """記一個錯誤。自己出問題也不能再丟例外，不然會蓋掉原本的錯誤。"""
    try:
        if exc_type is None or issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            return None
        frames = [f"{_where(f.filename)}:{f.lineno} {f.name}" for f in traceback.extract_tb(tb)]
        return _save(kind, exc_type.__name__, str(exc), frames)
    except Exception:
        return None


# ------------------------------------------------------------------ 整個程式閃退
_FATAL = re.compile(r"Windows fatal exception: (access violation|stack overflow|code 0xc[0-9a-f]{7})|Fatal Python error: ([^\n]{0,80})", re.I)


def _session_file() -> Path:
    return folder() / "session.json"


def session_started(crash_log: Path) -> None:
    """上次如果不是正常結束，看閃退紀錄檔裡上次那一段有沒有留下原因。（確定不是重複開啟之後才呼叫）"""
    try:
        last = safe_io.load_json(_session_file(), lambda x: isinstance(x, dict))
        if last:
            _check_last_crash(crash_log, last)
        folder().mkdir(parents=True, exist_ok=True)
        safe_io.write_json(_session_file(), {"pid": os.getpid(), "session": SESSION})
    except Exception:
        pass


def session_ended() -> None:
    try:
        d = safe_io.load_json(_session_file(), lambda x: isinstance(x, dict)) or {}
        if d.get("pid") == os.getpid():
            _session_file().unlink()
    except Exception:
        pass


def _check_last_crash(crash_log: Path, last: Dict[str, Any]) -> None:
    try:
        text = crash_log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    sid = str(last.get("session") or "")
    at = text.rfind(f"[{sid}]") if sid else -1
    if at < 0:
        return
    text = re.split(r"\n--- \d{4}-", text[at:], maxsplit=1)[0]      # 只看上次那一段，不看這次的
    hits = list(_FATAL.finditer(text))
    if not hits:
        return                      # 被強制關閉、斷電、或只是「已處理」的例外：不是閃退
    tail = text[hits[-1].start():]
    frames = [f"{_where(m.group(1))}:{m.group(2)} {m.group(3)}"
              for m in re.finditer(r'File "([^"]+)", line (\d+) in (\S+)', tail)]
    _save("crash", next(g for g in hits[-1].groups() if g), "上次執行時整個程式閃退", frames[:40][::-1], _steps_of(sid))


# ------------------------------------------------------------------ 到期刪除
def purge(now: Optional[float] = None) -> int:
    """刪掉超過 30 天的錯誤紀錄，以及啟動／閃退紀錄檔裡超過 30 天的段落。"""
    now, n = now or time.time(), 0
    with _lock:
        files = _files()
        for i, p in enumerate(files):
            try:
                if now - p.stat().st_mtime > KEEP_DAYS * 86400 or i < len(files) - KEEP_FILES:
                    p.unlink()
                    n += 1
            except OSError:
                pass
        for p in folder().glob("steps-*.log"):
            try:
                if now - p.stat().st_mtime > KEEP_DAYS * 86400:
                    p.unlink()
                    n += 1
            except OSError:
                pass
    return n


def drop_old_sessions(log: Path, now: Optional[dt.datetime] = None) -> None:
    """boot.log、crash_trace.log 是一次啟動一段、開頭有日期：只留最近 30 天。要在開啟紀錄檔之前呼叫。"""
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
        limit = (now or dt.datetime.now()) - dt.timedelta(days=KEEP_DAYS)
        for m in re.finditer(r"^--- .*?(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d).*$", text, re.M):
            if dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S") >= limit:
                if m.start():
                    safe_io.write_text(log, text[m.start():], newline="")
                return
    except (OSError, ValueError):
        pass


def delete_all() -> int:
    with _lock:
        files = _files()
        for p in [*files, *folder().glob("steps-*.log")]:
            try:
                p.unlink()
            except OSError:
                pass
        _steps.clear()
        return len(files)


# ------------------------------------------------------------------ 傳送
def payload(d: Dict[str, Any]) -> Dict[str, Any]:
    """真正會傳出去的內容；畫面上給使用者看的也是這一份。"""
    return {k: d.get(k) for k in ("id", "mark", "at", "kind", "error", "message", "frames", "times", "steps", "environment")}


def pending() -> List[Path]:
    return [p for p in _files() if not (_read(p) or {"sent": True}).get("sent")]


def send_pending(post=None) -> int:
    """把還沒送的送出去，回傳成功幾份。在背景執行緒呼叫；沒同意、沒網路都直接結束，下次再試。"""
    if not consent() or not _sending.acquire(blocking=False):
        return 0
    try:
        sent_today = sum(1 for p in _files() if time.time() - float((_read(p) or {}).get("sent_at") or 0) < 86400)
        done = 0
        for p in pending()[: max(0, SEND_PER_DAY - sent_today)]:
            d = _read(p)
            if not d or not consent():          # 每一份都再看一次：使用者可能剛取消
                break
            if not (post or _post)(payload(d)):
                break
            with _lock:
                if p.exists():
                    _write(p, {**(_read(p) or d), "sent": True, "sent_at": time.time()})
            done += 1
        return done
    finally:
        _sending.release()


def _post(body: Dict[str, Any]) -> bool:
    import httpx
    from core import egress_gateway as eg
    from core.legal_docs import _ssl_context, _ssl_lock
    if not eg.check_url(ENDPOINT, tool="error_reports").allowed:
        return False
    try:
        with _ssl_lock:
            ctx = _ssl_context()
        with httpx.Client(timeout=40, follow_redirects=False, verify=ctx) as cl:
            r = cl.post(ENDPOINT, json=body, headers={"User-Agent": "Syntra"})
        return r.status_code == 200 or r.status_code in (400, 413, 422)     # 伺服器說格式不對：再送也一樣，不要一直重試
    except httpx.HTTPError:
        return False


def install_hooks(log_line) -> None:
    """接住主執行緒與背景執行緒沒人處理的錯誤；原本的文字紀錄照寫。"""
    def on_error(t, e, tb):
        log_line("FATAL EXCEPTION:\n" + "".join(traceback.format_exception(t, e, tb)))
        record(t, e, tb)

    sys.excepthook = on_error
    threading.excepthook = lambda a: on_error(a.exc_type, a.exc_value, a.exc_traceback)
