# -*- coding: utf-8 -*-
"""多代理協作練習題：無介面接上 core.agent_team 的 host，用真實模型跑完整情境（單次執行）。

用法：python scripts/multi_agent_bench.py <情境> <工作資料夾> [timeout秒]
情境：split_big（三個模組）| split_diff | split_same | spawn | samefile | word_same | canvas_pair | pipeline | concurrent
環境變數：MA_FAIL_LEADER=N（組長呼叫模型 N 次後一律回 429，測臨時換組長）、MA_MODE（預設 auto）、MA_SOLO=1（單一代理基準：可以用 team_edit_file 寫檔，但不能開子代理、不交叉審查）。
批准請求一律拒絕（不代使用者批准），並記錄下來。要重複跑多次並評分請用 scripts/multi_agent_bench_run.py。
注意：執行期間 Syntra 的自我修復會監看 core/，跑的時候不要改 core/ 的程式。
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import os
# 工作資料夾要在切換目錄「之前」解析（否則相對路徑會被當成專案資料夾底下，把練習檔案建進專案裡）
_WORKDIR_ARG = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
os.chdir(str(REPO))

import syntra_headless as sh  # noqa: E402
from core.agent_team import team  # noqa: E402
from core.agent_terminal import terminal_manager  # noqa: E402
from core import team_dispatch as td  # noqa: E402

scenario, workdir = sys.argv[1], _WORKDIR_ARG
if workdir is None or workdir == REPO or REPO in workdir.parents:
    sys.exit("工作資料夾要放在專案外面（例如暫存資料夾），避免練習檔案混進專案。")
TIMEOUT = float(sys.argv[3]) if len(sys.argv) > 3 else 1500
workdir.mkdir(parents=True, exist_ok=True)
LOG = workdir / "_trace.jsonl"
T0 = time.time()


def trace(kind, **d):
    d.update(kind=kind, t=round(time.time() - T0, 1))
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(d, ensure_ascii=False) + "\n")
    if kind in ("step", "reply", "spawn", "approval", "dispatch", "handoff"):
        txt = str(d.get("text") or d.get("title") or "")[:160].replace("\n", " ")
        sh.log(f"[{d['t']:>6}s] {kind:<8} {d.get('name','')}: {txt}")


def on_event(kind, data):
    if kind == "step":
        trace("step", name=data.get("name"), text=data.get("text"))


rt = sh.Runtime(model_id=None, on_event=on_event, discord=False)
rt.security_guard.set_execution_mode(os.environ.get("MA_MODE", "auto"))
sh.log(f"執行模式：{rt.security_guard.execution_mode}")
host = rt.host
_orig_rct = rt.agent_brain.run_chat_turn


import contextvars as _cv
_CUR_SID = _cv.ContextVar("bench_sid", default="")
FAIL_LEADER = int(os.environ.get("MA_FAIL_LEADER", "0") or 0)
_llm_count: dict = {}
_failed_sids: set = set()


async def _logged_rct(*a, **kw):
    cb = kw.get("step_callback")
    sid = kw.get("session_id")
    _CUR_SID.set(sid or "")
    who = next((x.name for x in host.agents.values() if x.session_id == sid), sid)

    async def wrap(step):
        if step.get("tool") and step.get("status") not in ("RUNNING",):
            trace("tool_result", name=who, tool=step.get("tool"), status=step.get("status"),
                  args=str(step.get("args"))[:300], result=str(step.get("result_preview") or step.get("result") or "")[:600])
        if cb:
            await cb(step)
    kw["step_callback"] = wrap
    return await _orig_rct(*a, **kw)


rt.agent_brain.run_chat_turn = _logged_rct
_orig_llm = rt.agent_brain.call_llm


async def _logged_llm(*a, **kw):
    tools = kw.get("tools") or []
    names = [(t.get("function") or t).get("name") for t in tools]
    import time as _t
    t0 = _t.time()
    try:
        from core.team_roster import SOFT_PREFERRED as _SP
        assigned = _SP.get()
    except Exception:
        assigned = ""
    sid = _CUR_SID.get()
    if FAIL_LEADER and sid:
        _llm_count[sid] = _llm_count.get(sid, 0) + 1
        aid = team.agent_for_session(sid)
        if sid in _failed_sids or (aid and _llm_count[sid] > FAIL_LEADER and team._lead_kind(aid) in ("canvas", "spawn")):
            _failed_sids.add(sid)       # 模擬這位組長的模型額度用完：之後每次都 429
            trace("llm_fault", sid=sid, name=team.members[aid].name if aid in team.members else sid)
            return {"ok": False, "error": "HTTP 429 Too Many Requests（練習題模擬：組長的模型額度用完）", "model_used": ""}
    try:
        r = await _orig_llm(*a, **kw)
    except BaseException as e:   # 卡住被中止：記下當時正在等哪個模型（找出是誰卡住）
        try:
            from core.model_router import INFLIGHT_MODEL as _IM
            stuck = (_IM.get() or {}).get("model", "")
        except Exception:
            stuck = ""
        trace("llm_abort", dur=round(_t.time() - t0, 1), stuck_model=stuck, err=type(e).__name__)
        raise
    trace("llm", dur=round(_t.time() - t0, 1), assigned=assigned, n_tools=len(names), has_team_edit="team_edit_file" in names, has_spawn="spawn_subagent" in names,
          model=str((r or {}).get("model_used") if isinstance(r, dict) else ""), last5=names[-5:])
    return r


rt.agent_brain.call_llm = _logged_llm
terminal_manager.default_cwd = str(workdir)

pending = {}           # aid -> [text]
busy = set()
runs = []
lock = threading.RLock()


def _agent(aid):
    return host.agents.get(aid)


def _no(aid):
    return host._no(aid)


def h_create(parent_id, name):
    with lock:
        r = host.new_agent(name)
        a = host._by_no(r["no"])
        team.add(a.agent_id, name, a.session_id, parent_id)
        trace("spawn", name=name, parent=parent_id, aid=a.agent_id)
        return a.agent_id


def h_ask(aid, text):
    with lock:
        a = _agent(aid)
        if a is None:
            return False
        busy.add(aid)
        if a.running:
            pending.setdefault(aid, []).append(text)
            trace("queued", name=a.name, text=text[:200])
            return True
        trace("ask", name=a.name, text=text[:400])
        r = host.ask_agent(_no(aid), text)
        if not r.get("ok"):
            busy.discard(aid)
        return bool(r.get("ok"))


def h_status(aid):
    a = _agent(aid)
    if a is None:
        return "CLOSED", ""
    last = ""
    for m in reversed(a.messages):
        if m["role"] == "agent":
            last = m["text"]
            break
    is_busy = a.running or aid in busy or bool(pending.get(aid))
    return ("RUNNING" if is_busy else (a.status or "IDLE")), last


def h_resolve(session_id):
    for aid, a in host.agents.items():
        if a.session_id == session_id:
            return aid
    return None


team.set_host(h_create, h_ask, h_status)
team.set_session_resolver(h_resolve)

seen_replies = {}


def pump():
    """等同桌面版 _team_after_reply：一輪結束 → 送排隊訊息／推進接力／標記空閒；批准一律拒絕。"""
    seen_appr = set()
    while True:
        for ap in host.list_approvals():
            if ap["id"] not in seen_appr:
                seen_appr.add(ap["id"])
                trace("approval", title=ap["title"], reason=ap["reason"], risk=ap["risk_level"])
                host.resolve_approval(ap["id"], False)
        with lock:
            for aid, a in list(host.agents.items()):
                n_agent = sum(1 for m in a.messages if m["role"] == "agent")
                if a.running or n_agent <= seen_replies.get(aid, 0):
                    continue
                seen_replies[aid] = n_agent
                last = [m for m in a.messages if m["role"] == "agent"][-1]
                trace("reply", name=a.name, text=last["text"], seconds=last.get("seconds"), status=a.status)
                q = pending.get(aid) or []
                if q:
                    nxt = q.pop(0)
                    trace("ask", name=a.name, text=nxt[:400])
                    host.ask_agent(_no(aid), nxt)
                    continue
                busy.discard(aid)
                for run in list(runs):
                    if run.on_agent_finished(aid, last["text"]):
                        trace("handoff", name=a.name, text=f"stage→{run.current_stage_idx} finished={run.finished}")
        time.sleep(0.5)


threading.Thread(target=pump, daemon=True).start()

main = host._by_no(1)
SOLO = os.environ.get("MA_SOLO") == "1"
team.add(main.agent_id, main.name, main.session_id, None)
if SOLO:   # 單一代理基準：和團隊一樣有免批准的 team_edit_file（比較才公平），但不能開子代理、沒有交叉審查
    import core.agent_team as _atm
    from core import team_review as _tr
    _atm.TOOL_SPECS[:] = [s for s in _atm.TOOL_SPECS if s["name"] not in ("spawn_subagent", "take_over_work", "check_progress")]
    _tr.after_turn = lambda brain, sid, msg, steps, text, *a, **k: text

RULE = (f"工作資料夾是 {workdir}（終端機已經在這裡）。只在這個資料夾裡建立／修改檔案，"
        f"只用終端機與檔案工具，不要開任何桌面軟體或瀏覽器。")

PROMPTS = {
    "spawn": (
        f"{RULE}\n請建立一個小型 Python 模組 textstats.py，提供三個函式：\n"
        "- word_count(text) -> int：以空白切字（連續空白算一個分隔）\n"
        "- top_words(text, n=3) -> list[tuple[str,int]]：不分大小寫、去掉標點 .,!?;: 後依次數由多到少，同次數依字母排序\n"
        "- reading_time(text, wpm=200) -> int：分鐘數，無條件進位，空字串回 0\n"
        "請用 spawn_subagent 開兩個子代理平行做：一個負責寫 textstats.py 實作，另一個負責寫 pytest 測試 test_textstats.py（至少 8 個測試案例）。"
        "用 wait_subagents 收結果後，你自己在終端執行 `python -m pytest -q`，有失敗就修到全過，最後回報測試結果。"
    ),
    "samefile": (
        f"{RULE}\n資料夾裡的 inventory.py 有三個還沒實作的函式（add_item、remove_item、report），規格寫在各自的 docstring，"
        "test_inventory.py 是驗收測試（不要修改測試）。\n"
        "請用 spawn_subagent 開三個子代理，每個只負責 inventory.py 裡的一個函式（target_files 都是 inventory.py，ownership 填函式名），"
        "直接在同一份檔案原地修改，不可以另開新檔。等它們做完後，你在終端執行 `python -m pytest -q` 確認全過，有失敗就修好，最後回報。"
    ),
}

PROMPTS["split_same"] = (
    f"{RULE}\n資料夾裡的 inventory.py 有三個還沒實作的函式（add_item、remove_item、report），規格寫在各自的 docstring，"
    "test_inventory.py 是驗收測試（不要修改測試）。請盡快把三個函式都做好、讓測試全過，最後回報結果。"
)
PROMPTS["split_diff"] = (
    f"{RULE}\n資料夾裡有三個各自獨立的檔案要完成：temperature.py、textclean.py、money.py，"
    "每個檔案裡的函式規格寫在 docstring，對應的 test_temperature.py、test_textclean.py、test_money.py 是驗收測試（不要修改測試）。"
    "請盡快把三個檔案都做好、讓測試全過，最後回報結果。"
)


def seed_splitdiff():
    files = {
        "temperature.py": '''def c_to_f(c):
    """攝氏轉華氏，四捨五入到小數 1 位。"""
    raise NotImplementedError


def f_to_c(f):
    """華氏轉攝氏，四捨五入到小數 1 位。"""
    raise NotImplementedError
''',
        "test_temperature.py": '''from temperature import c_to_f, f_to_c


def test_temp():
    assert c_to_f(100) == 212.0 and c_to_f(-40) == -40.0 and c_to_f(36.6) == 97.9
    assert f_to_c(32) == 0.0 and f_to_c(98.6) == 37.0
''',
        "textclean.py": '''def slugify(text):
    """轉小寫；英數字以外的字元都換成 -；連續的 - 合併成一個；去掉頭尾的 -。"""
    raise NotImplementedError
''',
        "test_textclean.py": '''from textclean import slugify


def test_slug():
    assert slugify("Hello, World!") == "hello-world"
    assert slugify("  A--B__C  ") == "a-b-c"
    assert slugify("!!!") == ""
''',
        "money.py": '''def split_bill(total, people):
    """把 total（整數元）平分給 people 人，回傳每人金額的 list（整數）；除不盡的零頭從第一個人開始各多付 1 元。people < 1 丟 ValueError。"""
    raise NotImplementedError
''',
        "test_money.py": '''import pytest
from money import split_bill


def test_split():
    assert split_bill(100, 3) == [34, 33, 33]
    assert split_bill(10, 5) == [2, 2, 2, 2, 2]
    assert sum(split_bill(7, 4)) == 7
    with pytest.raises(ValueError):
        split_bill(10, 0)
''',
    }
    for name, body in files.items():
        (workdir / name).write_text(body, encoding="utf-8")


PROMPTS["split_big"] = (
    f"{RULE}\n資料夾裡有三個彼此獨立的模組要完成：stats_mod.py、strings_mod.py、dates_mod.py，每個檔案有 4 個函式，"
    "規格寫在 docstring；test_stats_mod.py、test_strings_mod.py、test_dates_mod.py 是驗收測試（不要修改測試）。"
    "請盡快全部完成、讓測試全過，最後回報結果。"
)
if os.environ.get("MA_FORCE_SPLIT") == "1":   # 測臨時換組長：一定要先開子代理分工（否則組長自己做完就沒有隊友可接手）
    PROMPTS["split_big"] += "請用 spawn_subagent 把三個模組分給三位子代理同時做，你負責整合與驗證。"


def seed_splitbig():
    F = {
        "stats_mod.py": ("mean(xs)：平均，空 list 丟 ValueError", "median(xs)：中位數（偶數個取中間兩數平均），空 list 丟 ValueError",
                         "mode(xs)：出現最多次的值，同次數取較小者，空 list 丟 ValueError", "stdev(xs)：母體標準差，四捨五入到小數 3 位，空 list 丟 ValueError"),
        "strings_mod.py": ("is_palindrome(s)：忽略大小寫與非英數字元後是否回文", "caesar(s, k)：英文字母位移 k（可負，保留大小寫），其他字元不變",
                           "count_vowels(s)：母音 aeiou 個數（不分大小寫）", "title_case(s)：每個以空白分隔的字首字母大寫、其餘小寫，多個空白保留"),
        "dates_mod.py": ("is_leap(y)：是否閏年（格里曆）", "days_in_month(y, m)：該月天數，m 不在 1~12 丟 ValueError",
                         "day_of_year(y, m, d)：一年中的第幾天", "add_days(y, m, d, n)：加 n 天（可負）後的 (y, m, d)，不可用 datetime 模組"),
    }
    for fn, specs in F.items():
        body = ""
        for sp in specs:
            sig = sp.split("：", 1)[0]
            body += f'def {sig}:\n    """{sp.split("：",1)[1]}"""\n    raise NotImplementedError\n\n\n'
        (workdir / fn).write_text(body, encoding="utf-8")
    (workdir / "test_stats_mod.py").write_text('''import pytest
from stats_mod import mean, median, mode, stdev


def test_stats():
    assert mean([1, 2, 3, 4]) == 2.5 and median([3, 1, 2]) == 2 and median([4, 1, 3, 2]) == 2.5
    assert mode([3, 1, 1, 3, 2]) == 1 and stdev([2, 4, 4, 4, 5, 5, 7, 9]) == 2.0
    for f in (mean, median, mode, stdev):
        with pytest.raises(ValueError):
            f([])
''', encoding="utf-8")
    (workdir / "test_strings_mod.py").write_text('''from strings_mod import is_palindrome, caesar, count_vowels, title_case


def test_strings():
    assert is_palindrome("A man, a plan, a canal: Panama") and not is_palindrome("abc")
    assert caesar("Hello, World!", 3) == "Khoor, Zruog!" and caesar("abc", -1) == "zab"
    assert count_vowels("Education") == 5
    assert title_case("hELLO  wORLD") == "Hello  World"
''', encoding="utf-8")
    (workdir / "test_dates_mod.py").write_text('''import pytest
from dates_mod import is_leap, days_in_month, day_of_year, add_days


def test_dates():
    assert is_leap(2000) and not is_leap(1900) and is_leap(2024)
    assert days_in_month(2024, 2) == 29 and days_in_month(2023, 2) == 28 and days_in_month(2023, 4) == 30
    with pytest.raises(ValueError):
        days_in_month(2023, 13)
    assert day_of_year(2024, 3, 1) == 61
    assert add_days(2023, 12, 31, 1) == (2024, 1, 1) and add_days(2024, 3, 1, -1) == (2024, 2, 29)
    assert add_days(2024, 1, 1, 366) == (2025, 1, 1)
''', encoding="utf-8")


PROMPTS["word_same"] = (
    f"{RULE}\n資料夾裡的「遠距工作指南.docx」已經有四個章節標題：一、遠距工作的好處；二、常見挑戰；三、工具推薦；四、團隊溝通原則。"
    "每章下面目前只有一行「（待撰寫）」。請盡快把四章都寫好：每章 150～250 字繁體中文，至少一個條列清單，"
    "第三章要有一個 Markdown 表格（工具／用途／費用）。只改這一份檔案，不要另存新檔，章節標題和順序不能動。最後回報結果。"
)


def seed_word():
    import zipfile as _z
    ct = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" '
          'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>')
    body = '<w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr><w:r><w:t>遠距工作指南</w:t></w:r></w:p>'
    for h in ("一、遠距工作的好處", "二、常見挑戰", "三、工具推薦", "四、團隊溝通原則"):
        body += (f'<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>{h}</w:t></w:r></w:p>'
                 '<w:p><w:r><w:t>（待撰寫）</w:t></w:r></w:p>')
    with _z.ZipFile(workdir / "遠距工作指南.docx", "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w='
                   f'"http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')


PIPE_TASKS_RO = [
    f"{RULE} 不要寫任何檔案。在終端用 Python 產生銷售資料並直接印出：random.seed(42)，依序產生 12 筆，每筆 region=random.choice(['北區','中區','南區','東區'])、amount=random.randint(100,5000)。把 12 筆資料完整列在你的回覆裡（region, amount 一行一筆）。",
    f"{RULE} 不要寫任何檔案。拿第 1 步隊友交接的 12 筆銷售資料（必須用它給的數字，不要自己重新產生），算出每個 region 的筆數、總額、平均（小數 1 位）與全部總額，以表格放在回覆裡。",
    f"{RULE} 不要寫任何檔案。依據第 2 步隊友交接的統計結果（不要自己重算或重新產生資料），用繁體中文寫一段 150 字內的摘要，指出總額最高與最低的區，數字必須和第 2 步完全一致。",
]

PIPE_TASKS = [
    f"{RULE} 用 Python 產生 sales.csv：random.seed(42)，40 筆資料，欄位 date(2026-01-01 起連續日期), region(從 北區/中區/南區/東區 隨機選), amount(100~5000 的隨機整數)。完成後回報檔名與筆數。",
    f"{RULE} 讀取第 1 步產生的 sales.csv，算出每個 region 的筆數、總額、平均（四捨五入到小數第 1 位），以及全部總額，存成 summary.json（UTF-8，鍵用 regions 與 grand_total）。完成後回報各區總額。",
    f"{RULE} 依據第 2 步產生的 summary.json，寫一份繁體中文 report.md：一段摘要、一個各區 Markdown 表格（筆數／總額／平均），並指出總額最高與最低的區。數字必須和 summary.json 完全一致。",
]


def seed_samefile():
    (workdir / "inventory.py").write_text('''# -*- coding: utf-8 -*-
"""簡易庫存。stock 是 dict：品名 -> 數量。"""


def add_item(stock, name, qty):
    """把 qty 個 name 加進 stock 並回傳 stock。qty 必須是正整數，否則丟 ValueError。name 前後空白要去掉、不分大小寫（一律存小寫）。"""
    raise NotImplementedError


def remove_item(stock, name, qty):
    """從 stock 移除 qty 個 name 並回傳 stock。name 處理同 add_item。數量不夠或品名不存在丟 KeyError；剩 0 時要把該品名刪掉。qty 必須是正整數，否則丟 ValueError。"""
    raise NotImplementedError


def report(stock, low=3):
    """回傳多行字串：每行「品名: 數量」，依品名字母排序；數量 < low 的行尾加上「 (低庫存)」。stock 為空時回傳「(空)」。"""
    raise NotImplementedError
''', encoding="utf-8")
    (workdir / "test_inventory.py").write_text('''import pytest
from inventory import add_item, remove_item, report


def test_add_and_normalize():
    s = {}
    add_item(s, "  Apple ", 2)
    add_item(s, "APPLE", 3)
    assert s == {"apple": 5}


@pytest.mark.parametrize("q", [0, -1, 1.5, "2"])
def test_add_bad_qty(q):
    with pytest.raises(ValueError):
        add_item({}, "a", q)


def test_remove_and_delete_zero():
    s = {"pear": 2}
    remove_item(s, " Pear", 2)
    assert s == {}


def test_remove_errors():
    with pytest.raises(KeyError):
        remove_item({"a": 1}, "a", 2)
    with pytest.raises(KeyError):
        remove_item({}, "b", 1)
    with pytest.raises(ValueError):
        remove_item({"a": 1}, "a", 0)


def test_report():
    assert report({}) == "(空)"
    assert report({"b": 5, "a": 1}) == "a: 1 (低庫存)\\nb: 5"
    assert report({"x": 3}, low=3) == "x: 3"
''', encoding="utf-8")


def wait_all_idle(deadline):
    time.sleep(3)
    while time.time() < deadline:
        with lock:
            active = [a.name for aid, a in host.agents.items() if a.running or aid in busy or pending.get(aid)]
            unfinished_runs = [r for r in runs if not r.finished]
        if not active and not unfinished_runs:
            return True
        time.sleep(2)
    return False


deadline = time.time() + TIMEOUT
if scenario == "canvas_pair":
    # 畫布：兩個主代理拖線串接＋一張便利貼連到兩人，右鍵「交給團隊執行」
    from core.agent_team import ToolNode
    from core import team_roster as _tr
    seed_splitbig()
    peer = h_create(None, "代理 #2")
    terminal_manager.link(main.agent_id, peer)
    team.add_tool(ToolNode(node_id="note1", kind="note", title="三個模組", content=PROMPTS["split_big"]))
    team.link_tool("note1", main.agent_id)
    team.link_tool("note1", peer)

    def _picker(aid, role, busy):
        pk = _tr.pick_model(rt.agent_brain, role, busy=busy) if _tr.global_is_auto(rt.agent_brain) else None
        return pk.get("full_id") if pk else None

    def _ranker(aid):
        mid = team.members[aid].model
        if not mid:
            return 0.0
        v = rt.agent_brain.model_router.inspect_capability_vector(mid.split(":", 1)[-1], full_id=mid)
        return min(v.strength(), v.reasoning)
    res = team.start_team_task("note1", picker=_picker, ranker=_ranker)
    trace("team_start", text=json.dumps(res, ensure_ascii=False))
elif scenario in PROMPTS:
    if scenario in ("samefile", "split_same"):
        seed_samefile()
    if scenario == "split_diff":
        seed_splitdiff()
    if scenario == "split_big":
        seed_splitbig()
    if scenario == "word_same":
        seed_word()
    h_ask(main.agent_id, PROMPTS[scenario])
else:
    mode = "pipeline" if scenario == "pipeline" else "auto"
    plan = td.plan_collaborative_dispatch(PIPE_TASKS_RO if os.environ.get("MA_RO") else PIPE_TASKS, mode=mode)
    ids = [main.agent_id] + [h_create(None, f"代理 #{i+2}") for i in range(len(PIPE_TASKS) - 1)]
    names = [host.agents[a].name for a in ids]
    # 桌面版協作模式會把參與代理串起來（共用終端／可互傳）
    for peer in ids[1:]:
        try:
            terminal_manager.link(ids[0], peer)
        except Exception as e:
            trace("link_error", text=str(e))
    run = td.CollaborativeDispatchRun(
        run_id=f"e2e_{int(T0)}", tasks=plan["tasks"], agent_ids=ids, agent_names=names,
        stages=plan["stages"], effective_mode=plan["effective_mode"], send_fn=h_ask,
        board_post_fn=lambda aid, msg: team.board_post(aid, msg),
        board_text_fn=lambda: team.board_context_text(limit=12))
    with lock:
        runs.append(run)
    trace("dispatch", text=f"mode={plan['effective_mode']} stages={plan['stages']}")
    run.start()

ok = wait_all_idle(deadline)
trace("end", ok=ok, elapsed=round(time.time() - T0, 1))
summary = {
    "scenario": scenario, "finished_in_time": ok, "elapsed_s": round(time.time() - T0, 1),
    "agents": [{"name": a.name, "status": a.status, "turns": sum(1 for m in a.messages if m["role"] == "agent"),
                "last_reply": ([m["text"] for m in a.messages if m["role"] == "agent"] or [""])[-1][:1500]}
               for a in host.agents.values()],
    "board": team.board_read(limit=60),
    "files": sorted(p.name for p in workdir.iterdir() if not p.name.startswith("_")),
}
(workdir / "_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
sh.log(f"=== 結束：{'完成' if ok else '逾時'}，{summary['elapsed_s']} 秒，檔案：{summary['files']}")
for a in host.agents.values():
    if a.running:
        a.future.cancel()
rt.shutdown()
os._exit(0)
