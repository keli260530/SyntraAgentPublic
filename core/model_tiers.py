"""模型分四級：簡單／中等／困難／終極。照各家官方給自家模型的定位來分，不靠 AI 憑印象打分。

判斷順序（前面有答案就用前面的）：
1. 服務商官方介紹文字怎麼說（flagship、positioned below the flagship、mid-tier、fast…），任何新模型都適用；
2. 官方系列名稱（Opus／Sonnet／Haiku、Astra／Sol／Terra／Luna、Carbon／Neon／Helium、Pro／Flash／Lite…）；
3. 都沒有：用 AI 評分推估，最高只到「困難」。
再用兩件客觀的事修正：不是這家最新一代就降級（舊旗艦不算終極）；參數量小的模型有上限。
「終極」只留給主要大廠的最新一代旗艦，或 AI 評分也同意的模型——不然小廠旗艦會跟大廠旗艦混在一起。
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

TIER_LABELS = {1: "簡單", 2: "中等", 3: "困難", 4: "終極"}
# 每一級對應的實力區間（對齊 model_router.LEVEL_NEED 的門檻）
BANDS = {1: (0.35, 0.54), 2: (0.55, 0.69), 3: (0.70, 0.81), 4: (0.82, 1.0)}
ULTIMATE_MIN_RATING = 0.9

# 名稱開頭 → 是哪一家的系列；第二個值是寫這份程式時（2026-12）已知的最新一代，清單裡有更新的會自動採用
VENDORS: Dict[str, Tuple[str, float]] = {
    "gpt": ("OpenAI", 6), "claude": ("Anthropic", 5), "gemini": ("Google", 4), "grok": ("xAI", 4),
    "deepseek": ("DeepSeek", 4), "kimi": ("Moonshot", 3), "glm": ("Z.ai", 5), "qwen": ("Alibaba", 3),
    "mistral": ("Mistral", 4),
}
# 各家自己的系列名稱（只在那一家有效）
SERIES: Dict[str, Dict[str, int]] = {
    "gpt": {"astra": 4, "sol": 3, "terra": 2, "luna": 1},
    "claude": {"fable": 4, "opus": 4, "sonnet": 3, "haiku": 1},
    "gemini": {"carbon": 4, "neon": 3, "helium": 2},
}
# 業界通用的大小字眼
SIZE_WORDS: List[Tuple[int, Tuple[str, ...]]] = [
    (1, ("nano", "lite", "tiny", "micro", "8b", "small", "ministral")),
    (2, ("flash", "flashx", "mini", "air", "turbo", "fast", "medium", "scout", "plus")),
    (4, ("pro", "max", "ultra", "large", "prime")),
]
# 名稱裡有這些字就是輕量版：介紹文字寫得再好聽，也不會高過這一級
LIGHT_CAP = {"nano": 1, "lite": 1, "tiny": 1, "micro": 1, "small": 2, "mini": 2, "flash": 2, "flashx": 2, "air": 2}
_ALIAS = (("pixtral", "mistral"), ("codestral", "mistral"), ("devstral", "mistral"), ("ministral", "mistral"),
          ("magistral", "mistral"), ("chatgpt", "gpt"))
_O_SERIES = re.compile(r"^o[134](-|$)")      # OpenAI 早期推理系列，屬於第 4 代
_BELOW = re.compile(r"(positioned|priced|sits|slots?) (just )?below", re.I)
_LIGHT = re.compile(r"\b(fastest|small, fast|fast, (cost|low)|low[- ]cost|lightweight|high-volume, cost-sensitive)", re.I)
_MID = re.compile(r"\bmid-?(tier|size|range)|\befficiency-optimized|\bfast, |\bbalanced\b", re.I)
_TOP = re.compile(r"\bflagship\b|\bfrontier (reasoning|multimodal)?\s*(\([^)]*\) )?model|most (capable|advanced|powerful) "
                  r"(generally available )?model|strongest model", re.I)
_TOK = re.compile(r"[^a-z0-9.]+")


def _base(model_id: str) -> str:
    s = str(model_id or "").strip().lower().lstrip("~").split("/")[-1]
    head, _, tail = s.partition(":")
    return tail if head == "ollama" and tail else head


def _tokens(model_id: str) -> List[str]:
    return [t for t in _TOK.split(_base(model_id)) if t]


def vendor_of(model_id: str) -> str:
    b = _base(model_id)
    if _O_SERIES.match(b):
        return "gpt"
    return next((v for a, v in _ALIAS if b.startswith(a)), "") or next((v for v in VENDORS if b.startswith(v)), "")


def version_of(model_id: str) -> Optional[float]:
    """第幾代（claude-opus-5.6 → 5.6、mistral-medium-3-5 → 3.5）；日期和參數量不算版本。"""
    if _O_SERIES.match(_base(model_id)):
        return 4.0
    toks = _tokens(model_id)
    for i, t in enumerate(toks):
        if re.fullmatch(r"\d{3,}", t):            # 走到日期了（2026-08-28、2512）：後面不會是版本
            return None
        m = re.fullmatch(r"[a-z]*?v?([1-9]\d?(?:\.\d{1,2})?)o?", t)
        if not m or (i == 0 and not vendor_of(model_id)):
            continue
        n = float(m.group(1))
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if "." not in t and re.fullmatch(r"\d", nxt):
            n += int(nxt) / 10
        return n if n < 20 else None
    return None


def newest_versions(model_ids: Iterable[str]) -> Dict[str, float]:
    """每一家目前看得到的最新一代。"""
    out = {v: float(n) for v, (_, n) in VENDORS.items()}
    found = sorted((version_of(m) or 0, m) for m in model_ids if vendor_of(m))
    for n, mid in found:                      # 由舊到新：一次跳超過一代的多半是別的數字，不當成版本
        v = vendor_of(mid)
        if n and n < int(out[v]) + 2:
            out[v] = max(out[v], n)
            for w in _words(mid):             # 同系列目前最新的版本（給 xxx-latest 用）
                out[f"{v}|{w}"] = max(out.get(f"{v}|{w}", 0), n)
    return out


def _words(model_id: str) -> List[str]:
    known = {w for d in SERIES.values() for w in d} | {w for _, ws in SIZE_WORDS for w in ws}
    return [t for t in _tokens(model_id) if t in known]


def _from_description(text: str) -> Tuple[int, str]:
    first = " ".join(re.split(r"(?<=[.。])\s+", str(text or "").strip())[:2])[:400]
    if not first or "same underlying model" in first or "always redirects" in first:
        return 0, ""
    if _MID.search(first) and not _TOP.search(first.split(",")[0]):
        return 2, "官方介紹：中階"
    if _BELOW.search(first):
        return (1, "官方介紹：輕量") if _LIGHT.search(first) or "the fast," in first else (3, "官方介紹：旗艦的下一級")
    if _LIGHT.search(first):
        return 1, "官方介紹：輕量"
    if _TOP.search(first):
        return 4, "官方介紹：旗艦"
    return 0, ""


def classify(model_id: str, meta: Optional[Dict[str, Any]] = None, rating: Optional[float] = None,
             newest: Optional[Dict[str, float]] = None, param_b: Optional[float] = None) -> Dict[str, Any]:
    """回傳 {"tier": 1~4, "official": 是否依官方定位, "why": 給人看的原因, "fresh": 0~1 有多新}。"""
    vendor, toks, meta = vendor_of(model_id), _tokens(model_id), meta or {}
    tier, why = 0, ""
    for t in toks:                                       # 自家系列名稱最明確（gpt-6-luna-pro 還是 Luna）
        if t in SERIES.get(vendor, {}):
            tier, why = SERIES[vendor][t], f"{VENDORS[vendor][0]} 官方系列 {t.capitalize()}"
            break
    if not tier:
        tier, why = _from_description(meta.get("description") or "")
    if not tier:
        for lv, words in SIZE_WORDS:
            hit = next((t for t in toks if t in words), None)
            if hit:
                tier, why = lv, f"型號定位 {hit}"
                break
    if not tier and vendor and (rating or 0) >= ULTIMATE_MIN_RATING and len(toks) <= 2 and version_of(model_id):
        tier, why = 4, f"{VENDORS[vendor][0]} 主力本體"      # grok-4.7、glm-5.3：沒有大小字眼就是本體
    light = min((LIGHT_CAP[t] for t in toks if t in LIGHT_CAP), default=4)
    if tier > light and not any(t in SERIES.get(vendor, {}) for t in toks):
        tier, why = light, "型號定位：輕量版"
    official = bool(tier)
    if not tier:
        r = 0.5 if rating is None else float(rating)
        tier, why = (3 if r >= 0.85 else 2 if r >= 0.6 else 1), "沒有官方定位，用評分推估"

    # 不是最新一代 → 降級
    fresh, ver = 0.5, version_of(model_id)
    top = (newest or {}).get(vendor) or (VENDORS[vendor][1] if vendor else None)
    if vendor and top:
        if "latest" in toks:
            ver = next((newest[f"{vendor}|{w}"] for w in _words(model_id) if f"{vendor}|{w}" in (newest or {})), top)
        if ver is None:
            if tier == 4:
                tier, why = 3, why + "，看不出是不是最新一代"
        else:
            fresh = max(0.0, min(1.0, 1.0 - (top - ver) / 2))
            behind = int(top) - int(ver)
            if behind > 0:
                fresh = 0.0
            if behind > (0 if tier >= 3 else 1):        # 輕量和中等的上一代還很好用，落後兩代才降
                tier, why = max(1, tier - min(2, behind if tier >= 3 else behind - 1)), why + f"，但已落後 {behind} 代"
    elif tier == 4 and (rating is None or rating < ULTIMATE_MIN_RATING):
        tier, why = 3, why + "，不是主要大廠的最新旗艦"
    if tier == 4 and rating is not None and rating < 0.7 and not meta.get("description"):
        tier, why = 3, why + "，但評分偏低"
    if param_b:
        cap = 1 if param_b < 13 else 2 if param_b < 60 else 4
        if tier > cap:
            tier, why = cap, why + f"，但只有 {param_b:g}B 參數"
    return {"tier": tier, "label": TIER_LABELS[tier], "official": official, "why": why, "fresh": round(fresh, 3)}


def borrow_ratings(model_ids: Iterable[str], book: Dict[str, Dict[str, Any]]) -> Dict[str, float]:
    """還沒評分的模型先借用評分：同一個模型的其他版本（:free／:tee、別家代管）優先，其次同一家同系列裡最高的。"""
    same: Dict[str, float] = {}
    series: Dict[str, float] = {}
    for k, e in book.items():
        r = e.get("strength")
        if r is None:
            continue
        same[_base(k)] = max(same.get(_base(k), 0.0), float(r))
        v, w = vendor_of(k), _words(k)
        if v and w:
            series[f"{v}|{w[0]}"] = max(series.get(f"{v}|{w[0]}", 0.0), float(r))
    out = {}
    for mid in model_ids:
        w = _words(mid)
        r = same.get(_base(mid)) or (series.get(f"{vendor_of(mid)}|{w[0]}") if w and vendor_of(mid) else None)
        if r:
            out[mid] = r
    return out


def place(tier: int, inner: float, fresh: float) -> float:
    """放進那一級的實力區間；同一級裡越新、評分越高越前面。"""
    lo, hi = BANDS[tier]
    x = 0.6 * max(0.0, min(1.0, inner)) + 0.4 * max(0.0, min(1.0, fresh))
    return round(lo + (hi - lo) * x, 4)
