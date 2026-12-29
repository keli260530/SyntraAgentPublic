# -*- coding: utf-8 -*-
"""
發版用：替安裝檔產生官方簽章檔（Syntra 自動更新只會安裝簽章正確的版本）。

    python scripts/sign_release.py dist/Syntra_Setup.exe V1.002
    → dist/Syntra_Setup.exe.sig.json（跟安裝檔一起上傳到 GitHub Releases）

私鑰來源（依序）：
1. 環境變數 SYNTRA_RELEASE_SIGNING_KEY（PEM 內容；GitHub Actions 用 secret 帶入）
2. --key 指定的檔案
3. data/.publisher_keys/release_ed25519.key（發行者本機，git 不會收）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.app_updater import RELEASE_PUBKEY_PEM, SIG_SUFFIX, sign_file, verify_signature  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="替 Syntra 安裝檔產生官方簽章檔")
    ap.add_argument("file")
    ap.add_argument("version")
    ap.add_argument("--key", default=str(ROOT / "data" / ".publisher_keys" / "release_ed25519.key"))
    a = ap.parse_args(argv)
    pem = os.environ.get("SYNTRA_RELEASE_SIGNING_KEY", "").strip().encode("utf-8")
    if not pem:
        kp = Path(a.key)
        if not kp.is_file():
            print("找不到發版簽章私鑰（SYNTRA_RELEASE_SIGNING_KEY 或 --key）", file=sys.stderr)
            return 2
        pem = kp.read_bytes()
    doc = sign_file(Path(a.file), a.version, pem)
    ok, msg = verify_signature(doc, RELEASE_PUBKEY_PEM)
    if not ok:
        print("私鑰和程式裡的官方公鑰不是同一對，已中止（用這把鑰匙簽的更新使用者端會拒絕）", file=sys.stderr)
        return 3
    out = Path(a.file).with_name(Path(a.file).name + SIG_SUFFIX)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已產生 {out}（sha256 {doc['payload']['sha256'][:16]}…）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
