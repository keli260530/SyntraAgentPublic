# -*- coding: utf-8 -*-
"""驗收測試上鎖：先寫好測試 → 上鎖 → 才開始寫成品。之後不能靠改測試來過關。

由程式保證，不靠模型自律：
- 上鎖後，改檔工具碰到這些檔案直接擋下；用指令繞過去改的，做完那一步立刻還原（改過的版本另外留著，不會弄丟）。
- 交最後回答前，程式自己在隔離沙箱裡跑「上鎖時的那份測試」：沒過就退回繼續改。
- 最多檢查 max_checks() 次（設定 → 一般 可以改，預設 3）；最後一次之前要求換個做法。還是沒過就停下，照實告訴使用者。
- 測試本身寫錯了：只有使用者本人同意才能解鎖。
"""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from core import safe_io

DEFAULT_CHECKS, MIN_CHECKS, MAX_CHECKS = 3, 1, 10
MAX_TESTS = 20
MAX_BYTES = 1_000_000
KEEP_SEC = 24 * 3600
ACTIONS = ("lock_tests", "unlock_tests")
_EDIT_TOOLS = frozenset({"team_edit_file", "write_text_file", "manage_files", "edit_word_document"})
# 上鎖之後才冒出來的測試設定檔不採用（可以用來略過測試）
_TEST_CONFIG = frozenset({"conftest.py", "pytest.ini", "tox.ini", "setup.cfg", ".pytest.ini"})
_guard = threading.RLock()
_locks: Optional[Dict[str, Dict[str, Any]]] = None      # session_id -> {files:{path:{sha,text}}, checks, ts, note}


def max_checks(brain: Any = None) -> int:
    """一份成果最多檢查幾次（多代理審查和驗收測試共用這個設定）。"""
    try:
        sm = getattr(brain, "settings_manager", None)
        if sm is None:
            return DEFAULT_CHECKS
        return clamp((sm.get_raw().get("review") or {}).get("max_checks", DEFAULT_CHECKS))
    except Exception:
        return DEFAULT_CHECKS


def clamp(n: Any) -> int:
    try:
        return max(MIN_CHECKS, min(MAX_CHECKS, int(n)))
    except (TypeError, ValueError):
        return DEFAULT_CHECKS


# ───────── 存檔（中斷、重開程式後鎖還在） ─────────

def _dir() -> Path:
    from . import runtime_paths as _rp
    return Path(_rp.writable_data_dir("acceptance_lock"))


def _load() -> Dict[str, Dict[str, Any]]:
    global _locks
    if _locks is None:
        try:
            _locks = json.loads((_dir() / "locks.json").read_text(encoding="utf-8"))
        except Exception:
            _locks = {}
    now = time.time()
    for sid in [s for s, d in _locks.items() if now - float(d.get("ts") or 0) > KEEP_SEC]:
        _locks.pop(sid, None)
    return _locks


def _save() -> None:
    try:
        d = _dir()
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "locks.tmp"
        safe_io.write_text(tmp, json.dumps(_locks or {}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, d / "locks.json")
    except OSError:
        pass


def reset() -> None:
    """測試用：清掉記憶體裡的鎖，下次重新讀檔。"""
    global _locks
    with _guard:
        _locks = None


def _norm(p: Any) -> str:
    return os.path.normcase(str(Path(str(p)).resolve()))


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _read(p: str) -> Optional[bytes]:
    try:
        return Path(p).read_bytes()
    except OSError:
        return None


# ───────── 上鎖／解鎖 ─────────

def _weak_test(p: Path, data: bytes) -> str:
    """Python 測試檔的基本把關：沒有測試、沒有任何判斷的測試檔不能拿來驗收。"""
    if p.suffix.lower() != ".py":
        return "目前只支援 Python 測試檔（.py）；其他語言請用 action=finish 的檢查方式驗收"
    try:
        tree = ast.parse(data.decode("utf-8-sig"))
    except (SyntaxError, UnicodeDecodeError, ValueError) as e:
        return f"讀不懂這個測試檔：{e}"
    if p.name in _TEST_CONFIG:
        return ""
    tests = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
             and n.name.startswith("test")]
    if not tests:
        return "裡面沒有任何 test_ 開頭的測試"
    for t in tests:
        real = False
        for n in ast.walk(t):
            if isinstance(n, ast.Assert) and not isinstance(n.test, ast.Constant):
                real = True
            elif isinstance(n, ast.Attribute) and (n.attr.startswith("assert") or n.attr in ("raises", "approx")):
                real = True
        if not real:
            return f"測試 {t.name} 沒有真的檢查任何結果"
    return ""


def lock(session_id: str, tests: List[Any]) -> Tuple[bool, str]:
    paths: List[Path] = []
    for raw in tests or []:
        p = Path(str(raw))
        if not p.is_absolute() or not p.is_file():
            return False, f"找不到測試檔（要寫完整路徑）：{raw}"
        if p.resolve() not in paths:
            paths.append(p.resolve())
    if not paths:
        return False, "tests 要填測試檔的完整路徑"
    for p in list(paths):              # 旁邊本來就有的測試設定檔一起鎖
        for folder in (p.parent, p.parent.parent):
            c = folder / "conftest.py"
            if c.is_file() and c.resolve() not in paths:
                paths.append(c.resolve())
    if len(paths) > MAX_TESTS:
        return False, f"一次最多鎖 {MAX_TESTS} 個測試檔"
    files: Dict[str, Dict[str, str]] = {}
    for p in paths:
        data = _read(str(p))
        if not data or len(data) > MAX_BYTES:
            return False, f"{p.name} 是空的、太大或讀不到"
        why = _weak_test(p, data)
        if why:
            return False, f"{p.name}：{why}"
        files[_norm(p)] = {"path": str(p), "sha": _sha(data), "text": data.decode("utf-8-sig")
                           if data.startswith(b"\xef\xbb\xbf") else data.decode("utf-8"), "bom": data.startswith(b"\xef\xbb\xbf")}
    with _guard:
        locks = _load()
        mine = locks.get(session_id)
        if mine and any(k not in files for k in mine["files"]):
            files = {**mine["files"], **files}          # 可以再加測試，不能藉重新上鎖拿掉舊的
        for k, f in files.items():
            old = next((d["files"][k] for d in locks.values() if k in d["files"]), None)
            if old and old["sha"] != f["sha"]:
                return False, f"{Path(f['path']).name} 已經上鎖，不能換成新的內容；測試真的寫錯時用 action=unlock_tests 請使用者同意"
        locks[session_id] = {"files": files, "checks": int((mine or {}).get("checks") or 0), "ts": time.time(),
                             "outside": list((mine or {}).get("outside") or [])}
        _save()
    return True, ""


def _bytes_of(f: Dict[str, Any]) -> bytes:
    return (b"\xef\xbb\xbf" if f.get("bom") else b"") + str(f["text"]).encode("utf-8")


def release(session_id: str) -> None:
    with _guard:
        if _load().pop(session_id, None) is not None:
            _save()


def locked(session_id: str) -> Optional[Dict[str, Any]]:
    with _guard:
        return _load().get(session_id)


def new_request(session_id: str) -> None:
    """使用者說了新的話：檢查次數重新算（鎖還在）。"""
    with _guard:
        d = _load().get(session_id)
        if d and d.get("checks"):
            d["checks"] = 0
            _save()


# ───────── 每一步工具的前後 ─────────

def _all_files() -> Dict[str, Tuple[str, Dict[str, Any]]]:
    return {k: (sid, f) for sid, d in _load().items() for k, f in d["files"].items()}


def _strings(v: Any) -> List[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [s for x in v.values() for s in _strings(x)]
    if isinstance(v, (list, tuple)):
        return [s for x in v for s in _strings(x)]
    return []


def before_tool(tool: str, args: Any) -> Tuple[Optional[str], Dict[str, bool]]:
    """回傳 (擋下的訊息或 None, 目前完好的檔案)。所有代理共用：叫隊友去改也一樣擋。"""
    with _guard:
        files = _all_files()
        if not files:
            return None, {}
        intact: Dict[str, bool] = {}
        for k, (sid, f) in files.items():
            data = _read(f["path"])
            intact[k] = data is not None and _sha(data) == f["sha"]
            if not intact[k]:
                # 這一步之前就被改了（可能是使用者本人，也可能是別的代理還在跑的指令）：不還原、也不採用，
                # 驗收一律用上鎖時的版本，並在回報裡說明
                out = _load()[sid].setdefault("outside", [])
                name = Path(f["path"]).name
                if name not in out:
                    out.append(name)
                    _save()
        if tool in _EDIT_TOOLS:
            for s in _strings(args):
                if not 3 < len(s) < 400 or "\n" in s:
                    continue
                try:
                    p = _norm(os.path.expandvars(os.path.expanduser(s.strip().strip('"'))))
                except (OSError, ValueError):
                    continue
                hit = next((f for k, (_, f) in files.items() if k == p or (tool == "manage_files" and k.startswith(p + os.sep))), None)
                if hit:
                    return json.dumps({"ok": False, "tests_locked": True, "error": (
                        f"🔒 {Path(hit['path']).name} 是已經上鎖的驗收測試，不能修改、搬走或刪除。請改成品，讓它真的通過測試。"
                        "如果確定是測試本身寫錯，用 task_segments 的 action=unlock_tests 說明哪裡錯，請使用者決定。")},
                        ensure_ascii=False), intact
        return None, intact


def after_tool(intact: Dict[str, bool]) -> str:
    """這一步把上鎖的測試改掉了（例如用指令改）：立刻還原，改過的版本另外留一份。"""
    if not intact:
        return ""
    names = []
    with _guard:
        for k, (_, f) in _all_files().items():
            if not intact.get(k):
                continue
            data = _read(f["path"])
            if data is not None and _sha(data) == f["sha"]:
                continue
            p = Path(f["path"])
            try:
                if data is not None:
                    keep = _dir() / "changed"
                    keep.mkdir(parents=True, exist_ok=True)
                    (keep / f"{time.strftime('%Y%m%d_%H%M%S')}_{p.name}").write_bytes(data)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(_bytes_of(f))
                names.append(p.name)
            except OSError:
                names.append(p.name + "（還原失敗，驗收時仍會用上鎖時的版本）")
    if not names:
        return ""
    return (f"🔒 剛才這一步改到了上鎖的驗收測試（{'、'.join(names)}），系統已經還原。"
            "不能改測試來過關，請改成品；測試真的寫錯時用 task_segments 的 action=unlock_tests 請使用者決定。")


# ───────── 由程式執行測試 ─────────

_RUNNER = r'''
import json, os, sys, traceback
sys.path[:0] = __DIRS__
FILES, MARK = __FILES__, "__MARK__"
R = {"passed": 0, "failed": [], "skipped": 0, "unsupported": "", "missing": ""}
def note(name, err):
    R["failed"].append([name, str(err)[-700:]])
try:
    import pytest
except ImportError:
    pytest = None
if pytest is not None:
    import pathlib
    def _quiet(fn):              # pytest 會看上層資料夾有沒有 __init__.py；沙箱讀不到上層，當作沒有
        def f(self, *a, **k):
            try:
                return fn(self, *a, **k)
            except PermissionError:
                return False
        return f
    for _n in ("is_file", "is_dir", "exists"):
        setattr(pathlib.Path, _n, _quiet(getattr(pathlib.Path, _n)))
    class P:
        def pytest_runtest_logreport(self, report):
            if report.failed:
                note(report.nodeid, report.longreprtext)
            elif report.skipped:
                R["skipped"] += 1
            elif report.when == "call" and report.passed:
                R["passed"] += 1
        def pytest_collectreport(self, report):
            if report.failed:
                note(report.nodeid, report.longreprtext)
    pytest.main(["-q", "-p", "no:cacheprovider", "--tb=short",
                 "-c", "_syntra_pytest.ini", "--rootdir", ".", "--confcutdir", ".", *FILES], plugins=[P()])
else:
    import importlib.util, inspect, unittest
    for i, f in enumerate(FILES):
        try:
            sp = importlib.util.spec_from_file_location("_accept_%d" % i, f)
            m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
        except ImportError as e:
            if getattr(e, "name", "") == "pytest":
                R["unsupported"] = "這台電腦的 Python 沒有安裝 pytest"
            else:
                note(f, traceback.format_exc())
            continue
        except BaseException:
            note(f, traceback.format_exc()); continue
        res = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromModule(m).run(res)
        for t, e in res.failures + res.errors:
            note(str(t), e)
        R["skipped"] += len(res.skipped)
        R["passed"] += res.testsRun - len(res.failures) - len(res.errors) - len(res.skipped)
        for n, fn in list(vars(m).items()):
            if n.startswith("test") and inspect.isfunction(fn):
                if inspect.signature(fn).parameters or inspect.iscoroutinefunction(fn):
                    R["unsupported"] = "這台電腦的 Python 沒有安裝 pytest，跑不了需要 pytest 功能的測試"; continue
                try:
                    fn(); R["passed"] += 1
                except BaseException:
                    note(n, traceback.format_exc())
sys.stdout.write("\n" + MARK + json.dumps(R, ensure_ascii=True) + "\n"); sys.stdout.flush()
'''


async def run_tests(session_id: str) -> Dict[str, Any]:
    """在沙箱裡跑上鎖時的那份測試。回傳 {ran, ok, passed, failed, why}。ran=False 表示環境跑不起來，不算沒過。"""
    d = locked(session_id)
    if not d:
        return {"ran": False, "why": "沒有上鎖的測試"}
    from . import team_check
    files = list(d["files"].values())
    roots: List[Path] = []
    for f in files:
        folder = Path(f["path"]).parent
        if folder.name.lower() in ("tests", "test") and not team_check._too_broad(folder.parent):
            folder = folder.parent
        if folder not in roots:
            roots.append(folder)
    mark = secrets.token_hex(16)

    def prepare(copied: Dict[str, bytes], root: Optional[Path]) -> str:
        rels = []
        for rel in [r for r in copied if Path(r).name.lower() in _TEST_CONFIG]:
            copied.pop(rel)
        for f in files:
            p = Path(f["path"])
            rel = p.relative_to(root).as_posix() if root is not None and root in p.parents else p.name
            copied[rel] = _bytes_of(f)
            if p.name not in _TEST_CONFIG:
                rels.append(rel)
        copied["_syntra_pytest.ini"] = b"[pytest]\n"       # 指定設定檔：不往上層資料夾找（沙箱讀不到，也避免被外面的設定影響）
        dirs = ["."] + sorted({str(Path(r).parent.as_posix()) for r in rels} - {"."})
        return (_RUNNER.replace("__DIRS__", repr(dirs)).replace("__FILES__", repr(rels)).replace("__MARK__", mark))

    try:
        res = await team_check.run_in_sandbox("", roots, [f["path"] for f in files], team_check.MAX_TIMEOUT, prepare)
    except Exception as e:
        return {"ran": False, "why": f"{type(e).__name__}: {e}"}
    if not res.get("ran"):
        return {"ran": False, "why": str(res.get("error") or res.get("output") or res.get("sandbox") or "沙箱沒有執行")[:300]}
    raw = str(res.get("raw_output") or "")
    at = raw.rfind(mark)
    if at < 0:
        if "Access is denied" in raw or "存取被拒" in raw:
            return {"ran": False, "why": "沙箱讀不到 Python"}
        return {"ran": True, "ok": False, "passed": 0,
                "failed": [["（整份測試）", "測試沒有跑完：程式中途結束或超過時間。\n" + raw[-500:]]]}
    try:
        r = json.loads(raw[at + len(mark):].strip().splitlines()[0])
    except (ValueError, IndexError):
        return {"ran": False, "why": "讀不到測試結果"}
    if r.get("unsupported"):
        return {"ran": False, "why": r["unsupported"]}
    if any(not name and "PermissionError" in err for name, err in r["failed"]):
        return {"ran": False, "why": "沙箱讀不到執行測試需要的資料夾"}
    for name, err in r["failed"]:       # 套件本機有、沙箱裡沒有：是環境問題，不是成品的錯
        m = re.search(r"No module named '([\w.]+)'", err)
        if m:
            try:
                if importlib.util.find_spec(m.group(1).split(".")[0]) is not None:
                    return {"ran": False, "why": f"沙箱裡沒有 {m.group(1)} 套件"}
            except (ImportError, ValueError):
                pass
    ok = not r["failed"] and r["passed"] > 0
    failed = r["failed"] or ([] if ok else [["（整份測試）", "沒有任何測試真的執行（全部被略過）"]])
    return {"ran": True, "ok": ok, "passed": r["passed"], "skipped": r["skipped"], "failed": failed}


def _fail_text(r: Dict[str, Any]) -> str:
    return "\n".join(f"❌ {n}\n{e.strip()[-500:]}" for n, e in r["failed"][:5])


async def run_action(args: Dict[str, Any], session_id: str, brain: Any = None) -> str:
    def reply(ok: bool, msg: str) -> str:
        return json.dumps({"ok": ok, "message": msg}, ensure_ascii=False)
    if args.get("action") == "lock_tests":
        tests = args.get("tests") or []
        ok, why = lock(session_id, [tests] if isinstance(tests, str) else list(tests))
        if not ok:
            return reply(False, why)
        r = await run_tests(session_id)
        msg = "🔒 驗收測試已上鎖，現在開始做成品。交出成果前系統會自己跑這份測試，沒過會請你繼續改。"
        if r.get("ran") and r.get("ok"):
            msg += ("\n⚠️ 但成品還沒做，這份測試就已經全部通過，很可能沒有測到這次要做的事。"
                    "請再寫一份真的會失敗的測試，用 lock_tests 加進來。")
        elif not r.get("ran"):
            msg += f"\n⚠️ 這台電腦沒辦法自動執行這份測試（{r.get('why')}），請你做完後自己跑，並如實回報結果。"
        return reply(True, msg)
    if not locked(session_id):
        return reply(False, "這個對話沒有上鎖的驗收測試")
    reason = str(args.get("reason") or "").strip()
    if len(reason) < 8:
        return reply(False, "reason 要寫清楚測試哪裡錯、應該是什麼，讓使用者判斷")
    names = "、".join(Path(f["path"]).name for f in locked(session_id)["files"].values())
    sg = getattr(brain, "security_guard", None)
    if sg is None:
        return reply(False, "現在沒辦法詢問使用者，測試維持上鎖")
    # external_content：每次都要本人決定，不能依前例自動放行
    yes, _ = await sg.request_user_approval(
        risk_level="MEDIUM_RISK", title="AI 想修改已經上鎖的驗收測試，要讓它改嗎？",
        reason=f"AI 說的原因：{reason[:600]}\n測試檔：{names}\n同意後，AI 就能改掉用來檢查成果的測試。不確定的話請拒絕。",
        action_payload={"action": "unlock_acceptance_tests", "files": names, "external_content": True},
        details={"kind": "permission_request", "what": f"修改驗收測試 {names}", "why": reason[:600], "risky": True})
    if not yes:
        return reply(False, "使用者沒有同意，測試維持上鎖。請改成品；做不到就照實說明卡在哪裡。")
    release(session_id)
    return reply(True, "使用者同意了，測試已解鎖。改好之後要再用 lock_tests 鎖起來。")


async def finish_check(brain: Any, session_id: str, turn_state: Optional[Dict[str, Any]]) -> str:
    """要交最後回答了：跑上鎖的測試。沒過且還有次數就回傳退回訊息；其他情況把結果記在 turn_state["lock_note"]。"""
    d = locked(session_id)
    if not d or turn_state is None or turn_state.get("denied_ops"):
        return ""
    if d["checks"] >= max_checks(brain):
        return ""
    r = await run_tests(session_id)
    outside = ("（" + "、".join(d["outside"]) + " 在過程中被改過或刪除；驗收用的是上鎖時的版本）") if d.get("outside") else ""
    if not r.get("ran"):
        turn_state["lock_note"] = f"⚠️ 驗收測試沒辦法自動執行（{r.get('why')}），所以沒有經過程式確認。{outside}"
        return ""
    if r["ok"]:
        skipped = f"、{r['skipped']} 項被略過" if r.get("skipped") else ""
        turn_state["lock_note"] = f"✅ 上鎖的驗收測試全部通過（{r['passed']} 項{skipped}）。{outside}"
        release(session_id)
        return ""
    limit = max_checks(brain)
    with _guard:
        d["checks"] += 1
        d["ts"] = time.time()
        n = d["checks"]
        _save()
    if n >= limit:
        turn_state["lock_note"] = (f"⚠️ 驗收測試檢查了 {n} 次仍沒通過（{len(r['failed'])} 項失敗："
                                   + "、".join(x[0] for x in r["failed"][:5]) + f"），先停在這裡。{outside}")
        return ""
    head = f"（系統檢查：上鎖的驗收測試沒通過，第 {n} 次，最多 {limit} 次）\n{_fail_text(r)}\n\n"
    return head + (RETHINK if n == limit - 1 else "請繼續改成品，讓測試真的通過；不能改測試，也不能只針對測試裡的輸入寫死答案。")


RETHINK = ("這是最後一次檢查之前的機會，先退一步，不要在原本的寫法上繼續補：\n"
           "1. 用一兩句話說清楚：為什麼前面的改法都沒有解決？真正的原因是什麼？\n"
           "2. 換一個不同的做法（重新設計那一部分也可以），說明為什麼這次會不一樣。\n"
           "3. 照新的做法改好，並把原始要求從頭逐條確認一次。")
