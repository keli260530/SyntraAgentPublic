# -*- coding: utf-8 -*-
"""
內建的官方 API 服務商目錄：認 Key、認名稱、各區域端點。

辨識順序（key_detector 使用）：
1. Key 有專屬前綴（AIza / AQ.、sk-or-、gsk_、nvapi-、csk-、mstrl_…）→ 直接認定。
2. 使用者在「名稱」打了服務商名稱（千問、Kimi、Cohere、DeepSeek…）→ 用名稱認定。
3. 這台電腦學過的前綴（core/endpoint_discovery.py）。
4. 只認得「形狀」、好幾家共用（例如 sk-＋32 位十六進位 = DeepSeek 或 通義千問）→ 列出候選讓使用者點選，
   **不會**自己把 Key 一家一家送去試。
5. 都不是 → 上網查官方端點（查找過程不送 Key）。

同一家公司有多個區域（Kimi 國際版／中國版、千問 新加坡／北京／美國）且 Key 只能用在申請的區域：
抓模型時在「同一家公司」的各區域端點之間自動換（不會送給別家）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple
from urllib.parse import urlparse


@dataclass(frozen=True)
class Provider:
    pid: str
    company: str
    base_url: str
    protocol: str = "openai"
    alt_urls: Tuple[str, ...] = ()          # 同一家公司其他區域的端點
    aliases: Tuple[str, ...] = ()           # 名稱關鍵字（小寫）
    prefixes: Tuple[str, ...] = ()          # Key 專屬前綴（認到就確定）
    exact: Tuple[str, ...] = ()             # Key 專屬完整格式（正則，認到就確定）
    shapes: Tuple[str, ...] = ()            # Key 可能的形狀（多家共用 → 列候選）
    models_urls: Tuple[str, ...] = ()       # /models 不在 base_url 底下時的模型清單網址
    suggested: Tuple[str, ...] = ()         # 抓到清單前先填的長期別名模型

    @property
    def all_urls(self) -> Tuple[str, ...]:
        return (self.base_url,) + tuple(self.alt_urls)


_HEX32_SK = r"^sk-[a-f0-9]{32}$"
_SK_LONG = r"^sk-[A-Za-z0-9]{40,64}$"
_SK_ANY = r"^sk-[A-Za-z0-9_-]{20,200}$"

PROVIDERS: Tuple[Provider, ...] = (
    Provider("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai",
             aliases=("gemini", "google", "ai studio", "aistudio", "谷歌"), prefixes=("AIza", "AQ."),
             suggested=("gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")),
    Provider("openrouter", "OpenRouter", "https://openrouter.ai/api/v1",
             aliases=("openrouter",), prefixes=("sk-or-",),
             suggested=("openai/gpt-4o-mini", "google/gemini-2.5-flash")),
    Provider("anthropic", "Anthropic Claude", "https://api.anthropic.com/v1", protocol="anthropic",
             aliases=("anthropic", "claude"), prefixes=("sk-ant-",)),
    Provider("openai", "OpenAI 官方", "https://api.openai.com/v1",
             aliases=("openai", "chatgpt"), prefixes=("sk-proj-", "sk-svcacct-", "sk-admin-"),
             shapes=(_SK_LONG, _SK_ANY), suggested=("gpt-4o-mini", "gpt-4o")),
    Provider("groq", "Groq 高速推理", "https://api.groq.com/openai/v1",
             aliases=("groq",), prefixes=("gsk_",),
             suggested=("llama-3.3-70b-versatile", "llama-3.1-8b-instant")),
    Provider("nvidia", "NVIDIA NIM", "https://integrate.api.nvidia.com/v1",
             aliases=("nvidia", "nim", "輝達", "英偉達", "build.nvidia"), prefixes=("nvapi-",),
             suggested=("meta/llama-3.3-70b-instruct", "deepseek-ai/deepseek-r1")),
    Provider("xai", "xAI Grok", "https://api.x.ai/v1", aliases=("xai", "grok"), prefixes=("xai-",)),
    Provider("cerebras", "Cerebras", "https://api.cerebras.ai/v1",
             aliases=("cerebras",), prefixes=("csk-",), suggested=("llama-3.3-70b", "llama3.1-8b")),
    Provider("mistral", "Mistral AI", "https://api.mistral.ai/v1",
             aliases=("mistral", "codestral"), prefixes=("mstrl_",), shapes=(r"^[A-Za-z0-9]{32}$",),
             suggested=("mistral-small-latest", "mistral-large-latest")),
    Provider("cohere", "Cohere", "https://api.cohere.ai/compatibility/v1",
             aliases=("cohere",), shapes=(r"^[A-Za-z0-9]{40}$",),
             models_urls=("https://api.cohere.com/v1/models",)),
    Provider("deepseek", "DeepSeek", "https://api.deepseek.com/v1",
             aliases=("deepseek", "深度求索"), shapes=(_HEX32_SK, _SK_ANY),
             suggested=("deepseek-chat", "deepseek-reasoner")),
    Provider("moonshot", "Moonshot Kimi", "https://api.moonshot.ai/v1",
             alt_urls=("https://api.moonshot.cn/v1",),
             aliases=("kimi", "moonshot", "月之暗面"), shapes=(_SK_LONG, _SK_ANY)),
    Provider("qwen", "阿里雲百煉 Qwen", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
             alt_urls=("https://dashscope.aliyuncs.com/compatible-mode/v1",
                       "https://dashscope-us.aliyuncs.com/compatible-mode/v1"),
             aliases=("qwen", "千問", "千问", "通義", "通义", "dashscope", "百煉", "百炼", "阿里", "alibaba", "aliyun"),
             shapes=(_HEX32_SK, _SK_ANY), suggested=("qwen-plus", "qwen-max", "qwen-turbo")),
    Provider("zhipu", "智譜 GLM", "https://open.bigmodel.cn/api/paas/v4",
             alt_urls=("https://api.z.ai/api/paas/v4",),
             aliases=("zhipu", "智譜", "智谱", "glm", "bigmodel", "z.ai"),
             exact=(r"^[a-f0-9]{32}\.[A-Za-z0-9]{16}$",)),
    Provider("doubao", "火山方舟 豆包", "https://ark.cn-beijing.volces.com/api/v3",
             aliases=("doubao", "豆包", "火山", "volcengine", "ark"),
             shapes=(r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$",)),
    Provider("doubao_speech", "豆包語音（即時通話）", "https://openspeech.bytedance.com",
             aliases=("豆包語音", "豆包语音", "doubao speech", "doubao voice", "seeduplex"),
             suggested=("doubao-seeduplex-realtime",)),
    Provider("stepfun", "階躍星辰 StepFun", "https://api.stepfun.com/v1",
             aliases=("stepfun", "階躍", "阶跃")),
    Provider("siliconflow", "SiliconFlow 硅基流動", "https://api.siliconflow.cn/v1",
             alt_urls=("https://api.siliconflow.com/v1",),
             aliases=("siliconflow", "硅基", "矽基"), shapes=(r"^sk-[a-z]{48}$", _SK_ANY)),
    Provider("together", "Together AI", "https://api.together.xyz/v1",
             aliases=("together",), prefixes=("tgp_v1_",)),
    Provider("sambanova", "SambaNova", "https://api.sambanova.ai/v1", aliases=("sambanova",)),
)

_BY_ID = {p.pid: p for p in PROVIDERS}


def get(pid: str) -> Optional[Provider]:
    return _BY_ID.get(pid)


def by_prefix(key: str) -> Optional[Provider]:
    """Key 有專屬前綴或專屬格式 → 確定是哪一家。最長前綴優先（sk-or- 先於 sk-）。"""
    best: Optional[Tuple[int, Provider]] = None
    for p in PROVIDERS:
        for pre in p.prefixes:
            if key.startswith(pre) and (best is None or len(pre) > best[0]):
                best = (len(pre), p)
        for pat in p.exact:
            if re.match(pat, key) and best is None:
                best = (999, p)
    return best[1] if best else None


def by_name(name: str) -> Optional[Provider]:
    """使用者打的名稱（例如「千問」「kimi #2」「Cohere 公司」）→ 服務商。取最長的符合關鍵字。"""
    low = (name or "").strip().lower()
    if not low:
        return None
    best: Optional[Tuple[int, Provider]] = None
    for p in PROVIDERS:
        for a in p.aliases:
            if len(a) <= 3 and a.isascii():   # 短英文字（glm、nim、ark、xai）要是完整單字
                hit = re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", low) is not None
            else:
                hit = a in low
            if hit and (best is None or len(a) > best[0]):
                best = (len(a), p)
    return best[1] if best else None


def candidates_by_shape(key: str) -> List[Provider]:
    """Key 形狀符合哪幾家（越精確的形狀排越前面）。"""
    ranked: List[Tuple[int, int, Provider]] = []
    for idx, p in enumerate(PROVIDERS):
        for rank, pat in enumerate(p.shapes):
            if re.match(pat, key):
                ranked.append((rank, idx, p))
                break
    ranked.sort(key=lambda t: (t[0], t[1]))
    return [p for _, _, p in ranked]


def _norm(url: str) -> str:
    return (url or "").strip().rstrip("/").lower()


def by_url(url: str) -> Optional[Provider]:
    u = _norm(url)
    if not u:
        return None
    for p in PROVIDERS:
        if any(_norm(x) == u for x in p.all_urls):
            return p
    host = (urlparse(u if "://" in u else f"https://{u}").netloc or "").lower()
    for p in PROVIDERS:
        for x in p.all_urls:
            if (urlparse(x).netloc or "").lower() == host:
                return p
    return None


def region_alternates(url: str) -> List[str]:
    """同一家公司其他區域的端點（不含自己）；不是已知服務商就回傳空清單。"""
    p = by_url(url)
    if p is None:
        return []
    return [x for x in p.all_urls if _norm(x) != _norm(url)]


def models_urls(url: str) -> List[str]:
    p = by_url(url)
    return list(p.models_urls) if p else []


def official_hosts() -> List[str]:
    out = []
    for p in PROVIDERS:
        for x in p.all_urls:
            h = (urlparse(x).netloc or "").lower()
            if h and h not in out:
                out.append(h)
    return out
