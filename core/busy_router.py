"""代理還在做事時，使用者又送了一句話：判斷要走哪條路（同一個對話裡）。

- STEER（插話）：針對正在做的這件事的修改、補充、問進度 → 交給正在做事的模型，下一步就照著調整
- QUICK（快速回答）：跟目前工作無關、查資料或直接回答就好的簡單問題 → 快的模型馬上回答，工作不中斷
- LATER（排隊）：另一件要操作電腦或改檔案的新工作 → 排在目前工作之後做（跟畫面有關的事不能同時兩件）

先用規則判斷（不用等模型）；判斷不出來才問快的模型，最多等 3 秒，逾時就排隊（不亂插話、不搶畫面）。
"""
from __future__ import annotations

import asyncio
import re
from typing import Optional

STEER, QUICK, LATER = "steer", "quick", "later"

_SUPPLEMENT = re.compile(
    r"^(其實|改成|改用|換成|換個|不要|別(?![人的處家墅名國])|還有|另外|順便|也要|也把|記得|然後|再加|加上|多加|只要|先不要|等等|等一下|"
    r"剛剛|剛才|結果|進度|做到哪|好了沒|完成了嗎|還要多久)")
_ABOUT_CURRENT = re.compile(r"(進度|做到哪|好了沒|好了嗎|完成了嗎|還要多久|還有多久|結果(呢|如何|怎樣|怎麼樣|出來)|卡住|怎麼這麼久|剛剛那|這份|那份|這些檔|那些檔)")
_ACTION = re.compile(
    r"(幫我|請你|替我)?(打開|開啟|關掉|關閉|整理|刪除|移動|搬|複製到|安裝|解除安裝|下載|上傳|寄給|寄信|傳給|"
    r"寫一|寫個|建立|新增|製作|做一|做個|點一下|點擊|修改|改一下|執行|跑一下|(?<![紀記目登收附語])錄|截圖|登入|填寫|送出|預約|訂(?![單閱婚正]))")
_QUESTION = re.compile(
    r"([？?]\s*$|嗎\s*[？?]?\s*$|什麼|幾點|幾號|幾個|多少|怎麼|如何|在哪|哪裡|哪個|哪些|哪一|哪座|哪位|誰|為什麼|是不是|有沒有|"
    r"^(what|when|where|who|why|how|is|are|can|does|do)\b)", re.I)


# 這些開頭也常用來接一個不相關的問題（「還有多少硬碟空間」「結果昨天誰贏」）：是問句就不能直接當插話
_LOOSE = re.compile(r"^(還有|另外|順便|然後|結果|剛剛|剛才)")


_PROGRESS = re.compile(r"(進度|做到哪|好了[沒嗎]|完成了?[沒嗎]|做完了?[沒嗎]|還要多久|還有多久|怎麼(這麼|還沒|那麼)|卡住了?嗎|"
                       r"在做什麼|現在怎[樣麼]|how.{0,12}(going|long)|progress|are you done|done yet)", re.I)
_COURTESY = re.compile(r"^(謝謝你?|感謝|多謝|好的?|嗯+|喔+|哦+|ok(ay)?|了解|知道了|收到|辛苦了|thanks?( you)?|bye)[。.!！~～]*$", re.I)


def is_progress(text: str) -> bool:
    """單純在問「做到哪了」（沒有夾帶要改什麼、做什麼）：看進度就能馬上回答，不用等代理。"""
    t = (text or "").strip()
    return 0 < len(t) <= 24 and bool(_PROGRESS.search(t)) and not _ACTION.search(t) and not _SUPPLEMENT_EDIT.search(t)


def is_courtesy(text: str) -> bool:
    """「謝謝」「好」這種：代理正在忙時不用排進佇列。"""
    return bool(_COURTESY.match((text or "").strip()))


_SUPPLEMENT_EDIT = re.compile(r"(改成|改用|換成|換個|不要|也要|記得|再加|加上|只要)")


def heuristic(text: str) -> Optional[str]:
    """規則判斷；判斷不出來回傳 None（再問模型）。"""
    t = (text or "").strip()
    if not t:
        return None
    act = bool(_ACTION.search(t))
    q = bool(_QUESTION.search(t))
    if _ABOUT_CURRENT.search(t):
        return STEER
    if _SUPPLEMENT.search(t):
        return None if q and _LOOSE.search(t) and len(t) > 6 else STEER
    if act and not q:
        return LATER
    if q and not act and len(t) <= 80:
        return QUICK
    return None


_PROMPT = ("有一個 AI 代理正在幫使用者做這件事：「{task}」。\n"
           "使用者在它做事的時候又說了：「{text}」。\n"
           "這句話屬於哪一種？只回一個字母：\n"
           "A＝針對目前這件工作的修改、補充、追問進度\n"
           "B＝跟目前工作無關、只要查資料或直接回答就能完成的簡單問題\n"
           "C＝另一件要操作電腦、開程式或修改檔案的新工作")


async def classify(brain, text: str, current_task: str = "", timeout: float = 3.0) -> str:
    h = heuristic(text)
    if h:
        return h
    try:
        res = await asyncio.wait_for(brain.call_llm(
            messages=[{"role": "user", "content": _PROMPT.format(task=(current_task or "")[:200], text=text[:300])}],
            model_full_id="auto_router", task_type="fast"), timeout=timeout)
        ans = str((res or {}).get("content") or "").strip().upper()
    except Exception:
        ans = ""
    m = re.search(r"[ABC]", ans)
    if not m:
        return LATER                       # 判斷不出來：排在後面做，最穩
    return {"A": STEER, "B": QUICK, "C": LATER}[m.group(0)]
