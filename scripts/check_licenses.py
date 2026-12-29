# -*- coding: utf-8 -*-
"""
授權檢查：擋下會讓閉源 DLC 被迫開源的強 copyleft 套件（GPL／AGPL／SSPL…）
=====================================================================

會檢查的範圍（都會展開間接相依）：
1. requirements.txt
2. installer/modules.py 各模組的 packages
3. installer/build_installer.py 的 ROOT_DISTS（實際打包進安裝程式的套件）
4. dlc/、modules/、guardian/ 底下 DLC／選配模組程式 import 的第三方套件

判斷依據：每個套件的 License-Expression／License／Classifier（importlib.metadata）。
- 允許：MIT、BSD、Apache、ISC、PSF、MPL、Zlib、Unlicense、CC0、HPND…
- 允許但有義務：LGPL（只能當獨立的動態函式庫用；授權全文在 licenses/，見 THIRD_PARTY_NOTICES.md）
- 擋下：GPL（非 LGPL）、AGPL、SSPL、OSL、EUPL、CC-BY-NC/SA、「非商業」等
- 「LGPL 或 GPL 任選」的雙授權（例如 PySide6）視為 LGPL
- 查不到授權的套件列為警告，請人工確認

用法：
    python scripts/check_licenses.py            # 有問題時結束碼為 1
    python scripts/check_licenses.py --json     # 輸出 JSON
"""
from __future__ import annotations

import argparse
import ast
import importlib.metadata as md
import json
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent

# 已知的強 copyleft 套件：就算沒安裝、讀不到後設資料也直接擋（名稱需正規化成小寫、連字號）
KNOWN_BLOCKED = {
    "pyqt5": "GPL-3.0（或 Riverbank 商業授權）→ 改用 PySide6-Essentials（LGPL）",
    "pyqt6": "GPL-3.0（或 Riverbank 商業授權）→ 改用 PySide6-Essentials（LGPL）",
    "pyqt5-sip": "PyQt5 的一部分",
    "pyqtwebengine": "GPL-3.0",
    "pyqtchart": "GPL-3.0",
    "pymupdf": "AGPL-3.0（或 Artifex 商業授權）→ 改用 pypdf／pypdfium2；只能讓使用者自行安裝",
    "fitz": "PyMuPDF 的舊名，AGPL-3.0",
    "pymupdfb": "PyMuPDF 的二進位，AGPL-3.0",
    "pymupdf-layout": "PyMuPDF 附加元件，AGPL-3.0",
    "ghostscript": "AGPL-3.0",
    "mysql-connector-python": "GPL-2.0（含 FOSS 例外，但不適用閉源散布）",
    "pyinstaller": "GPL-2.0（含 bootloader 例外；只在建置期使用時可以）",
    "unidecode": "GPL-2.0 → 改用 text-unidecode（Artistic）或 anyascii（ISC）",
    "python-poppler": "GPL-2.0",
    "pdftotext": "MIT 但需要 GPL 的 poppler",
    "pygraphviz": "BSD 但需要 EPL/GPL 的 graphviz",
    "rpy2": "GPL-2.0",
    "gmpy2": "LGPL（可）— 但 GMP 靜態連結時要注意",
}
# 這個 Python 環境沒安裝、但授權已人工確認過的套件（只用在讀不到後設資料時）
KNOWN_PERMISSIVE = {
    "watchdog": "Apache-2.0",
    "redis": "MIT",
    "pypdfium2": "Apache-2.0 OR BSD-3-Clause（PDFium：BSD-3-Clause／Apache-2.0）",
}
# 確認過、可以搭配閉源 DLC 的例外（套件 → 理由）
ALLOWED_EXCEPTIONS = {
    "pyside6": "LGPL-3.0（或 GPL）任選，選 LGPL；以獨立動態函式庫使用",
    "pyside6-essentials": "LGPL-3.0（或 GPL）任選，選 LGPL；以獨立動態函式庫使用",
    "pyside6-addons": "LGPL-3.0（或 GPL）任選，選 LGPL；以獨立動態函式庫使用（注意 Addons 內有少數僅 GPL 的 Qt 模組，不要打包）",
    "shiboken6": "LGPL-3.0（或 GPL）任選，選 LGPL；以獨立動態函式庫使用",
    "pynput": "LGPL-3.0；未修改的 Python 原始碼，使用者可自行替換",
    "certifi": "MPL-2.0；未修改，檔案層級 copyleft，不影響其他程式",
    "pytest": "MIT；只在開發時使用",
}
BLOCK_RE = re.compile(r"\b(A?GPL|GNU (Affero )?General Public|SSPL|Server Side Public|OSL|Open Software License|"
                      r"EUPL|CC-BY-NC|CC-BY-SA|NonCommercial|Non-Commercial|non commercial)", re.I)
LGPL_RE = re.compile(r"\bLGPL|Lesser General Public|Library General Public", re.I)
PERMISSIVE_RE = re.compile(r"\b(MIT|BSD|Apache|ISC|PSF|Python Software Foundation|MPL|Mozilla|Zlib|Unlicense|CC0|"
                           r"HPND|0BSD|Artistic|Public Domain|MIT-CMU|BlueOak|WTFPL|Historical Permission)", re.I)


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower().strip()


def _req_name(line: str) -> Optional[str]:
    line = line.split("#", 1)[0].strip()
    if not line or line.startswith(("-", "git+", "http")):
        return None
    if ";" in line and not _marker_ok(line.split(";", 1)[1]):
        return None
    m = re.match(r"[A-Za-z0-9_.\-]+", line)
    return m.group(0) if m else None


def _marker_ok(marker: str) -> bool:
    if "extra" in marker:
        return False
    try:
        from packaging.markers import Marker
        return Marker(marker).evaluate()
    except Exception:
        return "darwin" not in marker and "linux" not in marker


def roots_from_requirements(path: Path) -> List[str]:
    if not path.exists():
        return []
    return [n for n in (_req_name(l) for l in path.read_text(encoding="utf-8").splitlines()) if n]


def roots_from_modules_catalog() -> List[str]:
    path = ROOT / "installer" / "modules.py"
    if not path.exists():
        return []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "packages" and isinstance(node.value, (ast.Tuple, ast.List)):
            for elt in node.value.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    n = _req_name(elt.value)
                    if n:
                        out.append(n)
    return out


def roots_from_installer() -> List[str]:
    path = ROOT / "installer" / "build_installer.py"
    if not path.exists():
        return []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "ROOT_DISTS" for t in node.targets):
            return [e.value for e in node.value.elts if isinstance(e, ast.Constant)]
    return []


def _top_level_map() -> Dict[str, str]:
    """import 名稱 → 套件名稱（例如 fitz → PyMuPDF、yaml → PyYAML）。"""
    out: Dict[str, str] = {}
    try:
        for mod, dists in md.packages_distributions().items():
            if dists:
                out[mod] = dists[0]
    except Exception:
        pass
    return out


def roots_from_dlc_imports() -> List[Tuple[str, str]]:
    """DLC 程式（dlc/、modules/）import 的第三方套件。回傳 (套件或模組名, 出處)。"""
    stdlib = set(getattr(sys, "stdlib_module_names", ()))
    local = {p.name for p in ROOT.iterdir() if p.is_dir()} | {p.stem for p in ROOT.glob("*.py")}
    tl = _top_level_map()
    out: List[Tuple[str, str]] = []
    for base in ("dlc", "modules", "guardian"):
        d = ROOT / base
        if not d.exists():
            continue
        for py in d.rglob("*.py"):
            try:
                tree = ast.parse(py.read_text(encoding="utf-8"))
            except Exception:
                continue
            plugin_dir = {p.stem for p in py.parent.glob("*.py")} | {p.name for p in py.parent.iterdir() if p.is_dir()}
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                    names = [node.module]
                for n in names:
                    top = n.split(".")[0]
                    if top in stdlib or top in local or top in plugin_dir or top == "__future__":
                        continue
                    out.append((tl.get(top, top), str(py.relative_to(ROOT))))
    return out


def closure(roots: Iterable[str]) -> Tuple[Dict[str, md.Distribution], Set[str]]:
    seen: Dict[str, md.Distribution] = {}
    missing: Set[str] = set()
    stack = list(roots)
    while stack:
        name = stack.pop()
        try:
            dist = md.distribution(name)
        except md.PackageNotFoundError:
            missing.add(norm(name))
            continue
        key = norm(dist.metadata["Name"])
        if key in seen:
            continue
        seen[key] = dist
        for req in dist.requires or []:
            n = _req_name(req)
            if n:
                stack.append(n)
    return seen, missing


def license_text(dist: md.Distribution) -> str:
    meta = dist.metadata
    parts = [meta.get("License-Expression") or "", (meta.get("License") or "").splitlines()[0] if meta.get("License") else ""]
    parts += [c for c in (meta.get_all("Classifier") or []) if c.startswith("License")]
    return " | ".join(p for p in parts if p).strip()


def classify(name: str, lic: str) -> Tuple[str, str]:
    """回傳 (等級, 說明)。等級：ok / lgpl / blocked / unknown。"""
    key = norm(name)
    if key in ALLOWED_EXCEPTIONS:
        return ("lgpl" if LGPL_RE.search(lic) or "LGPL" in ALLOWED_EXCEPTIONS[key] else "ok"), ALLOWED_EXCEPTIONS[key]
    if key in KNOWN_BLOCKED:
        return "blocked", KNOWN_BLOCKED[key]
    if not lic:
        return "unknown", "讀不到授權資訊，請人工確認"
    # 去掉 LGPL 字樣再找 GPL，避免 LGPL 被誤判
    stripped = LGPL_RE.sub("", lic)
    if BLOCK_RE.search(stripped):
        # 「GPL 或 MIT」這種任選的雙授權可以選寬鬆的那個
        if re.search(r"\bOR\b", lic) and PERMISSIVE_RE.search(lic):
            return "ok", "雙授權，可選寬鬆授權"
        if LGPL_RE.search(lic) and re.search(r"\bOR\b", lic):
            return "lgpl", "LGPL／GPL 任選，選 LGPL"
        return "blocked", f"強 copyleft：{lic}"
    if LGPL_RE.search(lic):
        return "lgpl", "LGPL：只能以動態函式庫使用，需附授權並允許替換"
    if PERMISSIVE_RE.search(lic):
        return "ok", ""
    return "unknown", f"無法辨識的授權：{lic}"


def scan() -> dict:
    sources: Dict[str, Set[str]] = {}
    def add(names: Iterable[str], src: str) -> None:
        for n in names:
            sources.setdefault(norm(n), set()).add(src)
    add(roots_from_requirements(ROOT / "requirements.txt"), "requirements.txt")
    add(roots_from_modules_catalog(), "installer/modules.py")
    add(roots_from_installer(), "installer/build_installer.py ROOT_DISTS")
    for n, src in roots_from_dlc_imports():
        add([n], f"DLC import：{src}")

    dists, missing = closure(sources.keys())
    rows = []
    for key, dist in sorted(dists.items()):
        lic = license_text(dist)
        level, why = classify(key, lic)
        rows.append({"package": dist.metadata["Name"], "version": dist.version, "license": lic[:160],
                     "level": level, "note": why, "declared_in": sorted(sources.get(key, {"（間接相依）"}))})
    for key in sorted(missing):
        if key in KNOWN_BLOCKED:
            level, why, lic = "blocked", KNOWN_BLOCKED[key], ""
        elif key in KNOWN_PERMISSIVE:
            level, why, lic = "ok", "未安裝；授權已人工確認", KNOWN_PERMISSIVE[key]
        else:
            level, why, lic = "unknown", "這個 Python 環境沒有安裝，無法讀授權", ""
        rows.append({"package": key, "version": "", "license": lic, "level": level, "note": why,
                     "declared_in": sorted(sources.get(key, {"（間接相依）"}))})
    return {"rows": rows,
            "blocked": [r for r in rows if r["level"] == "blocked"],
            "unknown": [r for r in rows if r["level"] == "unknown"]}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    result = scan()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        icon = {"ok": "✅", "lgpl": "🟡", "blocked": "⛔", "unknown": "❓"}
        for r in result["rows"]:
            print(f"{icon[r['level']]} {r['package']} {r['version']}  {r['license'][:70]}"
                  + (f"  — {r['note']}" if r["note"] else ""))
        print(f"\n共 {len(result['rows'])} 個套件；擋下 {len(result['blocked'])} 個；無法確認 {len(result['unknown'])} 個。")
        for r in result["blocked"]:
            print(f"⛔ {r['package']}：{r['note']}（出處：{', '.join(r['declared_in'])}）")
    return 1 if result["blocked"] else 0


if __name__ == "__main__":
    sys.exit(main())
