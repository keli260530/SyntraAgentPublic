"""登入後的 Google 帳號資訊（名字、Email、頭像），給「以 xxx 的身分繼續使用」卡片用。

- 用已授權的 Drive「about」讀（不需要多要權限）；頭像下載前先過對外連線閘道。
- 存在「文件\\Syntra\\cache\\google_account」，登出時一起清掉。
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Callable, Dict, Optional
from core import safe_io

_lock = threading.Lock()
_busy = False


def _dir() -> Path:
    from core.runtime_paths import user_data_root
    d = Path(user_data_root()) / "cache" / "google_account"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cached() -> Dict[str, str]:
    """回傳 {name, email, avatar}；沒有就是空 dict。avatar 是本機圖檔路徑（可能是空字串）。"""
    try:
        d = json.loads((_dir() / "account.json").read_text(encoding="utf-8"))
        if isinstance(d, dict) and d.get("email"):
            av = _dir() / "avatar.img"
            d["avatar"] = str(av) if av.exists() else ""
            return d
    except Exception:
        pass
    return {}


def clear() -> None:
    for n in ("account.json", "avatar.img"):
        try:
            (_dir() / n).unlink()
        except Exception:
            pass


def _download_avatar(url: str) -> None:
    import httpx
    from urllib.parse import urljoin
    from core import egress_gateway as eg
    with httpx.Client(timeout=10, follow_redirects=False) as c:
        for _ in range(5):
            if not eg.check_url(url, tool="google_account").allowed:
                return
            r = c.get(url)
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                url = urljoin(url, r.headers["location"])
                continue
            if r.status_code == 200 and len(r.content) < 2_000_000:
                (_dir() / "avatar.img").write_bytes(r.content)
            return


def fetch(suite) -> Dict[str, str]:
    """向 Google 讀目前帳號（要在背景執行緒呼叫）。"""
    svc = suite._get_service("drive", "v3")
    u = (svc.about().get(fields="user(displayName,emailAddress,photoLink)").execute() or {}).get("user") or {}
    info = {"name": str(u.get("displayName") or ""), "email": str(u.get("emailAddress") or "")}
    if not info["email"]:
        return {}
    safe_io.write_text(_dir() / "account.json", json.dumps(info, ensure_ascii=False), encoding="utf-8")
    photo = str(u.get("photoLink") or "")
    if photo.startswith("https://"):
        try:
            _download_avatar(photo)
        except Exception:
            pass
    return cached()


def request(suite, on_done: Callable[[Dict[str, str]], None]) -> None:
    """背景讀帳號，讀完呼叫 on_done（在背景執行緒，呼叫端自己切回介面執行緒）。"""
    global _busy
    with _lock:
        if _busy:
            return
        _busy = True

    def run():
        global _busy
        info: Dict[str, str] = {}
        try:
            if suite.is_authenticated():
                info = fetch(suite)
        except Exception:
            info = cached()
        finally:
            with _lock:
                _busy = False
        try:
            on_done(info)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True, name="GoogleAccount").start()


# ---------------------------------------------------------------- 登入完成頁（瀏覽器那一頁）
_PAGE_TEXT = {
    "zh_TW": ("登入成功", "已經連結你的 Google 帳號，可以關閉這個分頁，回到 Syntra。"),
    "zh_CN": ("登录成功", "已经关联你的 Google 账号，可以关闭这个标签页，回到 Syntra。"),
    "en": ("You're signed in", "Your Google account is connected. You can close this tab and return to Syntra."),
    "ja": ("ログインしました", "Google アカウントを接続しました。このタブを閉じて Syntra に戻ってください。"),
    "ko": ("로그인되었습니다", "Google 계정이 연결되었습니다. 이 탭을 닫고 Syntra로 돌아가세요."),
}


def success_page_html(lang: Optional[str] = None) -> str:
    if not lang:
        try:
            from core.i18n import i18n
            lang = i18n.get_language()
        except Exception:
            lang = "zh_TW"
    title, body = _PAGE_TEXT.get(lang or "", _PAGE_TEXT["en"])
    return f"""<!DOCTYPE html><html lang="{(lang or 'en').replace('_', '-')}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Syntra · {title}</title>
<style>
html,body{{height:100%;margin:0}}
body{{display:flex;align-items:center;justify-content:center;background:#0e1015;color:#e6e8ec;
font-family:"Segoe UI","Microsoft JhengHei UI","Yu Gothic UI","Malgun Gothic",Roboto,sans-serif}}
.card{{background:#151821;border:1px solid rgba(255,255,255,.08);border-radius:16px;padding:40px 44px;
max-width:420px;text-align:center;box-shadow:0 20px 60px rgba(0,0,0,.45)}}
.ok{{width:56px;height:56px;border-radius:50%;background:rgba(74,222,128,.12);display:flex;align-items:center;
justify-content:center;margin:0 auto 18px}}
h1{{font-size:22px;margin:0 0 10px;font-weight:600}}
p{{color:#9aa3b2;font-size:15px;line-height:1.6;margin:0}}
.brand{{margin-top:26px;color:#6b7280;font-size:13px;letter-spacing:.04em}}
</style></head><body><div class="card">
<div class="ok"><svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#4ade80" stroke-width="2.5"
stroke-linecap="round" stroke-linejoin="round"><path d="M5 12l5 5L20 7"/></svg></div>
<h1>{title}</h1><p>{body}</p><div class="brand">SYNTRA</div></div>
<script>setTimeout(function(){{try{{window.close()}}catch(e){{}}}},4000)</script></body></html>"""


def install_html_success_page() -> None:
    """google_auth_oauthlib 的回呼頁固定用 text/plain；內容是 HTML 時改成 text/html。"""
    try:
        import wsgiref.util
        from google_auth_oauthlib import flow as _flow
    except Exception:
        return
    app = getattr(_flow, "_RedirectWSGIApp", None)
    if app is None or getattr(app, "_syntra_html", False):
        return

    def __call__(self, environ, start_response):
        msg = self._success_message or ""
        ctype = "text/html; charset=utf-8" if msg.lstrip().startswith("<") else "text/plain; charset=utf-8"
        start_response("200 OK", [("Content-type", ctype)])
        self.last_request_uri = wsgiref.util.request_uri(environ)
        return [msg.encode("utf-8")]
    app.__call__ = __call__
    app._syntra_html = True
