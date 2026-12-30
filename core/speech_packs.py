"""辨識語言包：每種介面語言一個，免費下載。

不是模型，只是資料：這個語言常用的名稱、提示句、容易聽錯的對照、辨識模型會憑空編出來的句子。
沒下載也有內建的基本名稱（各家 AI 與常用軟體），下載後再加上該語言自己的內容。

安全：語言包只當資料讀，不執行；欄位、長度、數量都有上限。下載後要符合程式內建的 SHA-256，
或有官方更新金鑰的簽章，兩個都沒有就不安裝。
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

LANGS = {"zh_TW": "繁體中文", "zh_CN": "简体中文", "en": "English (US)", "en_GB": "English (UK)",
         "en_AU": "English (Australia)", "ja": "日本語", "ko": "한국어", "de": "Deutsch", "fr": "Français",
         "es": "Español", "pt": "Português", "it": "Italiano", "nl": "Nederlands", "ru": "Русский"}

# 內建：不下載語言包也認得的名稱
BASE_TERMS = ("Syntra", "Gemini", "Claude", "ChatGPT", "Grok", "DeepSeek", "Mistral", "OpenAI", "Ollama",
              "Excel", "PowerPoint", "Chrome", "YouTube", "Discord", "GitHub")
RELEASE_TAG = "speech-packs"
MAX_BYTES = 256 * 1024
_ROOT = Path(__file__).resolve().parent.parent
_LOCK = threading.Lock()
_CACHE: Dict[str, Tuple[float, Optional[Dict[str, Any]]]] = {}


def norm_lang(lang: str) -> str:
    lang = (lang or "zh_TW").replace("-", "_")
    if lang in LANGS:
        return lang
    return {"zh": "zh_TW"}.get(lang.split("_")[0], lang.split("_")[0] if lang.split("_")[0] in LANGS else "en")


def packs_dir() -> Path:
    from core.runtime_paths import user_data_root
    return Path(str(user_data_root())) / "speech_packs"


def _strs(v: Any, n: int, size: int) -> List[str]:
    if not isinstance(v, list):
        raise ValueError("清單格式不對")
    out = [str(x).strip() for x in v if isinstance(x, str) and 0 < len(x.strip()) <= size and "\n" not in x]
    return list(dict.fromkeys(out))[:n]


def parse(raw: bytes, lang: str) -> Dict[str, Any]:
    """讀進語言包並檢查；不合格式就丟 ValueError。"""
    if len(raw) > MAX_BYTES:
        raise ValueError("語言包太大")
    d = json.loads(raw.decode("utf-8"))
    if not isinstance(d, dict) or d.get("kind") != "syntra_speech_pack" or d.get("lang") != lang:
        raise ValueError("不是這個語言的語言包")
    fixes = d.get("fixes") or {}
    if not isinstance(fixes, dict):
        raise ValueError("對照表格式不對")
    good = {str(a).strip(): str(b).strip() for a, b in fixes.items()
            if isinstance(b, str) and 2 <= len(str(a).strip()) <= 60 and 0 < len(b.strip()) <= 60}
    return {"lang": lang, "version": str(d.get("version") or "1.0.0")[:20],
            "hint": re.sub(r"\s+", " ", str(d.get("hint") or ""))[:300],
            "terms": _strs(d.get("terms") or [], 200, 40), "noise": _strs(d.get("noise") or [], 100, 80),
            "fixes": dict(list(good.items())[:500])}


def installed(lang: str) -> Optional[Dict[str, Any]]:
    lang = norm_lang(lang)
    p = packs_dir() / f"{lang}.json"
    try:
        stamp = p.stat().st_mtime
    except OSError:
        return None
    with _LOCK:
        hit = _CACHE.get(str(p))
        if hit and hit[0] == stamp:
            return hit[1]
        try:
            pack = parse(p.read_bytes(), lang)
        except Exception:
            pack = None                                     # 檔案壞掉：當作沒裝，辨識照常
        _CACHE[str(p)] = (stamp, pack)
        return pack


# ─────────────────────────── 辨識時使用 ───────────────────────────

def terms(lang: str, extra: Iterable[str] = (), limit: int = 60) -> List[str]:
    """要提醒辨識模型注意的名稱：使用者自己的（代理名、服務商）在前，再來是內建和語言包。"""
    pack = installed(lang) or {}
    out = []
    for t in [*extra, *BASE_TERMS, *(pack.get("terms") or [])]:
        t = re.sub(r"\s+", " ", str(t or "")).strip()
        if 1 < len(t) <= 40 and t.lower() not in {x.lower() for x in out}:
            out.append(t)
    return out[:limit]


def _is_latin(s: str) -> bool:
    return bool(re.search(r"[A-Za-z\u00c0-\u024f\u0400-\u04ff]", s))


def correct(text: str, lang: str, extra: Iterable[str] = ()) -> str:
    """把聽錯的名稱改回來。只改語言包列出的寫法，以及中日韓句子裡「拼得很像但不是字」的英文名稱。"""
    if not text:
        return text
    pack = installed(lang) or {}
    fixes = pack.get("fixes") or {}
    for bad in sorted(fixes, key=len, reverse=True):
        if _is_latin(bad[0]) or _is_latin(bad[-1]):
            left = r"(?<![A-Za-z0-9\u00c0-\u024f\u0400-\u04ff])" if _is_latin(bad[0]) else ""
            right = r"(?![A-Za-z0-9\u00c0-\u024f\u0400-\u04ff])" if _is_latin(bad[-1]) else ""
            text = re.sub(left + re.escape(bad) + right, lambda _m, g=fixes[bad]: g, text, flags=re.I)
        elif bad in text:
            text = text.replace(bad, fixes[bad])
    if norm_lang(lang)[:2] in ("zh", "ja", "ko"):
        names = [t for t in terms(lang, extra) if re.fullmatch(r"[A-Za-z]{6,}", t)]
        low = {t.lower(): t for t in names}

        def near(m):
            w = m.group(0)
            if w.lower() in low:
                return low[w.lower()]
            hit = difflib.get_close_matches(w.lower(), list(low), n=2, cutoff=0.76)
            return low[hit[0]] if len(hit) == 1 else w
        text = re.sub(r"(?<![A-Za-z0-9.@/_-])[A-Za-z]{5,12}(?![A-Za-z0-9.@/_-])", near, text)
    return text


def is_noise(text: str, lang: str) -> bool:
    """辨識模型沒聽到話時會編的句子（各語言不同）。"""
    t = re.sub(r"[\s。.!！?？,，~～…]+", "", text or "").lower()
    return bool(t) and t in {re.sub(r"[\s。.!！?？,，~～…]+", "", x).lower()
                             for x in ((installed(lang) or {}).get("noise") or [])}


# ─────────────────────────── 下載、安裝、移除 ───────────────────────────

def index() -> Dict[str, Dict[str, Any]]:
    """程式內建的清單：{語言: {version, sha256, size}}。"""
    try:
        return json.loads((_ROOT / "core" / "speech_packs_index.json").read_text(encoding="utf-8"))["packs"]
    except Exception:
        return {}


def file_name(lang: str) -> str:
    return f"syntra-dlc-speech-{lang}.json"


def _lf(raw: bytes) -> bytes:
    return raw.replace(b"\r\n", b"\n")


def _trusted(raw: bytes, lang: str, sig: Optional[bytes]) -> bool:
    digest = hashlib.sha256(raw).hexdigest()
    if digest == str((index().get(lang) or {}).get("sha256") or ""):
        return True
    if not sig:
        return False
    from core.app_updater import verify_signature
    try:
        doc = json.loads(sig.decode("utf-8"))
        ok, _msg = verify_signature(doc)
        p = doc.get("payload") or {}
        return bool(ok and p.get("sha256") == digest and p.get("file") == file_name(lang))
    except Exception:
        return False


def _fetch(url: str, limit: int = MAX_BYTES) -> bytes:
    from core.app_updater import _open_url
    with _open_url(url, timeout=20.0) as r:
        raw = r.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("下載的檔案太大")
    return raw


def install(lang: str, fetch=_fetch) -> Dict[str, Any]:
    """安裝一個語言包：程式資料夾裡有就直接用，沒有就從官方 GitHub 下載。會等網路，請在背景執行。"""
    if lang not in LANGS:
        return {"ok": False, "error": "沒有這個語言"}
    sig = None
    local = _ROOT / "speech_packs" / file_name(lang)
    try:
        if local.is_file():
            raw = _lf(local.read_bytes())
        else:
            from core.app_updater import repo
            base = f"https://github.com/{repo()}/releases/download/{RELEASE_TAG}/{file_name(lang)}"
            raw = fetch(base)
            if not _trusted(raw, lang, None):               # 比這版程式新的語言包：要有官方簽章
                try:
                    sig = fetch(base + ".sig")
                except Exception:
                    sig = None
        if not _trusted(raw, lang, sig):
            return {"ok": False, "error": "檔案跟官方的不一樣，為了安全沒有安裝"}
        pack = parse(raw, lang)
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "code", None)
        return {"ok": False, "error": "官方網站上還沒有這個語言包" if code == 404 else f"下載失敗：{e}"}
    d = packs_dir()
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{lang}.json.tmp"
    tmp.write_bytes(raw)
    os.replace(tmp, d / f"{lang}.json")
    return {"ok": True, "lang": lang, "version": pack["version"], "error": ""}


def remove(lang: str) -> bool:
    try:
        (packs_dir() / f"{norm_lang(lang)}.json").unlink()
        return True
    except OSError:
        return False


def status() -> List[Dict[str, Any]]:
    idx = index()
    out = []
    for lang, name in LANGS.items():
        have = installed(lang)
        new = str((idx.get(lang) or {}).get("version") or "")
        out.append({"lang": lang, "name": name, "installed": bool(have), "version": (have or {}).get("version", ""),
                    "update": bool(have and new and new != have["version"])})
    return out
