# -*- coding: utf-8 -*-
"""
3D 模型素材庫：需要時才從 NVIDIA SimReady Assets（Hugging Face）抓「一個」模型，不下載整包（約 107 GB）。

- 內容：機器、家電、家具、工業設備等的 USD 模型，附材質與物理屬性。授權 CC BY 4.0：可商用、可修改，但要標示出處。
- 先查再抓：find_3d_assets 只讀清單；get_3d_asset 才下載，太大時先回報大小讓使用者決定。
- 縮圖、中繼檔不抓；內容相同的貼圖只下載一次；每個大檔核對 SHA-256。
- 所有連線經過對外連線閘道（egress_gateway）。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
import time
import urllib.parse
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Tuple
from core import safe_io

REPO = "nvidia/simready-assets"
API = f"https://huggingface.co/api/datasets/{REPO}/tree/main"
RAW = f"https://huggingface.co/datasets/{REPO}/resolve/main/"
PAGE = f"https://huggingface.co/datasets/{REPO}"
DEFAULT_MAX_MB = 300
HARD_MAX_MB = 4000
INDEX_TTL = 7 * 86400
_TEXTURE = re.compile(r"\.(?:png|jpe?g|exr|tga|mdl)$", re.I)
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{1,120}$")

TOOL_SPECS = [{
    "name": "find_3d_assets",
    "description": ("找現成的 3D 模型（USD 格式，附材質與物理屬性）：機器、家電、家具、貨架、工業設備、醫療器材、路障等真實物品。"
                    "做 3D 場景、Blender、模擬、產品示意需要模型時先用這個查名稱與大小，再用 get_3d_asset 下載需要的那一個。"
                    "query 用英文（例如 microwave、hospital bed、steel shelf）。沒有人物、動物、角色。"),
    "parameters": {"type": "object", "properties": {
        "query": {"type": "string", "description": "要找的物品，英文"},
        "count": {"type": "integer", "description": "最多列幾個（預設 6，最多 15）"}},
        "required": ["query"]},
}, {
    "name": "get_3d_asset",
    "description": ("下載一個 3D 模型到使用者的素材資料夾，回傳主檔路徑與出處文字。name 必須是 find_3d_assets 查到的名稱。"
                    "只需要外形時用 parts=shape（通常幾 MB）；需要材質貼圖用 full（常有數百 MB）。"
                    "超過 max_mb 不會下載，會回報大小：先問使用者要不要，同意後再提高 max_mb。"),
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string", "description": "find_3d_assets 回傳的名稱"},
        "parts": {"type": "string", "enum": ["shape", "full"], "description": "shape＝只有外形與物理屬性（預設）；full＝含材質貼圖"},
        "max_mb": {"type": "integer", "description": f"最多下載幾 MB（預設 {DEFAULT_MAX_MB}）"}},
        "required": ["name"]},
}]
TOOL_NAMES = {t["name"] for t in TOOL_SPECS}


def asset_dir() -> Path:
    from core.runtime_paths import user_data_root
    d = user_data_root() / "3D 素材"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _client():
    import httpx
    return httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=15.0), headers={"User-Agent": "Syntra/1.0"})


async def _json(client, url: str) -> Tuple[Any, Optional[str]]:
    from core import egress_gateway as eg
    r = await eg.safe_get(client, url, tool="find_3d_assets", max_bytes=20_000_000)
    if r.status_code != 200:
        raise RuntimeError(f"素材庫回應 {r.status_code}")
    m = re.search(r'<([^>]+)>;\s*rel="next"', r.headers.get("link") or r.headers.get("Link") or "")
    return json.loads(r.text), (m.group(1) if m else None)


async def _index(client) -> List[str]:
    """所有模型名稱，存 7 天；連不上時用舊的。"""
    f = asset_dir() / ".index.json"
    old: List[str] = []
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        old = [str(x) for x in d["names"]]
        if time.time() - float(d["ts"]) < INDEX_TTL:
            return old
    except (OSError, ValueError, KeyError, TypeError):
        pass
    names: List[str] = []
    url: Optional[str] = API + "?limit=1000"
    try:
        for _ in range(40):
            if not url or not url.startswith(API):
                break
            data, url = await _json(client, url)
            names += [x["path"] for x in data if x.get("type") == "directory" and _NAME.match(str(x.get("path")))]
    except Exception:
        if old:
            return old
        raise
    if names:
        safe_io.write_text(f, json.dumps({"ts": time.time(), "names": names}), encoding="utf-8")
    return names or old


def _words(s: str) -> List[str]:
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s)          # dishDryer → dish dryer
    out = [w for w in re.findall(r"[a-z]+", s.lower()) if len(w) > 1]
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in out]


def rank(names: List[str], query: str, n: int) -> List[str]:
    q = _words(query)
    if not q:
        return []
    joined = "".join(q)
    scored = []
    for name in names:
        ws = _words(name)
        whole = "".join(ws)
        hit = sum(1.0 if w in ws else 0.6 if w in whole else 0.0 for w in q)
        if joined in whole:
            hit += 0.5
        if hit >= max(0.6, len(q) * 0.5):
            scored.append((-hit / len(q), len(ws), name))
    return [x[2] for x in sorted(scored)[:n]]


async def _files(client, name: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    url: Optional[str] = f"{API}/{name}?recursive=true&limit=1000"
    for _ in range(10):
        if not url or not url.startswith(API):
            break
        data, url = await _json(client, url)
        out += [x for x in data if x.get("type") == "file"]
    return out


def select(files: List[Dict[str, Any]], name: str, parts: str) -> List[Dict[str, Any]]:
    """挑出真的需要的檔案；路徑不合法的不要。"""
    res = []
    for f in files:
        p = PurePosixPath(str(f.get("path") or ""))
        if p.is_absolute() or ".." in p.parts or not p.parts or p.parts[0] != name or re.search(r'[\\:*?"<>|]', str(p)):
            continue
        if ".thumbs" in p.parts or (".metadata" in p.parts and p.name not in ("LICENSE.txt", "com.nvidia.simready.root_usds.json")):
            continue
        if parts != "full" and _TEXTURE.search(p.name):
            continue
        res.append(f)
    return res


def _oid(f: Dict[str, Any]) -> str:
    return str((f.get("lfs") or {}).get("oid") or f.get("oid") or f["path"])


def unique_bytes(files: List[Dict[str, Any]]) -> int:
    return sum({_oid(f): int(f.get("size") or 0) for f in files}.values())


async def find_assets(query: str, count: int = 6) -> Dict[str, Any]:
    n = max(1, min(15, int(count or 6)))
    async with _client() as client:
        names = await _index(client)
        hits = rank(names, query, n)
        if not hits:
            return {"ok": False, "query": query, "error": "素材庫沒有符合的模型。換個較短的英文名詞再試一次（這裡只有物品與設備，沒有人物或動物）。"}

        async def size(name: str) -> Dict[str, Any]:
            try:
                fs = await _files(client, name)
                return {"name": name, "shape_mb": round(unique_bytes(select(fs, name, "shape")) / 1e6, 1),
                        "full_mb": round(unique_bytes(select(fs, name, "full")) / 1e6, 1), "page": f"{PAGE}/tree/main/{name}"}
            except Exception:
                return {"name": name, "page": f"{PAGE}/tree/main/{name}"}
        info = list(await asyncio.gather(*(size(h) for h in hits[:6]))) + [{"name": h} for h in hits[6:]]
    return {"ok": True, "query": query, "assets": info, "license": "CC BY 4.0（可商用，要標示出處）",
            "note": "用 get_3d_asset 下載需要的那一個；只要外形用 parts=shape。"}


async def _fetch(client, f: Dict[str, Any], dest: Path) -> None:
    from core import egress_gateway as eg
    size = int(f.get("size") or 0)
    r = await eg.safe_get(client, RAW + urllib.parse.quote(f["path"]), tool="get_3d_asset", max_bytes=size + 1)
    if r.status_code != 200 or len(r.content) != size:
        raise RuntimeError(f"{PurePosixPath(f['path']).name} 下載不完整（{r.status_code}）")
    sha = (f.get("lfs") or {}).get("oid")
    if sha and hashlib.sha256(r.content).hexdigest() != sha:
        raise RuntimeError(f"{PurePosixPath(f['path']).name} 內容核對不符，已丟棄")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    await asyncio.to_thread(tmp.write_bytes, r.content)
    tmp.replace(dest)


async def get_asset(name: str, parts: str = "shape", max_mb: int = DEFAULT_MAX_MB) -> Dict[str, Any]:
    name = str(name or "").strip().strip("/")
    if not _NAME.match(name):
        return {"ok": False, "error": "名稱不正確，請先用 find_3d_assets 查。"}
    parts = "full" if parts == "full" else "shape"
    limit = max(1, min(HARD_MAX_MB, int(max_mb or DEFAULT_MAX_MB)))
    root = asset_dir()
    async with _client() as client:
        files = select(await _files(client, name), name, parts)
        if not any(re.search(r"\.usd[az]?$", f["path"], re.I) for f in files):
            return {"ok": False, "error": f"素材庫裡找不到「{name}」，請先用 find_3d_assets 查。"}
        mb = unique_bytes(files) / 1e6
        if mb > limit:
            return {"ok": False, "need_user_ok": True, "name": name, "size_mb": round(mb, 1),
                    "error": f"這個模型要下載約 {mb:.0f} MB，超過目前上限 {limit} MB，還沒有下載。請先問使用者要不要下載，或改用 parts=shape。"}
        if shutil.disk_usage(root).free < mb * 2e6 + 2e9:
            return {"ok": False, "error": f"硬碟空間不夠：需要約 {mb:.0f} MB，並保留 2 GB。"}
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for f in files:
            groups.setdefault(_oid(f), []).append(f)
        sem, got = asyncio.Semaphore(4), [0]

        async def one(same: List[Dict[str, Any]]) -> None:
            dests = [root.joinpath(*PurePosixPath(f["path"]).parts) for f in same]
            size = int(same[0].get("size") or 0)
            have = next((d for d in dests if d.is_file() and d.stat().st_size == size), None)
            if have is None:
                async with sem:
                    await _fetch(client, same[0], dests[0])
                got[0] += size
                have = dests[0]
            for d in dests:                       # 內容相同的貼圖不重複下載
                if d != have and not (d.is_file() and d.stat().st_size == size):
                    d.parent.mkdir(parents=True, exist_ok=True)
                    await asyncio.to_thread(shutil.copyfile, have, d)
        try:
            await asyncio.gather(*(one(g) for g in groups.values()))
        except Exception as e:
            return {"ok": False, "error": f"下載沒有完成：{e}。已下載的部分會保留，再試一次會接著抓。"}
    folder = root / name
    main = None
    try:
        entry = json.loads((folder / ".metadata" / "com.nvidia.simready.root_usds.json").read_text(encoding="utf-8"))["entries"][0]
        cand = folder.joinpath(*PurePosixPath(str(entry)).parts)
        main = cand if ".." not in str(entry) and cand.is_file() else None
    except (OSError, ValueError, KeyError, IndexError):
        pass
    if main is None:
        main = next(iter(sorted((folder / "simready_usd").glob("*.usd*"))), None) or next(iter(sorted(folder.rglob("*.usd*"))))
    credit = f"3D 模型：NVIDIA SimReady Assets「{name}」／CC BY 4.0（{PAGE}）"
    (folder / "出處.txt").write_text(credit + "\n", encoding="utf-8")
    return {"ok": True, "name": name, "main_file": str(main), "folder": str(folder), "parts": parts,
            "downloaded_mb": round(got[0] / 1e6, 1), "credit": credit,
            "note": ("main_file 是要匯入的檔案（Blender：檔案 → 匯入 → Universal Scene Description）；同資料夾的其他檔案不要移動。"
                     "作品公開時要附上 credit。" + ("" if parts == "full" else " 這次只有外形，沒有貼圖，材質會顯示成單色。"))}


async def run_tool(name: str, args: Dict[str, Any], brain=None):
    try:
        if name == "find_3d_assets":
            res = await find_assets(str(args.get("query") or ""), args.get("count") or 6)
        else:
            res = await get_asset(str(args.get("name") or ""), str(args.get("parts") or "shape"), args.get("max_mb") or DEFAULT_MAX_MB)
    except Exception as e:
        res = {"ok": False, "error": f"連不上 3D 素材庫：{type(e).__name__} {e}"[:300]}
    return json.dumps(res, ensure_ascii=False, indent=1), None
