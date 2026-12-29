"""對話搜尋：依標題或內容模糊搜尋所有保存的對話（不需要 Qt，可在背景執行緒跑）。

- 不分大小寫、全形半形（NFKC），多個關鍵字用空白隔開時每個都要出現（順序不拘）。
- 標題命中排最前；標題字依序出現（例如「週報」找得到「每週工作報告」）也算模糊命中。
- 內容命中會回傳附近的一小段文字，讓清單顯示「在哪裡找到」。
- 每個對話檔依修改時間快取內容，只重讀有變的檔案；圖片（base64）不讀。
"""
from __future__ import annotations

import json
import threading
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SNIPPET_RADIUS = 18
MAX_TEXT_PER_SESSION = 400_000       # 單一對話最多讀這麼多字，避免超大對話拖慢搜尋

_cache: Dict[str, Tuple[float, int, str]] = {}   # path -> (mtime, size, 已正規化的內容)
_raw_cache: Dict[str, str] = {}                  # path -> 原始內容（顯示片段用）
_lock = threading.Lock()


def normalize(s: str) -> str:
    return unicodedata.normalize("NFKC", str(s or "")).lower()


def _terms(query: str) -> List[str]:
    return [t for t in normalize(query).split() if t]


def _message_text(m: Any) -> str:
    if not isinstance(m, dict):
        return ""
    parts = []
    for k in ("text", "content"):
        v = m.get(k)
        if isinstance(v, str):
            parts.append(v)
        elif isinstance(v, list):                    # [{"type":"text","text":...}, ...]
            for p in v:
                if isinstance(p, dict) and isinstance(p.get("text"), str):
                    parts.append(p["text"])
    return "\n".join(parts)


def _session_text(path: Path) -> Tuple[str, str]:
    """回傳（原始內容, 正規化內容）。有快取且檔案沒變就不重讀。"""
    key = str(path)
    try:
        st = path.stat()
    except OSError:
        return "", ""
    with _lock:
        c = _cache.get(key)
        if c and c[0] == st.st_mtime and c[1] == st.st_size:
            return _raw_cache.get(key, ""), c[2]
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        data = {}
    msgs = data.get("messages") if isinstance(data, dict) else data
    raw = "\n".join(t for t in (_message_text(m) for m in (msgs or [])) if t)[:MAX_TEXT_PER_SESSION]
    norm = normalize(raw)
    with _lock:
        _cache[key] = (st.st_mtime, st.st_size, norm)
        _raw_cache[key] = raw
    return raw, norm


def _subsequence(needle: str, hay: str) -> bool:
    it = iter(hay)
    return all(ch in it for ch in needle)


def _snippet(raw: str, norm: str, term: str) -> str:
    i = norm.find(term)
    if i < 0:
        return ""
    # NFKC 幾乎不改長度；長度不同時用正規化文字取片段，避免位置錯開
    src = raw if len(raw) == len(norm) else norm
    a = max(0, i - SNIPPET_RADIUS)
    b = min(len(src), i + len(term) + SNIPPET_RADIUS)
    text = " ".join(src[a:b].split())
    return ("…" if a > 0 else "") + text + ("…" if b < len(src) else "")


def search(query: str, sessions: List[Dict[str, Any]], storage_dir: Path,
           should_stop=None, path_for=None) -> List[Dict[str, Any]]:
    """sessions：history_manager.list_sessions() 的項目（含 id、title、updated_at）。
    回傳排好序的命中結果：{"session": s, "where": "title"|"fuzzy"|"content", "snippet": str}"""
    terms = _terms(query)
    if not terms:
        return []
    joined = "".join(terms)
    hits: List[Tuple[int, float, Dict[str, Any]]] = []
    for s in sessions:
        if should_stop and should_stop():
            return []
        title = normalize(s.get("title") or "")
        upd = float(s.get("updated_at") or 0)
        if all(t in title for t in terms):
            hits.append((0, -upd, {"session": s, "where": "title", "snippet": ""}))
            continue
        path = path_for(s.get("id")) if path_for else Path(storage_dir) / f"{s.get('id')}.json"
        raw, norm = _session_text(Path(path))
        hay_ok = all((t in title) or (t in norm) for t in terms)
        if hay_ok:
            miss = [t for t in terms if t not in title]
            snip = _snippet(raw, norm, miss[0]) if miss else ""
            hits.append((2, -upd, {"session": s, "where": "content", "snippet": snip}))
            continue
        if len(joined) >= 2 and _subsequence(joined, title):
            hits.append((1, -upd, {"session": s, "where": "fuzzy", "snippet": ""}))
    hits.sort(key=lambda h: (h[0], h[1]))
    return [h[2] for h in hits]


def forget(path: Optional[Path] = None) -> None:
    with _lock:
        if path is None:
            _cache.clear(); _raw_cache.clear()
        else:
            _cache.pop(str(path), None); _raw_cache.pop(str(path), None)
