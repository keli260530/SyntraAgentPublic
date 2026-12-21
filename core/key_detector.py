# -*- coding: utf-8 -*-
import re
from typing import Any, Dict, List, Optional, Tuple


def sanitize_api_key(raw: str) -> str:
    """清理貼上的 API Key：去除前後空白、換行、零寬字元、引號與誤貼的 Bearer 前綴。"""
    if not raw:
        return ""
    cleaned = raw.strip().replace("\r", "").replace("\n", "").replace("\t", "")
    cleaned = cleaned.replace("\u200b", "").replace("\ufeff", "")
    cleaned = cleaned.strip("'\"` ")
    cleaned = re.sub(r"(?i)^bearer\s+", "", cleaned).strip("'\"` ")
    return cleaned


class ApiKeyDetector:
    """
    職責：依據 API Key 的特徵編碼、前綴與長度自動判斷所屬公司/Provider，
    並自動產生格式化的『公司名稱 (金鑰 #N)』與推薦模型清單，同時允許使用者自訂覆寫。
    """

    PATTERNS: List[Tuple[str, str, str, str, List[str]]] = [
        # (識別碼, 公司名稱, 協定, Base URL, 推薦模型 — 首項皆為高可用常駐對話模型)
        (
            # 舊格式 AIza...；Google 新版金鑰是 AQ. 開頭（例：AQ.Ab8R...）
            r"^(?:AIza[A-Za-z0-9_-]{30,60}|AQ\.[A-Za-z0-9_-]{30,160})$",
            "Google Gemini",
            "openai",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            ["gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"],
        ),
        (
            r"^sk-or-(?:v1-)?[A-Za-z0-9_-]{32,160}$",
            "OpenRouter",
            "openai",
            "https://openrouter.ai/api/v1",
            ["openai/gpt-4o-mini", "google/gemini-2.5-flash", "anthropic/claude-3.5-haiku"],
        ),
        (
            r"^sk-ant-[A-Za-z0-9_-]{40,220}$",
            "Anthropic Claude",
            "anthropic",
            "https://api.anthropic.com/v1",
            ["claude-sonnet-4-20250514", "claude-3-7-sonnet-latest", "claude-3-5-haiku-latest"],
        ),
        (
            r"^sk-(?:proj-|svcacct-)[A-Za-z0-9_-]{40,260}$",
            "OpenAI 官方",
            "openai",
            "https://api.openai.com/v1",
            ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
        ),
        (
            r"^gsk_[A-Za-z0-9_-]{30,120}$",
            "Groq 高速推理",
            "openai",
            "https://api.groq.com/openai/v1",
            ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"],
        ),
        (
            r"^nvapi-[A-Za-z0-9_-]{30,180}$",
            "NVIDIA NIM",
            "openai",
            "https://integrate.api.nvidia.com/v1",
            ["meta/llama-3.3-70b-instruct", "deepseek-ai/deepseek-r1", "nvidia/llama-3.1-nemotron-70b-instruct"],
        ),
        (
            r"^xai-[A-Za-z0-9_-]{30,180}$",
            "xAI Grok",
            "openai",
            "https://api.x.ai/v1",
            ["grok-3-mini", "grok-3", "grok-2-latest"],
        ),
        (
            r"^csk-[A-Za-z0-9_-]{30,140}$",
            "Cerebras",
            "openai",
            "https://api.cerebras.ai/v1",
            ["llama-3.3-70b", "llama3.1-8b"],
        ),
        # sk-＋32 位十六進位：DeepSeek 和 通義千問 共用這種形狀，改由 provider_catalog 列候選讓使用者選
    ]

    def __init__(self):
        pass

    def detect_and_suggest(
        self,
        api_key: str,
        existing_providers: List[Dict[str, Any]],
        manual_override_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        分析 API Key 字串：
        1. 自動判斷公司（特定前綴優先於通用 sk- 前綴，絕不把 sk-or- / sk-ant- 誤判成 OpenAI）
        2. 計算該公司已存在幾組 Key，自動產生『公司名 (金鑰 #N)』
        3. 回傳自動辨識結果（包含推薦端點與模型），若使用者有自訂名稱則以自訂為主
        """
        key = sanitize_api_key(api_key)
        matched_company = "自訂 API"
        protocol = "openai"
        base_url = "https://api.openai.com/v1"
        models = ["gpt-4o-mini", "gpt-4o"]
        ambiguous_sk = False
        candidates: List[Dict[str, Any]] = []

        from core import provider_catalog as _pc

        def _use(p) -> None:
            nonlocal matched_company, protocol, base_url, models
            matched_company, protocol, base_url = p.company, p.protocol, p.base_url
            models = list(p.suggested)

        # 優先正則精準比對
        for pat, comp_name, proto, url, m_list in self.PATTERNS:
            if re.match(pat, key):
                matched_company = comp_name
                protocol = proto
                base_url = url
                models = list(m_list)
                break
        else:
            # 1. 專屬前綴／專屬格式（mstrl_、tgp_v1_、智譜 GLM…）
            # 2. 使用者在「名稱」打的服務商名稱（千問、Kimi、Cohere…）
            hit = _pc.by_prefix(key) or _pc.by_name(manual_override_name or "")
            if hit is not None:
                _use(hit)
        if matched_company == "自訂 API":
            # 沒有內建規則時，先查這台電腦「學過」的前綴（測試成功後自動記住，見 core/endpoint_discovery.py）
            learned = None
            try:
                from core import endpoint_discovery
                learned = endpoint_discovery.lookup(key)
            except Exception:
                learned = None
            if learned:
                matched_company = learned["company"]
                protocol = learned["protocol"]
                base_url = learned["base_url"]
                models = []
            else:
                # 只認得形狀、好幾家共用（例如 sk-＋32 位十六進位＝DeepSeek 或 通義千問）：
                # 列出候選讓使用者點選，絕不自己把 Key 一家一家送去試、也不預設送去 OpenAI。
                for p in _pc.candidates_by_shape(key):
                    candidates.append({"id": p.pid, "company": p.company, "base_url": p.base_url,
                                       "protocol": p.protocol, "suggested_models": list(p.suggested)})
                ambiguous_sk = key.startswith("sk-") and bool(candidates)

        # 計算編號：例如目前已有 1 個 Gemini，這組自動命名為『Google Gemini (金鑰 #2)』
        existing_same_company_count = 0
        for p in existing_providers:
            p_name = p.get("name", "")
            if matched_company.lower() in p_name.lower():
                existing_same_company_count += 1

        suggested_index = existing_same_company_count + 1
        auto_name = f"{matched_company} (金鑰 #{suggested_index})"
        final_name = manual_override_name.strip() if manual_override_name and manual_override_name.strip() else auto_name

        return {
            "detected": matched_company != "自訂 API",
            "company": matched_company,
            "auto_name": auto_name,
            "final_name": final_name,
            "protocol": protocol,
            "base_url": base_url,
            "suggested_models": models,
            "ambiguous_sk": ambiguous_sk,
            "candidates": candidates,   # 認不準時可能的服務商（讓使用者選，不自動送 Key）
        }
