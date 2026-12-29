# -*- coding: utf-8 -*-
"""
個資外流防護：AI 讀過使用者的檔案、信件、記憶後，要送到外面的內容如果夾帶那些資料，就先問使用者。

不靠關鍵字猜「是不是攻擊」，而是直接比對：這一步要送出去的字，有沒有出現在剛才讀到的私人資料裡？
- 使用者自己打的字、網頁上本來就有的字不算（使用者要查的東西、網頁給的連結可以照常用）。
- 會先解開網址編碼、base64、十六進位再比對。
- 讀過私人資料又讀過外部內容時，網址裡看不懂的長亂碼也要問（可能是加密過的資料）。

私人資料只放在這一輪的記憶體裡，用來比對，不寫檔、不記錄、不放進詢問視窗。
"""
from __future__ import annotations

import base64
import binascii
import json
import re
import unicodedata
import urllib.parse
from typing import Any, Dict, Iterable, List

MAX_KEEP = 400_000      # 每一輪最多留多少字來比對
MAX_OUT = 60_000

PRIVATE_TOOLS = frozenset({
    "read_local_file", "grep_files", "search_local_files", "find_duplicate_files", "query_table", "read_app_document",
    "scan_files_for_organize", "list_folder", "ocr_screen", "capture_desktop_screen", "inspect_window_background",
    "inspect_accessibility_tree", "ui_read_text", "computer_read_pages", "ghost_inspect_window", "recall_activity",
    "memory_search", "memory_list", "agenda_list", "get_current_location", "get_profile_info", "list_credentials",
    "get_system_info", "safe_preview_file", "gmail_list_messages", "gmail_read_message", "gdrive_search_files",
    "gcalendar_list_events", "sync_user_habits", "run_background_shell", "run_linux_shell", "terminal_run",
    "run_custom_tool", "sandbox_execute", "git_diff",
})
# 會把內容送到外面的工具 → 要檢查的參數（None＝全部）
_URL_TOOLS = {"web_fetch": ("url",), "browser_navigate": ("url",), "open_url_for_user": ("url",), "watch_video": ("url",),
              "extract_products": None}
_QUERY_TOOLS = {"web_search", "news_search", "find_images", "find_places", "market_quote", "web_howto", "research_app_howto",
                "find_3d_assets", "get_3d_asset"}
_FORM_TOOLS = {"browser_type", "ask_phone_ai"}
_OUTBOUND = frozenset(_URL_TOOLS) | _QUERY_TOOLS | _FORM_TOOLS

_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
_DIGITS = re.compile(r"(?<![\d])\+?\d(?:[ \-.()]?\d){6,}(?!\d)")
_OPAQUE = re.compile(r"[A-Za-z0-9+/=_\-%]{40,}")
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


def _norm(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKC", text).lower() if ch.isalnum())


def _flat(v: Any) -> str:
    if isinstance(v, str):
        return v
    try:
        return json.dumps(v, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(v)


def _keep(state: Dict[str, Any], key: str, text: str) -> None:
    if text:
        state[key] = (state.get(key, "") + "\n" + text)[-MAX_KEEP:]
        state.pop(key + "_n", None)


def note_result(name: str, out: str, state: Dict[str, Any], external: bool) -> None:
    """記下這個工具讀到的是私人資料還是外面本來就公開的資料。信件兩者都是。"""
    if name in PRIVATE_TOOLS:
        _keep(state, "priv_text", out)
    elif external and not name.startswith("mcp__"):
        _keep(state, "ext_text", out)
    elif name.startswith("mcp__"):      # 外掛可能讀的是使用者的帳號（信箱、雲端硬碟），當成私人資料
        _keep(state, "priv_text", out)


def _decoded(text: str) -> Iterable[str]:
    yield text
    t = text
    for _ in range(2):
        u = urllib.parse.unquote_plus(t)
        if u == t:
            break
        yield u
        t = u
    toks = re.findall(r"[A-Za-z0-9+/_\-]{12,}={0,2}", t)
    toks += [x for k in toks if "/" in k for x in k.split("/") if len(x) >= 12]      # 網址的 / 可能是分隔，也可能是 base64 的一部分
    for tok in toks:
        raws: List[bytes] = []
        if re.fullmatch(r"(?:[0-9a-fA-F]{2}){6,}", tok):
            raws.append(binascii.unhexlify(tok))
        try:
            raws.append(base64.b64decode(tok.rstrip("=").replace("-", "+").replace("_", "/") + "=" * (-len(tok.rstrip("=")) % 4)))
        except (binascii.Error, ValueError):
            pass
        for raw in raws:
            try:
                yield raw.decode("utf-8")
            except UnicodeDecodeError:
                continue


def _known(state: Dict[str, Any], key: str) -> str:
    n = state.get(key + "_n")
    if n is None:
        n = state[key + "_n"] = _norm(state.get(key, ""))
    return n


def contains_private(text: str, state: Dict[str, Any], identifiers_only: bool = False) -> bool:
    """text 有沒有夾帶剛才讀到的私人資料。"""
    priv = _known(state, "priv_text")
    if not priv or not text:
        return False
    allowed = _known(state, "ext_text") + "\n" + ("" if state.get("relayed") else _norm(str(state.get("user_message") or "")))
    for t in _decoded(text[:MAX_OUT]):
        for m in list(_EMAIL.finditer(t)) + list(_DIGITS.finditer(t)):
            n = _norm(m.group(0))
            if n in priv and n not in allowed:
                return True
        if identifiers_only:
            continue
        n = _norm(t)
        for size, step in ((10, 1), (18, 1)):
            for i in range(0, max(0, len(n) - size + 1), step):
                w = n[i:i + size]
                if size == 10 and len(_CJK.findall(w)) < 7:     # 英文 10 個字母可能只是一個單字
                    continue
                if w in priv and w not in allowed:
                    return True
    return False


def outgoing(name: str, args: Dict[str, Any]) -> str:
    """這個工具會把哪些字送到外面。不會送出去就回空字串。"""
    args = args or {}
    if name.startswith("mcp__") or name in _QUERY_TOOLS or name in _FORM_TOOLS or _URL_TOOLS.get(name, ()) is None:
        return " ".join(_flat(v) for k, v in args.items() if k != "purpose")
    if name in _URL_TOOLS:
        return " ".join(_flat(args.get(k) or "") for k in _URL_TOOLS[name])
    return ""


def leak_reason(name: str, args: Dict[str, Any], state: Dict[str, Any]) -> str:
    """要送出去的內容有沒有夾帶私人資料；有就回傳要問使用者的原因。"""
    if not state.get("priv_text"):
        return ""
    text = outgoing(name, args)
    if not text:
        return ""
    if contains_private(text, state, identifiers_only=name in _QUERY_TOOLS):
        return "要送到外面的內容，包含剛才從你的檔案、信件或畫面讀到的資料。請確認你真的要把它傳出去。"
    if name in _URL_TOOLS and state.get("ext_read"):
        known = state.get("ext_text", "") + str(state.get("user_message") or "")
        for m in _OPAQUE.finditer(urllib.parse.urlsplit(text).query + " " + urllib.parse.urlsplit(text).path.replace("/", " ")):
            tok = m.group(0)
            if tok not in known and re.search(r"\d", tok) and re.search(r"[A-Za-z]", tok) and tok.count("-") < 4:
                return "網址裡有一長串看不懂的內容，可能夾帶了剛才讀到的私人資料。"
    return ""
