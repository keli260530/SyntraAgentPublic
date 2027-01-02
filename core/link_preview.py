"""畫布「🔗 連結」卡片的網頁預覽：網頁標題、說明、縮圖（og:image）。

- 只在使用者把連結放上畫布時讀一次，結果存在「文件\\Syntra」的快取，之後重開不用再連網。
- 每一次連線（含轉址）都先過對外連線閘道（egress_gateway）：內網、中繼資料位址一律不連。
- 不帶任何 cookie 或帳號資訊；網頁最多讀 600 KB、圖片最多 4 MB。"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Optional
from urllib.parse import urljoin, urlparse
from core import safe_io

MAX_HTML = 600_000
MAX_IMAGE = 4_000_000
TIMEOUT = 8.0
RETRY_AFTER = 6 * 3600          # 讀不到的網址：6 小時後才再試
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"

_lock = threading.Lock()
_running: set = set()
_mem: Dict[str, dict] = {}


def _cache_dir() -> Path:
    try:
        from core.runtime_paths import user_data_root
        d = Path(user_data_root()) / "cache" / "link_previews"
    except Exception:
        d = Path.home() / ".syntra_cache" / "link_previews"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _key(url: str) -> str:
    return hashlib.sha1(url.strip().encode("utf-8")).hexdigest()[:20]


def normalize(url: str) -> str:
    u = (url or "").strip()
    if u and "://" not in u:
        u = "https://" + u
    return u


def cached(url: str) -> Optional[dict]:
    """有快取就回傳 {title, desc, site, image}（image 是本機圖檔路徑或空字串），沒有回傳 None。"""
    url = normalize(url)
    if not url:
        return None
    with _lock:
        if url in _mem:
            return _mem[url]
    f = _cache_dir() / (_key(url) + ".json")
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if d.get("error") and time.time() - float(d.get("at", 0)) > RETRY_AFTER:
        return None
    if d.get("image") and not Path(d["image"]).exists():
        d["image"] = ""
    with _lock:
        _mem[url] = d
    return d


def _get(client, url: str, limit: int):
    """自己跟著轉址走，每一跳都先問閘道；回傳（最後網址, 內容 bytes, content-type）。"""
    from core import egress_gateway as eg
    for _ in range(6):
        d = eg.check_url(url, tool="link_preview")
        if not d.allowed:
            raise PermissionError(d.reason or "這個網址不允許連線")
        with client.stream("GET", url) as r:
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                url = urljoin(url, r.headers["location"])
                continue
            r.raise_for_status()
            buf = bytearray()
            for chunk in r.iter_bytes():
                buf += chunk
                if len(buf) >= limit:
                    break
            return url, bytes(buf[:limit]), r.headers.get("content-type", "")
    raise RuntimeError("轉址太多次")


def _parse(html: bytes, ctype: str, base: str) -> dict:
    from bs4 import BeautifulSoup
    enc = None
    if "charset=" in ctype.lower():
        enc = ctype.lower().split("charset=", 1)[1].split(";")[0].strip()
    soup = BeautifulSoup(html, "html.parser", from_encoding=enc)

    def meta(*names):
        for n in names:
            tag = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
            if tag and tag.get("content"):
                return " ".join(tag["content"].split())
        return ""
    title = meta("og:title", "twitter:title") or (soup.title.get_text(" ", strip=True) if soup.title else "")
    desc = meta("og:description", "twitter:description", "description")
    img = meta("og:image", "og:image:url", "twitter:image", "twitter:image:src")
    site = meta("og:site_name") or urlparse(base).hostname or ""
    if not img:
        icon = soup.find("link", rel=lambda v: v and "apple-touch-icon" in " ".join(v).lower())
        img = icon.get("href", "") if icon else ""
    return {"title": title[:200], "desc": desc[:400], "site": site[:80],
            "image_url": urljoin(base, img) if img else ""}


def fetch(url: str) -> dict:
    """連網讀預覽（會花幾秒，請在背景執行）。結果寫進快取並回傳。"""
    import httpx
    url = normalize(url)
    out = {"title": "", "desc": "", "site": urlparse(url).hostname or "", "image": "", "at": time.time()}
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=False, headers={
                "User-Agent": _UA, "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8"}) as c:
            final, html, ctype = _get(c, url, MAX_HTML)
            if ctype.startswith("image/"):
                info = {"title": Path(urlparse(final).path).name, "desc": "", "site": out["site"],
                        "image_url": final}
            else:
                info = _parse(html, ctype, final)
            out.update(title=info["title"], desc=info["desc"], site=info["site"] or out["site"])
            if info["image_url"]:
                try:
                    _, data, ictype = _get(c, info["image_url"], MAX_IMAGE)
                    if data and (ictype.startswith("image/") or data[:4] in (b"\x89PNG", b"GIF8", b"RIFF")
                                 or data[:2] == b"\xff\xd8"):
                        p = _cache_dir() / (_key(url) + ".img")
                        p.write_bytes(data)
                        out["image"] = str(p)
                except Exception:
                    pass             # 縮圖讀不到不影響標題與說明
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)[:200]
    try:
        safe_io.write_text(_cache_dir() / (_key(url) + ".json"), json.dumps(out, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    with _lock:
        _mem[url] = out
    return out


def request(url: str, on_done: Callable[[dict], None]) -> None:
    """沒有快取時在背景讀一次；同一個網址同時只會讀一次。讀完呼叫 on_done（在背景執行緒）。"""
    url = normalize(url)
    if not url or cached(url) is not None:
        return
    with _lock:
        if url in _running:
            return
        _running.add(url)

    def work():
        try:
            on_done(fetch(url))
        finally:
            with _lock:
                _running.discard(url)
    threading.Thread(target=work, daemon=True, name="link-preview").start()


def forget(url: str) -> None:
    url = normalize(url)
    with _lock:
        _mem.pop(url, None)
    for ext in (".json", ".img"):
        try:
            (_cache_dir() / (_key(url) + ext)).unlink()
        except OSError:
            pass
