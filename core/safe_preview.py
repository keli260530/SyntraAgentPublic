# -*- coding: utf-8 -*-
"""
安全預覽（Safe Preview）：在沙箱裡把可疑文件逐頁畫成圖片，只把「像素」交給使用者看。

為什麼需要：CDR 是「找出主動內容拿掉」，總會有沒想到的寫法；安全預覽則完全不讓原檔的
程式（巨集、JavaScript、DDE、內嵌物件、解析器漏洞）有機會在使用者的 Word／Acrobat 裡執行。

流程：
1. 原檔與轉圖程式（core/safe_preview_worker.py）複製進 AppContainer 沙箱：不能連網、讀不到使用者
   檔案、寫不到沙箱外、受記憶體／行程數／時間限制。
2. 沙箱裡用 MuPDF 把每一頁畫成原始 RGB 像素（檔頭 SPV1 + 寬 + 高 + 像素）。
3. 主程式只讀像素、檢查尺寸，用 Image.frombytes 組回 PNG，再把 PNG 合成「只有圖片的安全版 PDF」。
   主程式從頭到尾不解析不可信的檔案格式。

PyMuPDF 是選配元件（AGPL／商業雙授權）：Syntra 不內附、不代裝，使用者自己安裝後才能用；
這裡只會找「已經裝好 pymupdf 的 Python」來執行轉圖程式。

支援：PDF、XPS、EPUB、SVG、圖片、純文字／程式碼、HTML、Word／Excel／PowerPoint（OpenXML，含啟用巨集版本：
巨集只會被當成資料，不會執行）。舊版 .doc/.xls/.ppt 不支援。
"""
from __future__ import annotations

import json
import shutil
import struct
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

MAGIC = b"SPV1"
WORKER_NAME = "spv_worker.py"
MAX_INPUT_BYTES = 100 * 1024 * 1024
DEFAULT_MAX_PAGES = 20
HARD_MAX_PAGES = 100
MAX_SIDE = 1600                     # 每頁最長邊像素
MAX_TOTAL_PIXEL_BYTES = 400 * 1024 * 1024

SUPPORTED = {
    ".pdf", ".xps", ".oxps", ".epub", ".mobi", ".fb2", ".cbz", ".svg", ".txt", ".md", ".csv", ".log",
    ".json", ".xml", ".py", ".js", ".ts", ".ps1", ".sh", ".html", ".htm", ".xhtml",
    ".docx", ".docm", ".dotx", ".dotm", ".xlsx", ".xlsm", ".xltx", ".xltm",
    ".pptx", ".pptm", ".potx", ".potm", ".ppsx", ".ppsm",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".jxr",
}


PYMUPDF_LICENSE_NOTE = ("安全預覽使用 PyMuPDF（AGPL-3.0／Artifex 商業雙授權）。Syntra 不內附、也不會替你安裝；"
                        "要用的話請自行安裝，並自行確認授權是否符合你的用途。")


def _python_candidates() -> List[Path]:
    """可能拿來在沙箱裡跑轉圖程式的 Python（依序）：Syntra 自己用的、PATH 上的 python／py。
    安裝版內建的 Python 沒有 pip，使用者裝不了套件，所以也要看系統上另外安裝的 Python。"""
    import shutil as _sh
    import subprocess as _sp
    out: List[Path] = []
    try:
        from core import team_check as _tc
        exe, _base = _tc.find_python()
        if exe:
            out.append(Path(exe))
    except Exception:
        pass
    if not getattr(sys, "frozen", False):
        out.append(Path(sys.base_prefix) / "python.exe")
    for cand in ("python", "py"):
        w = _sh.which(cand)
        if not w or "windowsapps" in w.lower():      # Microsoft Store 版是套件程式，沙箱裡跑不起來
            continue
        try:
            r = _sp.run([w, "-c", "import sys;print(sys.base_prefix)"], capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=20,
                        creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0))
            out.append(Path((r.stdout or "").strip()) / "python.exe")
        except Exception:
            continue
    seen, uniq = set(), []
    for e in out:
        k = str(e).lower()
        if k not in seen and e.is_file():
            seen.add(k)
            uniq.append(e)
    return uniq


def _has_pymupdf(exe: Path) -> bool:
    """用和沙箱裡完全相同的參數（-I -E -s：不看個人 site-packages）檢查 pymupdf 能不能匯入。"""
    import subprocess as _sp
    try:
        r = _sp.run([str(exe), "-I", "-E", "-s", "-c", "import pymupdf"], capture_output=True, timeout=60,
                    creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0
    except Exception:
        return False


SAFE_PREVIEW_UNAVAILABLE = ("安全預覽需要使用者自行安裝的選配元件 PyMuPDF，這台電腦沒有安裝，所以目前做不到。"
                            "使用者要求安全預覽時，請用繁體中文直接告知做不到並附上安裝方式（python -m pip install pymupdf），"
                            "不要自己替使用者安裝，也不要改用其他方式硬開原檔或一直重試")
_INSTALLED_CACHE: Dict[str, Any] = {"t": 0.0, "v": None}


def renderer_installed(max_age: float = 120.0) -> bool:
    """快速判斷「有沒有可用的 PyMuPDF」：只看檔案是否存在，不啟動任何程式（每輪對話都會問，不能慢）。
    判斷範圍與沙箱一致：只看各個 Python 本體的 Lib\\site-packages（-I -E -s 不讀個人 site-packages）。"""
    import time as _t
    now = _t.monotonic()
    if _INSTALLED_CACHE["v"] is not None and now - _INSTALLED_CACHE["t"] < max_age:
        return bool(_INSTALLED_CACHE["v"])
    bases: List[Path] = []
    if not getattr(sys, "frozen", False):
        bases.append(Path(sys.base_prefix))
    for cand in ("python", "py"):
        w = shutil.which(cand)
        if w and "windowsapps" not in w.lower():
            bases.append(Path(w).parent)
    found = False
    for base in bases:
        sp = base / "Lib" / "site-packages"
        if (sp / "pymupdf" / "__init__.py").is_file() or (sp / "fitz" / "__init__.py").is_file():
            found = True
            break
    _INSTALLED_CACHE.update(t=now, v=found)
    return found


def find_renderer_python() -> Dict[str, Any]:
    """找一個裝了 pymupdf、可以在沙箱裡用的 Python。回傳 {ok, exe, base} 或 {ok: False, error, install_hint}。"""
    cands = _python_candidates()
    for exe in cands:
        if _has_pymupdf(exe):
            return {"ok": True, "exe": exe, "base": exe.parent}
    target = next((c for c in cands if "syntra" not in str(c).lower()), None)
    cmd = f'"{target}" -m pip install pymupdf' if target else "python -m pip install pymupdf"
    hint = ("安全預覽需要 PyMuPDF，這台電腦還沒有安裝。\n"
            + ("請在命令提示字元執行：\n    " + cmd + "\n" if target else
               "請先從 python.org 安裝 Python（不要用 Microsoft Store 版），再執行：\n    " + cmd + "\n")
            + "注意：如果安裝時出現「Defaulting to user installation」，代表裝到個人資料夾，沙箱讀不到；"
              "請改用系統管理員身分重新執行。\n" + PYMUPDF_LICENSE_NOTE)
    _INSTALLED_CACHE.update(t=0.0, v=None)   # 下次重新檢查（使用者可能剛裝好）
    return {"ok": False, "needs_install": True, "do_not_retry": True, "install_command": cmd,
            "error": "這台電腦沒有安裝安全預覽需要的 PyMuPDF（選配元件，需要你自己安裝）",
            "install_hint": hint, "license_note": PYMUPDF_LICENSE_NOTE}


def _output_root() -> Path:
    from core import runtime_paths as _rp
    return _rp.local_appdata_dir() / "Syntra_Runtime" / "safe_preview"


def _read_pixels(path: Path, budget: List[int]):
    """讀沙箱交出來的像素檔。只接受固定格式，尺寸不合理就丟掉（沙箱裡的程式可能已被攻破）。"""
    from PIL import Image
    raw = path.read_bytes()
    if len(raw) < 12 or raw[:4] != MAGIC:
        raise ValueError("像素檔格式不對")
    w, h = struct.unpack("<II", raw[4:12])
    if not (1 <= w <= MAX_SIDE * 2 and 1 <= h <= MAX_SIDE * 2):
        raise ValueError(f"頁面尺寸不合理（{w}×{h}）")
    need = w * h * 3
    if len(raw) - 12 != need:
        raise ValueError("像素資料長度和尺寸不符")
    budget[0] -= need
    if budget[0] < 0:
        raise ValueError("像素總量超過上限")
    return Image.frombytes("RGB", (w, h), raw[12:])


async def render_preview(file_path: str, max_pages: int = DEFAULT_MAX_PAGES, timeout: float = 120.0,
                         output_dir: Optional[Path] = None) -> Dict[str, Any]:
    """在沙箱裡把文件轉成圖片。回傳 {ok, images, safe_pdf, page_count, rendered, truncated, mode, note}。"""
    src = Path(str(file_path)).expanduser()
    try:
        src = src.resolve()
    except Exception:
        pass
    if not src.is_file():
        return {"ok": False, "error": f"找不到檔案：{file_path}"}
    ext = src.suffix.lower()
    if ext not in SUPPORTED:
        hint = "舊版 Office 請先另存成 .docx/.xlsx/.pptx" if ext in (".doc", ".xls", ".ppt", ".rtf") else \
            "可執行檔不能預覽" if ext in (".exe", ".dll", ".msi", ".bat", ".cmd", ".vbs", ".lnk", ".scr") else ""
        return {"ok": False, "error": f"不支援預覽「{ext or '沒有副檔名'}」格式" + (f"：{hint}" if hint else "")}
    size = src.stat().st_size
    if size > MAX_INPUT_BYTES:
        return {"ok": False, "error": f"檔案太大（{size // (1024 * 1024)} MB），安全預覽上限 {MAX_INPUT_BYTES // (1024 * 1024)} MB"}
    if sys.platform != "win32":
        return {"ok": False, "error": "安全預覽需要 Windows 的 AppContainer 沙箱"}
    max_pages = max(1, min(HARD_MAX_PAGES, int(max_pages or DEFAULT_MAX_PAGES)))

    import asyncio
    found = await asyncio.to_thread(find_renderer_python)
    if not found.get("ok"):
        return found
    exe, base = found["exe"], found["base"]
    from core import team_check as _tc
    from core import appcontainer_launch as _ac
    try:
        _, sid_str = _ac._container_sid()
    except Exception as e:
        return {"ok": False, "error": f"無法建立沙箱隔離身分（{e}），為了安全沒有預覽"}
    # 沙箱要能「唯讀」使用 Python 與 pymupdf（第一次授權大資料夾要一兩分鐘）。
    # 裝在 Program Files 的 Python 一般使用者無法加授權，但那裡本來就開放給沙箱唯讀，所以授權失敗不中止，
    # 真的讀不到時沙箱裡的 Python 會啟動失敗，下面會回報。
    if await asyncio.to_thread(_ac.grant_read, str(base), sid_str):
        _tc._record_grant(sid_str, str(base))

    worker_src = (Path(__file__).resolve().parent / "safe_preview_worker.py").read_bytes()
    in_name = "in/document" + ext
    files = {WORKER_NAME: worker_src, in_name: src.read_bytes()}
    exe_q = str(exe).replace("'", "''")
    command = (f"& '{exe_q}' -I -E -s -B {WORKER_NAME} '{in_name}' 'out' {max_pages} {MAX_SIDE}; "
               f"exit $LASTEXITCODE")

    from core.sandbox_executor import SandboxExecutor
    res = await SandboxExecutor().execute_in_sandbox(command, timeout=timeout, max_memory_mb=1024,
                                                     clean_scratch_after=False, allow_network=False,
                                                     extra_files=files)
    box = Path(res.get("sandbox_dir") or "")
    try:
        if res.get("isolation") != "appcontainer":
            return {"ok": False, "error": "無法建立沙箱隔離，為了安全沒有預覽：" + str(res.get("output") or "")[:200]}
        if res.get("exit_code") == -2:
            return {"ok": False, "error": f"轉換超過 {int(timeout)} 秒被強制中止（檔案可能過大或刻意拖延）"}
        meta: Dict[str, Any] = {}
        for line in reversed(str(res.get("output") or "").splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    meta = json.loads(line)
                except Exception:
                    meta = {}
                break
        out_dir = box / "out"
        pix_files = sorted(out_dir.glob("p*.rgb")) if out_dir.is_dir() else []
        if not pix_files:
            err = meta.get("error") or ("沙箱裡沒有產出任何頁面（沙箱可能讀不到這個 Python：" + str(exe) + "）")
            return {"ok": False, "error": f"無法預覽：{err}"}

        dest = Path(output_dir) if output_dir else _output_root() / f"{src.stem[:40]}_{uuid.uuid4().hex[:6]}"
        dest.mkdir(parents=True, exist_ok=True)
        budget = [MAX_TOTAL_PIXEL_BYTES]
        images: List[str] = []
        pil_pages = []
        skipped = 0
        for i, pf in enumerate(pix_files[:max_pages], 1):
            try:
                img = _read_pixels(pf, budget)
            except ValueError:
                skipped += 1
                continue
            out_png = dest / f"page_{i:03d}.png"
            img.save(out_png, format="PNG", optimize=False)
            images.append(str(out_png))
            pil_pages.append(img)
        if not images:
            return {"ok": False, "error": "沙箱交出的頁面格式都不正確，已全部捨棄"}
        safe_pdf = dest / f"{src.stem[:60]}_安全預覽.pdf"
        try:
            pil_pages[0].save(safe_pdf, format="PDF", save_all=True, append_images=pil_pages[1:], resolution=110)
        except Exception:
            safe_pdf = None
        note = meta.get("note") or ""
        if meta.get("truncated"):
            note = (note + "；" if note else "") + f"只轉了前 {len(images)} 頁（共 {meta.get('page_count')} 頁）"
        if skipped:
            note = (note + "；" if note else "") + f"{skipped} 頁格式不正確已捨棄"
        return {
            "ok": True,
            "source_file": str(src),
            "images": images,
            "safe_pdf": str(safe_pdf) if safe_pdf else None,
            "output_dir": str(dest),
            "page_count": meta.get("page_count") or len(images),
            "rendered": len(images),
            "truncated": bool(meta.get("truncated")),
            "mode": meta.get("mode") or "render",
            "note": note,
            "isolation": "appcontainer",
            "renderer_python": str(exe),
            "license_note": PYMUPDF_LICENSE_NOTE,
            "explain": ("已在隔離沙箱裡把文件畫成圖片；圖片與安全版 PDF 只有像素，"
                        "原檔裡的巨集、腳本、連結都不會執行，可以放心開啟。"),
        }
    finally:
        if box and box.name.startswith("box_") and box.exists():
            shutil.rmtree(box, ignore_errors=True)
