"""把官網的隱私權政策／服務條款／退款政策（website/*.html）取出條文，存成程式內建版 assets/legal/*.html。
發版前跑一次：python scripts/sync_legal_docs.py"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.legal_docs import DOCS, extract_article  # noqa: E402

out = ROOT / "assets" / "legal"
out.mkdir(parents=True, exist_ok=True)
for doc in DOCS:
    art = extract_article((ROOT / "website" / f"{doc}.html").read_text(encoding="utf-8"))
    (out / f"{doc}.html").write_text(art, encoding="utf-8")
    print(doc, len(art))
