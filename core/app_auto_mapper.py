# -*- coding: utf-8 -*-
"""
軟體自主建圖與實測學習引擎（App Auto Mapper）。

核心原則（禁止寫死）：
1. 不硬編碼任何軟體清單、分類或固定操作步驟；所有軟體皆透過本機掃描動態發現。
2. 兩階段使用者授權：
   - Phase 1（建圖授權）：首次全面掃描、遇到未知軟體、或偵測到新下載/安裝軟體時，
     先通知並詢問使用者是否允許掃描與構建「使用說明＋操作地圖」。
   - Phase 2（實測授權）：建圖完成後，再詢問使用者是否允許實際啟動並測試操作軟體，
     以補全 UI 地圖（含啟動彈窗處理、控制項驗證）並確保後續操作正確。
3. 動態學習成果持久化至：
   - data/app_learning/installed_snapshot.json（已掃描軟體快照，用於比對新安裝/下載）
   - data/app_learning/app_profiles.json（各軟體動態生成的使用說明、能力與實測紀錄）
   - data/app_atlas/<proc>.json（UIA 實測操作地圖）
   - data/app_knowledge/<app>.json（操作步驟與彈窗處理知識）
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from . import app_atlas, app_knowledge

logger = logging.getLogger(__name__)

from core import runtime_paths as _rp_user  # 使用者資料一律放「文件\Syntra」，不放程式資料夾
from core import safe_io
_LEARNING_DIR = _rp_user.writable_data_dir("app_learning")
_SNAPSHOT_FILE = _LEARNING_DIR / "installed_snapshot.json"
_PROFILES_FILE = _LEARNING_DIR / "app_profiles.json"
_STATE_FILE = _LEARNING_DIR / "mapper_state.json"

_DOC_PATTERNS = ("readme", "manual", "help", "guide", "說明", "使用手冊", "changelog", "release")
_DOC_EXTS = {".txt", ".md", ".rst", ".log", ".ini"}
# 學習時關彈窗只按「不做任何事」的按鈕，而且要整個按鈕名稱完全相同（不再用部分比對；
# 以前連 Yes／OK／Accept／Continue 都會按，等於幫使用者同意授權、立即更新、開機自動啟動）
_DISMISS_LABELS = ("關閉", "取消", "略過", "稍後", "以後再說", "不用了", "不要", "否", "暫時不要", "下次再說",
                   "close", "cancel", "skip", "not now", "later", "maybe later", "no thanks", "no, thanks",
                   "remind me later", "dismiss", "no", "x", "×", "✕")
# 這些彈窗代表會改動電腦或帳號：學習時不碰，直接結束這次實測
_RISKY_DIALOG_WORDS = ("更新", "升級", "安裝", "解除安裝", "移除", "登入", "登出", "授權", "條款", "同意", "購買", "付款",
                       "訂閱", "重新啟動", "重新開機", "儲存", "存檔", "刪除", "重設", "還原", "預設", "管理員", "權限", "使用者帳戶控制", "帳戶",
                       "update", "upgrade", "install", "uninstall", "sign in", "log in", "login", "sign out", "license",
                       "terms", "agree", "eula", "purchase", "buy", "subscribe", "restart", "reboot", "save",
                       "delete", "reset", "restore", "default", "administrator", "permission", "user account control")
_QUEUE_FILE = _LEARNING_DIR / "test_queue.json"
_CHAT_PAY_KEYWORDS = ("chat", "message", "messenger", "mail", "im", "聊天", "訊息", "傳送", "通訊", "pay", "payment", "wallet", "bank", "checkout", "order", "trade", "付款", "支付", "轉帳", "結帳", "下單", "銀行", "錢包")
_UNSAFE_EXPLORE_WORDS = ("傳送", "送出", "發送", "付款", "結帳", "下單", "轉帳", "刪除", "移除", "登出", "結束", "關閉",
                         "更新", "升級", "安裝", "解除安裝", "重設", "還原", "修復", "重新啟動", "關機", "格式化", "清除",
                         "清空", "驗證", "播放", "開始", "啟動", "下載", "購買", "套用", "預設", "同步", "連線", "登入",
                         "儲存", "匯出", "列印", "上傳", "分享",
                         "send", "pay", "checkout", "delete", "remove", "exit", "quit", "update", "upgrade", "install",
                         "uninstall", "reset", "restore", "repair", "restart", "shutdown", "format", "wipe", "clear",
                         "verify", "play", "launch", "start", "download", "buy", "apply", "default", "sync", "connect",
                         "sign", "log", "save", "export", "print", "upload", "share")


def _has_unsafe_word(text: str) -> bool:
    low = (text or "").lower()
    for w in _UNSAFE_EXPLORE_WORDS:
        if (w.isascii() and re.search(rf"(?<![a-z]){re.escape(w)}", low)) or (not w.isascii() and w in low):
            return True
    return False


import threading

_JSON_IO_LOCK = threading.RLock()


def _load_json(path: Path, default: Any) -> Any:
    with _JSON_IO_LOCK:
        try:
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, type(default)):
                    return data
        except Exception:
            pass
    return default


def _save_json(path: Path, data: Any) -> None:
    with _JSON_IO_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        safe_io.write_text(tmp, json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)


def load_snapshot(data_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    p = (data_dir / "installed_snapshot.json") if data_dir else _SNAPSHOT_FILE
    return _load_json(p, {})


def save_snapshot(snapshot: Dict[str, Dict[str, Any]], data_dir: Optional[Path] = None) -> None:
    p = (data_dir / "installed_snapshot.json") if data_dir else _SNAPSHOT_FILE
    _save_json(p, snapshot)


def load_profiles(data_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    p = (data_dir / "app_profiles.json") if data_dir else _PROFILES_FILE
    return _load_json(p, {})


def save_profiles(profiles: Dict[str, Dict[str, Any]], data_dir: Optional[Path] = None) -> None:
    p = (data_dir / "app_profiles.json") if data_dir else _PROFILES_FILE
    _save_json(p, profiles)


def load_state(data_dir: Optional[Path] = None) -> Dict[str, Any]:
    p = (data_dir / "mapper_state.json") if data_dir else _STATE_FILE
    return _load_json(p, {"initialized": False, "declined_keys": [], "skip_scan_keys": [], "skip_test_keys": [], "last_scan_ts": 0.0})


def save_state(state: Dict[str, Any], data_dir: Optional[Path] = None) -> None:
    p = (data_dir / "mapper_state.json") if data_dir else _STATE_FILE
    _save_json(p, state)


# ---------------------------------------------------------------- 動態掃描與差異比對
def _current_syntra_version() -> str:
    try:
        vf = Path(__file__).resolve().parent.parent / "VERSION"
        if vf.exists():
            return vf.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    return ""


def _version_tag(app_ver: str) -> str:
    return app_ver or "unversioned"


def detect_unmapped_or_new_apps(
    force_refresh: bool = True,
    scanner: Optional[Callable[[bool], List[Dict[str, Any]]]] = None,
    data_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    動態掃描電腦目前已安裝軟體，並與快照及已建圖檔案比對：
    - is_initial: 是否為第一次掃描（尚未建立過快照）
    - new_apps: 相較上次快照新出現的軟體（新下載/新安裝）
    - unmapped_apps: 尚未建立使用說明與操作地圖的軟體
    - all_apps: 本次掃描到的全部軟體
    """
    if scanner is None:
        from .app_discovery_and_launcher import scan_all_local_apps
        scanner = scan_all_local_apps

    all_apps = scanner(force_refresh)
    snapshot = load_snapshot(data_dir)
    profiles = load_profiles(data_dir)
    state = load_state(data_dir)
    app_ver = _current_syntra_version()
    # 同一個版本只主動問一次全機掃描（使用者拒絕後不再每輪重問；之後仍可手動要求）
    already_asked = state.get("all_scan_asked_for") == _version_tag(app_ver)
    is_updated = bool(app_ver) and state.get("mapped_version") != app_ver and not already_asked
    is_initial = (not bool(state.get("initialized")) and len(snapshot) == 0 and not already_asked) or is_updated

    new_apps: List[Dict[str, Any]] = []
    unmapped_apps: List[Dict[str, Any]] = []
    updated_apps: List[Dict[str, Any]] = []
    for app in all_apps:
        key = str(app.get("key") or "").strip()
        if not key:
            continue
        if key not in snapshot:
            new_apps.append(app)
        else:
            changed = detect_version_change(snapshot[key], app)
            if changed:
                updated_apps.append({**app, **changed})
        if key not in profiles:
            unmapped_apps.append(app)

    return {
        "is_initial": is_initial,
        "all_apps": all_apps,
        "new_apps": new_apps,
        "unmapped_apps": unmapped_apps,
        "updated_apps": updated_apps,
    }


# ---------------------------------------------------------------- 新開權限的軟體：先學習再實做
def note_newly_allowed_apps(before: Dict[str, Any], after: Dict[str, Any],
                            apps: List[Tuple[str, str, str]], data_dir: Optional[Path] = None) -> List[str]:
    """比對存檔前後的應用程式權限：原本沒開、這次打開的程式標成「待學習」。apps＝[(key, 名稱, 發行商)]。"""
    from .permissions import is_app_allowed
    newly: List[Dict[str, str]] = []
    for key, name, publisher in apps or []:
        if not key:
            continue
        if not is_app_allowed(before, key, name, publisher) and is_app_allowed(after, key, name, publisher):
            newly.append({"key": key, "name": name or key})
    if newly:
        mark_pending_learning(newly, data_dir=data_dir)
    return [n["key"] for n in newly]


def mark_pending_learning(apps: List[Dict[str, str]], data_dir: Optional[Path] = None) -> None:
    state = load_state(data_dir)
    pending = dict(state.get("pending_learn") or {})
    for a in apps:
        pending[a["key"]] = {"name": a.get("name") or a["key"], "since": time.strftime("%Y-%m-%d %H:%M:%S")}
    state["pending_learn"] = pending
    save_state(state, data_dir)


def pending_learning(data_dir: Optional[Path] = None) -> Dict[str, Dict[str, str]]:
    return dict(load_state(data_dir).get("pending_learn") or {})


def clear_pending_learning(key: str, data_dir: Optional[Path] = None) -> None:
    state = load_state(data_dir)
    pending = dict(state.get("pending_learn") or {})
    if pending.pop(key, None) is not None:
        state["pending_learn"] = pending
        save_state(state, data_dir)


def _app_authorized(brain, app_entry: Dict[str, Any]) -> bool:
    """這個軟體有沒有在「設定 → 權限 → 應用程式」開啟（名稱、程序名、執行檔任一對得上就算）。"""
    from .permissions import current_settings, identify_app, is_app_allowed
    try:
        settings = brain.settings_manager.get_raw() if brain is not None and hasattr(brain, "settings_manager") \
            else current_settings()
    except Exception:
        settings = current_settings()
    names = [str(app_entry.get(k) or "") for k in ("process_name", "name", "launch_target", "key")]
    names = [n for n in names if n] or [_detect_process_name(app_entry)]
    disp, pub = str(app_entry.get("name") or ""), str(app_entry.get("publisher") or "")
    keys = []
    for n in names:
        k = identify_app(n)[0] if n else ""
        if k and k not in keys:
            keys.append(k)
    entry_key = str(app_entry.get("key") or "").strip()
    if entry_key and entry_key not in keys:
        keys.insert(0, entry_key)
    from .permissions import denied_apps
    if any(k in denied_apps(settings) for k in keys):  # 任一名稱被手動關閉就不行
        return False
    return any(is_app_allowed(settings, k, disp, pub) for k in keys)


# ---------------------------------------------------------------- 軟體更新偵測（不寫死任何軟體）
def file_fingerprint(target: str) -> str:
    """主程式檔的大小＋修改時間。登錄檔沒寫版本號（例如部分 Store 版／免安裝軟體）時，靠它判斷有沒有被更新。"""
    try:
        t = str(target or "").strip().strip('"')
        if t and os.path.isfile(t):
            st = os.stat(t)
            return f"{st.st_size}:{int(st.st_mtime)}"
    except Exception:
        pass
    return ""


def detect_version_change(old: Dict[str, Any], app: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """比對上次快照與這次掃描：版本號不同，或（沒有版本號時）主程式檔變了，就算更新。"""
    old_ver = str(old.get("version") or "").strip()
    new_ver = str(app.get("version") or "").strip()
    if old_ver and new_ver and old_ver != new_ver:
        return {"old_version": old_ver, "new_version": new_ver, "change_basis": "version"}
    old_fp = str(old.get("fingerprint") or "").strip()
    new_fp = file_fingerprint(str(app.get("launch_target") or ""))
    if old_fp and new_fp and old_fp != new_fp and not (old_ver and new_ver and old_ver == new_ver):
        return {"old_version": old_ver or "舊版", "new_version": new_ver or "新版", "change_basis": "file"}
    return None


_RELEASE_PATTERNS = ("changelog", "change_log", "changes", "release", "whatsnew", "whats_new", "history", "news",
                     "更新", "版本")


def read_release_notes_head(exe_path: str, max_chars: int = 4000) -> List[Dict[str, str]]:
    """在安裝資料夾（及上一層）找更新紀錄檔，讀開頭一段（新版內容通常寫在最前面）。純讀取。"""
    if not exe_path:
        return []
    p = Path(str(exe_path).strip().strip('"'))
    base = p.parent if p.is_file() else p
    out: List[Dict[str, str]] = []
    for folder in (base, base.parent):
        try:
            if not folder.is_dir():
                continue
            for entry in list(folder.iterdir())[:80]:
                low = entry.name.lower()
                if not entry.is_file() or entry.suffix.lower() not in (_DOC_EXTS | {".html", ".htm", ""}):
                    continue
                if not any(k in low for k in _RELEASE_PATTERNS) or entry.stat().st_size > 2_000_000:
                    continue
                raw = entry.read_text(encoding="utf-8", errors="ignore")
                raw = re.sub(r"<[^>]+>", " ", raw) if entry.suffix.lower() in (".html", ".htm") else raw
                if raw.strip():
                    out.append({"file": entry.name, "head": raw.strip()[:max_chars]})
                if len(out) >= 3:
                    return out
        except Exception:
            continue
    return out


def diff_release_notes(old_heads: List[Dict[str, str]], new_heads: List[Dict[str, str]], max_chars: int = 1500) -> str:
    """只取這次更新紀錄裡「上次沒有」的段落，當作這次更新了什麼。"""
    old_lines = set()
    for d in old_heads or []:
        old_lines.update(l.strip() for l in str(d.get("head") or "").splitlines() if l.strip())
    parts: List[str] = []
    for d in new_heads or []:
        fresh = [l.rstrip() for l in str(d.get("head") or "").splitlines() if l.strip() and l.strip() not in old_lines]
        if fresh:
            parts.append(f"［{d.get('file')}］\n" + "\n".join(fresh[:40]))
    return "\n".join(parts)[:max_chars]


def handle_updated_apps(
    updated_apps: List[Dict[str, Any]],
    data_dir: Optional[Path] = None,
    atlas_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """處理偵測到的軟體更新（只讀本機資料，不開啟任何程式）：
    記下舊版→新版、比出本機更新紀錄的新內容、把舊的按鈕知識標成待重新驗證，下次開啟時優先重新學。"""
    if not updated_apps:
        return []
    from . import app_button_learner
    profiles = load_profiles(data_dir)
    snapshot = load_snapshot(data_dir)
    state = load_state(data_dir)
    log = list(state.get("update_log") or [])
    results: List[Dict[str, Any]] = []
    for app in updated_apps:
        key = str(app.get("key") or "").strip()
        if not key:
            continue
        name = str(app.get("name") or key)
        target = str(app.get("launch_target") or "")
        prof = profiles.get(key) or {}
        proc = str(prof.get("process_name") or _detect_process_name(app) or "")
        new_ver = str(app.get("new_version") or "")
        if new_ver in ("", "新版"):
            new_ver = _read_pe_version_info(target).get("FileVersion", "") or new_ver
        old_ver = str(app.get("old_version") or "")
        heads = read_release_notes_head(target)
        notes = diff_release_notes(prof.get("release_notes_head") or [], heads)
        marked = 0
        if proc:
            try:
                marked = app_button_learner.mark_stale_after_update(proc, old_ver, new_ver, data_dir=atlas_dir).get("marked", 0)
            except Exception:
                pass
        info = {
            "key": key, "name": name, "process_name": proc,
            "from": old_ver, "to": new_ver,
            "detected_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "local_release_notes": notes,
            "stale_controls": marked,
            "ui_relearn_pending": bool(marked),
        }
        if prof:
            prof["previous_version"] = old_ver
            prof["version"] = new_ver
            prof["update_info"] = info
            prof["release_notes_head"] = heads
            profiles[key] = prof
        snap = dict(snapshot.get(key) or {})
        snap.update({"version": str(app.get("version") or new_ver), "fingerprint": file_fingerprint(target),
                     "last_seen": info["detected_at"]})
        snapshot[key] = snap
        log.append({k: info[k] for k in ("key", "name", "from", "to", "detected_at")})
        results.append(info)
    save_profiles(profiles, data_dir)
    save_snapshot(snapshot, data_dir)
    state["update_log"] = log[-100:]
    save_state(state, data_dir)
    return results


def record_update_offer(process_name: str, title: str, versions: List[str], text: str = "",
                        data_dir: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """軟體自己跳出「有新版可裝」的彈窗：記下來（尚未安裝）。之後真的裝好，版本比對會接手。"""
    proc = (process_name or "").strip().lower()
    if not proc:
        return None
    profiles = load_profiles(data_dir)
    key, prof = next(((k, p) for k, p in profiles.items()
                      if str(p.get("process_name") or "").lower() == proc), (proc, {}))
    offer = {
        "process_name": proc, "name": prof.get("name") or process_name,
        "installed_version": prof.get("version") or "",
        "offered_versions": [v for v in versions if v != prof.get("version")][:3],
        "popup_title": title[:120], "popup_text": text[:600],
        "seen_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    state = load_state(data_dir)
    offers = dict(state.get("update_offers") or {})
    offers[key] = offer
    state["update_offers"] = dict(list(offers.items())[-100:])
    save_state(state, data_dir)
    if prof:
        prof["update_offer"] = offer
        profiles[key] = prof
        save_profiles(profiles, data_dir)
    return offer


def update_offers(data_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """軟體跳彈窗說有新版、但還沒裝的清單（已經裝到該版本的會自動排除）。"""
    profiles = load_profiles(data_dir)
    out: List[Dict[str, Any]] = []
    for key, o in (load_state(data_dir).get("update_offers") or {}).items():
        cur = str((profiles.get(key) or {}).get("version") or "")
        if cur and o.get("offered_versions") and cur in o["offered_versions"]:
            continue
        out.append(o)
    return out


def recent_updates(limit: int = 10, data_dir: Optional[Path] = None, atlas_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """最近偵測到的軟體更新，附上本機更新紀錄的新內容與重新探索後的介面變化。"""
    profiles = load_profiles(data_dir)
    state = load_state(data_dir)
    out: List[Dict[str, Any]] = []
    seen = set()
    for ev in reversed(state.get("update_log") or []):
        key = ev.get("key")
        if key in seen:
            continue
        seen.add(key)
        prof = profiles.get(key) or {}
        info = dict(prof.get("update_info") or ev)
        proc = info.get("process_name") or prof.get("process_name") or ""
        if proc:
            info["ui_changes"] = app_atlas.whats_new(proc, data_dir=atlas_dir)
        out.append(info)
        if len(out) >= limit:
            break
    return out


def render_update_notice(info: Dict[str, Any]) -> str:
    """給代理看的更新提醒：更新了什麼、哪些知識要重新驗證、怎麼查官方更新說明（不寫死網站）。"""
    name = info.get("name") or info.get("key") or "這個軟體"
    lines = [f"⚠️ 「{name}」已更新：{info.get('from') or '舊版'} → {info.get('to') or '新版'}（偵測於 {info.get('detected_at', '?')}）。"]
    if info.get("local_release_notes"):
        lines.append("本機更新紀錄的新內容：\n" + str(info["local_release_notes"])[:800])
    if info.get("ui_changes"):
        lines.append(str(info["ui_changes"]))
    elif info.get("ui_relearn_pending"):
        lines.append("舊的按鈕知識已標成「待重新驗證」：開啟它之後先用 learn_app_ui 重新探索，比對新版多了哪些按鈕。")
    lines.append(f"要知道官方說這版改了什麼，可用 web_search 查「{name} {info.get('to') or ''} 更新內容 release notes」，"
                 "以官方來源為準，查到的重點用 save_app_knowledge 記下來。")
    return "\n".join(lines)


def _find_matching_scanned_apps(
    target_app: str,
    scanner: Optional[Callable[[bool], List[Dict[str, Any]]]] = None,
) -> List[Dict[str, Any]]:
    """依名稱/關鍵字在動態掃描結果中比對目標軟體。"""
    if scanner is None:
        from .app_discovery_and_launcher import scan_all_local_apps
        scanner = scan_all_local_apps
    q = (target_app or "").strip().lower()
    if not q:
        return []
    q_norm = re.sub(r"[\s_\-\.]+", "", q)
    apps = scanner(False) or scanner(True)
    exact: List[Dict[str, Any]] = []
    partial: List[Dict[str, Any]] = []
    for app in apps:
        name = str(app.get("name") or "").lower()
        key = str(app.get("key") or "").lower()
        exe = os.path.basename(str(app.get("launch_target") or "")).lower()
        if q in (key, name, exe) or q_norm == re.sub(r"[\s_\-\.]+", "", name):
            exact.append(app)
        elif q in name or q in key or q in exe or (q_norm and q_norm in re.sub(r"[\s_\-\.]+", "", name)):
            partial.append(app)
    return exact or partial


# ---------------------------------------------------------------- 靜態與執行期情報收集（無寫死）
def _read_pe_version_info(exe_path: str) -> Dict[str, str]:
    """透過 Windows version.dll 唯讀取得執行檔產品名稱、描述與公司名稱。"""
    out: Dict[str, str] = {}
    if os.name != "nt" or not exe_path or not os.path.isfile(exe_path):
        return out
    try:
        ver_dll = ctypes.windll.version
        size = ver_dll.GetFileVersionInfoSizeW(exe_path, None)
        if not size:
            return out
        buf = ctypes.create_string_buffer(size)
        if not ver_dll.GetFileVersionInfoW(exe_path, 0, size, buf):
            return out

        lptr = ctypes.c_void_p()
        ulen = ctypes.c_uint()
        # 取得語系/字碼頁清單
        lang_pairs = [(0x0404, 0x04B0), (0x0409, 0x04B0), (0x0409, 0x04E4), (0x0000, 0x04B0)]
        if ver_dll.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(lptr), ctypes.byref(ulen)) and ulen.value >= 4:
            arr = (ctypes.c_ushort * (ulen.value // 2)).from_address(lptr.value)
            for idx in range(0, len(arr) - 1, 2):
                lang_pairs.insert(0, (int(arr[idx]), int(arr[idx + 1])))

        fields = ("FileDescription", "ProductName", "CompanyName", "FileVersion", "Comments")
        seen_pairs = set()
        for lang, cp in lang_pairs:
            if (lang, cp) in seen_pairs:
                continue
            seen_pairs.add((lang, cp))
            for field in fields:
                if field in out:
                    continue
                sub = f"\\StringFileInfo\\{lang:04x}{cp:04x}\\{field}"
                vptr = ctypes.c_void_p()
                vlen = ctypes.c_uint()
                if ver_dll.VerQueryValueW(buf, sub, ctypes.byref(vptr), ctypes.byref(vlen)) and vptr.value and vlen.value > 0:
                    val = ctypes.wstring_at(vptr.value).strip()
                    if val:
                        out[field] = val
            if len(out) >= 3:
                break
    except Exception:
        pass
    return out


def _read_supported_extensions(exe_name: str) -> List[str]:
    """從 Windows 登錄檔 HKCR\Applications\<exe>\SupportedTypes 讀取該軟體可處理的副檔名。"""
    if os.name != "nt" or not exe_name:
        return []
    exts: List[str] = []
    try:
        import winreg
        sub = f"Applications\\{exe_name}\\SupportedTypes"
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, sub) as k:
            cnt = winreg.QueryInfoKey(k)[1]
            for i in range(min(cnt, 25)):
                vname, _, _ = winreg.EnumValue(k, i)
                if vname and vname.startswith("."):
                    exts.append(vname.lower())
    except Exception:
        pass
    return exts


def _read_registered_app_description(app_name: str, exe_name: str) -> str:
    """從 RegisteredApplications / Capabilities 與 MSIX AppxManifest.xml 讀取軟體官方描述。"""
    if os.name != "nt":
        return ""
    try:
        import winreg
        targets = [t.lower() for t in (app_name, os.path.splitext(exe_name)[0]) if t]
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\RegisteredApplications") as rk:
                    cnt = winreg.QueryInfoKey(rk)[1]
                    for i in range(min(cnt, 150)):
                        vname, vval, _ = winreg.EnumValue(rk, i)
                        if any(t in vname.lower() for t in targets) and isinstance(vval, str):
                            try:
                                with winreg.OpenKey(hive, vval) as ck:
                                    desc, _ = winreg.QueryValueEx(ck, "ApplicationDescription")
                                    if isinstance(desc, str) and desc.strip() and not desc.startswith("@"):
                                        return desc.strip()[:300]
                            except Exception:
                                pass
            except Exception:
                continue
    except Exception:
        pass
    return ""


def _is_uninstall_like_file(name: str) -> bool:
    """解除安裝／安裝／更新程式與它們的紀錄檔（unins000.exe、unins000.dat、setup.exe…）：直接略過，不讀也不執行。"""
    stem = os.path.splitext(str(name or ""))[0]
    return bool(_INSTALLER_EXE_RE.match(stem)) or stem.lower().startswith(("unins", "uninst"))


def _collect_local_docs(exe_path: str, max_chars: int = 1600) -> List[Dict[str, str]]:
    """從安裝資料夾安全讀取 README / 說明文字檔摘要（純讀取、不執行任何檔）。"""
    if not exe_path:
        return []
    base = Path(exe_path).parent if os.path.isfile(exe_path) else Path(exe_path)
    if not base.exists() or not base.is_dir():
        return []
    docs: List[Dict[str, str]] = []
    try:
        candidates = []
        for entry in list(base.iterdir())[:40]:
            if _is_uninstall_like_file(entry.name) or not entry.is_file():
                continue
            low = entry.name.lower()
            if entry.suffix.lower() in _DOC_EXTS and any(p in low for p in _DOC_PATTERNS):
                candidates.append(entry)
        for doc_path in candidates[:3]:
            try:
                if doc_path.stat().st_size > 250_000:
                    continue
                raw = doc_path.read_text(encoding="utf-8", errors="ignore").strip()
                if raw:
                    docs.append({"file": doc_path.name, "excerpt": raw[: max_chars // max(1, len(candidates[:3]))]})
            except Exception:
                continue
    except Exception:
        pass
    return docs


_SHORTCUT_PAT = re.compile(
    r"\b(?:Ctrl|Alt|Shift|Win|Cmd|Meta)(?:\s*\+\s*(?:Ctrl|Alt|Shift|Win|[A-Za-z0-9]|F(?:1[0-2]|[1-9])|Esc|Enter|Tab|Space|Delete|Insert|Home|End|PageUp|PageDown|Up|Down|Left|Right))+\b",
    re.IGNORECASE,
)
_CLI_FLAG_PAT = re.compile(r"(?<!\w)(--[a-z][a-z0-9\-]{1,28})\b")
_HIDDEN_HINT_WORDS = (
    "hidden", "advanced", "experimental", "developer", "debug", "shortcut", "hotkey",
    "command palette", "macro", "plugin", "extension", "batch", "export", "import", "cli",
    "隱藏", "進階", "實驗", "開發者", "快捷鍵", "快速鍵", "巨集", "外掛", "批次", "匯出", "命令列",
)


def _discover_static_hidden_features(exe_path: str, docs: List[Dict[str, str]]) -> Dict[str, List[str]]:
    """純靜態從本機說明檔與安裝目錄文字提取快捷鍵、命令列參數與進階／隱藏功能線索（嚴禁寫死軟體）。"""
    shortcuts: List[str] = []
    cli_flags: List[str] = []
    advanced_hints: List[str] = []
    seen_sc, seen_flag, seen_hint = set(), set(), set()

    texts: List[str] = [str(d.get("excerpt") or "") for d in (docs or [])]
    if exe_path:
        base = Path(exe_path).parent if os.path.isfile(exe_path) else Path(exe_path)
        if base.is_dir():
            try:
                # 逐一看資料夾裡每個檔案的資訊；只「讀」說明類的文字檔，任何檔案都不執行
                for p in sorted(base.iterdir()):
                    if _is_uninstall_like_file(p.name) or not p.is_file() or p.stat().st_size > 200_000:
                        continue
                    low = p.name.lower()
                    if any(k in low for k in ("shortcut", "keymap", "hotkey", "manual", "guide", "help", "changelog")):
                        if p.suffix.lower() in (".txt", ".md", ".json", ".cfg", ".ini", ""):
                            texts.append(p.read_text(encoding="utf-8", errors="ignore")[:8000])
            except Exception:
                pass

    for blob in texts:
        for raw_ln in blob.splitlines():
            ln = " ".join(raw_ln.split()).strip()
            if not ln or len(ln) > 220:
                continue
            for m in _SHORTCUT_PAT.finditer(ln):
                sc = m.group(0)
                if sc.lower() not in seen_sc and len(shortcuts) < 20:
                    seen_sc.add(sc.lower())
                    shortcuts.append(f"{sc}（{ln[:90]}）")
            for m in _CLI_FLAG_PAT.finditer(ln):
                fl = m.group(1)
                if fl.lower() not in seen_flag and len(cli_flags) < 20:
                    seen_flag.add(fl.lower())
                    cli_flags.append(fl)
            low_ln = ln.lower()
            if any(w in low_ln for w in _HIDDEN_HINT_WORDS) and low_ln not in seen_hint and len(advanced_hints) < 12:
                seen_hint.add(low_ln)
                advanced_hints.append(ln[:140])

    return {
        "shortcuts": shortcuts,
        "cli_flags": cli_flags,
        "advanced_hints": advanced_hints,
    }


def _detect_process_name(app_entry: Dict[str, Any]) -> str:
    target = str(app_entry.get("launch_target") or "").strip()
    if target.lower().endswith(".exe"):
        return os.path.basename(target).lower()
    key = str(app_entry.get("key") or "unknown").strip().lower()
    return f"{key}.exe"


def _find_open_windows_for_app(app_entry: Dict[str, Any]) -> List[Dict[str, Any]]:
    """尋找目前螢幕上屬於該軟體的視窗（若有開啟）。"""
    try:
        from .desktop_controller import desktop
        wins = desktop.list_open_windows() or []
    except Exception:
        return []
    proc = _detect_process_name(app_entry)
    name = str(app_entry.get("name") or "").lower()
    key = str(app_entry.get("key") or "").lower()
    matched = []
    for w in wins:
        wp = str(w.get("process_name") or "").lower()
        wt = str(w.get("title") or "").lower()
        if (proc and wp == proc) or (name and name in wt) or (key and len(key) >= 2 and key in wp):
            matched.append(w)
    return matched


async def _synthesize_usage_guide(brain, profile: Dict[str, Any]) -> str:
    """若有 LLM 可用，依據收集到的真實資訊歸納該軟體使用說明；否則以事實結構化整理。"""
    meta = profile.get("metadata") or {}
    docs = profile.get("local_docs") or []
    controls_summary = profile.get("atlas_summary") or ""
    facts = [
        f"軟體名稱：{profile.get('name')}",
        f"出版商：{profile.get('publisher') or meta.get('CompanyName') or '未知'}",
        f"版本：{profile.get('version') or meta.get('FileVersion') or '未知'}",
        f"執行檔：{profile.get('launch_target') or '未知'}",
    ]
    if meta.get("FileDescription"):
        facts.append(f"檔案描述：{meta['FileDescription']}")
    if meta.get("ProductName"):
        facts.append(f"產品名稱：{meta['ProductName']}")
    reg_desc = str(profile.get("registered_description") or "").strip()
    if reg_desc:
        facts.append("系統註冊用途說明：" + reg_desc)
    exts = profile.get("supported_extensions") or []
    if exts:
        facts.append("支援開啟檔案類型：" + ", ".join(exts[:15]))
    if docs:
        facts.append("本機說明摘錄：" + " | ".join(f"{d['file']}: {d['excerpt'][:300]}" for d in docs))
    btn_catalog = profile.get("button_catalog") or []
    if btn_catalog:
        facts.append("各按鈕與控制項用途清冊：\n" + "\n".join(f"- {b}" for b in btn_catalog[:25]))
    hidden_feats = profile.get("hidden_features") or []
    if hidden_feats:
        facts.append("已探測深層／折疊／隱藏功能：\n" + "\n".join(f"- {h}" for h in hidden_feats[:18]))
    static_hid = profile.get("static_hidden") or {}
    if static_hid.get("shortcuts"):
        facts.append("說明文件記載快捷鍵：" + "；".join(static_hid["shortcuts"][:10]))
    if static_hid.get("cli_flags"):
        facts.append("命令列進階參數：" + ", ".join(static_hid["cli_flags"][:15]))
    if static_hid.get("advanced_hints"):
        facts.append("進階／隱藏功能線索：" + " | ".join(static_hid["advanced_hints"][:8]))
    if controls_summary:
        facts.append("已探索介面控制項：\n" + controls_summary[:900])

    fallback = "\n".join(facts)
    if brain is None or not hasattr(brain, "call_llm"):
        return fallback

    prompt = (
        "請根據以下真實掃描到的本機軟體資訊，為代理程式撰寫一份結構化「軟體完整操作手冊」（繁體中文，250~450字），必須包含三段：\n"
        "1. 【核心用途與支援檔案】\n"
        "2. 【主要按鈕／選單能做什麼】（逐一對應掃描到的按鈕名稱、位置與說明）\n"
        "3. 【深層／隱藏功能、快捷鍵與進階參數】（整理折疊選單、深層子項、快捷鍵與命令列參數）\n"
        "注意：只能依據提供的真實事實歸納；若某項資訊不足，請誠實標註「需實際開啟探索」，嚴禁編造不存在的按鈕或快捷鍵。\n\n"
        + fallback
    )
    try:
        res = await brain.call_llm(
            messages=[
                {"role": "system", "content": "你是謹慎的本機軟體分析專家，只依據真實中繼資料與介面樹撰寫簡潔的使用說明。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
        )
        text = ""
        if isinstance(res, dict):
            text = str(res.get("content") or res.get("text") or "").strip()
        elif isinstance(res, str):
            text = res.strip()
        if text:
            return text
    except Exception as e:
        logger.debug("LLM 歸納軟體說明略過：%s", e)
    return fallback


# ---------------------------------------------------------------- Phase 1：構建使用說明與操作地圖
async def build_app_guide_and_map(
    app_entry: Dict[str, Any],
    brain=None,
    data_dir: Optional[Path] = None,
    atlas_dir: Optional[Path] = None,
    knowledge_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Phase 1：為單一軟體動態構建使用說明與 UI 操作地圖（不執行未知程序，若視窗已開啟則唯讀探索 UIA）。
    """
    key = str(app_entry.get("key") or "").strip()
    name = str(app_entry.get("name") or key).strip()
    target = str(app_entry.get("launch_target") or "").strip()
    proc_name = _detect_process_name(app_entry)

    pe_meta = await asyncio.to_thread(_gently(_read_pe_version_info), target) if target else {}
    docs = await asyncio.to_thread(_gently(_collect_local_docs), target) if target else []
    static_hidden = await asyncio.to_thread(_gently(_discover_static_hidden_features), target, docs)
    supported_exts = await asyncio.to_thread(_gently(_read_supported_extensions), proc_name) if proc_name else []
    reg_desc = await asyncio.to_thread(_gently(_read_registered_app_description), name, proc_name)

    atlas_info: Dict[str, Any] = {}
    atlas_summary = ""
    # 沒授權的軟體：只讀安裝資料（檔案資訊、說明檔），不讀它的視窗
    open_wins = _find_open_windows_for_app(app_entry) if _app_authorized(brain, app_entry) else []
    for w in open_wins[:2]:
        try:
            atlas_info = await asyncio.to_thread(
                _gently(app_atlas.learn_window), w["hwnd"], w.get("process_name") or proc_name, w.get("title", ""), atlas_dir
            )
            atlas_summary = app_atlas.summarize(w.get("process_name") or proc_name, "", limit=30, data_dir=atlas_dir)
            if atlas_info.get("total", 0) > 0:
                break
        except Exception:
            pass

    if not atlas_summary:
        atlas_summary = app_atlas.summarize(proc_name, "", limit=30, data_dir=atlas_dir)
    btn_hidden = app_atlas.extract_button_and_hidden_summary(proc_name, data_dir=atlas_dir)

    profile: Dict[str, Any] = {
        "key": key,
        "name": name,
        "process_name": proc_name,
        "launch_target": target,
        "shortcut_path": str(app_entry.get("shortcut_path") or ""),
        "publisher": str(app_entry.get("publisher") or pe_meta.get("CompanyName") or ""),
        "version": str(app_entry.get("version") or pe_meta.get("FileVersion") or ""),
        "source": str(app_entry.get("source") or ""),
        "metadata": pe_meta,
        "local_docs": docs,
        "static_hidden": static_hidden,
        "supported_extensions": supported_exts,
        "registered_description": reg_desc,
        "atlas_summary": atlas_summary,
        "button_catalog": btn_hidden.get("button_catalog") or [],
        "hidden_features": btn_hidden.get("hidden_features") or [],
        "shortcuts_map": btn_hidden.get("shortcuts") or {},
        "tested": False,
        "modal_handlers": [],
        "release_notes_head": await asyncio.to_thread(_gently(read_release_notes_head), target) if target else [],
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    profile["usage_guide"] = await _synthesize_usage_guide(brain, profile)

    profiles = load_profiles(data_dir)
    prev = profiles.get(key) or {}
    if prev.get("tested"):
        profile["tested"] = True
        profile["modal_handlers"] = prev.get("modal_handlers") or []
        profile["test_notes"] = prev.get("test_notes") or []
    if prev.get("update_info"):  # 重新建圖不要把更新紀錄洗掉
        profile["update_info"] = prev["update_info"]
        profile["previous_version"] = prev.get("previous_version", "")
    profiles[key] = profile
    save_profiles(profiles, data_dir)

    # 更新快照
    snapshot = load_snapshot(data_dir)
    snapshot[key] = {
        "name": name,
        "launch_target": target,
        "version": str(app_entry.get("version") or profile["version"]),
        "publisher": profile["publisher"],
        "fingerprint": file_fingerprint(target),
        "last_seen": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    save_snapshot(snapshot, data_dir)

    # 同步登記到 app_learning 與 app_knowledge
    try:
        from . import app_learning
        app_learning.register(name, data_dir=data_dir)
        app_learning.register(proc_name, data_dir=data_dir)
    except Exception:
        pass
    try:
        steps = [s.strip() for s in profile["usage_guide"].splitlines() if s.strip()][:8]
        if steps:
            app_knowledge.save_note(
                app=name,
                task="軟體使用說明與功能概覽",
                steps=steps,
                origin="auto_mapper",
                verified=bool(profile.get("tested")),
                data_dir=knowledge_dir,
            )
    except Exception:
        pass

    return {"ok": True, "key": key, "name": name, "process_name": proc_name, "profile": profile, "atlas": atlas_info}


def _resolve_real_uwp_process_name(hwnd: int, host_pid: int, host_proc_name: str) -> str:
    """當頂層視窗為 UWP 宿主 ApplicationFrameHost.exe 時，向下探測 CoreWindow 子視窗取得真實 App 執行檔名。"""
    if (host_proc_name or "").lower() != "applicationframehost.exe" or os.name != "nt" or not hwnd:
        return host_proc_name
    try:
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        real_pids: List[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(ch_hwnd, _):
            cpid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(ch_hwnd, ctypes.byref(cpid))
            if cpid.value and int(cpid.value) != int(host_pid):
                real_pids.append(int(cpid.value))
                return False
            return True

        user32.EnumChildWindows(int(hwnd), _cb, 0)
        if real_pids:
            import psutil
            return psutil.Process(real_pids[0]).name().lower()
    except Exception:
        pass
    return host_proc_name


# ---------------------------------------------------------------- Phase 2：實際測試補全與彈窗學習
def _inspect_app_modal_and_windows_sync(proc_name: str, name_hint: str) -> Dict[str, Any]:
    """檢查目標程式所有頂層視窗，偵測主視窗是否被模態彈窗禁用，並讀取彈窗按鈕。"""
    import uiautomation as auto

    target_windows: List[Dict[str, Any]] = []
    root = auto.GetRootControl()
    proc_low = (proc_name or "").lower()
    hint_low = (name_hint or "").lower()

    for win in root.GetChildren():
        try:
            hwnd = int(win.NativeWindowHandle or 0)
            if not hwnd:
                continue
            title = (win.Name or "").strip()
            pid = int(win.ProcessId or 0)
            wp = ""
            try:
                import psutil
                wp = psutil.Process(pid).name().lower()
                wp = _resolve_real_uwp_process_name(hwnd, pid, wp)
            except Exception:
                pass
            by_proc = bool(proc_low and wp == proc_low)
            if by_proc or (hint_low and hint_low in title.lower()):
                enabled = bool(win.IsEnabled)
                controls = app_atlas._walk_uia(hwnd)
                rect = win.BoundingRectangle
                target_windows.append({
                    "hwnd": hwnd,
                    "title": title,
                    # 只靠標題對上的視窗（例如使用者開的「Zoom 會議筆記.txt」）不一定是這個軟體的：
                    # 收拾時不能拿它的程序來關
                    "matched_by": "process" if by_proc else "title",
                    "process_name": wp or proc_low,
                    "enabled": enabled,
                    "controls": controls,
                    "rect": (rect.left, rect.top, rect.right, rect.bottom) if rect else None,
                })
        except Exception:
            continue

    disabled_wins = [w for w in target_windows if not w["enabled"]]
    enabled_wins = [w for w in target_windows if w["enabled"]]
    return {
        "windows": target_windows,
        "has_modal_block": bool(disabled_wins and enabled_wins),
        "modal_windows": enabled_wins if disabled_wins else [],
        "main_windows": disabled_wins or enabled_wins,
    }


def _norm_label(s: str) -> str:
    return re.sub(r"[\s\.\u2026&_:：()（）\[\]]+", " ", (s or "").lower()).strip()


def _is_safe_dismiss_label(name: str) -> bool:
    n = _norm_label(name)
    return bool(n) and n in {_norm_label(x) for x in _DISMISS_LABELS}


def _modal_risk_reason(modal_win: Dict[str, Any]) -> str:
    """彈窗的標題或文字有更新／安裝／登入／授權／付款／重新啟動…就回傳原因（學習時不碰這種彈窗）。"""
    texts = [str(modal_win.get("title") or "")]
    for c in (modal_win.get("controls") or [])[:200]:
        if isinstance(c, dict):
            texts.append(str(c.get("name") or c.get("Name") or ""))
    hay = " ".join(texts).lower()
    for w in _RISKY_DIALOG_WORDS:
        if (w.isascii() and re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", hay)) or (not w.isascii() and w in hay):
            return w
    return ""


def _try_dismiss_modal_sync(modal_win: Dict[str, Any]) -> Dict[str, Any]:
    """關閉阻擋主視窗的彈窗：只按名稱完全是「關閉／取消／稍後／略過…」的按鈕，或送 Esc 給這個彈窗。
    絕不按 Enter（Enter 會按下預設按鈕，常常就是「同意／立即更新／確定」）；
    彈窗內容跟更新、安裝、登入、授權、付款、重新啟動有關的完全不碰。"""
    import uiautomation as auto

    hwnd = modal_win["hwnd"]
    title = modal_win.get("title") or ""
    risk = _modal_risk_reason(modal_win)
    if risk:
        return {"dismissed": False, "risky": True, "method": f"risky_dialog:{risk}", "modal_title": title}
    ctrl_root = auto.ControlFromHandle(hwnd)
    if ctrl_root is None:
        return {"dismissed": False, "method": "none", "modal_title": title}

    # 1. 找名稱完全符合的「不做事」按鈕
    try:
        stack = [ctrl_root]
        visited = 0
        while stack and visited < 200:
            c = stack.pop()
            visited += 1
            cname = (c.Name or "").strip()
            ctype = getattr(c, "ControlTypeName", "")
            if ctype == "ButtonControl" and _is_safe_dismiss_label(cname):
                try:
                    c.GetInvokePattern().Invoke()
                    time.sleep(0.5)
                    return {"dismissed": True, "method": f"uia_invoke:{cname}", "modal_title": title}
                except Exception:
                    pass
            try:
                stack.extend(reversed(c.GetChildren()))
            except Exception:
                pass
    except Exception:
        pass

    # 2. 只送 Esc（等同按取消），而且只在這個彈窗確實在最前面時才送，免得送到別的視窗
    try:
        import ctypes
        ctrl_root.SetFocus()
        time.sleep(0.2)
        if int(ctypes.windll.user32.GetForegroundWindow() or 0) == int(hwnd):
            auto.SendKeys("{Esc}")
            time.sleep(0.6)
            if not auto.ControlFromHandle(hwnd):
                return {"dismissed": True, "method": "key:Esc", "modal_title": title}
    except Exception:
        pass

    return {"dismissed": False, "method": "unhandled_custom_drawn_modal", "modal_title": title}


def create_desktop_test_sandbox(desktop_dir: Optional[Path] = None) -> Path:
    """在桌面底下建立專屬測試暫存資料夾，供實測存檔使用，測完一次刪除。"""
    from core import runtime_paths
    base = desktop_dir or runtime_paths.desktop_dir()
    sandbox = base / f"Syntra_AppTest_Tmp_{int(time.time())}"
    sandbox.mkdir(parents=True, exist_ok=True)
    return sandbox


class LazyTestSandbox:
    """桌面測試暫存資料夾：真的需要存檔、第一次讀取 .path 時才建立；沒用到就完全不碰桌面。"""

    def __init__(self, desktop_dir: Optional[Path] = None):
        self._desktop_dir = desktop_dir
        self._path: Optional[Path] = None

    @property
    def created(self) -> bool:
        return self._path is not None

    @property
    def path(self) -> Path:
        if self._path is None:
            self._path = create_desktop_test_sandbox(self._desktop_dir)
        return self._path

    def cleanup(self) -> bool:
        """沒建立過就什麼都不做；建立過則一次刪除乾淨。"""
        if self._path is None:
            return True
        return cleanup_desktop_test_sandbox(self._path)


def cleanup_desktop_test_sandbox(sandbox: Optional[Path]) -> bool:
    """測試完畢後一次刪除桌面測試暫存資料夾。"""
    if sandbox is None:
        return False
    try:
        if sandbox.exists():
            shutil.rmtree(sandbox, ignore_errors=True)
        return not sandbox.exists()
    except Exception:
        return False


def is_chat_or_payment_app(app_entry: Dict[str, Any], profile: Optional[Dict[str, Any]] = None) -> bool:
    """動態從掃描到的名稱、檔案描述、說明摘錄判斷是否為聊天／通訊／付款／交易軟體（不寫死清單，英文採單詞邊界）。"""
    parts = [
        str(app_entry.get("name") or ""),
        str(app_entry.get("publisher") or ""),
        os.path.basename(str(app_entry.get("launch_target") or "")),
    ]
    if profile:
        meta = profile.get("metadata") or {}
        parts.extend([
            str(meta.get("FileDescription") or ""),
            str(meta.get("ProductName") or ""),
            str(profile.get("usage_guide") or "")[:400],
        ])
    hay = " ".join(parts).lower()
    for kw in _CHAT_PAY_KEYWORDS:
        if kw.isascii():
            if re.search(rf"\b{re.escape(kw)}\b", hay):
                return True
        elif kw in hay:
            return True
    return False


# ── 會動到系統的程式：自動學習一律跳過，使用者親自指定才學（每步確認） ──
# 判斷全部來自掃描到的事實（路徑、檔名、說明、執行檔要不要管理員權限），不寫死任何軟體清單。
_SYSTEM_TOOL_WORDS = (
    # 驅動／硬體調校
    "driver", "drivers", "firmware", "bios", "uefi", "chipset", "overclock", "overclocking", "gpu tweak",
    "control panel", "control center", "command center", "support assistant", "graphics software",
    "驅動", "驅動程式", "韌體", "晶片組", "超頻", "控制台", "控制中心", "顯示卡設定",
    # Windows 系統管理
    "task manager", "task scheduler", "registry", "regedit", "device manager", "disk management",
    "computer management", "system configuration", "group policy", "services", "event viewer",
    "performance monitor", "resource monitor", "memory diagnostic", "memory diagnostics", "print management",
    "odbc", "iscsi", "defragment", "optimize drives", "disk cleanup", "system restore", "recovery drive",
    "bitlocker", "firewall", "windows security", "defender", "hyper-v", "partition",
    "工作管理員", "工作排程器", "登錄編輯程式", "裝置管理員", "磁碟管理", "電腦管理", "系統設定", "群組原則",
    "事件檢視器", "效能監視器", "資源監視器", "記憶體診斷", "列印管理", "磁碟重組", "磁碟清理", "系統還原",
    "復原磁碟", "防火牆", "防毒", "分割區",
    # 安裝／移除／重置／修復
    "uninstall", "uninstaller", "installer", "setup", "repair", "reset utility", "updater", "update assistant",
    "redistributable", "runtime", "shared framework",
    "解除安裝", "移除程式", "安裝程式", "重置", "修復", "更新程式",
    # 命令列／系統殼層／協助工具（會改變整台電腦的行為）
    "powershell", "command prompt", "terminal", "narrator", "magnifier", "on-screen keyboard", "run dialog",
    "命令提示字元", "終端機", "朗讀程式", "放大鏡", "螢幕小鍵盤",
    # 系統服務、安全性、備份、遠端控制、相容性與原則
    "service", "security", "backup", "remote desktop", "remote assistance", "quick assist", "compatibility",
    "policy", "administrative tools", "windows tools", "build tools", "steps recorder", "audio console",
    "audio control",
    "服務", "安全性", "備份", "遠端桌面", "遠端協助", "快速助手", "相容性", "原則", "系統管理工具",
    "windows 工具", "步驟收錄", "移除",
)
_SYSTEM_EXACT_NAMES = ("run", "執行", "settings", "設定")
_INSTALLER_EXE_RE = re.compile(r"^(unins\d*|uninst\w*|setup\w*|install\w*|\w*installer\w*|\w*updater\w*)$", re.I)
_SYSTEM_EXE_RE = re.compile(r"^(regedit|taskmgr|taskschd|mmc|msconfig|devmgmt|diskmgmt|compmgmt|gpedit|perfmon|resmon|"
                            r"mdsched|cmd|powershell|pwsh|wt|narrator|magnify|osk|cleanmgr|control|services|"
                            r"eventvwr|dfrgui|rstrui|sysdm|systempropertiesadvanced)$", re.I)
# Windows 內建的系統資料夾 Known Folder GUID（System32、SysWOW64、Windows）——是 Windows 常數，不是軟體清單
_SYSTEM_FOLDER_GUIDS = ("{1ac14e77-02e7-4e5d-b744-2eb1ae5198b7}", "{d65231b0-b2f1-4857-a4ce-a8e7c6ea7d27}",
                        "{f38bf404-1d43-42f2-9305-67de0b28fc23}")
_SYSTEM_START_MENU_DIRS = ("administrative tools", "windows tools", "system tools", "windows 系統管理工具",
                           "windows 工具", "系統工具", "accessibility", "協助工具", "windows administrative tools")
_ADMIN_MANIFEST_CACHE: Dict[str, bool] = {}


def _exe_requires_admin(path: str) -> bool:
    """讀執行檔內嵌的 manifest：要求以系統管理員執行的程式，本身就是會改系統的工具。"""
    if not path or not path.lower().endswith(".exe") or not os.path.isfile(path):
        return False
    try:
        key = f"{path}|{os.path.getmtime(path)}"
    except OSError:
        return False
    if key in _ADMIN_MANIFEST_CACHE:
        return _ADMIN_MANIFEST_CACHE[key]
    need = False
    try:
        import win32api
        h = win32api.LoadLibraryEx(path, 0, 0x2)  # LOAD_LIBRARY_AS_DATAFILE：只讀資源，不執行
        try:
            for rid in win32api.EnumResourceNames(h, 24):  # RT_MANIFEST
                data = win32api.LoadResource(h, 24, rid)
                low = bytes(data).lower()
                if b"requireadministrator" in low or b"highestavailable" in low:
                    need = True
                    break
        finally:
            win32api.FreeLibrary(h)
    except Exception:
        need = False
    _ADMIN_MANIFEST_CACHE[key] = need
    return need


def system_tool_reason(app_entry: Dict[str, Any], profile: Optional[Dict[str, Any]] = None) -> str:
    """會動到系統的程式（驅動／硬體控制台、系統管理工具、安裝／移除／重置程式、命令列、協助工具）
    回傳原因；一般軟體回傳空字串。自動學習一律跳過這類程式，等使用者親自指定才學。"""
    name = str(app_entry.get("name") or "")
    target = str(app_entry.get("launch_target") or "")
    low_target = target.lower().replace("/", "\\")
    exe = os.path.splitext(os.path.basename(low_target.rstrip("\\")))[0]
    from core import runtime_paths as _sysp
    windir = str(_sysp.system_root()).lower().rstrip("\\") + "\\"

    if low_target.endswith((".msc", ".cpl", ".msi")):
        return "系統管理主控台或安裝套件"
    # 開始功能表用 Known Folder GUID 表示 System32 等資料夾：換回真實路徑，後面才能讀 manifest
    for g, sub in zip(_SYSTEM_FOLDER_GUIDS, ("System32", "SysWOW64", "")):
        if g in low_target:
            rest = low_target.split(g, 1)[1].lstrip("\\")
            target = os.path.join(windir, sub, rest) if sub else os.path.join(windir, rest)
            low_target = target.lower()
            exe = os.path.splitext(os.path.basename(low_target))[0]
            break
    # 注意：只放在 Windows 資料夾不算（檔案總管、記事本也在那裡），要再看檔名／說明／是否要求管理員
    if "windows.immersivecontrolpanel" in low_target or name.strip().lower() in _SYSTEM_EXACT_NAMES:
        return "Windows 設定或系統對話框"
    if any(f"\\{d}\\" in low_target for d in _SYSTEM_START_MENU_DIRS):
        return "開始功能表的系統管理／協助工具"
    if "\\package cache\\" in low_target:
        return "安裝程式快取（執行會重新安裝或移除）"
    if exe and _INSTALLER_EXE_RE.match(exe):
        return "安裝／移除／更新程式"
    if exe and _SYSTEM_EXE_RE.match(exe):
        return "Windows 系統管理工具"

    parts = [name, str(app_entry.get("publisher") or ""), exe]
    if profile:
        meta = profile.get("metadata") or {}
        parts += [str(meta.get("FileDescription") or ""), str(meta.get("ProductName") or "")]
    hay = " ".join(parts).lower()
    # Store／系統元件的套件識別碼（例如 Microsoft.WindowsTerminal）常把字黏在一起，另外比對去掉空白的版本
    aumid = low_target.split("appsfolder\\", 1)[1] if "appsfolder\\" in low_target else ""
    aumid = re.sub(r"[^a-z0-9]", "", aumid)
    for kw in _SYSTEM_TOOL_WORDS:
        if kw.isascii():
            if re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", hay):
                return f"名稱或說明顯示是系統／驅動類工具（{kw}）"
            flat = re.sub(r"[^a-z0-9]", "", kw)
            if aumid and len(flat) >= 6 and flat in aumid:
                return f"系統元件套件（{kw}）"
        elif kw in hay:
            return f"名稱或說明顯示是系統／驅動類工具（{kw}）"
    if _exe_requires_admin(target):
        return "執行檔要求系統管理員權限"
    return ""


def is_system_tool_app(app_entry: Dict[str, Any], profile: Optional[Dict[str, Any]] = None) -> bool:
    return bool(system_tool_reason(app_entry, profile))


# ── 遊戲：通常不會交給 AI 玩，AI 模擬操作還可能被反作弊判定 → 不自動學，使用者要用時先問 ──
# 判斷依據：Windows 自己偵測到的遊戲清單（Game Bar 的 GameConfigStore）、遊戲平台的啟動網址與遊戲庫資料夾。
_GAME_URL_SCHEMES = ("steam://", "com.epicgames.launcher://", "uplay://", "origin://", "battlenet://", "goggalaxy://")
_GAME_PATH_MARKS = ("\\steamapps\\", "\\epic games\\", "\\xboxgames\\", "\\gog galaxy\\games\\")
_GAME_WORDS = ("game", "games", "gaming", "遊戲", "anti-cheat", "anticheat", "反作弊")
_GAME_ROOT_CACHE: Dict[str, Any] = {"ts": 0.0, "roots": [], "exes": []}


def _generic_dirs() -> set:
    env = os.environ
    vals = [env.get(k, "") for k in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData", "USERPROFILE",
                                      "APPDATA", "LOCALAPPDATA", "PUBLIC", "WINDIR")]
    prof = env.get("USERPROFILE", "")
    vals += [os.path.join(prof, d) for d in ("Documents", "Desktop", "Downloads", "AppData")] if prof else []
    vals += [os.path.dirname(prof)] if prof else []
    return {os.path.normcase(os.path.normpath(v)) for v in vals if v}


def _windows_detected_games() -> Tuple[List[str], List[str]]:
    """Windows Game Bar 偵測到的遊戲執行檔，以及它們的安裝根目錄（快取 10 分鐘）。"""
    now = time.time()
    if now - _GAME_ROOT_CACHE["ts"] < 600:
        return _GAME_ROOT_CACHE["roots"], _GAME_ROOT_CACHE["exes"]
    exes: List[str] = []
    try:
        import winreg
        base = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"System\GameConfigStore\Children")
        i = 0
        while i < 5000:
            try:
                sub = winreg.EnumKey(base, i)
            except OSError:
                break
            i += 1
            try:
                with winreg.OpenKey(base, sub) as k:
                    v = str(winreg.QueryValueEx(k, "MatchedExeFullPath")[0] or "")
                if v:
                    exes.append(os.path.normcase(os.path.normpath(v)))
            except OSError:
                continue
    except Exception:
        exes = []
    generic = _generic_dirs()
    roots: List[str] = []
    for exe in set(exes):
        d = os.path.dirname(exe)
        chain = []
        while d and os.path.dirname(d) != d:
            chain.append(d)
            d = os.path.dirname(d)
        # 由上往下找第一層「不是通用資料夾」的目錄（Program Files、使用者資料夾、遊戲庫 steamapps 都跳過）
        for c in reversed(chain):
            leaf = os.path.basename(c).lower()
            if c in generic or leaf in ("steamapps", "common", "steamlibrary", "games", "game"):
                continue
            roots.append(c)
            break
    _GAME_ROOT_CACHE.update(ts=now, roots=sorted(set(roots)), exes=sorted(set(exes)))
    return _GAME_ROOT_CACHE["roots"], _GAME_ROOT_CACHE["exes"]


# ── 用「特徵」認遊戲／遊戲平台，不靠名稱清單（名稱清單永遠列不完） ──
# 資料夾裡有這些東西＝遊戲：反作弊、遊戲平台的 SDK、遊戲引擎的執行階段
_GAME_DIR_FILE_MARKS = ("steam_api.dll", "steam_api64.dll", "steamclient.dll", "steamclient64.dll",
                        "eossdk-win64-shipping.dll", "eossdk-win32-shipping.dll", "galaxy.dll", "galaxy64.dll",
                        "unityplayer.dll", "gameassembly.dll", "easyanticheat_setup.exe", "start_protected_game.exe",
                        "battleye", "easyanticheat", "beservice.exe", "socialclubhelper.exe", "playgtav.exe")
_GAME_DIR_SUBDIR_MARKS = ("easyanticheat", "battleye", "_commonredist", "engine\\binaries", "mono\\etc",
                          "data\\streamingassets")
# 這些網址協定是遊戲平台註冊的；登錄檔裡「誰負責開這種網址」＝遊戲平台主程式
_GAME_PROTOCOLS = ("steam", "com.epicgames.launcher", "uplay", "origin", "origin2", "link2ea", "battlenet",
                   "goggalaxy", "rockstar", "riotclient", "roblox", "roblox-player", "minecraft", "hoyoplay",
                   "itch-io", "amazon-games", "eadesktop")
_DIR_MARK_CACHE: Dict[str, Tuple[float, str]] = {}
_LAUNCHER_CACHE: Dict[str, Any] = {"ts": 0.0, "exes": [], "dirs": [], "steam_roots": []}


def _dir_game_marks(d: str) -> str:
    """看程式所在資料夾（和上一層）有沒有反作弊、遊戲平台 SDK、遊戲引擎的檔案（快取 1 小時）。"""
    d = os.path.normcase(os.path.normpath(d or ""))
    if not d or d in _generic_dirs() or _is_shared_dir(d):
        return ""
    now = time.time()
    hit = _DIR_MARK_CACHE.get(d)
    if hit and now - hit[0] < 3600:
        return hit[1]
    found = ""
    for base in (d, os.path.dirname(d)):
        if not base or base in _generic_dirs() or _is_shared_dir(base):
            continue
        try:
            names = {n.lower() for n in os.listdir(base)[:4000]}
        except Exception:
            continue
        m = next((x for x in _GAME_DIR_FILE_MARKS if x in names), "")
        if not m:
            m = next((x for x in _GAME_DIR_SUBDIR_MARKS if os.path.isdir(os.path.join(base, x))), "")
        if not m and any(n.endswith(".pak") or n.endswith(".bundle") for n in list(names)[:4000]) \
                and any(n.endswith("_data") or n == "content" for n in names):
            m = "遊戲資源包"
        if m:
            found = m
            break
    _DIR_MARK_CACHE[d] = (now, found)
    return found


def _game_launchers() -> Tuple[List[str], List[str], List[str]]:
    """登錄檔裡註冊遊戲平台網址協定的程式（＝遊戲平台主程式）、它們的資料夾，以及 Steam 遊戲的安裝位置。"""
    now = time.time()
    if now - _LAUNCHER_CACHE["ts"] < 600:
        return _LAUNCHER_CACHE["exes"], _LAUNCHER_CACHE["dirs"], _LAUNCHER_CACHE["steam_roots"]
    exes, dirs, roots = [], [], []
    try:
        import winreg
        for proto in _GAME_PROTOCOLS:
            for hive in (winreg.HKEY_CLASSES_ROOT, winreg.HKEY_CURRENT_USER):
                sub = proto + r"\shell\open\command" if hive == winreg.HKEY_CLASSES_ROOT \
                    else "Software\\Classes\\" + proto + r"\shell\open\command"
                try:
                    with winreg.OpenKey(hive, sub) as k:
                        cmd = str(winreg.QueryValueEx(k, "")[0] or "")
                except OSError:
                    continue
                m = re.match(r'\s*"([^"]+\.exe)"|\s*(\S+\.exe)', cmd, re.I)
                exe = (m.group(1) or m.group(2)) if m else ""
                if exe:
                    exe = os.path.normcase(os.path.normpath(os.path.expandvars(exe)))
                    exes.append(exe)
                    dd = os.path.dirname(exe)
                    if dd and dd not in _generic_dirs() and not _is_shared_dir(dd):
                        dirs.append(dd)
        for hive, path in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                           (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                           (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall")):
            try:
                base = winreg.OpenKey(hive, path)
            except OSError:
                continue
            i = 0
            while i < 5000:
                try:
                    name = winreg.EnumKey(base, i)
                except OSError:
                    break
                i += 1
                if not re.match(r"(?i)steam app \d+$", name):
                    continue
                try:
                    with winreg.OpenKey(base, name) as k:
                        loc = str(winreg.QueryValueEx(k, "InstallLocation")[0] or "")
                    if loc:
                        roots.append(os.path.normcase(os.path.normpath(loc)))
                except OSError:
                    continue
    except Exception:
        pass
    _LAUNCHER_CACHE.update(ts=now, exes=sorted(set(exes)), dirs=sorted(set(dirs)), steam_roots=sorted(set(roots)))
    return _LAUNCHER_CACHE["exes"], _LAUNCHER_CACHE["dirs"], _LAUNCHER_CACHE["steam_roots"]


def _url_shortcut_target(path: str) -> str:
    """.url 網址捷徑裡真正的網址（例如 steam://rungameid/271590）。"""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f.read(8192).splitlines():
                if line.strip().lower().startswith("url="):
                    return line.split("=", 1)[1].strip()
    except Exception:
        pass
    return ""


def game_reason(app_entry: Dict[str, Any], profile: Optional[Dict[str, Any]] = None) -> str:
    """遊戲或遊戲平台回傳原因；其他程式回傳空字串。"""
    target = str(app_entry.get("launch_target") or "")
    low = target.lower().replace("/", "\\")
    if any(s in target.lower() for s in _GAME_URL_SCHEMES):
        return "遊戲平台的遊戲"
    # .url 網址捷徑：裡面不是一般網頁（http/https）就是遊戲平台或其他程式的協定
    for p in (target, str(app_entry.get("shortcut_path") or "")):
        if p.lower().endswith(".url"):
            url = _url_shortcut_target(p).lower()
            if url and not url.startswith(("http://", "https://")):
                return "遊戲平台的捷徑（" + url.split(":", 1)[0] + "://）"
    if target and not low.startswith("shell:") and os.path.isabs(target):
        norm = os.path.normcase(os.path.normpath(target))
        l_exes, l_dirs, s_roots = _game_launchers()
        if norm in l_exes or any(norm.startswith(d + os.sep) for d in l_dirs):
            return "遊戲平台（有註冊遊戲平台的網址協定）"
        if any(norm.startswith(r + os.sep) for r in s_roots):
            return "Steam 安裝的遊戲"
        mark = _dir_game_marks(os.path.dirname(norm))
        if mark:
            return f"資料夾裡有遊戲／反作弊的檔案（{mark}）"
    if any(mk in low for mk in _GAME_PATH_MARKS) or low.endswith("!game"):
        return "遊戲庫裡的遊戲"
    if target and not low.startswith("shell:"):
        norm = os.path.normcase(os.path.normpath(target))
        roots, exes = _windows_detected_games()
        if norm in exes or any(norm.startswith(r + os.sep) for r in roots):
            return "Windows 偵測到的遊戲"
        tdir = os.path.dirname(norm)
        if tdir and tdir not in _generic_dirs() and any(e.startswith(tdir + os.sep) for e in exes):
            return "遊戲平台（裡面裝了遊戲）"
    # 路徑上的資料夾名稱（例如開始功能表的「Riot Games」資料夾、D:\\download_game）也算
    parts = [str(app_entry.get("name") or ""), str(app_entry.get("publisher") or ""), low,
             str(app_entry.get("shortcut_path") or "").lower()]   # 捷徑所在資料夾（例如「Rockstar Games」）也算
    if profile:
        meta = profile.get("metadata") or {}
        parts += [str(meta.get("FileDescription") or ""), str(meta.get("ProductName") or ""),
                  str(meta.get("CompanyName") or "")]
    hay = " ".join(parts).lower()
    aumid = re.sub(r"[^a-z0-9]", "", low.split("appsfolder\\", 1)[1]) if "appsfolder\\" in low else ""
    if aumid and ("gaming" in aumid or aumid.endswith("game")):
        return "遊戲平台的 Store App"
    for w in _GAME_WORDS:
        if (w.isascii() and re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", hay)) or (not w.isascii() and w in hay):
            return f"名稱或發行商顯示是遊戲（{w}）"
    return ""


# ── Syntra 自己：任何自動學習、AI 做事都不准打開自己（會多開一份、搶畫面，甚至反覆開自己） ──
_SELF_NAME_RE = re.compile(r"syntra|星樞|syntrahub", re.I)
_SELF_EXE_STEMS = {"syntra", "tray_launcher", "desktop_app", "syntra_headless", "syntra_silent_launcher"}


def _self_dirs() -> List[str]:
    dirs = [Path(__file__).resolve().parent.parent]
    try:
        from core import runtime_paths as _rp
        dirs.append(Path(_rp.runtime_base_dir()))
    except Exception:
        pass
    for env in ("APPDATA", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            dirs.append(Path(base) / "SyntraHub")
    out = []
    for d in dirs:
        try:
            out.append(os.path.normcase(str(d.resolve())))
        except Exception:
            continue
    return sorted(set(out))


def is_self_app(app_entry: Dict[str, Any]) -> bool:
    """這個程式是不是 Syntra 自己（安裝目錄、程式資料夾、啟動捷徑、名稱）。"""
    name = str(app_entry.get("name") or "")
    target = str(app_entry.get("launch_target") or "")
    if _SELF_NAME_RE.search(name) or _SELF_NAME_RE.search(os.path.basename(target)):
        return True
    stem = os.path.splitext(os.path.basename(target.rstrip("\\/")))[0].lower()
    if stem in _SELF_EXE_STEMS:
        return True
    if target and os.path.isabs(target):  # 只有完整路徑才比對資料夾；「chrome」這種名稱不能當成相對路徑
        try:
            norm = os.path.normcase(os.path.abspath(target))
        except Exception:
            return False
        if any(norm == d or norm.startswith(d + os.sep) for d in _self_dirs()):
            return True
    return False


def protected_app_reason(app_entry: Dict[str, Any], profile: Optional[Dict[str, Any]] = None) -> str:
    """要先避開、等使用者決定的程式：會動系統的程式＋遊戲。"""
    return system_tool_reason(app_entry, profile) or game_reason(app_entry, profile)


_INSTALLER_REASON_WORDS = ("安裝", "移除", "uninstall", "installer", "setup", "repair", "reset", "updater",
                           "update assistant", "redistributable", "重置", "修復", "更新程式")
# 預設不自動學的軟體類別 → 設定 → 應用程式裡的開關（permissions.apps.<key>），使用者同意才學
LEARN_FLAGS = {"games": "games_learn", "anticheat": "games_anticheat_learn", "system": "system_tools_auto_learn",
               "installer": "installers_learn", "sensitive": "chat_pay_learn"}
_LEARN_FLAG_CACHE: Dict[str, Any] = {"ts": 0.0, "apps": {}}


def _learn_flag(kind: str) -> bool:
    """使用者有沒有同意自動學這一類。快取 30 秒，免得每次都讀設定檔；存檔後會清掉。"""
    now = time.time()
    if now - _LEARN_FLAG_CACHE["ts"] >= 30:
        try:
            from .settings_manager import SettingsManager
            apps = ((SettingsManager().get_raw() or {}).get("permissions") or {}).get("apps") or {}
        except Exception:
            apps = {}
        _LEARN_FLAG_CACHE.update(ts=now, apps=apps)
    return bool(_LEARN_FLAG_CACHE["apps"].get(LEARN_FLAGS[kind]))


def reset_learn_flags() -> None:
    _LEARN_FLAG_CACHE["ts"] = 0.0


def system_auto_learn_enabled() -> bool:
    return _learn_flag("system")


_ANTI_CHEAT_MARKS = ("easyanticheat", "battleye", "anticheat", "anti-cheat", "start_protected_game", "vgc", "vanguard",
                     "gameguard", "xigncode", "faceit", "punkbuster")


def game_learn_enabled() -> bool:
    return _learn_flag("games")


def has_anti_cheat(app_entry: Dict[str, Any]) -> bool:
    """有反作弊的遊戲：AI 操作可能讓帳號被停權，就算開了「允許學習遊戲」也不自動學。看不到安裝位置的當作有。"""
    exe = str(app_entry.get("launch_target") or "").strip().strip('"')
    if not (os.path.isabs(exe) and exe.lower().endswith(".exe")):
        return True
    d = os.path.dirname(os.path.normpath(exe))
    for _ in range(4):          # 反作弊常放在遊戲根目錄，執行檔在好幾層底下
        if not d or d == os.path.dirname(d) or os.path.normcase(d) in _generic_dirs() or _is_shared_dir(os.path.normcase(d)):
            break
        try:
            names = [n.lower() for n in os.listdir(d)[:4000]]
        except OSError:
            return True
        if any(m in n for n in names for m in _ANTI_CHEAT_MARKS if m != "vgc") or "vgc.exe" in names:
            return True
        d = os.path.dirname(d)
    return False


def game_learn_ok(app_entry: Dict[str, Any]) -> bool:
    if not game_learn_enabled():
        return False
    return _learn_flag("anticheat") or not has_anti_cheat(app_entry)


def is_installer_like_reason(reason: str) -> bool:
    """安裝／移除／修復／重置類：打開就可能改動整台電腦，要使用者另外同意才自動開。"""
    low = (reason or "").lower()
    return "安裝程式快取" in low or any(w in low for w in _INSTALLER_REASON_WORDS)


def learn_block_kind(app_entry: Dict[str, Any], profile: Optional[Dict[str, Any]] = None) -> str:
    """這個軟體因為哪一類還沒經過使用者同意而不自動學（LEARN_FLAGS 的鍵）；可以學就回空字串。"""
    if game_reason(app_entry, profile):
        if not game_learn_enabled():
            return "games"
        return "" if game_learn_ok(app_entry) else "anticheat"
    reason = system_tool_reason(app_entry, profile)
    if reason:
        if is_installer_like_reason(reason) or \
                is_installer_like_reason(os.path.basename(str(app_entry.get("launch_target") or ""))):
            return "" if _learn_flag("installer") else "installer"
        return "" if system_auto_learn_enabled() else "system"
    if is_chat_or_payment_app(app_entry, profile) and not _learn_flag("sensitive"):
        return "sensitive"
    return ""


def system_tool_auto_learn_blocked(app_entry: Dict[str, Any], profile: Optional[Dict[str, Any]] = None) -> bool:
    """會動系統的程式與遊戲能不能自動學：預設不行，使用者在設定同意那一類之後可以。"""
    return learn_block_kind(app_entry, profile) not in ("", "sensitive")


def _auto_learn_blocked(app_entry: Dict[str, Any], profile: Optional[Dict[str, Any]] = None) -> bool:
    """背景／批次自動學習要避開的：Syntra 自己＋使用者還沒同意的類別。"""
    return is_self_app(app_entry) or bool(learn_block_kind(app_entry, profile))


def load_test_queue(data_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    p = (data_dir / "test_queue.json") if data_dir else _QUEUE_FILE
    data = _load_json(p, [])
    return data if isinstance(data, list) else []


def save_test_queue(queue: List[Dict[str, Any]], data_dir: Optional[Path] = None) -> None:
    p = (data_dir / "test_queue.json") if data_dir else _QUEUE_FILE
    _save_json(p, queue)


def has_pending_test_queue(data_dir: Optional[Path] = None) -> int:
    return len(load_test_queue(data_dir))


def enqueue_test_targets(targets: List[Dict[str, Any]], data_dir: Optional[Path] = None, front: bool = False) -> List[Dict[str, Any]]:
    q = load_test_queue(data_dir)
    by_key = {item.get("key"): item for item in q if item.get("key")}
    if front:
        new_items = [t for t in targets if t.get("key") and not _auto_learn_blocked(t)]
        rest = [item for item in q if item.get("key") not in {x.get("key") for x in new_items}]
        merged = new_items + rest
    else:
        merged = list(q)
        for t in targets:
            k = t.get("key")
            if k and k not in by_key and not _auto_learn_blocked(t):
                merged.append(t)
                by_key[k] = t
    save_test_queue(merged, data_dir)
    return merged


APP_RESCAN_INTERVAL_SEC = 30 * 60  # 讀不到安裝變動指紋時（非 Windows 等）的備援：最多 30 分鐘才重掃一次

_INSTALL_REG_ROOTS = (
    ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ("HKLM", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
    ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
    ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\App Paths"),
    ("HKCU", r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"),
)


def install_change_signature() -> str:
    """不掃硬碟就知道「有沒有軟體被安裝、移除或更新」：只讀登錄檔各軟體項目的最後修改時間，
    加上開始功能表／桌面資料夾本身的修改時間（新增或刪除捷徑會改變它）。沒變就完全不重掃。"""
    import hashlib
    parts: List[str] = []
    try:
        import winreg
        hives = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}
        for hive, path in _INSTALL_REG_ROOTS:
            try:
                root = winreg.OpenKey(hives[hive], path)
            except OSError:
                continue
            with root:
                n_sub = winreg.QueryInfoKey(root)[0]
                parts.append(f"{hive}\\{path}#{n_sub}")
                for i in range(n_sub):
                    try:
                        name = winreg.EnumKey(root, i)
                        with winreg.OpenKey(root, name) as sub:
                            parts.append(f"{name}={winreg.QueryInfoKey(sub)[2]}")
                    except OSError:
                        continue
    except Exception:
        return ""
    dirs = [
        os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"),
        os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs"),
    ]
    for d in dirs:
        try:
            parts.append(f"{d}={os.stat(d).st_mtime_ns}")
            with os.scandir(d) as it:   # 只看第一層資料夾本身，不往下走
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        parts.append(f"{e.name}={e.stat(follow_symlinks=False).st_mtime_ns}")
        except OSError:
            continue
    for d in (os.path.join(os.path.expanduser("~"), "Desktop"), os.path.expandvars(r"%PUBLIC%\Desktop")):
        try:
            parts.append(f"{d}={os.stat(d).st_mtime_ns}")
        except OSError:
            continue
    return hashlib.sha1("\n".join(parts).encode("utf-8", "replace")).hexdigest() if parts else ""


def _needs_version_scan_ask(state: Dict[str, Any]) -> bool:
    app_ver = _current_syntra_version()
    return bool(app_ver) and state.get("mapped_version") != app_ver \
        and state.get("all_scan_asked_for") != _version_tag(app_ver)

NO_MODEL_MESSAGE = "還沒有接任何模型，先不學軟體；到「設定 → API」接好任一個雲端或本機模型後會自動開始。"


def model_ready(brain) -> bool:
    """學軟體要靠模型寫說明、判斷按鈕用途；沒接模型就先不學，免得存下沒有 AI 整理的半成品、又白白操作電腦。
    拿不到判斷依據（例如沒有 api_manager）時不擋。"""
    am = getattr(brain, "api_manager", None) if brain is not None else None
    fn = getattr(am, "has_usable_model", None)
    if not callable(fn):
        return True
    try:
        return bool(fn())
    except Exception:
        return True


MODEL_BROKEN_MESSAGE = "已設定的模型實際測試連不上（Key 錯、額度用完或本機模型沒開），先不學軟體；修好後會自動開始。"
_MODEL_CHECK: Dict[str, Any] = {"sig": "", "ok": None, "ts": 0.0}
_MODEL_OK_TTL = 6 * 3600.0     # 測通過：6 小時內不重測（每輪對話都會檢查，不能每次都打 API）
_MODEL_FAIL_TTL = 600.0        # 測失敗：10 分鐘後再試；改了 API 設定則立刻重測


def _model_config_signature(am) -> str:
    """設定一改（新增、換 Key、停用）就不同；Key 只取雜湊，不留原文。"""
    import hashlib
    parts = []
    for p in getattr(am, "providers", []) or []:
        if not p.get("enabled", True):
            continue
        key_h = hashlib.sha256(str(p.get("api_key") or "").strip().encode("utf-8")).hexdigest()[:12]
        parts.append(f"{p.get('id')}|{p.get('base_url')}|{key_h}|{','.join(map(str, p.get('models') or []))}")
    return hashlib.sha256("|".join(sorted(parts)).encode("utf-8")).hexdigest()


def _local_get(base_url: str, path: str, timeout: float = 2.5) -> Optional[Dict[str, Any]]:
    from . import local_model_profile as lmp
    return lmp._get_json(f"{lmp._ollama_root(base_url)}{path}", timeout)


def _local_model_listed(provider: Dict[str, Any]) -> bool:
    """本機模型只問「服務有沒有開、模型在不在」，不送對話：一送對話就會把整個模型（常常 5～20 GB）
    載進記憶體。以前每次開 Syntra 都會這樣，使用者什麼都沒做，記憶體就被吃到九成。"""
    data = _local_get(str(provider.get("base_url") or ""), "/v1/models")
    have = {str(m.get("id") or "") for m in (data or {}).get("data") or [] if isinstance(m, dict)}
    want = [str(m) for m in provider.get("models") or []]
    return bool(have) and (not want or any(m in have or f"{m}:latest" in have for m in want))


def _enabled_providers(brain) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """（雲端, 本機）兩份啟用中的服務商。"""
    from .api_manager import is_local_endpoint
    am = getattr(brain, "api_manager", None) if brain is not None else None
    cloud, local = [], []
    for p in getattr(am, "providers", []) or []:
        if not p.get("enabled", True):
            continue
        if is_local_endpoint(p.get("base_url", "")):
            local.append(p)
        elif str(p.get("api_key") or "").strip():
            cloud.append(p)
    return cloud, local


def _local_model_wont_fit(brain) -> str:
    """只接了本機模型、它還沒載入、而且剩下的記憶體放不下時，背景工作先不要叫醒它。回傳原因，空字串＝可以。"""
    try:
        import psutil
        cloud, local = _enabled_providers(brain)
        if cloud or not local:
            return ""
        sizes = []
        for p in local:
            names = {str(m) for m in p.get("models") or []}
            base = str(p.get("base_url") or "")
            hit = lambda m: {str(m.get("name") or ""), str(m.get("model") or "")} & names   # noqa: E731
            if any(hit(m) for m in (_local_get(base, "/api/ps") or {}).get("models") or []):
                return ""      # 使用者自己已經在用，不會再多吃
            sizes += [int(m.get("size") or 0) for m in (_local_get(base, "/api/tags") or {}).get("models") or [] if hit(m)]
        sizes = [s for s in sizes if s]
        if sizes and psutil.virtual_memory().available < min(sizes) * 1.2 + 2 * 1024 ** 3:
            return "剩下的記憶體放不下本機模型，等空出來再學。"
    except Exception:
        pass
    return ""


async def ensure_model_working(brain, timeout: float = 45.0) -> bool:
    """有設定還不夠：雲端模型實際送一次請求，有回應才算接好；本機模型只確認服務有開、模型還在。結果依設定快取。"""
    if not model_ready(brain):
        return False
    am = getattr(brain, "api_manager", None) if brain is not None else None
    tester = getattr(am, "test_connection", None)
    if not callable(tester):
        return True  # 沒辦法實測就不擋（與 model_ready 一致）
    sig = _model_config_signature(am)
    now = time.time()
    if _MODEL_CHECK["sig"] == sig and _MODEL_CHECK["ok"] is not None:
        ttl = _MODEL_OK_TTL if _MODEL_CHECK["ok"] else _MODEL_FAIL_TTL
        if now - float(_MODEL_CHECK["ts"]) < ttl:
            return bool(_MODEL_CHECK["ok"])
    cloud, local = _enabled_providers(brain)
    ok = False
    for p in local:
        if await asyncio.to_thread(_local_model_listed, p):
            ok = True
            break
    for p in ([] if ok else cloud):
        try:
            res = await asyncio.wait_for(tester(p["id"]), timeout=timeout)
            if isinstance(res, dict) and res.get("ok"):
                ok = True
                break
        except Exception as e:  # noqa: BLE001
            logger.debug("模型實測失敗 %s：%s", p.get("id"), e)
    _MODEL_CHECK.update(sig=sig, ok=ok, ts=time.time())
    return ok


def _is_user_using_computer(brain, strict: bool = True) -> bool:
    """檢查使用者是否正在用電腦（有操作、看影片、打遊戲），若是則讓出控制權給使用者優先。
    strict=False 用於使用者當下親自要求的單一軟體：只看緊急停止／遊戲／影片／免打擾，不因剛動過滑鼠就暫停。
    使用者按了「停止學習」也算（所有學習檢查點都經過這裡，不論 strict）。"""
    if _LEARN_STOP.is_set():
        return True
    desk = getattr(brain, "desktop", None) if brain else None
    sec = getattr(brain, "security_guard", None) if brain else None
    if sec is not None and getattr(sec, "emergency_stop_triggered", False) is True:
        return True
    if desk is None:
        return False
    try:
        if desk.hard_block_reason():
            return True
        if not strict:
            return False
        cg = getattr(desk, "context_guard", None)
        if cg is not None:
            can_use, _, _ = cg.can_take_foreground_control()
            return not can_use
    except Exception:
        pass
    return False


_OVERFLOW_CUES = ("...", "…", "更多", "more", "選項", "options", "進階", "advanced", "工具", "tools", "檢視", "view", "檔案", "file", "編輯", "edit", "說明", "help", "設定", "settings")


def _deep_explore_ui_and_hidden_features_sync(
    hwnd: int,
    proc_name: str,
    atlas_dir: Optional[Path] = None,
    brain=None,
    max_targets: int = 12,
    strict_yield: bool = True,
) -> Dict[str, int]:
    """
    安全深度探索軟體的頂層選單、分頁、SplitButton 與折疊／更多（...）按鈕，
    挖出原本折疊在選單深處的隱藏功能、按鈕說明與快捷鍵（避開傳送/付款/刪除/關閉；使用者一操作立即讓出）。
    """
    import uiautomation as auto

    kw = dict(atlas_dir=atlas_dir, brain=brain, max_targets=max_targets, strict_yield=strict_yield)
    init_ctx = getattr(auto, "UIAutomationInitializerInThread", None)
    if init_ctx is not None:
        with init_ctx():
            return _deep_explore_ui_impl(auto, hwnd, proc_name, **kw)
    return _deep_explore_ui_impl(auto, hwnd, proc_name, **kw)


def _deep_explore_ui_impl(
    auto: Any,
    hwnd: int,
    proc_name: str,
    atlas_dir: Optional[Path] = None,
    brain=None,
    max_targets: int = 12,
    strict_yield: bool = True,
) -> Dict[str, int]:
    root = auto.ControlFromHandle(int(hwnd))
    if root is None:
        return {"explored": 0, "hidden_added": 0, "interrupted": False}
    explored = 0
    hidden_added = 0
    interrupted = False
    try:
        stack = [(root, 0)]
        targets: List[Tuple[str, Any]] = []
        visited = 0
        while stack and visited < 320 and len(targets) < max_targets + 4:
            ctrl, depth = stack.pop()
            visited += 1
            try:
                ctype = ctrl.ControlTypeName
                cname = (ctrl.Name or "").strip()
                low = cname.lower()
                if cname and len(cname) <= 45 and not _has_unsafe_word(cname):
                    # 只收「本身就是展開／收合」的控制項與分頁；一般按鈕、選單指令一律不碰
                    # （以前沒有展開功能的就直接 Invoke／Click，等於真的執行了選單指令）
                    has_expand = False
                    try:
                        has_expand = ctrl.GetExpandCollapsePattern() is not None
                    except Exception:
                        has_expand = False
                    if ctype == "TabItemControl":
                        targets.append(("tab_switch", ctrl))
                    elif has_expand and ctype in ("MenuItemControl", "SplitButtonControl", "ButtonControl",
                                                  "MenuBarControl", "TreeItemControl"):
                        targets.append(("menu_expand" if ctype == "MenuItemControl" else "overflow_expand", ctrl))
                if depth < 5:
                    for ch in reversed(ctrl.GetChildren()):
                        stack.append((ch, depth + 1))
            except Exception:
                continue

        # 記下原本選中的分頁，探索完切回去（不留下「分頁被換掉」的痕跡）
        original_tabs = []
        for origin_tag, item in targets:
            if origin_tag == "tab_switch":
                try:
                    if item.GetSelectionItemPattern().IsSelected:
                        original_tabs.append(item)
                except Exception:
                    pass
        for origin_tag, item in targets[:max_targets]:
            if _LEARN_STOP.is_set() or (brain is not None and _is_user_using_computer(brain, strict=strict_yield)):
                interrupted = True
                break
            try:
                expanded_via_pattern = False
                if origin_tag == "tab_switch":
                    try:
                        item.GetSelectionItemPattern().Select()
                    except Exception:
                        continue
                else:
                    try:
                        ep = item.GetExpandCollapsePattern()
                        if ep is None:
                            continue
                        ep.Expand()
                        expanded_via_pattern = True
                    except Exception:
                        continue
                time.sleep(0.30)
                learn_res = app_atlas.learn_window(
                    hwnd, proc_name, "", data_dir=atlas_dir, origin_tag=origin_tag
                )
                hidden_added += int(learn_res.get("added") or 0)
                explored += 1
                if expanded_via_pattern:
                    try:
                        ep = item.GetExpandCollapsePattern()
                        if ep is not None:
                            ep.Collapse()
                    except Exception:
                        pass
            except Exception:
                continue
        # 不再對「目前最前面的視窗」送 Esc（可能送到使用者的視窗）；展開的都已各自收合，分頁切回原本那頁
        for tab in original_tabs:
            try:
                tab.GetSelectionItemPattern().Select()
            except Exception:
                pass
    except Exception:
        pass
    return {"explored": explored, "hidden_added": hidden_added, "interrupted": interrupted}


def _explore_top_menus_and_tabs_sync(hwnd: int, proc_name: str, atlas_dir: Optional[Path] = None) -> int:
    """向後相容包裝：安全遍歷軟體頂層選單、分頁與隱藏折疊控制項。"""
    res = _deep_explore_ui_and_hidden_features_sync(hwnd, proc_name, atlas_dir=atlas_dir)
    return int(res.get("explored") or 0)


_IDLE_WORKER_STATE = {"busy": False}


# ---------------------------------------------------------------- 學習途中停止
# 使用者按「停止學習」：正在跑的學習（建圖、實測、按鈕學習）在下一個檢查點就收手並收拾桌面；
# 同時記下「自動學習已暫停」，閒置排程與開機偵測都不再自己開始，直到使用者按「繼續」。
_LEARN_STOP = threading.Event()
_LEARN_LOCK = threading.Lock()
_LEARN_ACTIVE: Dict[str, Any] = {"count": 0, "what": "", "since": 0.0, "key": "", "name": "", "step": "",
                                  "step_ts": 0.0}
_LEARN_WAIT: Dict[str, Any] = {"reason": "", "ts": 0.0}
_ACTIVE_TRACKER: Dict[str, Any] = {"t": None}             # 正在實測的軟體：開起來後降優先順序用   # 背景實測上次為什麼沒開始（給 AI 活動監控顯示）


def _set_learn_step(text: str) -> None:
    """目前這一步在做什麼（AI 活動監控即時顯示，例如「啟動中」「讀取介面元件」）。"""
    with _LEARN_LOCK:
        _LEARN_ACTIVE["step"] = str(text or "")
        _LEARN_ACTIVE["step_ts"] = time.time()


def _learning_wait_text(data_dir: Optional[Path] = None) -> str:
    """沒在學、但還有軟體排隊時，說明它在等什麼。"""
    try:
        if auto_learning_paused(data_dir) or not has_pending_test_queue(data_dir):
            return ""
        wait = _learn_idle_wait()
        if wait <= 0:
            return "準備開始學下一個軟體"
        mins = f"{int(wait // 60)} 分鐘" if wait >= 60 else f"{int(wait)} 秒"
        left = max(wait - _human_idle_seconds(),
                   wait - (time.time() - float(load_state(data_dir).get("user_pause_ts") or 0)))
        if left > 0:
            return f"等您離開電腦滿 {mins}後開始學（還要約 {int(left) + 1} 秒）"
        if _LEARN_WAIT.get("reason") and time.time() - float(_LEARN_WAIT.get("ts") or 0) < 300:
            return str(_LEARN_WAIT["reason"])
        return "您已離開電腦，馬上開始學下一個軟體"
    except Exception:
        return ""


def learning_stop_requested() -> bool:
    return _LEARN_STOP.is_set()


def auto_learning_paused(data_dir: Optional[Path] = None) -> bool:
    return bool(load_state(data_dir).get("auto_learning_paused"))


def _set_auto_learning_paused(paused: bool, data_dir: Optional[Path] = None) -> None:
    st = load_state(data_dir)
    if bool(st.get("auto_learning_paused")) != paused:
        st["auto_learning_paused"] = paused
        save_state(st, data_dir)


def request_learning_stop(pause_auto: bool = True, data_dir: Optional[Path] = None) -> Dict[str, Any]:
    """停止正在進行的學習；pause_auto=True 時也暫停之後的自動學習（直到 resume_auto_learning）。"""
    with _LEARN_LOCK:
        active = _LEARN_ACTIVE["count"] > 0
        what = _LEARN_ACTIVE["what"]
        if active:
            _LEARN_STOP.set()   # 最後一個學習活動結束時會自動清掉
    if pause_auto:
        _set_auto_learning_paused(True, data_dir)
    if active:
        msg = f"正在停止「{what or '軟體學習'}」，會在目前這一步做完後收手並關掉測試時開的視窗。"
    else:
        msg = "目前沒有正在進行的學習。"
    if pause_auto:
        msg += "之後不會再自動學軟體，要恢復時說「繼續學軟體」或從系統匣選單打開。"
    return {"ok": True, "was_running": active, "what": what, "auto_paused": pause_auto, "message": msg}


def resume_auto_learning(data_dir: Optional[Path] = None) -> Dict[str, Any]:
    _set_auto_learning_paused(False, data_dir)
    with _LEARN_LOCK:
        if _LEARN_ACTIVE["count"] == 0:
            _LEARN_STOP.clear()
    rem = has_pending_test_queue(data_dir)
    return {"ok": True, "auto_paused": False, "queued_remaining": rem,
            "message": "已恢復自動學軟體" + (f"，還有 {rem} 個軟體待實測，會在您沒用電腦時接著學。" if rem else "。")}


def never_scan_list(data_dir: Optional[Path] = None) -> List[Dict[str, str]]:
    """「永遠不掃」名單：背景／批次不掃描、不建使用說明、不實測，直到使用者從名單移出。
    使用者親自指定要學某一個（mode=single）時照樣學，學完仍留在名單裡。"""
    st = load_state(data_dir)
    names = st.get("never_scan_names") or {}
    keys = sorted(set(st.get("skip_scan_keys") or []) | set(st.get("skip_test_keys") or []),
                  key=lambda k: str(names.get(k) or k).lower())
    return [{"key": k, "name": str(names.get(k) or k)} for k in keys]


def add_never_scan(items: List[Dict[str, Any]], data_dir: Optional[Path] = None) -> Dict[str, Any]:
    """把軟體放進「永遠不掃」：寫進不掃描＋不實測清單、移出待測清單；正在實測它的話立刻停下來。"""
    items = [i for i in items if str(i.get("key") or "").strip()]
    if not items:
        return {"ok": False, "message": "沒有選到軟體。"}
    keys = {str(i["key"]) for i in items}
    st = load_state(data_dir)
    names = dict(st.get("never_scan_names") or {})
    for i in items:
        names[str(i["key"])] = str(i.get("name") or i["key"])
    st["skip_scan_keys"] = sorted(set(st.get("skip_scan_keys") or []) | keys)
    st["skip_test_keys"] = sorted(set(st.get("skip_test_keys") or []) | keys)
    st["never_scan_names"] = names
    save_state(st, data_dir)
    save_test_queue([q for q in load_test_queue(data_dir) if q.get("key") not in keys], data_dir)
    stopped_now = False
    with _LEARN_LOCK:
        cur_key, cur_what = _LEARN_ACTIVE.get("key", ""), _LEARN_ACTIVE.get("what", "")
        if _LEARN_ACTIVE["count"] > 0 and cur_key in keys and not cur_what.startswith("認識"):
            _LEARN_STOP.set()   # 正在實測這個軟體 → 停下來（其他軟體下次閒置照常學）
            stopped_now = True
    shown = "、".join(str(i.get("name") or i["key"]) for i in items[:6]) + ("…" if len(items) > 6 else "")
    return {"ok": True, "added": sorted(keys), "stopped_current": stopped_now,
            "message": f"已把 {shown} 放進「永遠不掃」，以後不會再自動掃描或學它們（您親自要求時照樣能學）"
                       + ("；正在學的這個已停止。" if stopped_now else "。")}


def remove_never_scan(keys: List[str], data_dir: Optional[Path] = None) -> Dict[str, Any]:
    """從「永遠不掃」移出：之後偵測到時可以再學（不會馬上自己開始）。"""
    keys_set = {str(k) for k in keys if k}
    if not keys_set:
        return {"ok": False, "message": "沒有選到軟體。"}
    st = load_state(data_dir)
    names = dict(st.get("never_scan_names") or {})
    shown = "、".join(str(names.get(k) or k) for k in sorted(keys_set)[:6])
    st["skip_scan_keys"] = sorted(set(st.get("skip_scan_keys") or []) - keys_set)
    st["skip_test_keys"] = sorted(set(st.get("skip_test_keys") or []) - keys_set)
    st["declined_keys"] = sorted(set(st.get("declined_keys") or []) - keys_set)
    for k in keys_set:
        names.pop(k, None)
    st["never_scan_names"] = names
    save_state(st, data_dir)
    return {"ok": True, "removed": sorted(keys_set),
            "message": f"已把 {shown} 移出「永遠不掃」，之後需要時可以再學。"}


def learning_active_brief() -> Dict[str, Any]:
    """只看記憶體的學習狀態（正在學什麼、是否停止中），不讀任何檔案。
    給每幾百毫秒輪詢一次的介面用；要排隊數、等待說明等完整資訊用 learning_status()。"""
    with _LEARN_LOCK:
        active = _LEARN_ACTIVE["count"] > 0
        what = _LEARN_ACTIVE["what"]
    return {"active": active, "what": what, "stopping": active and _LEARN_STOP.is_set()}


def learning_status(data_dir: Optional[Path] = None) -> Dict[str, Any]:
    with _LEARN_LOCK:
        active = _LEARN_ACTIVE["count"] > 0
        what = _LEARN_ACTIVE["what"]
        since = _LEARN_ACTIVE["since"]
        key, name = _LEARN_ACTIVE.get("key", ""), _LEARN_ACTIVE.get("name", "")
        step = _LEARN_ACTIVE.get("step", "")
    return {"active": active, "what": what, "since": since, "stopping": active and _LEARN_STOP.is_set(),
            "key": key if active else "", "name": name if active else "",
            "step": step if active else "", "waiting": "" if active else _learning_wait_text(data_dir),
            "auto_paused": auto_learning_paused(data_dir), "queued_remaining": has_pending_test_queue(data_dir)}


class _learning_activity:
    """標記「正在學習」：介面據此顯示停止按鈕；全部學習活動結束時清掉停止旗標，下次可以重新開始。"""

    def __init__(self, what: str, key: str = "", name: str = ""):
        self.what = what
        self.key, self.name = key, name
        self._prev = ("", "", "")

    def __enter__(self):
        with _LEARN_LOCK:
            if _LEARN_ACTIVE["count"] == 0:
                _LEARN_ACTIVE["since"] = time.time()
            self._prev = (_LEARN_ACTIVE["what"], _LEARN_ACTIVE.get("key", ""), _LEARN_ACTIVE.get("name", ""))
            _LEARN_ACTIVE["count"] += 1
            _LEARN_ACTIVE["what"] = self.what
            if self.key:
                _LEARN_ACTIVE["key"], _LEARN_ACTIVE["name"] = self.key, self.name or self.key
        return self

    def __exit__(self, *exc):
        with _LEARN_LOCK:
            _LEARN_ACTIVE["count"] = max(0, _LEARN_ACTIVE["count"] - 1)
            if _LEARN_ACTIVE["count"]:
                _LEARN_ACTIVE["what"], _LEARN_ACTIVE["key"], _LEARN_ACTIVE["name"] = self._prev
            else:
                _LEARN_ACTIVE.update(what="", key="", name="", step="")
                _LEARN_STOP.clear()
        return False

    async def __aenter__(self):
        return self.__enter__()

    async def __aexit__(self, *exc):
        return self.__exit__(*exc)


def _stop_requested(brain=None) -> bool:
    """使用者按了停止學習，或按了緊急停止。"""
    if _LEARN_STOP.is_set():
        return True
    sec = getattr(brain, "security_guard", None) if brain is not None else None
    return bool(sec is not None and getattr(sec, "emergency_stop_triggered", False) is True)


_SCRIPT_EXTS = (".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".reg", ".url",
                ".msi", ".msp", ".scr", ".com", ".pif", ".lnk")
_LOLBIN_STEMS = {"wscript", "cscript", "mshta", "rundll32", "regsvr32", "msiexec", "reg", "cmd", "powershell", "pwsh",
                 "schtasks", "sc", "bcdedit", "diskpart", "format", "taskkill", "shutdown"}


def strict_launch_target_problem(target: str, app_entry: Optional[Dict[str, Any]] = None) -> str:
    """背景自動學習只准開「確實存在的 .exe」或 Store App；其餘（捷徑、網址捷徑、腳本、只給名稱要模糊比對的）
    都不開——模糊比對可能開到同名的遊戲捷徑、解除安裝程式。回傳空字串＝可以開。"""
    t = (target or "").strip().strip('"')
    low = t.lower()
    if low.startswith("shell:appsfolder\\") or low.startswith("shell:appsfolder/"):
        return ""
    if "://" in low:
        return "是網址或遊戲平台協定（例如 steam://），背景學習不開"
    if low.endswith(_SCRIPT_EXTS):
        return "是捷徑、腳本或安裝檔，背景學習不開"
    if not (os.path.isabs(t) and low.endswith(".exe")):
        return "沒有明確的程式路徑（只有名稱），背景學習不靠猜名稱去開"
    if not os.path.isfile(t):
        return "程式路徑已經不存在（可能更新或移除了）"
    if os.path.splitext(os.path.basename(low))[0] in _LOLBIN_STEMS:
        return "是系統指令工具，背景學習不開"
    entry = dict(app_entry or {})
    entry["launch_target"] = t
    if _auto_learn_blocked(entry):
        return "開之前再檢查一次，發現是遊戲、系統工具或敏感軟體"
    return ""


def launch_app_for_test(brain, target: str, strict: bool = False,
                        app_entry: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """實測用啟動：走主程式同一套 smart_launch_application（支援 Store App；免打擾時在背景啟動不搶焦點）。
    strict=True（背景自動學習）：只開確實存在的 .exe 或 Store App，開之前再查一次是不是遊戲／系統工具。"""
    from .app_discovery_and_launcher import smart_launch_application
    desk = getattr(brain, "desktop", None) if brain is not None else None
    if desk is None:
        return {"ok": False, "error": "沒有桌面控制器，無法啟動軟體。"}
    if strict:
        why = strict_launch_target_problem(target, app_entry)
        if why:
            return {"ok": False, "blocked": True, "error": f"不開啟：{why}。"}
    return smart_launch_application(desk, target)


def _drop_from_test_queue(key: str, data_dir: Optional[Path] = None) -> int:
    """從佇列移除某個軟體（每次重讀磁碟，避免蓋掉同時新加入的項目），回傳剩餘數量。"""
    q = [item for item in load_test_queue(data_dir) if item.get("key") != key]
    save_test_queue(q, data_dir)
    return len(q)


USER_IDLE_BEFORE_LEARN_SEC = 2 * 60  # 使用者離開電腦滿 2 分鐘才開始背景實測；中途回來就暫停，再等滿 2 分鐘


def _learn_idle_wait() -> float:
    """要等使用者離開多久才開始背景實測（秒）。SYNTRA_LEARN_IDLE_WAIT 可調；0 代表不等（測試用）。"""
    try:
        return max(0.0, float(os.environ.get("SYNTRA_LEARN_IDLE_WAIT", USER_IDLE_BEFORE_LEARN_SEC)))
    except ValueError:
        return float(USER_IDLE_BEFORE_LEARN_SEC)
LEARN_BREATHER_SEC = 5.0  # 兩個軟體之間停幾秒，讓上一個完全退出、電腦喘口氣（SYNTRA_LEARN_BREATHER 可調）


def _breather_sec() -> float:
    try:
        return max(0.0, float(os.environ.get("SYNTRA_LEARN_BREATHER", LEARN_BREATHER_SEC)))
    except ValueError:
        return LEARN_BREATHER_SEC
DISK_BUSY_BYTES_PER_SEC = 25_000_000  # 整台電腦硬碟讀寫超過約 25 MB/s 就先不開新軟體


def _human_idle_seconds() -> float:
    """使用者「親手」多久沒碰鍵盤滑鼠。優先用只記真人輸入的監看（Syntra 自己的模擬點擊不算），
    沒有在監看時退回 Windows 的最後輸入時間。"""
    try:
        from core import desktop_session_guard as _tsg
        sec = _tsg.physical_idle_seconds()
        if sec is not None:
            return float(sec)
        return float(_tsg._last_input_idle())
    except Exception:
        return 0.0


def _disk_busy(sample_sec: float = 1.0) -> bool:
    """硬碟正在忙（使用者在複製檔案、遊戲讀取、系統更新…）就不要再開軟體加重負擔。"""
    try:
        import psutil
        a = psutil.disk_io_counters()
        time.sleep(sample_sec)
        b = psutil.disk_io_counters()
        if not a or not b:
            return False
        rate = ((b.read_bytes - a.read_bytes) + (b.write_bytes - a.write_bytes)) / max(sample_sec, 0.1)
        return rate > DISK_BUSY_BYTES_PER_SEC
    except Exception:
        return False


def _live_test_budget(data_dir: Optional[Path] = None, brain=None) -> Tuple[bool, str]:
    """背景實測什麼時候可以開始：使用者離開滿 2 分鐘，而且上次因使用者回來而暫停也已過 2 分鐘。"""
    wait = _learn_idle_wait()
    idle = _human_idle_seconds()
    if idle < wait:
        return False, "使用者最近還在用電腦，離開滿 2 分鐘後才開始學軟體。"
    paused_at = float(load_state(data_dir).get("user_pause_ts") or 0)
    if time.time() - paused_at < wait:
        return False, "剛才使用者回來用電腦而暫停，滿 2 分鐘後才繼續。"
    hw = _hardware_not_ready() or _local_model_wont_fit(brain)
    if hw:
        return False, hw
    return True, ""


LEARN_MAX_MEMORY_PERCENT = 85   # 記憶體已經很滿就不再開軟體
LEARN_MAX_CPU_PERCENT = 50   # 整台電腦 CPU 超過這個就先不學（使用者可能在背景轉檔、算圖、跑更新）


def _gaming_now() -> bool:
    try:
        from .process_event_hub import process_hub
        return bool(process_hub.is_gaming())
    except Exception:
        return False


def _hardware_not_ready() -> str:
    """筆電用電池時不學（長時間背景開軟體很耗電、會熱）；CPU 本來就很忙時不學。回傳原因，空字串＝可以。"""
    if _gaming_now():
        return "正在玩遊戲，結束後再學。"
    try:
        import psutil
        if psutil.virtual_memory().percent > LEARN_MAX_MEMORY_PERCENT:
            return "電腦的記憶體快滿了，等空出來再學。"
        bat = psutil.sensors_battery()
        if bat is not None and not bat.power_plugged:
            return "電腦正在用電池，插上電源後才學軟體。"
        if psutil.cpu_percent(interval=1.0) > LEARN_MAX_CPU_PERCENT:
            return "電腦目前很忙（CPU 使用率高），等它空下來再學。"
    except Exception:
        pass
    return ""


LEARN_MAX_ATTEMPTS = 2   # 同一個軟體學到一半被打斷／失敗，最多重試 2 次，避免一直重開同一個程式


def _note_attempt(key: str, data_dir: Optional[Path] = None, reset: bool = False) -> int:
    st = load_state(data_dir)
    att = dict(st.get("test_attempts") or {})
    if reset:
        att.pop(key, None)
        n = 0
    else:
        n = int(att.get(key) or 0) + 1
        att[key] = n
    st["test_attempts"] = att
    save_state(st, data_dir)
    return n


def _note_user_pause(data_dir: Optional[Path] = None) -> None:
    st = load_state(data_dir)
    st["user_pause_ts"] = time.time()
    save_state(st, data_dir)


async def run_idle_test_worker(
    brain,
    data_dir: Optional[Path] = None,
    atlas_dir: Optional[Path] = None,
    knowledge_dir: Optional[Path] = None,
    max_per_run: int = 0,
    throttle: bool = True,
) -> Dict[str, Any]:
    """在系統閒置不打擾使用者時消化待測佇列；使用者一動滑鼠或有任務就立刻暫停，
    正在測的軟體留在佇列最前面（斷點），下次閒置從它繼續。
    throttle=True（預設）：使用者離開滿 2 分鐘才開始、中途回來就暫停並再等 2 分鐘、硬碟忙就跳過；
    閒置期間一個接一個盡快做完，不限每天幾個。max_per_run=0 代表不限。"""
    if throttle and _learn_idle_wait() > 0 and not auto_learning_paused(data_dir) and not _IDLE_WORKER_STATE["busy"]:
        ok_budget, why = await asyncio.to_thread(_live_test_budget, data_dir, brain)
        _LEARN_WAIT.update(reason=why, ts=time.time())
        if not ok_budget:
            return {"ok": True, "tested": 0, "remaining": has_pending_test_queue(data_dir), "throttled": why,
                    "results": []}
        if await asyncio.to_thread(_disk_busy):
            _LEARN_WAIT.update(reason="硬碟正在忙，等它空下來再開始學", ts=time.time())
            return {"ok": True, "tested": 0, "remaining": has_pending_test_queue(data_dir),
                    "throttled": "硬碟正在忙，先不開新軟體。", "results": []}
    if auto_learning_paused(data_dir):
        return {"ok": True, "tested": 0, "remaining": has_pending_test_queue(data_dir), "auto_paused": True,
                "message": "自動學軟體已被使用者暫停。", "results": []}
    if _IDLE_WORKER_STATE["busy"]:
        return {"ok": True, "tested": 0, "remaining": has_pending_test_queue(data_dir), "busy": True, "results": []}
    _IDLE_WORKER_STATE["busy"] = True  # 實測模型要等一下，先佔住免得同時跑兩個
    try:
        model_ok = await ensure_model_working(brain)
    except Exception:
        model_ok = False
    if not model_ok:
        _IDLE_WORKER_STATE["busy"] = False
        return {"ok": True, "tested": 0, "remaining": has_pending_test_queue(data_dir), "waiting_for_model": True,
                "message": NO_MODEL_MESSAGE if not model_ready(brain) else MODEL_BROKEN_MESSAGE, "results": []}
    tested_now: List[Dict[str, Any]] = []
    paused = False
    stopped = False
    sandbox = LazyTestSandbox()
    activity = _learning_activity("背景實測軟體")
    activity.__enter__()
    try:
        profiles = load_profiles(data_dir)
        skip_test = set(load_state(data_dir).get("skip_test_keys") or [])
        rotated: Set[str] = set()
        while not max_per_run or len(tested_now) < max_per_run:
            queue = load_test_queue(data_dir)
            if not queue:
                break
            if _stop_requested(brain):
                stopped = True
                break
            if _is_user_using_computer(brain):
                paused = True
                break
            app_entry = queue[0]
            activity.what = f"背景實測「{app_entry.get('name') or app_entry.get('key') or ''}」"
            with _LEARN_LOCK:
                _LEARN_ACTIVE["what"] = activity.what
            _set_learn_step(f"準備實測「{app_entry.get('name') or app_entry.get('key') or ''}」"
                            f"（待測還有 {len(queue)} 個）")
            key = str(app_entry.get("key") or "")
            if not key or key in skip_test or _auto_learn_blocked(app_entry, profiles.get(key)):
                # 使用者後來設成不測試、聊天／付款類、或會動系統的程式 → 背景排程一律避開
                _drop_from_test_queue(key, data_dir)
                continue
            if int((load_state(data_dir).get("test_attempts") or {}).get(key) or 0) >= LEARN_MAX_ATTEMPTS:
                # 已經試過 2 次都沒學完（例如一開就全螢幕、一直被打斷）：不再自動重開它
                _drop_from_test_queue(key, data_dir)
                continue
            _note_attempt(key, data_dir)
            res = await live_test_and_complete_map(
                app_entry,
                brain=brain,
                data_dir=data_dir,
                atlas_dir=atlas_dir,
                knowledge_dir=knowledge_dir,
                sandbox_dir=sandbox,
            )
            if res.get("paused_for_user") or res.get("stopped_by_user"):
                if res.get("stopped_by_user") or _stop_requested(brain) or _human_idle_seconds() < 30:
                    # 使用者自己回來用電腦、或按了停止：不算這個軟體的失敗次數
                    st = load_state(data_dir)
                    att = dict(st.get("test_attempts") or {})
                    if att.get(key):
                        att[key] = max(0, int(att[key]) - 1)
                        st["test_attempts"] = att
                        save_state(st, data_dir)
                if res.get("stopped_by_user") or _stop_requested(brain):
                    stopped = True
                else:
                    paused = True
                break
            if res.get("skipped_already_open"):
                # 使用者正開著：排到最後，下次再學（這一輪同一個軟體只排一次，免得原地打轉）
                _note_attempt(key, data_dir, reset=True)
                if key in rotated:
                    break
                rotated.add(key)
                q2 = [it for it in load_test_queue(data_dir) if it.get("key") != key] + [app_entry]
                save_test_queue(q2, data_dir)
                continue
            if res.get("ok"):
                _note_attempt(key, data_dir, reset=True)
            tested_now.append(res)
            _drop_from_test_queue(key, data_dir)
            _set_learn_step("休息一下再學下一個（讓電腦喘口氣）")
            if _breather_sec():
                await asyncio.sleep(_breather_sec())
    finally:
        sandbox.cleanup()
        _IDLE_WORKER_STATE["busy"] = False
        activity.__exit__(None, None, None)
    if paused and throttle:
        _note_user_pause(data_dir)  # 使用者回來了：之後至少再等 2 分鐘才繼續
    out = {"ok": True, "tested": len(tested_now), "remaining": has_pending_test_queue(data_dir),
           "paused_for_user": paused, "results": tested_now}
    if stopped:
        out["stopped_by_user"] = True
    return out


# ---------------------------------------------------------------- 不傷電腦：低優先順序＋只收自己開的程式
_THREAD_MODE_BACKGROUND_BEGIN = 0x00010000
_THREAD_MODE_BACKGROUND_END = 0x00020000


def _gently(fn: Callable) -> Callable:
    """讓掃描／讀介面這類背景工作在 Windows「背景模式」執行緒跑：CPU、硬碟、記憶體的優先順序都降到最低，
    使用者或其他程式要用時一定先讓給它們——慢一點，但不會把電腦效能吃滿。"""
    def run(*a, **kw):
        began = False
        if os.name == "nt":
            try:
                import ctypes
                k32 = ctypes.windll.kernel32
                began = bool(k32.SetThreadPriority(k32.GetCurrentThread(), _THREAD_MODE_BACKGROUND_BEGIN))
            except Exception:
                began = False
        try:
            return fn(*a, **kw)
        finally:
            if began:
                try:
                    import ctypes
                    k32 = ctypes.windll.kernel32
                    k32.SetThreadPriority(k32.GetCurrentThread(), _THREAD_MODE_BACKGROUND_END)
                except Exception:
                    pass
    return run


def _proc_matches_app(info: Dict[str, Any], proc_name: str, roots: List[str]) -> bool:
    name = str(info.get("name") or "").lower()
    if proc_name and name == proc_name.lower():
        return True
    exe = os.path.normcase(str(info.get("exe") or ""))
    return bool(exe) and any(exe.startswith(r) for r in roots)


class _TestProcessTracker:
    """實測前記下電腦上已經在跑的程式；測完只結束「這次為了實測才開起來」的那個軟體的程序。
    原本就在執行的（含使用者自己開的同一個軟體）一律不碰。"""

    def __init__(self, app_entry: Dict[str, Any]):
        self.proc_name = _detect_process_name(app_entry)
        self.t0 = time.time()
        self.pre_pids: Set[int] = set()
        self.was_running = False
        self.roots: List[str] = []
        target = str(app_entry.get("launch_target") or "")
        if target.lower().endswith(".exe") and os.path.isabs(target):
            d = os.path.dirname(target)
            # 只用夠具體的安裝資料夾（避免 C:\Windows、Program Files 這種大家共用的上層）
            if d and len(Path(d).parts) >= 3 and not _is_shared_dir(d):
                self.roots.append(os.path.normcase(d) + os.sep)
        try:
            import psutil
            for p in psutil.process_iter(["pid", "name", "exe"]):
                self.pre_pids.add(p.info["pid"])
                if _proc_matches_app(p.info, self.proc_name, self.roots):
                    self.was_running = True
        except Exception:
            self.was_running = True   # 讀不到就保守：當作原本在跑，什麼都不關

    def new_app_processes(self) -> List[Any]:
        """這次才出現、屬於這個軟體（同名、同安裝資料夾，或由它們開出來的子程序）、而且是目前使用者身分的程序。"""
        if self.was_running:
            return []
        try:
            import psutil
            me = psutil.Process().username()
            own = {os.getpid(), os.getppid()}
            fresh = {}
            for p in psutil.process_iter(["pid", "ppid", "name", "exe", "create_time"]):
                if p.info["pid"] in self.pre_pids or p.info["pid"] in own:
                    continue
                if (p.info.get("create_time") or 0) < self.t0 - 2:
                    continue
                fresh[p.info["pid"]] = p
            picked = {pid for pid, p in fresh.items() if _proc_matches_app(p.info, self.proc_name, self.roots)}
            grew = True
            while grew:   # 加上它們開出來的子程序（例如 Electron 的 GPU／渲染程序、更新小幫手）
                grew = False
                for pid, p in fresh.items():
                    if pid not in picked and p.info.get("ppid") in picked:
                        picked.add(pid)
                        grew = True
            out = []
            for pid in picked:
                p = fresh[pid]
                try:
                    if p.username() == me:     # 系統服務、別的帳號的程序不碰
                        out.append(p)
                except Exception:
                    continue
            return out
        except Exception:
            return []

    def lower_priority(self) -> None:
        """剛開起來的測試軟體降成「低於一般」優先順序＋低硬碟優先順序，不跟使用者搶效能。"""
        try:
            import psutil
            for p in self.new_app_processes():
                try:
                    p.nice(getattr(psutil, "BELOW_NORMAL_PRIORITY_CLASS", 10))
                    if hasattr(psutil, "IOPRIO_LOW"):
                        p.ionice(psutil.IOPRIO_LOW)
                except Exception:
                    continue
        except Exception:
            pass

    def ensure_exited(self, wait: float = 10.0, graceful_wait: float = 45.0) -> List[str]:
        """視窗已由桌面收拾關掉後，確認這次開的程序有結束。
        絕不強制結束（TerminateProcess／kill）：遊戲平台、啟動器常在背景自我更新、寫存檔或設定，
        強制結束會把它們弄壞。還活著的只送「請關閉」訊息給它自己的視窗，正在寫硬碟的不打擾；
        真的關不掉就讓它繼續跑，記在 self.left_running 讓使用者知道。"""
        self.left_running: List[str] = []
        procs = self.new_app_processes()
        if not procs:
            return []
        try:
            import psutil
            _gone, alive = psutil.wait_procs(procs, timeout=wait)
            if not alive:
                return []
            asked = []
            writing = _procs_writing_disk(alive)
            for p in alive:
                if p.pid in writing:
                    continue          # 正在更新／存檔：不打擾
                if _post_close_to_process_windows(p.pid):
                    asked.append(p)
            ended = []
            if asked:
                gone2, _still = psutil.wait_procs(asked, timeout=graceful_wait)
                for p in gone2:
                    try:
                        ended.append(p.name())
                    except Exception:
                        continue
            for p in alive:
                try:
                    if p.is_running():
                        self.left_running.append(p.name())
                except Exception:
                    continue
            return ended
        except Exception:
            return []


def _hwnd_pid(hwnd: int) -> int:
    if not hwnd or os.name != "nt":
        return 0
    try:
        import ctypes
        from ctypes import wintypes
        owner = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(owner))
        return int(owner.value)
    except Exception:
        return 0


def _procs_writing_disk(procs, sample: float = 1.0) -> Set[int]:
    """這些程序裡，一秒內有寫硬碟的（例如正在下載更新、寫存檔）。全部一起量，只等一次。"""
    before = {}
    for p in procs:
        try:
            before[p.pid] = p.io_counters().write_bytes
        except Exception:
            continue
    if not before:
        return set()
    time.sleep(sample)
    out = set()
    for p in procs:
        try:
            if p.pid in before and p.io_counters().write_bytes - before[p.pid] > 64 * 1024:
                out.add(p.pid)
        except Exception:
            continue
    return out


def _post_close_to_process_windows(pid: int) -> bool:
    """對這個程序自己的頂層視窗送 WM_CLOSE（等同按右上角 X，程式可以先存檔、問使用者）。"""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        found: List[int] = []
        proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def cb(hwnd, _lp):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid:
                found.append(hwnd)
            return True
        user32.EnumWindows(proto(cb), 0)
        for h in found:
            user32.PostMessageW(h, 0x0010, 0, 0)   # WM_CLOSE
        return bool(found)
    except Exception:
        return False


def _is_shared_dir(d: str) -> bool:
    low = os.path.normcase(os.path.abspath(d)).rstrip("\\/")
    shared = {os.environ.get(v, "") for v in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432",
                                               "LOCALAPPDATA", "APPDATA", "ProgramData", "USERPROFILE")}
    shared = {os.path.normcase(os.path.abspath(x)).rstrip("\\/") for x in shared if x}
    if low in shared:
        return True
    return low.endswith(("\\system32", "\\syswow64", "\\programs", "\\windowsapps"))


def _start_desktop_session(app_entry: Dict[str, Any], brain=None):
    """開測前記下桌面現場（失敗就不收拾，絕不影響實測本身）。"""
    if os.environ.get("SYNTRA_NO_DESKTOP_SESSION") == "1":
        return None
    if not _app_authorized(brain, app_entry):
        return None   # 沒授權的軟體根本不會開，不必去讀使用者的視窗
    try:
        from core.desktop_session_guard import DesktopSession
        name = f"軟體實測 {app_entry.get('name') or app_entry.get('key') or ''}".strip()
        return DesktopSession(name).start()
    except Exception:
        return None


async def live_test_and_complete_map(
    app_entry: Dict[str, Any],
    brain=None,
    data_dir: Optional[Path] = None,
    atlas_dir: Optional[Path] = None,
    knowledge_dir: Optional[Path] = None,
    sandbox_dir: Optional["LazyTestSandbox"] = None,
    foreground_request: bool = False,
) -> Dict[str, Any]:
    """實測一個軟體，並保護使用者的桌面現場：開測前記下原本開著的視窗與分頁，測完（含中途暫停）
    只關測試期間新開的——原本就開著的、使用者自己開的、有未儲存內容的一律不碰。
    測試中改用「真人輸入監看」判斷使用者是否在用電腦，Syntra 自己的模擬點擊不會被誤判。"""
    session = await asyncio.to_thread(_start_desktop_session, app_entry, brain)
    tracker = await asyncio.to_thread(_TestProcessTracker, app_entry)
    _ACTIVE_TRACKER["t"] = tracker
    rep = None
    ended: List[str] = []
    try:
        async with _learning_activity(f"實測「{app_entry.get('name') or app_entry.get('key') or ''}」",
                                      key=str(app_entry.get("key") or ""), name=str(app_entry.get("name") or "")):
            res = await _live_test_and_complete_map_impl(
                app_entry, brain=brain, data_dir=data_dir, atlas_dir=atlas_dir, knowledge_dir=knowledge_dir,
                sandbox_dir=sandbox_dir, foreground_request=foreground_request)
    finally:
        _ACTIVE_TRACKER["t"] = None
        _set_learn_step("測完收拾：只關這次開的視窗與程式")
        if session is not None:
            try:
                # 只關這次學習的軟體自己的視窗：它的程序（含子程序）＋實測時讀過的那些視窗的程序
                own = {p.pid for p in await asyncio.to_thread(tracker.new_app_processes)}
                if not tracker.was_running:
                    own |= set(getattr(tracker, "window_pids", set()))
                rep = await asyncio.to_thread(session.restore, False, 10.0, (), own)
                await asyncio.to_thread(session.stop)
            except Exception:
                rep = None
        # 原本就在執行的軟體不碰；這次才開的，確認整個程式（含背景小幫手）真的結束，不留在工作管理員
        ended = await asyncio.to_thread(tracker.ensure_exited)
    if isinstance(res, dict) and not tracker.was_running:
        res["closed_processes"] = ended
        if getattr(tracker, "left_running", None):
            res["left_running"] = list(tracker.left_running)
            res.setdefault("test_notes", [])
            if isinstance(res["test_notes"], list):
                res["test_notes"] = res["test_notes"] + [
                    "這些程式沒有正常關掉，為了不弄壞它們（可能在更新或存檔）就讓它們繼續開著："
                    + "、".join(tracker.left_running)]
    if session is not None and rep is not None and isinstance(res, dict):
        res["desktop_restore"] = rep.as_dict()
        if rep.closed_windows or rep.closed_tabs or rep.left_open:
            res.setdefault("test_notes", [])
            if isinstance(res["test_notes"], list):
                res["test_notes"] = res["test_notes"] + [f"測後收拾：{rep.summary()}"]
    return res


async def _live_test_and_complete_map_impl(
    app_entry: Dict[str, Any],
    brain=None,
    data_dir: Optional[Path] = None,
    atlas_dir: Optional[Path] = None,
    knowledge_dir: Optional[Path] = None,
    sandbox_dir: Optional["LazyTestSandbox"] = None,
    foreground_request: bool = False,
) -> Dict[str, Any]:
    """
    Phase 2：在使用者同意後，實際啟動軟體進行測試、偵測並學習如何通過啟動彈窗、
    補全完整 UI 操作地圖與測試註記。

    - 使用者優先：啟動前、每個彈窗前、每次展開選單前都檢查使用者是否在用電腦，是就回傳
      paused_for_user（不標記為已測），由佇列保留斷點。
    - foreground_request=True：使用者當下親自要求的軟體，只因緊急停止／遊戲／影片／免打擾而暫停。
    - 聊天／付款類：進入監督模式，每一個操作步驟前都先徵求同意，任何一步拒絕即停止。
    """
    key = str(app_entry.get("key") or "").strip()
    name = str(app_entry.get("name") or key).strip()
    proc_name = _detect_process_name(app_entry)

    # 0. 應用程式授權（最高原則）：設定裡沒開的軟體不開啟、不操作，只保留靜態使用說明
    if not _app_authorized(brain, app_entry):
        return {"ok": False, "key": key, "name": name, "skipped_not_authorized": True,
                "note": f"「{name}」沒有在設定的應用程式權限中開啟，已略過實測（不會開啟或操作它）。"}

    profiles_map = load_profiles(data_dir)
    sys_reason = system_tool_reason(app_entry, profiles_map.get(key))
    g_reason = "" if sys_reason else game_reason(app_entry, profiles_map.get(key))
    if g_reason and game_learn_ok(app_entry):      # 使用者已經在設定同意學遊戲
        g_reason = ""
    is_sensitive = bool(is_chat_or_payment_app(app_entry, profiles_map.get(key)) or sys_reason or g_reason)
    if is_sensitive:
        kind_text = (f"會動到系統的程式（{sys_reason}）" if sys_reason
                     else f"遊戲（{g_reason}；AI 模擬操作可能被反作弊判定）" if g_reason else "聊天／付款／敏感類軟體")
        ok_sup, sup_msg = await _ask_user(
            brain,
            title=f"敏感軟體「{name}」監督測試確認",
            reason=(f"偵測為{kind_text}（背景排程會自動避開）。若要測試，需由您盯場："
                    "每一個操作步驟前都會再請您確認，任何一步按拒絕就立刻停止，也可隨時按緊急停止。確定要開始嗎？"),
            payload={"action": "supervised_sensitive_test", "key": key},
            details={"kind": "sensitive_app_step_confirm", "what": f"監督測試 {name}", "why": "每步操作前皆會請您確認"},
        )
        if not ok_sup:
            return {"ok": False, "skipped_safety": True, "key": key, "name": name,
                    "note": sup_msg or "已依安全原則避開聊天／付款軟體自動測試，僅保留使用說明學習。"}

    # 使用者親自要求或正在盯場的監督測試：只因緊急停止／遊戲／影片／免打擾暫停
    strict_yield = not (foreground_request or is_sensitive)

    def _paused(stage: str) -> Dict[str, Any]:
        if _LEARN_STOP.is_set():
            return {"ok": False, "key": key, "name": name, "paused_for_user": True, "stopped_by_user": True,
                    "stage": stage, "note": f"已依您的要求停止「{name}」的學習；已學到的部分有保留，進度留在待測清單。"}
        return {"ok": False, "key": key, "name": name, "paused_for_user": True, "stage": stage,
                "note": f"偵測到您正在使用電腦（或已按緊急停止），已暫停「{name}」的實測，之後閒置時再從這裡繼續。"}

    def _stopped(msg: str) -> Dict[str, Any]:
        return {"ok": False, "key": key, "name": name, "stopped_by_user": True,
                "note": msg or f"已依您的指示停止「{name}」的監督測試。"}

    async def _step_ok(what: str, why: str) -> Tuple[bool, str]:
        """敏感軟體：每一步動手前都先徵求同意；一般軟體直接放行。"""
        if not is_sensitive:
            return True, ""
        if _is_user_using_computer(brain, strict=False):
            return False, "已觸發緊急停止或免打擾，監督測試已中止。"
        return await _ask_user(
            brain,
            title=f"監督測試「{name}」：{what}",
            reason=f"下一步：{what}。{why}\n同意才會執行；按拒絕會立刻停止整個測試。",
            payload={"action": "supervised_sensitive_step", "key": key, "step": what},
            details={"kind": "sensitive_app_step_confirm", "what": what, "why": why},
        )

    # 1. 若尚未開啟，透過本機啟動器啟動
    open_wins = _find_open_windows_for_app(app_entry)
    launched_now = False
    if open_wins and not foreground_request and not is_sensitive:
        # 背景學習不碰使用者已經開著的軟體（裡面可能有沒存的東西、正在進行的工作）
        return {"ok": False, "key": key, "name": name, "skipped_already_open": True,
                "note": f"「{name}」本來就開著，背景學習不會去動使用者正在用的視窗，等它關掉後再學。"}
    if not open_wins:
        if _is_user_using_computer(brain, strict=strict_yield):
            return _paused("launch")
        ok_step, step_msg = await _step_ok(f"啟動「{name}」", "只開啟程式，不做其他操作。")
        if not ok_step:
            return _stopped(step_msg)
        _set_learn_step(f"開啟「{name}」中")
        try:
            launch_res = await asyncio.to_thread(
                launch_app_for_test, brain, app_entry.get("launch_target") or name,
                (not foreground_request) and (not is_sensitive), app_entry)
            if launch_res.get("ok"):
                launched_now = True
                for _ in range(16):
                    await asyncio.sleep(0.5)
                    open_wins = _find_open_windows_for_app(app_entry)
                    if open_wins:
                        break
                tr = _ACTIVE_TRACKER.get("t")
                if tr is not None:
                    await asyncio.to_thread(tr.lower_priority)
        except Exception as e:
            return {"ok": False, "key": key, "name": name, "error": f"啟動 {name} 失敗：{e}"}

    if not open_wins:
        return {"ok": False, "key": key, "name": name, "error": f"未能偵測到「{name}」的可見視窗，無法完成實測建圖。"}

    # 2. 偵測模態彈窗並嘗試通用處理（每個彈窗動手前都先確認使用者沒在用電腦；敏感軟體逐一徵求同意）
    modal_notes: List[str] = []
    inspect = await asyncio.to_thread(_gently(_inspect_app_modal_and_windows_sync), proc_name, name)
    tr = _ACTIVE_TRACKER.get("t")
    if tr is not None and launched_now:
        # Store App、交棒啟動的程式追不到程序：記下實測時讀到的視窗屬於哪些程序，收拾時只關它們
        wp = set(getattr(tr, "window_pids", set()))
        for w in (inspect.get("windows") or []):
            if w.get("matched_by") != "process":
                continue   # 只有標題含軟體名稱的視窗可能是使用者自己開的，不記（收拾時不會關它）
            pid = _hwnd_pid(int(w.get("hwnd") or 0))
            if pid and pid not in tr.pre_pids:
                wp.add(pid)
        tr.window_pids = wp
    if inspect.get("has_modal_block"):
        for mw in inspect.get("modal_windows", []):
            if _is_user_using_computer(brain, strict=strict_yield):
                return _paused("modal")
            ok_step, step_msg = await _step_ok(
                f"關閉啟動彈窗「{mw.get('title') or ''}」",
                "會按這個彈窗的確定／關閉按鈕，或送出 Enter／Esc。",
            )
            if not ok_step:
                return _stopped(step_msg)
            _set_learn_step(f"關閉啟動彈窗「{mw.get('title') or ''}」")
            res = await asyncio.to_thread(_try_dismiss_modal_sync, mw)
            if res.get("risky"):
                return {"ok": False, "key": key, "name": name, "skipped_risky_dialog": True,
                        "note": f"「{name}」一開就跳出跟「{res['method'].split(':', 1)[-1]}」有關的視窗"
                                f"（{res.get('modal_title') or ''}），這種會改動電腦或帳號，學習時不碰；"
                                "要學請您自己處理完這個視窗後再指定學習。"}
            if res.get("dismissed"):
                modal_notes.append(f"啟動時偵測到阻擋彈窗「{res['modal_title']}」，實測以 {res['method']} 成功關閉。")
            else:
                modal_notes.append(
                    f"啟動時偵測到自繪阻擋彈窗「{res['modal_title']}」（UIA 與 Enter/Esc 未能直接關閉），"
                    "後續操作遇到此視窗需改用截圖視覺定位按鈕並滑鼠點擊。"
                )
        await asyncio.sleep(0.5)
        inspect = await asyncio.to_thread(_gently(_inspect_app_modal_and_windows_sync), proc_name, name)

    # 3. 對主視窗執行完整 UIA 地圖探索 + 深度展開安全選單／分頁／折疊按鈕挖出隱藏功能
    if inspect.get("windows"):
        ok_step, step_msg = await _step_ok("讀取視窗的介面元件清單", "唯讀，不會點擊或輸入任何東西。")
        if not ok_step:
            return _stopped(step_msg)
    total_controls = 0
    deep_explored = 0
    deep_hidden_added = 0
    interrupted = False
    for w_i, w in enumerate(inspect.get("windows", []), 1):
        w_proc = w.get("process_name") or proc_name
        try:
            _set_learn_step(f"讀取視窗介面元件（第 {w_i} 個視窗：{w.get('title') or name}）")
            res = await asyncio.to_thread(
                _gently(app_atlas.learn_window), w["hwnd"], w_proc, w.get("title", ""), atlas_dir
            )
            total_controls = max(total_controls, int(res.get("total") or 0))
            if is_sensitive:
                continue  # 聊天／付款類只做唯讀地圖，不展開選單
            if _is_user_using_computer(brain, strict=strict_yield):
                interrupted = True
                break
            _set_learn_step(f"展開選單／分頁找出所有功能（第 {w_i} 個視窗）")
            deep_res = await asyncio.to_thread(
                _gently(_deep_explore_ui_and_hidden_features_sync), w["hwnd"], w_proc, atlas_dir, brain, 12, strict_yield
            )
            deep_explored += int(deep_res.get("explored") or 0)
            deep_hidden_added += int(deep_res.get("hidden_added") or 0)
            refreshed = app_atlas.load(w_proc, data_dir=atlas_dir)
            if refreshed:
                total_controls = max(total_controls, len(refreshed.get("controls") or []))
            if deep_res.get("interrupted"):
                interrupted = True
                break
        except Exception:
            pass
    if interrupted or _stop_requested(brain):
        # 已收錄的控制項保留在地圖裡，但不標記為「已實測」，留待下次閒置續測
        return _paused("explore")

    atlas_summary = app_atlas.summarize(proc_name, "", limit=35, data_dir=atlas_dir)
    btn_hidden = app_atlas.extract_button_and_hidden_summary(proc_name, data_dir=atlas_dir)
    test_notes: List[str] = [
        f"已實測啟動並深度探索（視窗數：{len(inspect.get('windows', []))}，收錄控制項：{total_controls}，"
        f"展開選單／分頁／折疊區：{deep_explored} 次，新挖出深層隱藏項：{deep_hidden_added} 項）。",
    ] + modal_notes
    if total_controls <= 6:
        test_notes.append("UIA 控制項較少（可能為自繪 / Electron / DirectUI 介面），操作時應優先結合快捷鍵或視覺截圖點擊。")

    # 4. 更新 profile（含每個按鈕用途清冊、隱藏功能清單與快捷鍵表）與知識庫
    profiles = load_profiles(data_dir)
    prof = profiles.get(key) or {"key": key, "name": name, "process_name": proc_name}
    prof["tested"] = True
    prof["tested_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    prof["modal_handlers"] = modal_notes
    prof["test_notes"] = test_notes
    prof["atlas_summary"] = atlas_summary
    prof["button_catalog"] = btn_hidden.get("button_catalog") or prof.get("button_catalog") or []
    prof["hidden_features"] = btn_hidden.get("hidden_features") or prof.get("hidden_features") or []
    prof["shortcuts_map"] = btn_hidden.get("shortcuts") or prof.get("shortcuts_map") or {}
    prof["ui_control_count"] = total_controls
    if brain is not None:
        _set_learn_step("請 AI 整理使用說明")
        prof["usage_guide"] = await _synthesize_usage_guide(brain, prof)
    profiles[key] = prof
    save_profiles(profiles, data_dir)

    try:
        app_knowledge.save_note(
            app=name,
            task="實測驗證與啟動彈窗處理",
            steps=test_notes,
            shortcuts=prof.get("shortcuts_map") or None,
            origin="live_test",
            verified=True,
            data_dir=knowledge_dir,
        )
        if prof.get("hidden_features") or prof.get("button_catalog"):
            app_knowledge.save_note(
                app=name,
                task="按鈕用途與隱藏功能清冊",
                steps=((prof.get("button_catalog") or [])[:8] + (prof.get("hidden_features") or [])[:8]),
                shortcuts=prof.get("shortcuts_map") or None,
                origin="live_test",
                verified=True,
                data_dir=knowledge_dir,
            )
    except Exception:
        pass

    return {
        "ok": True,
        "key": key,
        "name": name,
        "launched_now": launched_now,
        "controls_mapped": total_controls,
        "deep_explored": deep_explored,
        "hidden_features_count": len(prof.get("hidden_features") or []),
        "modal_notes": modal_notes,
        "test_notes": test_notes,
        "atlas_summary": atlas_summary,
    }


# ---------------------------------------------------------------- 詢問使用者授權 + 完整工作流
async def _ask_user(brain, title: str, reason: str, payload: Dict[str, Any], details: Dict[str, Any]) -> Tuple[bool, str]:
    sec = getattr(brain, "security_guard", None) if brain else None
    if sec is None or not hasattr(sec, "request_user_approval"):
        return False, "缺少安全審批介面，無法取得使用者同意。"
    return await sec.request_user_approval(
        risk_level="LOW_RISK",
        title=title,
        reason=reason,
        action_payload=payload,
        details=details,
    )


def _apply_user_selection(
    targets: List[Dict[str, Any]],
    user_note: str,
    persist_skip_field: str,
    data_dir: Optional[Path] = None,
    honor_existing: bool = True,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    依使用者回覆或既有不願意清單過濾軟體：
    - 先排除 mapper_state 內已標記不掃描/不測試的項目（「永遠不掃」名單）。
      honor_existing=False：使用者這次親自指定要學 → 不管名單照樣學（名單本身不變，之後背景仍會避開）。
    - 若使用者回覆附帶排除條件（例如「跳過: A, B」或「不要測試 X」），將對應項目加入持久化跳過清單。
    """
    state = load_state(data_dir)
    skip_set = set(state.get(persist_skip_field) or [])
    newly: set = set()
    note = (user_note or "").strip()
    if note and any(k in note for k in ("跳過", "排除", "不要", "不測", "skip", "exclude")):
        low_note = note.lower()
        for t in targets:
            nm = str(t.get("name") or "").lower()
            ky = str(t.get("key") or "").lower()
            if (nm and nm in low_note) or (ky and ky in low_note):
                skip_set.add(t["key"])
                newly.add(t["key"])
        state[persist_skip_field] = sorted(skip_set)[-300:]
        save_state(state, data_dir)

    if not honor_existing:
        skip_set = newly          # 只排除這次回覆裡明講要跳過的
    kept = [t for t in targets if t.get("key") not in skip_set]
    skipped = [t for t in targets if t.get("key") in skip_set]
    return kept, skipped


def set_app_opt_out(app_key: str, skip_scan: Optional[bool] = None, skip_test: Optional[bool] = None, data_dir: Optional[Path] = None) -> Dict[str, Any]:
    """供使用者或介面隨時切換某個軟體是否不掃描／不測試。"""
    state = load_state(data_dir)
    scan_skips = set(state.get("skip_scan_keys") or [])
    test_skips = set(state.get("skip_test_keys") or [])
    if skip_scan is True:
        scan_skips.add(app_key)
    elif skip_scan is False:
        scan_skips.discard(app_key)
    if skip_test is True:
        test_skips.add(app_key)
    elif skip_test is False:
        test_skips.discard(app_key)
    state["skip_scan_keys"] = sorted(scan_skips)
    state["skip_test_keys"] = sorted(test_skips)
    save_state(state, data_dir)
    return {"ok": True, "key": app_key, "skip_scan": app_key in scan_skips, "skip_test": app_key in test_skips}


async def run_discovery_and_mapping_flow(
    brain,
    mode: str = "unknown",
    target_app: str = "",
    ask_live_test: bool = True,
    scanner: Optional[Callable[[bool], List[Dict[str, Any]]]] = None,
    data_dir: Optional[Path] = None,
    atlas_dir: Optional[Path] = None,
    knowledge_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    完整兩階段流程：
    1. 掃描並辨識未知軟體 / 新下載軟體 / 全部軟體（不寫死）。
    2. 詢問使用者是否允許構建使用說明與操作地圖。
    3. 同意後構建使用說明與地圖。
    4. 構建完成後，詢問使用者是否允許實際測試補全並確保操作正確。
    5. 同意後進行實測並寫回知識庫。
    """
    diff = detect_unmapped_or_new_apps(force_refresh=True, scanner=scanner, data_dir=data_dir)
    mode_low = (mode or "unknown").strip().lower()

    if mode_low == "single" and target_app.strip():
        targets = _find_matching_scanned_apps(target_app, scanner=scanner)
        if not targets:
            return {"ok": False, "error": f"在本機電腦掃描不到名為「{target_app}」的軟體。"}
        targets = targets[:1]
        ask_title = f"請求授權認識「{targets[0]['name']}」"
        ask_reason = f"是否允許我掃描並了解「{targets[0]['name']}」的功能與介面操作方式？"
    elif mode_low == "new":
        targets = diff["new_apps"]
        if not targets:
            return {"ok": True, "message": "目前沒有偵測到新下載或新安裝的軟體。", "mapped": []}
        names_preview = "、".join(a["name"] for a in targets[:6]) + ("..." if len(targets) > 6 else "")
        ask_title = f"偵測到 {len(targets)} 個新安裝／下載的軟體"
        ask_reason = f"發現新軟體：{names_preview}。是否允許我掃描並學習這些軟體的介面與操作方式？"
    elif mode_low == "all":
        targets = diff["all_apps"]
        ask_title = f"請求掃描電腦已安裝軟體（共 {len(targets)} 個）"
        ask_reason = "是否允許我掃描您電腦目前的軟體清單，以了解各軟體的功能與操作方式？"
    else:
        targets = diff["unmapped_apps"]
        if not targets:
            return {"ok": True, "message": "電腦目前所有已掃描軟體皆已學習完成。", "mapped": []}
        names_preview = "、".join(a["name"] for a in targets[:6]) + ("..." if len(targets) > 6 else "")
        ask_title = f"發現 {len(targets)} 個尚未認識的本機軟體"
        ask_reason = f"包含：{names_preview}。是否允許我掃描並學習這些軟體的使用方式？"

    # Syntra 自己：任何模式都不學、不打開
    targets = [t for t in targets if not is_self_app(t)]
    if not targets:
        return {"ok": True, "mapped": [], "message": "這是 Syntra 自己，不需要也不會打開自己來學。"}

    # 先過濾使用者先前標記為不掃描的軟體（「永遠不掃」只擋背景／批次；使用者親自指定單一軟體時照樣學）
    user_requested = mode_low == "single"
    targets, _ = _apply_user_selection(targets, "", "skip_scan_keys", data_dir=data_dir,
                                       honor_existing=not user_requested)
    if not targets:
        return {"ok": True, "message": "目標軟體已依您的偏好設為不掃描。", "mapped": []}

    # 會動到系統的程式：批次（全機／新軟體／未認識）一律先不學，使用者親自指定才學
    system_skipped: List[Dict[str, Any]] = []
    if mode_low != "single" and brain is not None:
        kinds: Dict[str, int] = {}
        for t in targets:
            k = learn_block_kind(t)
            if k:
                kinds[k] = kinds.get(k, 0) + 1
        if kinds:       # 使用者要求學一整批，裡面有預設不學的：說明原因，讓使用者決定要開放哪幾類
            from . import setting_gate

            def _opened() -> bool:
                apps = ((brain.settings_manager.get_raw() or {}).get("permissions") or {}).get("apps") or {}
                return any(apps.get(LEARN_FLAGS[k]) for k in kinds)
            if await setting_gate.ask(brain, setting_gate.LEARN_SCOPE, setting_gate.reason_learn(kinds), _opened):
                reset_learn_flags()
    if mode_low != "single":
        system_skipped = [t for t in targets if system_tool_auto_learn_blocked(t)]
        targets = [t for t in targets if not system_tool_auto_learn_blocked(t)]
        if not targets:
            return {"ok": True, "mapped": [], "system_tools_skipped": [t["name"] for t in system_skipped],
                    "message": "這批都是驅動、系統管理、安裝／移除類的程式或遊戲，先不學；需要時跟我說要學哪一個。"}

    # 標記聊天/付款性質軟體，不允許自動實測
    for t in targets:
        if is_chat_or_payment_app(t):
            t["chat_or_payment_restricted"] = True

    consent_cb = getattr(brain, "app_consent_callback", None) if brain else None
    if callable(consent_cb) and len(targets) > 1:
        sel_res = await consent_cb(ask_title, ask_reason, targets, "確認掃描勾選軟體", "scan")
        if sel_res is not None:
            selected, skipped, remember = sel_res
            if remember and skipped:
                st = load_state(data_dir)
                sk = set(st.get("skip_scan_keys") or [])
                for s in skipped:
                    if s.get("key"):
                        sk.add(s["key"])
                st["skip_scan_keys"] = sorted(sk)[-400:]
                save_state(st, data_dir)
            if not selected:
                return {"ok": False, "declined": True, "message": "使用者未勾選任何要掃描學習的軟體。"}
            targets = selected
            approved_map = True
            msg = "ok"
        else:
            approved_map, msg = await _ask_user(
                brain,
                title=ask_title,
                reason=ask_reason,
                payload={"action": "discover_and_map_apps", "mode": mode_low, "count": len(targets)},
                details={"kind": "app_mapping_consent", "what": ask_title, "why": ask_reason},
            )
    else:
        approved_map, msg = await _ask_user(
            brain,
            title=ask_title,
            reason=ask_reason,
            payload={"action": "discover_and_map_apps", "mode": mode_low, "count": len(targets)},
            details={"kind": "app_mapping_consent", "what": ask_title, "why": ask_reason},
        )
    if mode_low == "all":
        st = load_state(data_dir)
        st["all_scan_asked_for"] = _version_tag(_current_syntra_version())
        save_state(st, data_dir)
    if not approved_map:
        # 若為新軟體被使用者拒絕掃描，記錄至 skip_scan_keys 避免重複請求
        if mode_low in ("new", "single"):
            st = load_state(data_dir)
            sk = set(st.get("skip_scan_keys") or [])
            for t in targets:
                sk.add(t["key"])
            st["skip_scan_keys"] = sorted(sk)[-300:]
            save_state(st, data_dir)
    if approved_map:
        targets, _ = _apply_user_selection(targets, msg, "skip_scan_keys", data_dir=data_dir,
                                           honor_existing=not user_requested)
    if not approved_map:
        state = load_state(data_dir)
        declined = set(state.get("declined_keys") or [])
        for t in targets[:30]:
            declined.add(t["key"])
        state["declined_keys"] = sorted(declined)[-200:]
        save_state(state, data_dir)
        return {"ok": False, "declined": True, "message": msg or "使用者未同意構建軟體使用說明與操作地圖。"}

    what = (f"學習「{targets[0].get('name')}」" if len(targets) == 1 else f"學習 {len(targets)} 個軟體")
    async with _learning_activity(what):
        return await _mapping_and_test_phase(
            brain, targets, mode_low, system_skipped, ask_live_test, data_dir, atlas_dir, knowledge_dir)


async def _mapping_and_test_phase(
    brain,
    targets: List[Dict[str, Any]],
    mode_low: str,
    system_skipped: List[Dict[str, Any]],
    ask_live_test: bool,
    data_dir: Optional[Path],
    atlas_dir: Optional[Path],
    knowledge_dir: Optional[Path],
) -> Dict[str, Any]:
    """使用者同意後：Phase 1 建使用說明與地圖 → 詢問實測 → Phase 2 實測。每個軟體之間都可被「停止學習」打斷。"""
    # 執行 Phase 1 建圖（若是大量全機掃描，先建完快照與靜態說明）
    mapped_results: List[Dict[str, Any]] = []
    stopped = False
    for app_entry in targets:
        if _stop_requested(brain):
            stopped = True
            break
        if mode_low != "single" and str(app_entry.get("key") or "") in set(load_state(data_dir).get("skip_scan_keys") or []):
            continue   # 批次學到一半被使用者拖進「永遠不掃」（使用者親自指定的單一軟體照樣學）
        with _LEARN_LOCK:
            _LEARN_ACTIVE["what"] = f"認識「{app_entry.get('name') or app_entry.get('key') or ''}」"
            _LEARN_ACTIVE["key"] = str(app_entry.get("key") or "")
            _LEARN_ACTIVE["name"] = str(app_entry.get("name") or "")
        _set_learn_step(f"讀本機資料建立說明（第 {len(mapped_results) + 1}／{len(targets)} 個）")
        # 批次大量軟體時先以本機資料建檔，單一或少量（<= 5）時呼叫 LLM 深入歸納
        use_brain = brain if len(targets) <= 5 else None
        res = await build_app_guide_and_map(
            app_entry, brain=use_brain, data_dir=data_dir, atlas_dir=atlas_dir, knowledge_dir=knowledge_dir
        )
        mapped_results.append({"key": res["key"], "name": res["name"], "process_name": res["process_name"]})

    state = load_state(data_dir)
    state["initialized"] = True
    state["mapped_version"] = _current_syntra_version()
    state["last_scan_ts"] = time.time()
    save_state(state, data_dir)

    out: Dict[str, Any] = {
        "ok": True,
        "mapped_count": len(mapped_results),
        "mapped": mapped_results[:30],
        "tested": [],
    }
    if system_skipped:
        out["system_tools_skipped"] = [t["name"] for t in system_skipped]
    if stopped:
        out["stopped_by_user"] = True
        out["note"] = (f"已依您的要求停止學習：完成 {len(mapped_results)}/{len(targets)} 個軟體的使用說明，"
                       "其餘這次先不學，也不會進行實測。")
        return out

    if not ask_live_test or not targets:
        return out

    # 第二階段：建圖完成後，詢問使用者是否允許實際測試補全並確保操作正確
    requested_now = mode_low == "single"
    test_targets, _ = _apply_user_selection(targets, "", "skip_test_keys", data_dir=data_dir,
                                            honor_existing=not requested_now)
    if not test_targets:
        out["note"] = "目標軟體皆已依您的偏好設為不實際測試。"
        return out
    # 使用者親自指定單一軟體 → 插隊立即測；批次掃描時聊天／付款類不排入（需使用者單獨指定並盯場）
    sensitive_skipped: List[Dict[str, Any]] = []
    if not requested_now:
        sensitive_skipped = [t for t in test_targets if _auto_learn_blocked(t)]
        test_targets = [t for t in test_targets if not _auto_learn_blocked(t)]
        if sensitive_skipped:
            out["sensitive_not_queued"] = [t["name"] for t in sensitive_skipped]
        if not test_targets:
            out["note"] = "這批軟體屬聊天／付款類，不會自動實測；若需要，請單獨指定並由您盯場逐步確認。"
            return out
    test_names = "、".join(t["name"] for t in test_targets[:6]) + (f" 等 {len(test_targets)} 個" if len(test_targets) > 6 else "")
    when_text = ("現在就打開它實際操作一次" if requested_now
                 else "在您沒有使用電腦時於背景逐一打開實際操作一次（您一動滑鼠鍵盤就會暫停，下次閒置再接著測）")
    approved_test, test_msg = await _ask_user(
        brain,
        title=f"是否允許實際測試並補全「{test_names}」的操作地圖？",
        reason=(
            f"已完成 {len(mapped_results)} 個軟體的初步使用說明與操作地圖構建。"
            f"是否允許我{when_text}，確認操作方式正確？"
            "（若測試過程需要存檔，會在桌面建立暫存測試資料夾，測試完畢後會一次自動刪除。）"
        ),
        payload={"action": "live_test_app_map", "targets": [t["key"] for t in test_targets]},
        details={"kind": "app_live_test_consent", "what": f"實測補全：{test_names}", "why": "確保操作路徑與彈窗處理正確"},
    )
    if approved_test:
        test_targets, _ = _apply_user_selection(test_targets, test_msg, "skip_test_keys", data_dir=data_dir,
                                                honor_existing=not requested_now)
    if not approved_test:
        out["live_test_declined"] = True
        out["note"] = test_msg or "已完成使用說明與初步地圖建構；使用者暫不允許實際啟動測試。"
        return out

    tested_results: List[Dict[str, Any]] = []
    if requested_now:
        # 插隊：使用者當下要用的軟體優先測，其餘軟體仍照背景閒置排程慢慢測
        sandbox = LazyTestSandbox()
        try:
            for app_entry in test_targets:
                t_res = await live_test_and_complete_map(
                    app_entry, brain=brain, data_dir=data_dir, atlas_dir=atlas_dir,
                    knowledge_dir=knowledge_dir, sandbox_dir=sandbox, foreground_request=True,
                )
                if t_res.get("paused_for_user"):
                    enqueue_test_targets([app_entry], data_dir=data_dir, front=True)
                tested_results.append(t_res)
                if _stop_requested(brain):
                    out["stopped_by_user"] = True
                    break
        finally:
            sandbox.cleanup()
    else:
        # 全部排入待測佇列（不截斷），現在若剛好閒置就先測幾個，其餘交給閒置排程與下次開機續測
        enqueue_test_targets(test_targets, data_dir=data_dir)
        worker = await run_idle_test_worker(brain, data_dir=data_dir, atlas_dir=atlas_dir, knowledge_dir=knowledge_dir)
        tested_results = list(worker.get("results") or [])
        if worker.get("stopped_by_user"):
            out["stopped_by_user"] = True
        if worker.get("auto_paused"):
            out["auto_paused"] = True
    out["tested"] = tested_results
    out["queued_remaining"] = has_pending_test_queue(data_dir)
    if out.get("stopped_by_user"):
        out["note"] = (f"已依您的要求停止學習；還有 {out['queued_remaining']} 個軟體留在待測清單，"
                       "自動學習已暫停，要繼續時說「繼續學軟體」。")
    elif out.get("auto_paused") and out["queued_remaining"]:
        out["note"] = (f"自動學軟體目前是暫停狀態，{out['queued_remaining']} 個軟體已排進待測清單；"
                       "說「繼續學軟體」或從系統匣恢復後才會開始實測。")
    elif out["queued_remaining"]:
        out["note"] = f"還有 {out['queued_remaining']} 個軟體排在背景待測，會在您沒使用電腦時繼續（關機後下次開機也會接著測）。"
    return out


# ---------------------------------------------------------------- 給 context_for / howto 查詢
def search_profiles_by_intent(query: str, limit: int = 5, data_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """依使用者描述的功能/意圖（例如「看盤」「技術分析」「剪輯」），在動態學到的 usage_guide 與 metadata 中搜尋本機軟體。"""
    profiles = load_profiles(data_dir)
    if not profiles or not query:
        return []
    q_low = query.lower()
    terms: List[str] = [w for w in re.findall(r"[a-z0-9]{2,}", q_low)]
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", q_low):
        if len(seg) <= 4:
            terms.append(seg)
        for i in range(len(seg) - 1):
            terms.append(seg[i : i + 2])
    terms = list(dict.fromkeys(terms))
    if not terms:
        return []
    scored = []
    for prof in profiles.values():
        hay = " ".join([
            str(prof.get("name") or ""),
            str(prof.get("publisher") or ""),
            str(prof.get("usage_guide") or ""),
            str((prof.get("metadata") or {}).get("FileDescription") or ""),
            str(prof.get("atlas_summary") or ""),
        ]).lower()
        hits = sum(2 if t in str(prof.get("name") or "").lower() else (1 if t in hay else 0) for t in terms)
        if hits > 0:
            scored.append((hits, prof))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [p for _, p in scored[:limit]]


def find_profile_for_text(text: str, data_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """從使用者對話文字中動態比對已建圖的軟體（不寫死）。"""
    profiles = load_profiles(data_dir)
    if not profiles or not text:
        return []
    low = text.lower()
    low_compact = re.sub(r"[\s_\-]+", "", low)
    matched: List[Dict[str, Any]] = []
    for key, prof in profiles.items():
        name = str(prof.get("name") or "").lower()
        proc = str(prof.get("process_name") or "").lower().removesuffix(".exe")
        candidates = [c for c in (key.lower(), name, proc) if len(c) >= 2]
        if any((c in low) or (re.sub(r"[\s_\-]+", "", c) in low_compact) for c in candidates):
            matched.append(prof)
    return matched


def render_profile_context(prof: Dict[str, Any], query: str = "", atlas_dir: Optional[Path] = None) -> str:
    """組合動態學習到的使用說明、按鈕用途、隱藏功能、彈窗處理與實測 UI 地圖。"""
    parts: List[str] = [f"#### 📘 {prof.get('name')}（動態學習檔案，已實測：{bool(prof.get('tested'))}）"]
    offer = prof.get("update_offer")
    if offer and not (prof.get("version") and prof.get("version") in (offer.get("offered_versions") or [])):
        vers = "、".join(offer.get("offered_versions") or []) or "新版"
        parts.append(f"🔔 這個軟體曾跳出更新彈窗（{offer.get('seen_at')}）：有 {vers} 可安裝，目前還沒裝。"
                     "要不要更新請先問使用者，不要自己按安裝。")
    upd = prof.get("update_info")
    if upd and _update_still_relevant(upd, prof, atlas_dir):
        info = dict(upd)
        if info.get("process_name"):
            info["ui_changes"] = app_atlas.whats_new(info["process_name"], data_dir=atlas_dir)
        parts.append(render_update_notice(info))
    guide = str(prof.get("usage_guide") or "").strip()
    if guide:
        parts.append(guide[:900])
    hidden_feats = prof.get("hidden_features") or []
    if hidden_feats:
        parts.append("已探測深層／隱藏功能：\n" + "\n".join(f"- {h}" for h in hidden_feats[:8]))
    static_hid = prof.get("static_hidden") or {}
    if static_hid.get("cli_flags"):
        parts.append("命令列進階參數：" + ", ".join(static_hid["cli_flags"][:12]))
    modals = prof.get("modal_handlers") or []
    if modals:
        parts.append("啟動彈窗與實測備註：\n" + "\n".join(f"- {m}" for m in modals[:4]))
    proc = str(prof.get("process_name") or "").strip()
    if proc:
        atlas_txt = app_atlas.summarize(proc, query, limit=18, data_dir=atlas_dir)
        if atlas_txt:
            parts.append(atlas_txt)
    return "\n".join(parts)


async def check_new_apps_on_startup_or_turn(
    brain,
    data_dir: Optional[Path] = None,
    scanner: Optional[Callable[[bool], List[Dict[str, Any]]]] = None,
) -> Optional[Dict[str, Any]]:
    """
    輕量檢查：若從未掃描過電腦軟體，或偵測到新下載/新安裝的軟體，
    通知使用者並詢問是否允許構建使用說明與操作地圖（同批不重複打擾）。
    """
    if not model_ready(brain):
        # 第一次安裝還沒接模型：先不掃描、不記時間，接好模型後再從頭開始
        return {"ok": False, "waiting_for_model": True, "message": NO_MODEL_MESSAGE}
    if auto_learning_paused(data_dir):
        return None   # 使用者暫停了自動學軟體：不掃描、不跳詢問
    from .yield_resources import under_pressure
    if _gaming_now() or under_pressure():
        return None   # 正在玩遊戲或電腦吃緊：不掃描、不碰模型，下次開啟或下一輪對話再看
    state = load_state(data_dir)
    now = time.time()
    # 被動偵測：只有登錄檔／開始功能表／桌面真的有安裝、移除、更新的變動才重新比對；沒變動就一個檔案都不讀
    sig = await asyncio.to_thread(_gently(install_change_signature))
    if state.get("initialized") and not _needs_version_scan_ask(state):
        if sig and state.get("install_sig") == sig:
            return None
        if not sig and now - float(state.get("last_scan_ts") or 0.0) < APP_RESCAN_INTERVAL_SEC:
            return None
    # 真的有東西要比對才確認模型能用（以前每次開啟都先測，白白叫醒模型）
    if not await ensure_model_working(brain):
        return {"ok": False, "waiting_for_model": True, "model_broken": True, "message": MODEL_BROKEN_MESSAGE}
    diff = await asyncio.to_thread(_gently(detect_unmapped_or_new_apps), True, scanner, data_dir)
    declined = set(state.get("declined_keys") or [])
    state["last_scan_ts"] = now
    if sig:
        state["install_sig"] = sig
    save_state(state, data_dir)
    updates: List[Dict[str, Any]] = []
    if diff.get("updated_apps"):
        # 軟體更新只讀本機資料（版本、更新紀錄檔），不開程式，所以不用另外徵詢同意
        try:
            updates = await asyncio.to_thread(_gently(handle_updated_apps), diff["updated_apps"], data_dir)
        except Exception as e:
            logger.debug("處理軟體更新略過：%s", e)
        if updates:
            _notify_updates(brain, updates)

    if diff["is_initial"] and diff["all_apps"]:
        return await run_discovery_and_mapping_flow(
            brain, mode="all", ask_live_test=True, scanner=scanner, data_dir=data_dir
        )

    pending_new = [a for a in diff["new_apps"] if a.get("key") not in declined]
    if pending_new:
        return await run_discovery_and_mapping_flow(
            brain, mode="new", ask_live_test=True, scanner=scanner, data_dir=data_dir
        )
    if updates:
        return {"ok": True, "updated": updates}
    return None


def _notify_updates(brain, updates: List[Dict[str, Any]]) -> None:
    """有軟體更新時通知使用者（有通知管道才送，沒有就只留在知識庫給代理看）。"""
    names = "、".join(f"{u['name']}（{u.get('from') or '舊版'}→{u.get('to') or '新版'}）" for u in updates[:5])
    msg = f"🔄 偵測到軟體更新：{names}。下次用到時我會先重新認識它的新介面。"
    for attr in ("notify_user", "push_notification"):
        fn = getattr(brain, attr, None) if brain is not None else None
        if callable(fn):
            try:
                res = fn(msg)
                if asyncio.iscoroutine(res):
                    asyncio.ensure_future(res)
                return
            except Exception:
                pass


def _update_still_relevant(upd: Dict[str, Any], prof: Dict[str, Any], atlas_dir: Optional[Path] = None,
                           days: float = 14.0) -> bool:
    """更新提醒要顯示多久：介面還沒重新學完，或更新後兩週內。"""
    proc = upd.get("process_name") or prof.get("process_name")
    if proc:
        atlas = app_atlas.load(proc, atlas_dir) or {}
        if atlas.get("update_pending"):
            return True
    try:
        ts = time.mktime(time.strptime(str(upd.get("detected_at")), "%Y-%m-%d %H:%M:%S"))
        return time.time() - ts < days * 86400
    except Exception:
        return False
