"""隱私權政策／服務條款／退款政策：程式裡內建一份，打開就能看；背景自動從官網抓最新版蓋上去。

讀取順序：上次從官網抓到的最新版（文件\\Syntra\\cache\\legal）→ 安裝時內建的版本（assets\\legal）。
沒網路、官網連不上都還看得到內建版或上次的版本。抓官網前先過對外連線閘道；一天最多檢查一次。
"""
from __future__ import annotations

import functools
import json
import re
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Optional
from core import safe_io

SITE = "https://syntraagent.keli260530.workers.dev"
DOCS = {"privacy": "隱私權政策", "terms": "服務條款", "refund": "退款政策"}
CHECK_EVERY = 24 * 3600
_lock = threading.Lock()
_busy: set = set()


def url(doc: str) -> str:
    return f"{SITE}/{doc}.html"


def _cache_dir() -> Path:
    from core.runtime_paths import user_data_root
    d = Path(user_data_root()) / "cache" / "legal"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _bundled_dir() -> Path:
    from core.runtime_paths import runtime_base_dir
    return Path(runtime_base_dir()) / "assets" / "legal"


def extract_article(page_html: str) -> str:
    """從官網整頁取出條文本身（去掉導覽列、頁尾、script、style）。"""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(page_html, "html.parser")
    art = soup.find("article", class_="legal-article") or soup.find("main") or soup.body
    if art is None:
        return ""
    for bad in art.find_all(["script", "style", "nav", "iframe", "form", "button"]):
        bad.decompose()
    for tag in art.find_all(True):
        for attr in list(tag.attrs):
            if attr.lower().startswith("on") or attr in ("style", "class", "id"):
                del tag.attrs[attr]
    return str(art)


def updated_on(article_html: str) -> str:
    m = re.search(r"最後更新[:：]\s*([0-9]{4}\s*年\s*[0-9]{1,2}\s*月\s*[0-9]{1,2}\s*日)", article_html)
    return re.sub(r"\s+", "", m.group(1)) if m else ""


def load(doc: str) -> Dict[str, str]:
    """回傳 {html, source: latest|bundled|none, fetched_at, updated}。"""
    c = _cache_dir() / f"{doc}.html"
    meta = {}
    try:
        meta = json.loads((_cache_dir() / f"{doc}.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    for path, src in ((c, "latest"), (_bundled_dir() / f"{doc}.html", "bundled")):
        try:
            h = path.read_text(encoding="utf-8")
            if h.strip():
                return {"html": h, "source": src, "fetched_at": str(meta.get("fetched_at", "")) if src == "latest" else "",
                        "updated": updated_on(h)}
        except Exception:
            continue
    return {"html": "", "source": "none", "fetched_at": "", "updated": ""}


def _due(doc: str) -> bool:
    try:
        meta = json.loads((_cache_dir() / f"{doc}.json").read_text(encoding="utf-8"))
        return time.time() - float(meta.get("checked", 0)) > CHECK_EVERY
    except Exception:
        return True


_ssl_lock = threading.Lock()


@functools.lru_cache(maxsize=1)
def _ssl_context():
    """憑證清單讀一次要好幾十萬次小讀取；三份文件共用同一份，不要各讀各的。"""
    import httpx
    return httpx.create_ssl_context()


def fetch(doc: str) -> Optional[bool]:
    """抓官網最新版；內容有變才寫入。回傳 True＝更新了、False＝已是最新、None＝連不上。（在背景執行緒呼叫）"""
    import httpx
    from core import egress_gateway as eg
    u = url(doc)
    if not eg.check_url(u, tool="legal_docs").allowed:
        return None
    with _ssl_lock:            # 三份文件同時查時，只有第一個真的去讀
        ctx = _ssl_context()
    with httpx.Client(timeout=15, follow_redirects=False, verify=ctx) as cl:
        r = cl.get(u)
    meta_p = _cache_dir() / f"{doc}.json"
    meta = {"checked": time.time(), "fetched_at": time.strftime("%Y-%m-%d %H:%M")}
    if r.status_code != 200 or len(r.content) > 2_000_000:
        old = {}
        try:
            old = json.loads(meta_p.read_text(encoding="utf-8"))
        except Exception:
            pass
        old["checked"] = time.time()
        safe_io.write_text(meta_p, json.dumps(old), encoding="utf-8")
        return None
    art = extract_article(r.text)
    if not art or len(art) < 200:
        return None
    p = _cache_dir() / f"{doc}.html"
    changed = not p.exists() or p.read_text(encoding="utf-8") != art
    if changed:
        p.write_text(art, encoding="utf-8")
    safe_io.write_text(meta_p, json.dumps(meta), encoding="utf-8")
    return changed


def refresh(doc: Optional[str] = None, force: bool = False, on_done: Optional[Callable[[str, Optional[bool]], None]] = None) -> None:
    """背景檢查官網（一天一次；force 就馬上查）。on_done(doc, changed) 在背景執行緒被呼叫。"""
    docs = [doc] if doc else list(DOCS)

    def run(d):
        changed = None
        try:
            changed = fetch(d)
        except Exception:
            changed = None
        finally:
            with _lock:
                _busy.discard(d)
        if on_done:
            try:
                on_done(d, changed)
            except Exception:
                pass
    for d in docs:
        if not force and not _due(d):
            continue
        with _lock:
            if d in _busy:
                continue
            _busy.add(d)
        threading.Thread(target=run, args=(d,), daemon=True, name=f"Legal-{d}").start()
