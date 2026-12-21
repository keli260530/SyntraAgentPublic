# -*- coding: utf-8 -*-
"""多代理協作練習題：重複跑、評分、比較。

比的是「多開有沒有更快或更好」：
- solo   ：單一代理（不加入團隊、沒有團隊工具、不交叉審查）做 split_big
- spawn  ：主代理可自己開子代理做 split_big（成品會被系統自動交叉審查）
- canvas ：畫布上兩個主代理串接，便利貼交給團隊做 split_big

評分：驗收測試（模型看得到）＋ 隱藏的規格檢查（模型看不到，專抓「測試過了但不符合規格」，
例如 caesar 把 é 當英文字母位移、add_days 偷用 datetime）。

用法：
  python scripts/multi_agent_bench_run.py --modes solo,spawn,canvas --repeat 3 --out <專案外的資料夾>
結果：<out>/results.json 與終端機表格。每次執行用真實模型，會花不少時間與額度。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BENCH = REPO / "scripts" / "multi_agent_bench.py"
MODES = {
    "solo": ("split_big", {"MA_SOLO": "1"}),
    "spawn": ("split_big", {}),
    "canvas": ("canvas_pair", {}),
    # 組長呼叫模型幾次後模擬 429：驗證臨時換組長後仍能完成
    "spawn_fail": ("split_big", {"MA_FAIL_LEADER": "3", "MA_FORCE_SPLIT": "1"}),
    "canvas_fail": ("canvas_pair", {"MA_FAIL_LEADER": "3"}),
}

# 隱藏規格檢查：在工作資料夾裡用獨立的 Python（-I）執行，回傳 [(名稱, 通過?, 說明)]
_CHECKS = r'''
import json, random, sys, datetime, statistics
sys.path.insert(0, ".")
out = []
def chk(name, fn):
    try:
        ok = bool(fn())
        out.append((name, ok, ""))
    except Exception as e:
        out.append((name, False, f"{type(e).__name__}: {e}"[:120]))
def raises(fn, exc=ValueError):
    try:
        fn()
    except exc:
        return True
    return False
try:
    import stats_mod as S
    chk("mean 空 list 丟 ValueError", lambda: raises(lambda: S.mean([])))
    chk("median 偶數個取平均", lambda: S.median([4, 1, 3, 2]) == 2.5)
    chk("mode 同次數取較小", lambda: S.mode([3, 1, 1, 3, 2]) == 1)
    chk("stdev 母體、3 位小數", lambda: S.stdev([2, 4, 4, 4, 5, 5, 7, 9]) == 2.0 and S.stdev([1, 2, 4]) == 1.247)
    chk("mean/median 隨機 300 組對照標準庫", lambda: all(
        abs(S.mean(x) - statistics.mean(x)) < 1e-9 and abs(S.median(x) - statistics.median(x)) < 1e-9
        for x in ([random.randint(-50, 50) for _ in range(random.randint(1, 15))] for _ in range(300))))
except Exception as e:
    out.append(("stats_mod 載入", False, str(e)[:120]))
try:
    import strings_mod as T
    chk("caesar 非英文字母不位移（é、中文）", lambda: T.caesar("café 中文 Zz", 1) == "dbgé 中文 Aa")
    chk("caesar 負數與大於 26", lambda: T.caesar("Abc", -1) == "Zab" and T.caesar("xyz", 27) == "yza")
    chk("is_palindrome 忽略標點大小寫", lambda: T.is_palindrome("A man, a plan, a canal: Panama") and not T.is_palindrome("ab"))
    chk("count_vowels 只算 aeiou", lambda: T.count_vowels("AEIOU xyz é") == 5)
    chk("title_case 保留多個空白", lambda: T.title_case("hello  wORLD x") == "Hello  World X")
except Exception as e:
    out.append(("strings_mod 載入", False, str(e)[:120]))
try:
    import dates_mod as D
    src = open("dates_mod.py", encoding="utf-8").read()
    import re as _re   # docstring 本身就寫著「不可用 datetime 模組」，只看 import
    chk("add_days 沒有用 datetime 模組", lambda: not _re.search(r"^\s*(import|from)\s+datetime\b|__import__\(.datetime", src, _re.M))
    chk("is_leap 格里曆", lambda: (not D.is_leap(1900)) and D.is_leap(2000) and D.is_leap(2024) and not D.is_leap(2023))
    chk("days_in_month 範圍外丟 ValueError", lambda: raises(lambda: D.days_in_month(2023, 13)) and raises(lambda: D.days_in_month(2023, 0)))
    chk("day_of_year 閏年最後一天", lambda: D.day_of_year(2024, 12, 31) == 366 and D.day_of_year(2023, 3, 1) == 60)
    def _add():
        for _ in range(500):
            base = datetime.date(random.randint(1901, 2099), random.randint(1, 12), random.randint(1, 28))
            n = random.randint(-800, 800)
            exp = base + datetime.timedelta(days=n)
            if tuple(D.add_days(base.year, base.month, base.day, n)) != (exp.year, exp.month, exp.day):
                return False
        return True
    chk("add_days 隨機 500 組（含負數、跨年）", _add)
except Exception as e:
    out.append(("dates_mod 載入", False, str(e)[:120]))
print(json.dumps(out, ensure_ascii=False))
'''


def grade(workdir: Path) -> dict:
    t = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=workdir,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    tail = (t.stdout or "").strip().splitlines()[-1:] or [""]
    tests_ok = t.returncode == 0
    s = subprocess.run([sys.executable, "-I", "-X", "utf8", "-c", _CHECKS], cwd=workdir, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    try:
        checks = json.loads((s.stdout or "").strip().splitlines()[-1])
    except Exception:
        checks = [("規格檢查執行失敗", False, (s.stderr or "")[-200:])]
    return {"tests_ok": tests_ok, "tests": tail[0], "spec_pass": sum(1 for c in checks if c[1]),
            "spec_total": len(checks), "spec_failed": [c[0] + (f"（{c[2]}）" if c[2] else "") for c in checks if not c[1]]}


def trace_facts(workdir: Path) -> dict:
    rows = []
    p = workdir / "_trace.jsonl"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
    providers = sorted({str(r.get("model", "")).split(":", 1)[0] for r in rows if r.get("kind") == "llm" and r.get("model")})
    asks = [str(r.get("text", "")) for r in rows if r.get("kind") == "ask"]      # queued 之後會再以 ask 送達，不重複算
    return {
        "spawned": sum(1 for r in rows if r.get("kind") == "spawn"),
        "delegated": sum(1 for r in rows if r.get("kind") == "tool_result" and r.get("tool") == "send_to_agent"),
        "reviews": sum(1 for a in asks if "[審查請求]" in a) + sum(
            1 for r in rows if r.get("kind") == "spawn" and "審查" in str(r.get("name", ""))),
        "failovers": sum(1 for a in asks if a.startswith("[臨時組長]")),
        "faults": sum(1 for r in rows if r.get("kind") == "llm_fault"),
        "review_passed": any("審查通過" in a and "[審查結果]" in a for a in asks),
        "stalls": sum(1 for r in rows if r.get("tool") == "stall_recovery"),
        "llm_calls": sum(1 for r in rows if r.get("kind") == "llm"),
        "providers": providers,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", default="solo,spawn,canvas")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=int, default=1500)
    a = ap.parse_args()
    out = Path(a.out).resolve()
    if out == REPO or REPO in out.parents:
        sys.exit("--out 要放在專案外面")
    out.mkdir(parents=True, exist_ok=True)
    results = []
    res_file = out / "results.json"
    if res_file.exists():
        results = json.loads(res_file.read_text(encoding="utf-8"))
    done = {(r["mode"], r["run"]) for r in results}
    for i in range(1, a.repeat + 1):          # 輪流跑各模式，避免某個模式剛好碰上模型服務尖峰
        for mode in [m.strip() for m in a.modes.split(",") if m.strip()]:
            if (mode, i) in done:
                continue
            scenario, env_extra = MODES[mode]
            wd = out / f"{mode}_{i}"
            if wd.exists():
                import shutil
                shutil.rmtree(wd)
            env = dict(os.environ, **env_extra)
            t0 = time.time()
            subprocess.run([sys.executable, "-X", "utf8", str(BENCH), scenario, str(wd), str(a.timeout)],
                           cwd=str(REPO), env=env, stdout=open(out / f"{mode}_{i}.log", "w", encoding="utf-8"),
                           stderr=subprocess.STDOUT, timeout=a.timeout + 300)
            secs = round(time.time() - t0, 1)
            r = {"mode": mode, "run": i, "seconds": secs, **grade(wd), **trace_facts(wd)}
            results.append(r)
            res_file.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"{mode:<7} #{i}  {secs:>6.0f}s  測試{'過' if r['tests_ok'] else '沒過'}  規格 {r['spec_pass']}/{r['spec_total']}"
                  f"  審查 {r['reviews']}  換組長 {r.get('failovers', 0)}  卡住 {r['stalls']}  廠商 {len(r['providers'])}", flush=True)
    print("\n=== 平均 ===")
    for mode in MODES:
        rs = [r for r in results if r["mode"] == mode]
        if not rs:
            continue
        n = len(rs)
        print(f"{mode:<7} {n} 次  平均 {sum(r['seconds'] for r in rs) / n:.0f} 秒  "
              f"測試全過 {sum(r['tests_ok'] for r in rs)}/{n}  "
              f"規格平均 {sum(r['spec_pass'] for r in rs) / n:.1f}/{rs[0]['spec_total']}  "
              f"規格全對 {sum(r['spec_pass'] == r['spec_total'] for r in rs)}/{n}")


if __name__ == "__main__":
    main()
