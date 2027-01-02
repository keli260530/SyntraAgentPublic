# -*- coding: utf-8 -*-
"""
各家模型清單的官方資訊（不只 OpenRouter）。

抓模型清單時，各家端點其實都會附上模型資訊，只是欄位名稱不同：
- OpenRouter：architecture.input_modalities、context_length、pricing、supported_parameters
- Google Gemini 原生：displayName、inputTokenLimit、outputTokenLimit、supportedGenerationMethods、thinking
- Anthropic：display_name、max_input_tokens、max_tokens、capabilities.image_input / thinking、lifecycle
- Mistral：capabilities.vision / function_calling / completion_chat、max_context_length
- Groq：context_window；Together：type、context_length、pricing；xAI：input_modalities
- Ollama /api/show：capabilities 陣列（vision、tools、embedding…）
- vLLM／LM Studio 等 OpenAI 相容：max_model_len 等

這裡依「欄位名稱」通用解析，不依服務商名稱判斷，所以新的或自架的 OpenAI 相容服務只要回傳
類似欄位也能認得。解析結果存在「文件\\Syntra\\data\\model_learning\\model_meta.json」，
辨識模型能力時官方資訊優先，沒有官方資訊才退回用名稱推估。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse
from core import safe_io

_LOCK = threading.Lock()
_rev = {"n": 0}
_cache: Dict[str, Any] = {"path": None, "data": None}

# 非對話類型（Together type、OpenAI 相容 type 等）
_NON_CHAT_TYPES = {"embedding", "embeddings", "image", "moderation", "rerank", "audio", "tts", "stt",
                   "transcribe", "transcription", "speech", "video"}
_CHAT_TYPES = {"chat", "language", "code", "llm", "text", "vlm", "chat_completion"}


# ------------------------------------------------------------------ 解析
def _supported(v: Any) -> Optional[bool]:
    if isinstance(v, bool):
        return v
    if isinstance(v, dict) and isinstance(v.get("supported"), bool):
        return v["supported"]
    return None


def _int(v: Any) -> Optional[int]:
    try:
        n = int(float(v))
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


def _first(d: Dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if "." in k:
            cur: Any = d
            for part in k.split("."):
                cur = cur.get(part) if isinstance(cur, dict) else None
            if cur not in (None, "", [], {}):
                return cur
        elif d.get(k) not in (None, "", [], {}):
            return d[k]
    return None


def _lower_list(v: Any) -> List[str]:
    if isinstance(v, str):
        return [s.strip().lower() for s in v.replace("+", ",").replace("->", ",").split(",") if s.strip()]
    if isinstance(v, (list, tuple, set)):
        return [str(x).strip().lower() for x in v if str(x).strip()]
    return []


def _price_per_million(v: Any) -> Optional[float]:
    """OpenRouter 給每個 token 的美元（如 "0.000003"），Together 等給每百萬 token；統一成每百萬。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f < 0:
        return None
    return round(f * 1_000_000, 4) if 0 < f < 0.01 else round(f, 4)


def clean_model_id(mid: Any) -> str:
    s = str(mid or "").strip()
    return s[7:] if s.startswith("models/") else s


def extract_meta(item: Dict[str, Any]) -> Dict[str, Any]:
    """把任何一家回傳的單一模型資料，整理成通用欄位（沒有的欄位就不放）。"""
    if not isinstance(item, dict):
        return {}
    mid = clean_model_id(item.get("id") or item.get("name") or item.get("model"))
    caps = item.get("capabilities")
    cap_list = _lower_list(caps) if isinstance(caps, list) else []
    # Cohere：features（tools、vision…）只拿來「確認有」，沒列不代表沒有
    features = _lower_list(item.get("features")) if isinstance(item.get("features"), list) else []
    cap_dict = caps if isinstance(caps, dict) else {}
    meta: Dict[str, Any] = {}

    # 顯示名稱
    disp = _first(item, "display_name", "displayName", "title")
    if disp is None:
        nm = item.get("name")
        if isinstance(nm, str) and nm and clean_model_id(nm) != mid and not nm.startswith("models/"):
            disp = nm
    if isinstance(disp, str) and disp.strip() and disp.strip() != mid:
        meta["display_name"] = disp.strip()[:80]

    # 上下文長度／輸出上限
    ctx = _int(_first(item, "context_length", "context_window", "max_context_length", "inputTokenLimit",
                      "max_input_tokens", "max_model_len", "top_provider.context_length", "context_size",
                      "n_ctx", "max_context_tokens"))
    if ctx:
        meta["context"] = ctx
    out = _int(_first(item, "outputTokenLimit", "max_output_tokens", "max_completion_tokens",
                      "top_provider.max_completion_tokens", "max_tokens"))
    if out:
        meta["max_output"] = out

    arch = item.get("architecture") if isinstance(item.get("architecture"), dict) else {}
    in_mods = _lower_list(_first(item, "input_modalities", "architecture.input_modalities", "modalities.input")
                          or [])
    out_mods = _lower_list(_first(item, "output_modalities", "architecture.output_modalities", "modalities.output")
                           or [])
    if not in_mods and isinstance(arch.get("modality"), str) and "->" in arch["modality"]:
        a, _, b = arch["modality"].partition("->")
        in_mods, out_mods = _lower_list(a), _lower_list(b)
    if not in_mods and isinstance(item.get("modalities"), list):
        in_mods = _lower_list(item["modalities"])

    # 看圖
    vision: Optional[bool] = None
    if in_mods:
        vision = "image" in in_mods
    for k in ("image_input", "vision", "image", "multimodal"):
        v = _supported(cap_dict.get(k))
        if v is not None:
            vision = v
            break
    if cap_list:
        vision = "vision" in cap_list or "image" in cap_list or bool(vision)
    if "vision" in features or "image_input" in features or item.get("supports_vision") is True:
        vision = True
    if vision is not None:
        meta["vision"] = vision

    # 工具呼叫
    params = _lower_list(item.get("supported_parameters"))
    tools: Optional[bool] = None
    if params:
        tools = "tools" in params or "tool_choice" in params
    for k in ("function_calling", "tools", "tool_use", "tool_calling"):
        v = _supported(cap_dict.get(k))
        if v is not None:
            tools = v
            break
    if cap_list:
        tools = "tools" in cap_list or "tool_use" in cap_list or bool(tools)
    if "tools" in features or "strict_tools" in features:
        tools = True
    if tools is not None:
        meta["tools"] = tools

    # 深度思考
    reasoning: Optional[bool] = None
    if params and ("reasoning" in params or "include_reasoning" in params or "reasoning_effort" in params):
        reasoning = True
    if isinstance(item.get("thinking"), bool):
        reasoning = item["thinking"] or bool(reasoning)
    for k in ("thinking", "reasoning"):
        v = _supported(cap_dict.get(k))
        if v is not None:
            reasoning = v or bool(reasoning)
    if cap_list and ("thinking" in cap_list or "reasoning" in cap_list):
        reasoning = True
    if reasoning is not None:
        meta["reasoning"] = reasoning

    # 是不是對話模型
    chat: Optional[bool] = None
    typ = str(item.get("type") or "").strip().lower()
    if typ in _NON_CHAT_TYPES:
        chat = False
    elif typ in _CHAT_TYPES:
        chat = True
    methods = item.get("supportedGenerationMethods")
    if isinstance(methods, list) and methods:
        chat = "generateContent" in methods
    v = _supported(cap_dict.get("completion_chat"))
    if v is not None:
        chat = v
    # Cohere：["chat", "generate"] 或 ["embed"]；OpenRouter：["/api/v1/chat/completions", ...]
    endpoints = _lower_list(item.get("endpoints"))
    if endpoints:
        chat = any(s in e for e in endpoints
                   for s in ("chat", "generate", "complet", "messages", "responses")) and chat is not False
    if out_mods:
        chat = ("text" in out_mods) and (chat is not False)
    if cap_list:
        if "completion" in cap_list or "chat" in cap_list:
            chat = True
        elif "embedding" in cap_list:
            chat = False
    if chat is not None:
        meta["chat"] = chat

    # 價格（每百萬 token，美元）
    pricing = item.get("pricing") if isinstance(item.get("pricing"), dict) else {}
    pin = _price_per_million(_first(pricing, "prompt", "input"))
    pout = _price_per_million(_first(pricing, "completion", "output"))
    if pin is not None:
        meta["price_in"] = pin
    if pout is not None:
        meta["price_out"] = pout
    if pin == 0 and pout in (0, None):
        meta["free"] = True

    # 即將下架
    life = str(item.get("lifecycle") or item.get("status") or "").lower()
    if life in ("deprecated", "retired") or item.get("deprecated") is True:
        meta["deprecated"] = True
    if item.get("active") is False:
        meta["deprecated"] = True

    desc = item.get("description")
    if isinstance(desc, str) and desc.strip():
        meta["description"] = " ".join(desc.split())[:200]
    return meta


def parse_models_payload(data: Any) -> List[Tuple[str, Dict[str, Any]]]:
    """解析各家 /models 回應：{"data": [...]}、{"models": [...]}、純陣列都可以。回傳 [(model_id, meta)]。"""
    items: Iterable[Any] = []
    if isinstance(data, dict):
        for key in ("data", "models", "items", "results"):
            if isinstance(data.get(key), list):
                items = data[key]
                break
    elif isinstance(data, list):
        items = data
    out: List[Tuple[str, Dict[str, Any]]] = []
    for item in items:
        if isinstance(item, str):
            mid = clean_model_id(item)
            if mid:
                out.append((mid, {}))
        elif isinstance(item, dict):
            mid = clean_model_id(item.get("id") or item.get("name") or item.get("model"))
            if mid:
                out.append((mid, extract_meta(item)))
    return out


# ------------------------------------------------------------------ 儲存與查詢
def _path(data_dir: Optional[Path] = None) -> Path:
    if data_dir is not None:
        return Path(data_dir) / "model_meta.json"
    from core import runtime_paths as _rp
    return _rp.writable_data_dir("model_learning") / "model_meta.json"


def _host(base_url: str) -> str:
    try:
        return (urlparse(base_url if "://" in base_url else f"https://{base_url}").netloc or "").lower()
    except Exception:
        return ""


def _key(model_id: str) -> str:
    return clean_model_id(model_id).lower()


def _load(data_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    p = _path(data_dir)
    if _cache["path"] == str(p) and _cache["data"] is not None:
        return _cache["data"]
    data: Dict[str, Dict[str, Any]] = {}
    try:
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                data = {k: v for k, v in d.items() if isinstance(v, dict)}
    except Exception:
        data = {}
    _cache.update(path=str(p), data=data)
    return data


def record(base_url: str, metas: Dict[str, Dict[str, Any]], data_dir: Optional[Path] = None) -> int:
    """記住某個端點回傳的模型資訊。同一模型在不同端點各記一份（host::id），另記一份不分端點的。"""
    metas = {k: v for k, v in (metas or {}).items() if k and isinstance(v, dict) and v}
    if not metas:
        return 0
    host = _host(base_url)
    now = int(time.time())
    with _LOCK:
        data = _load(data_dir)
        for mid, meta in metas.items():
            entry = dict(meta, updated=now)
            if host:
                data[f"{host}::{_key(mid)}"] = entry
            data[_key(mid)] = entry
        _rev["n"] += 1
        p = _path(data_dir)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            safe_io.write_text(tmp, json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
            tmp.replace(p)
        except Exception:
            pass
    return len(metas)


def lookup(model_id: str, base_url: str = "", data_dir: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """查模型的官方資訊：先找同一端點的，沒有再找不分端點的；都沒有回傳 None（改用名稱推估）。"""
    if not model_id:
        return None
    data = _load(data_dir)
    k = _key(model_id)
    host = _host(base_url) if base_url else ""
    if host and f"{host}::{k}" in data:
        return data[f"{host}::{k}"]
    if k in data:
        return data[k]
    return None


def revision(data_dir: Optional[Path] = None) -> Tuple[int, int]:
    """官方資訊有沒有更新過（給快取判斷用）。"""
    d = _load(data_dir)
    return _rev["n"], len(d)


def lookup_many(pairs: List[Tuple[str, str]]) -> List[Optional[Dict[str, Any]]]:
    """一次查很多個：檔案位置只找一次。"""
    data, hosts, out = _load(), {}, []
    for mid, url in pairs:
        if url not in hosts:
            hosts[url] = _host(url) if url else ""
        k = _key(mid) if mid else ""
        out.append((data.get(f"{hosts[url]}::{k}") if hosts[url] else None) or data.get(k) if k else None)
    return out


def reset_cache() -> None:
    _cache.update(path=None, data=None)
