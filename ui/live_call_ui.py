"""把即時語音通話（core/live_call）接到主視窗：工具要做的事都在介面執行緒執行，走跟打字一樣的路。"""
from __future__ import annotations

import concurrent.futures
import html
import re
import threading
import time
from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, QTimer, Qt, Signal

from core import live_call, voice_input


def work_status(win, aid: str) -> str:
    """代理現在做到哪（純文字）：給語音模型和「問進度」用。沒在做事回空字串。"""
    fut = getattr(win, "_turn_by_agent", {}).get(aid)
    if fut is None or fut.done():
        return ""
    slot = win.agent_slots.get(aid)
    task = next((str(m.get("text") or "") for m in reversed(slot.messages)
                 if m.get("role") == "user" and not m.get("badge")), "") if slot is not None else ""
    out = [f"正在做：{task[:200]}"] if task else []
    work = getattr(win, "_work", {}).get(aid)
    if work:
        items = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", h))).strip() for _k, h in work["items"]]
        n = sum(1 for k, _ in work["items"] if str(k).startswith("step:"))
        out.append(f"已經 {win._fmt_elapsed(time.time() - work['t0'])}，完成 {n} 個動作")
        out += [x[:300] for x in items if x][-6:]
    if slot is not None and slot.prompt_queue:
        out.append("排在後面的：" + "；".join(x[:60] for x in slot.prompt_queue[:5]))
    return "\n".join(out)


class LiveBridge(QObject):
    sig_event = Signal(str, object)
    sig_tool = Signal(str, object, object)

    def __init__(self, voice):
        super().__init__(voice)
        self.voice, self.win = voice, voice.win
        self.aid = getattr(self.win, "active_agent_id", None)
        self.call: Optional[live_call.LiveCall] = None
        self._bubbled = False          # 這一輪的話已經由工具放進對話了
        self._tasked = False
        self._peak, self._t0, self._warned = 0.0, time.monotonic(), False
        self.closed = False
        self.sig_event.connect(self._on_event, Qt.QueuedConnection)
        self.sig_tool.connect(self._do_tool, Qt.QueuedConnection)
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._on_tick)

    def start(self, mic_pref: str, voice_name: str, language: str, vendor: str = "") -> None:
        win, aid = self.win, self.aid
        cands = live_call.candidates(win.api_manager)
        if vendor:                     # 只連你同意過的那一家（它的每把金鑰都試）
            cands = [c for c in cands if c["vid"] == vendor]
        guard = getattr(win.agent_brain, "security_guard", None)

        def safe(m: Dict[str, Any]) -> bool:
            try:
                return guard is None or not guard.is_credential_leak_attempt(str(m.get("text") or ""))[0]
            except Exception:
                return False
        ctx = [dict(m) for m in win.agent_slots[aid].messages[-8:] if m.get("text") and safe(m)]
        system = live_call.instructions(language, ctx, work_status(win, aid), self.voice._lang_code())

        def go():
            try:
                info = voice_input.pick_microphone(mic_pref)
            except Exception:
                info = {"device": voice_input.WAVE_MAPPER, "name": "Windows 預設麥克風"}
            if self.closed:
                return
            self.sig_event.emit("mic", info)
            c = live_call.LiveCall(cands, system, self.sig_event.emit, self._tool,
                                   device=int(info.get("device", voice_input.WAVE_MAPPER)), voice=voice_name,
                                   mic_name="" if info.get("device") == voice_input.WAVE_MAPPER else str(info.get("name") or ""))
            self.call = c
            c.start()
            if self.closed:
                c.close()
        threading.Thread(target=go, name="Syntra-LivePick", daemon=True).start()

    def close(self) -> None:
        self.closed = True
        self._tick.stop()
        if self.call is not None:
            self.call.close()

    def speaking(self) -> bool:
        return self.call is not None and self.call.speaking()

    def use_microphone(self, name: str) -> None:
        if self.call is not None:
            self.call.use_microphone(name)

    def set_muted(self, on: bool) -> None:
        if self.call is not None:
            self.call.muted = on

    def agent_reported(self, res: Dict[str, Any]) -> None:
        """代理做完／查到結果：請它用講的告訴你。"""
        if self.call is None or res.get("cancelled"):
            return
        text = str(res.get("reply") or "").strip()
        text = f"代理回報結果：{text[:1800]}" if text else f"代理沒有完成，原因：{str(res.get('error') or '不明')[:400]}"
        guard = getattr(self.win.agent_brain, "security_guard", None)
        self.call.notify(guard.sanitize_secrets(text) if guard is not None else text)     # 密碼、金鑰不送出去

    # ── 背景執行緒 → 介面執行緒 ──
    def _tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        f: concurrent.futures.Future = concurrent.futures.Future()
        self.sig_tool.emit(name, args, f)
        return f.result(timeout=7)

    def _do_tool(self, name: str, args, fut) -> None:
        try:
            fut.set_result(self.run_tool(name, dict(args or {})) if not self.closed else {"status": "通話已結束"})
        except Exception as e:  # noqa: BLE001
            fut.set_result({"error": str(e)[:200]})

    def run_tool(self, name: str, a: Dict[str, Any]) -> Dict[str, Any]:
        win, aid = self.win, self.aid
        if aid not in win.agent_slots:
            return {"error": "這個代理已經關掉了"}
        fut = win._turn_by_agent.get(aid)
        busy = fut is not None and not fut.done()
        text = str(a.get("request") or a.get("question") or a.get("instruction") or "").strip()
        if name in ("start_task", "look_up", "change_task") and not text:
            return {"error": "內容是空的，請問清楚使用者要做什麼"}
        if name == "look_up" and win._quick_allowed(aid):
            self._bubbled = self._tasked = True
            win._start_quick_lane(aid, text)
            return {"status": "正在查，幾秒後會用 [系統通知] 給你結果"}
        if name == "change_task" and busy:
            self._bubbled = self._tasked = True
            win._route_busy_message(aid, text, "steer")
            return {"status": "已轉達，代理下一步就會照著調整"}
        if name in ("start_task", "look_up", "change_task"):
            self._bubbled = self._tasked = True
            if busy:
                win._route_busy_message(aid, text, "later")
                return {"status": "代理正在忙，已排在目前工作後面，做完會自動接著做"}
            QTimer.singleShot(0, lambda: win._send_to_idle_agent(aid, text))
            return {"status": "已交給代理，現在開始做；完成後會用 [系統通知] 給你結果"}
        if name == "task_status":
            return {"status": work_status(win, aid) or "目前沒有正在做的工作"}
        if name == "stop_task":
            if not busy:
                return {"status": "目前沒有正在做的工作"}
            if win.active_agent_id != aid:
                win.switch_to_agent(aid)
            win._cancel_active_turn()
            return {"status": "已停止"}
        if name == "hang_up":
            self._hang(time.monotonic() + 6)
            return {"status": "會在你說完再見後掛斷"}
        return {"error": "沒有這個工具"}

    def _hang(self, deadline: float, waited: bool = False) -> None:
        if self.closed:
            return
        if (self.speaking() or not waited) and time.monotonic() < deadline:
            QTimer.singleShot(1200, lambda: self._hang(deadline, True))
            return
        self.voice.end_call()

    def _on_event(self, kind: str, data) -> None:
        if self.closed:
            return
        v = self.voice
        if kind == "mic":
            v._mic_name = data.get("name") or ""
            v._tell_switched(data)
        elif kind.startswith("mic_"):
            v._on_mic_state(kind[4:], data, v._run)
            return
        elif kind == "ready":
            v.state = "listening"
            self._t0 = time.monotonic()
            self._tick.start(500)
            v._status("", 0)
        elif kind == "level":
            self._peak = max(self._peak, data)
            v._on_level(data)
            return
        elif kind == "you":
            v._caption = voice_input.fix_script(str(data), v._lang_code())
        elif kind == "turn":
            self._record(*data)
        elif kind == "told":
            v._caption = ""                    # 代理的結果對話裡已經有了，不重複寫
        elif kind == "closed":
            v._live_closed(str(data or ""))
            return
        v._refresh_call_bar()

    def _record(self, you: str, said: str) -> None:
        win, slot = self.win, self.win.agent_slots.get(self.aid)
        bubbled, tasked = self._bubbled, self._tasked
        self._bubbled = self._tasked = False
        self.voice._caption = ""
        if slot is None:
            return
        if not you:                              # 查完工具後接著講的那句（例如真正的進度）
            if said:
                win._add_live_bubble(slot, "agent", said)
            return
        you = voice_input.fix_script(you, self.voice._lang_code())
        if not bubbled:
            win._add_live_bubble(slot, "user", you)
        if said:
            win._add_live_bubble(slot, "agent", said)
        fut = win._turn_by_agent.get(self.aid)
        if said and not tasked and (fut is None or fut.done()):
            win.agent_brain.note_exchange(slot.session_id, you, said)

    def _on_tick(self) -> None:
        v, c = self.voice, self.call
        if self.closed or c is None:
            return
        if v._mic_lost:                             # 斷線等它回來的時候，不算「很久沒人說話」
            return
        if not self._warned and not v.muted and time.monotonic() - self._t0 > 3 and self._peak < voice_input.DEAD_LEVEL:
            self._warned = True
            v._warn_dead_mic()
        fut = self.win._turn_by_agent.get(self.aid)
        from ui.voice_ui import CALL_IDLE_S
        if (fut is None or fut.done()) and not v.muted and time.monotonic() - c.last_heard > CALL_IDLE_S:
            v.end_call("📞 很久沒有人說話，已自動結束語音通話。")
            return
        v._refresh_call_bar()
