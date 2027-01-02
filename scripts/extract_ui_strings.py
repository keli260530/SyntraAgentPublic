"""把介面上的中文字串抽成翻譯目錄 core/locales/source.json。

- 一般字串：原文就是 key。
- f-string：變數部分換成 {0}、{1}…（顯示時用樣板比對，把變數原封不動帶過去）。
- 不抽：docstring、print()/logging 的訊息（只給開發者看）。
- 新增或改了介面文字，重跑這支：新字串會列在 source.json，翻譯檔缺的會由 check 列出。

用法：python scripts/extract_ui_strings.py          # 重建 source.json
      python scripts/extract_ui_strings.py --check  # 列出各語言還缺幾條
"""
from __future__ import annotations

import ast
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
# 這些檔案的 HTML 長文：不收整段，改收「標籤之間的每一段文字」（畫面上翻譯器也是一段一段翻）
HTML_SEGMENT_FILES = {"core/help_dialog.py"}
SOURCES = ["ui", "desktop_app.py", "core/chat_input_card.py", "core/tool_labels.py", "core/help_dialog.py",
           "core/model_selector_popup.py", "core/permissions.py", "core/setting_gate.py", "core/use_policy.py"]
MODULE_JSONS = ["guardian/module.json", "modules/*/module.json"]   # DLC 的名稱與說明（翻譯放 core/locales，不動簽章檔）
MODEL_ONLY_FILES = {"live_call_ui.py"}        # 裡面的字是給模型看的，不會顯示在畫面上
OUT = ROOT / "core" / "locales" / "source.json"
SKIP_CALLS = {"print", "debug", "info", "warning", "error", "exception", "critical", "_log", "log", "_log_boot", "step", "timed"}


def _files():
    for s in SOURCES:
        p = ROOT / s
        if p.is_dir():
            yield from (f for f in sorted(p.rglob("*.py")) if f.name not in MODEL_ONLY_FILES)
        elif p.exists():
            yield p


def _call_name(node) -> str:
    f = getattr(node, "func", None)
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return ""


def extract() -> dict:
    found: dict = {}
    for f in _files():
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print("skip", f, e)
            continue
        skip = set()
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)) and n.body:
                b0 = n.body[0]
                if isinstance(b0, ast.Expr) and isinstance(b0.value, ast.Constant):
                    skip.add(id(b0.value))
            if isinstance(n, ast.Call) and _call_name(n) in SKIP_CALLS:
                for sub in ast.walk(n):
                    skip.add(id(sub))
        rel = f.relative_to(ROOT).as_posix()
        for n in ast.walk(tree):
            if id(n) in skip:
                continue
            if isinstance(n, ast.JoinedStr):
                parts, k = [], 0
                for v in n.values:
                    if isinstance(v, ast.Constant):
                        parts.append(str(v.value).replace("{", "{{").replace("}", "}}"))
                    else:
                        parts.append("{%d}" % k)
                        k += 1
                    skip.add(id(v))
                s = "".join(parts)
                if CJK.search(s) and k > 0:
                    found.setdefault(s, {"files": set(), "fmt": True})["files"].add(rel)
                elif CJK.search(s):
                    s2 = s.replace("{{", "{").replace("}}", "}")
                    found.setdefault(s2, {"files": set(), "fmt": False})["files"].add(rel)
            elif isinstance(n, ast.Constant) and isinstance(n.value, str) and CJK.search(n.value):
                found.setdefault(n.value, {"files": set(), "fmt": False})["files"].add(rel)
    try:   # 舊的 key 翻譯表（core/i18n.py）裡的繁中原文也要能翻
        sys.path.insert(0, str(ROOT))
        from core.i18n import TRANSLATIONS
        for v in TRANSLATIONS.get("zh_TW", {}).values():
            if isinstance(v, str) and CJK.search(v):
                fmt = bool(re.search(r"\{[a-zA-Z_]\w*\}", v))
                found.setdefault(v, {"files": set(), "fmt": False})["files"].add("core/i18n.py")
    except Exception as e:  # noqa: BLE001
        print("i18n table skipped:", e)
    for pat in MODULE_JSONS:
        for mj in sorted(ROOT.glob(pat)):
            try:
                meta = json.loads(mj.read_text(encoding="utf-8"))
            except Exception:
                continue
            for key in ("name", "display_name", "description", "summary", "short_description"):
                v = meta.get(key)
                if isinstance(v, str) and CJK.search(v):
                    found.setdefault(v, {"files": set(), "fmt": False})["files"].add(mj.relative_to(ROOT).as_posix())
    for k in [k for k, v in found.items() if set(v["files"]) & HTML_SEGMENT_FILES and "<" in k]:
        meta = found.pop(k)
        for seg in re.split(r"<[^>]+>", k):
            seg = seg.strip()
            if seg and CJK.search(seg):
                fmt = bool(re.search(r"\{\d+\}", seg))
                if fmt:     # 段落裡的 {n} 是網址等變數：看不到譯文時照原樣，這裡當一般文字
                    continue
                found.setdefault(seg, {"files": set(), "fmt": False})["files"].update(meta["files"])
    # 程式內部用的正規表示式／字元範圍不是畫面文字，不收
    found = {k: v for k, v in found.items() if not (".*?" in k or "(?" in k or (len(k) == 1 and ord(k) >= 0x9FA6)
                                               or k.startswith("\n\n### "))}     # 「### 」開頭的是給模型看的提示
    return {k: {"fmt": v["fmt"], "files": sorted(v["files"])} for k, v in sorted(found.items())}


def main() -> int:
    if "--check" in sys.argv:
        src = json.loads(OUT.read_text(encoding="utf-8"))
        for p in sorted(OUT.parent.glob("*.json")):
            if p.name == "source.json":
                continue
            tr = json.loads(p.read_text(encoding="utf-8"))
            missing = [k for k in src if k not in tr]
            print(f"{p.stem:8s} {len(src) - len(missing):5d}/{len(src)}  缺 {len(missing)}")
        return 0
    data = extract()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"{len(data)} strings → {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
