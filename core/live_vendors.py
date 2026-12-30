"""各家即時語音的差異都放在這裡（連線網址、設定格式、事件名稱）；通話本身在 core/live_call.py。

每個協定物件把服務商的訊息翻成同一組事件，LiveCall 只認得這些：
  ("handle", 字串) ("goaway",) ("tools", [{"id","name","args"}]) ("you", 追加的字) ("you_all", 整句)
  ("heard_start",) ("heard_end",) ("interrupted",) ("audio", pcm) ("said", 追加的字) ("done",) ("error", 說明)

依各家官方文件（2026-12）：OpenAI、xAI Grok、阿里千問、智譜 GLM、階躍 StepFun 都是 OpenAI Realtime 這一類協定；Google 自成一套。
豆包（Seeduplex 全雙工版）事件名稱相近但格式不同，金鑰是火山引擎「豆包語音」控制台的，跟方舟（聊天模型）的不同把。
Claude、DeepSeek、Kimi 沒有即時語音 API。
沒有即時語音的，通話照樣能用：聽和說交給別家，做事的還是使用者選的模型。
"""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

IN_RATE = 16000
DOUBAO_HOST = "openspeech.bytedance.com"
DOUBAO_MODEL = "doubao-seeduplex-realtime"      # 只給清單顯示用；連線時填的是官方規定的版本號


@dataclass(frozen=True)
class Vendor:
    vid: str
    name: str
    hosts: Tuple[str, ...]                      # 使用者填的 base_url 主機名稱（結尾符合就算）
    path: str
    models: Tuple[str, ...]                     # 依序試，不能用就換下一個
    voices: Tuple[str, ...]
    match: Tuple[str, ...] = ()                 # 帳號模型清單裡，名稱含這些字的也試
    ws_host: str = ""                           # 空的＝用使用者填的主機（同一家不同區域的金鑰不能混用）
    style: Dict[str, Any] = field(default_factory=dict, hash=False, compare=False)


VENDORS: Tuple[Vendor, ...] = (
    Vendor("google", "Google Gemini", ("generativelanguage.googleapis.com",),
           "/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent",
           ("gemini-live-1", "gemini-4-live", "gemini-3.8-live", "gemini-3.1-flash-live-preview",
            "gemini-2.5-flash-native-audio-latest"),
           ("Kore", "Puck", "Aoede", "Charon", "Leda", "Zephyr")),
    Vendor("openai", "OpenAI GPT", ("api.openai.com",), "/v1/realtime",
           ("gpt-realtime-2.1", "gpt-realtime"), ("marin", "cedar"), ("gpt-realtime",),
           style={"nested_audio": True, "rate": 24000, "vad": "semantic_vad", "denoise": "far_field",
                  "transcribe": "gpt-transcribe", "truncate": True}),
    Vendor("xai", "xAI Grok", ("api.x.ai", "api.grok.com"), "/v1/realtime",
           ("grok-voice-latest",), ("eve", "ara", "leo", "rex", "sal"), ("grok-voice",),
           style={"nested_audio": True, "rate": 16000}),
    Vendor("qwen", "阿里千問", ("aliyuncs.com",), "/api-ws/v1/realtime",
           ("qwen3.8-omni-flash-realtime", "qwen3.5-omni-flash-realtime"), ("Tina",), ("omni",),
           style={"format": "pcm", "vad": "semantic_vad", "nested_tools": True, "transcribe": "qwen3-asr-flash-realtime",
                  "note_by_session": True}),
    Vendor("zhipu", "智譜 GLM", ("open.bigmodel.cn",), "/api/paas/v4/realtime",
           ("glm-realtime", "glm-realtime-flash", "glm-realtime-air"), ("tongtong", "xiaochen", "female-tianmei",
                                                                      "male-qn-jingying"),
           ("glm-realtime",),
           style={"format": "pcm", "model_in_session": True, "denoise": "far_field", "vad_flags": True,
                  "extra": {"beta_fields": {"chat_mode": "audio", "tts_source": "e2e", "auto_search": False}}}),
    Vendor("stepfun", "階躍 StepFun", ("api.stepfun.com", "api.stepfun.ai"), "/v1/realtime",
           ("stepaudio-3-realtime", "stepaudio-2.5-realtime", "step-audio-2"), ("",), ("audio",),
           style={"format": "pcm16", "rate": 24000, "nested_tools": True, "cancel": True,
                  "vad_extra": {"prefix_padding_ms": 500, "silence_duration_ms": 600}}),
    Vendor("doubao", "豆包 Seeduplex", (DOUBAO_HOST,), "/api/v3/duplex/realtime/dialogue", ("1.2.6.1",),
           ("zh_female_vv_uranus_bigtts", "zh_female_xiaohe_uranus_bigtts", "zh_male_m191_uranus_bigtts",
            "zh_male_taocheng_uranus_bigtts")),
)
BY_ID = {v.vid: v for v in VENDORS}
_SKIP = ("transcri", "whisper", "translate", "tts", "asr", "image")


def candidates(api_manager) -> List[Dict[str, Any]]:
    """使用者接的服務商裡能即時語音通話的，依 VENDORS 順序；沒有就回空清單，改走一般通話。"""
    out: List[Dict[str, Any]] = []
    try:
        provs = api_manager.get_providers(mask_keys=False)
    except Exception:
        return out
    seen = set()
    for v in VENDORS:
        for p in provs:
            key = str(p.get("api_key") or "").strip()
            host = (urlparse(str(p.get("base_url") or "")).hostname or "").lower()
            if not key or p.get("enabled") is False or (v.vid, key) in seen:
                continue
            if not any(host == h or host.endswith("." + h) for h in v.hosts):
                continue
            seen.add((v.vid, key))
            ids = [str(m.get("id") if isinstance(m, dict) else m or "") for m in p.get("models") or []]
            mine = sorted((i for i in ids if any(k in i.lower() for k in v.match) and
                           ("realtime" in i.lower() or "voice" in i.lower()) and not any(k in i.lower() for k in _SKIP)),
                          reverse=True)
            out.append({"name": v.name, "key": key, "vid": v.vid, "url": f"wss://{v.ws_host or host}{v.path}",
                        "models": list(dict.fromkeys([*v.models, *mine]))})
    return out


def pick(cands: List[Dict[str, Any]], prefer: str = "") -> List[Dict[str, Any]]:
    """使用者指定的服務商排最前面；沒指定或沒接那家就照預設順序。"""
    return sorted(cands, key=lambda c: c["vid"] != prefer)


def make(cand: Dict[str, Any], tools: List[Dict[str, Any]], voice: str):
    v = BY_ID[cand.get("vid") or "google"]
    voice = voice if voice in v.voices else v.voices[0]
    return {"google": GoogleProto, "doubao": DoubaoProto}.get(v.vid, OpenAIProto)(v, cand["key"], tools, voice)


def _b64(pcm: bytes) -> str:
    return base64.b64encode(pcm).decode("ascii")


class GoogleProto:
    keeps_context = True                         # 斷線後服務商記得前面講過的

    def __init__(self, vendor: Vendor, key: str, tools, voice: str):
        self.v, self.key, self.tools, self.voice = vendor, key, tools, voice

    def url(self, base: str, model: str) -> str:
        return base

    def headers(self) -> Dict[str, str]:
        return {"x-goog-api-key": self.key}

    def setup(self, model: str, system: str, handle: Optional[str]) -> Dict[str, Any]:
        return {"setup": {
            "model": "models/" + model,
            "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": self.voice}}}},
            "systemInstruction": {"parts": [{"text": system}]},
            "tools": [{"functionDeclarations": self.tools}],
            "realtimeInputConfig": {"automaticActivityDetection": {
                "startOfSpeechSensitivity": "START_SENSITIVITY_LOW"}},     # 雜音不容易被當成開口
            "inputAudioTranscription": {}, "outputAudioTranscription": {},
            "contextWindowCompression": {"slidingWindow": {}},             # 沒有這個，講 15 分鐘就會被切斷
            "sessionResumption": {"handle": handle} if handle else {},
        }}

    def is_ready(self, m: Dict[str, Any]) -> bool:
        if "setupComplete" not in m:
            raise ConnectionError("setup rejected")
        return True

    def audio(self, pcm: bytes) -> List[Dict[str, Any]]:
        return [{"realtimeInput": {"audio": {"data": _b64(pcm), "mimeType": f"audio/pcm;rate={IN_RATE}"}}}]

    def note(self, text: str) -> List[Dict[str, Any]]:
        return [{"realtimeInput": {"text": text}}]

    def tool_results(self, res: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [{"toolResponse": {"functionResponses": [
            {"id": r["id"], "name": r["name"], "response": {"result": r["result"]}} for r in res]}}]

    def interrupted(self, left_ms: int) -> List[Dict[str, Any]]:
        return []

    def parse(self, m: Dict[str, Any]) -> List[Tuple]:
        ev: List[Tuple] = []
        up = m.get("sessionResumptionUpdate") or {}
        if up.get("resumable") and up.get("newHandle"):
            ev.append(("handle", up["newHandle"]))
        if m.get("goAway") is not None:
            ev.append(("goaway",))
        calls = (m.get("toolCall") or {}).get("functionCalls") or []
        if calls:
            ev.append(("tools", [{"id": c.get("id"), "name": c.get("name") or "", "args": c.get("args") or {}}
                                 for c in calls]))
        c = m.get("serverContent") or {}
        t = (c.get("inputTranscription") or {}).get("text")
        if t:
            ev.append(("you", t))
        if c.get("interrupted"):
            return ev + [("interrupted",)]
        for p in (c.get("modelTurn") or {}).get("parts") or []:
            d = (p.get("inlineData") or {}).get("data")
            if d:
                ev.append(("audio", base64.b64decode(d)))
        t = (c.get("outputTranscription") or {}).get("text")
        if t:
            ev.append(("said", t))
        if c.get("turnComplete"):
            ev.append(("done",))
        return ev


def _lower_types(x: Any) -> Any:
    """Google 的型別是大寫（OBJECT），其他家是 JSON Schema 的小寫（object）。"""
    if isinstance(x, dict):
        return {k: v.lower() if k == "type" and isinstance(v, str) else _lower_types(v) for k, v in x.items()}
    return [_lower_types(i) for i in x] if isinstance(x, list) else x


class OpenAIProto:
    keeps_context = False                        # 斷線重連等於新的一通：前面講過的由 LiveCall 補進說明

    def __init__(self, vendor: Vendor, key: str, tools, voice: str):
        self.v, self.key, self.voice, self.s = vendor, key, voice, vendor.style
        fns = [{"parameters": {"type": "object", "properties": {}}, **_lower_types(t)} for t in tools]
        self.tools = [{"type": "function", "function": f} if self.s.get("nested_tools") else {"type": "function", **f}
                      for f in fns]
        self.rate = int(self.s.get("rate") or IN_RATE)
        self.system = ""
        self._last = 0.0                         # 轉取樣率時，上一塊最後一點（接縫才不會有喀聲）
        self._calls: List[Dict[str, Any]] = []
        self._names: Dict[str, str] = {}
        self._active = self._drop = False
        self._item = ""
        self._item_ms = 0.0

    def url(self, base: str, model: str) -> str:
        return base if self.s.get("model_in_session") else f"{base}?model={quote(model)}"

    def headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self.key}"}

    def setup(self, model: str, system: str, handle: Optional[str]) -> Dict[str, Any]:
        s, self.system = self.s, system
        vad: Dict[str, Any] = {"type": s.get("vad") or "server_vad", **(s.get("vad_extra") or {})}
        if s.get("vad_flags"):
            vad.update(create_response=True, interrupt_response=True)
        ses: Dict[str, Any] = {"instructions": system, "tools": self.tools}
        if s.get("nested_audio"):
            fmt = {"type": "audio/pcm", "rate": self.rate}
            inp: Dict[str, Any] = {"format": fmt}
            out: Dict[str, Any] = {"format": {"type": "audio/pcm", "rate": 24000}}
            if self.v.vid == "openai":
                ses.update(type="realtime", output_modalities=["audio"])
                inp.update(turn_detection=vad, noise_reduction={"type": s["denoise"]},
                           transcription={"model": s["transcribe"]})
                out["voice"] = self.voice
            else:
                ses.update(voice=self.voice, turn_detection=vad)
            ses["audio"] = {"input": inp, "output": out}
        else:
            ses.update(modalities=["text", "audio"], turn_detection=vad, input_audio_format=s["format"],
                       output_audio_format=s["format"])
            if self.voice:
                ses["voice"] = self.voice
            if s.get("transcribe"):
                ses["input_audio_transcription"] = {"model": s["transcribe"]}
            if s.get("denoise"):
                ses["input_audio_noise_reduction"] = {"type": s["denoise"]}
            if s.get("model_in_session"):
                ses["model"] = model
            ses.update(s.get("extra") or {})
        return {"type": "session.update", "session": ses}

    def is_ready(self, m: Dict[str, Any]) -> bool:
        if m.get("type") == "error":
            raise ConnectionError(str((m.get("error") or {}).get("message") or "setup rejected")[:200])
        return m.get("type") == "session.updated"

    def audio(self, pcm: bytes) -> List[Dict[str, Any]]:
        return [{"type": "input_audio_buffer.append", "audio": _b64(self._resample(pcm))}]

    def _resample(self, pcm: bytes) -> bytes:
        if self.rate == IN_RATE or not pcm:
            return pcm
        import numpy as np
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
        n = len(x) * self.rate // IN_RATE
        src = np.concatenate([[self._last], x])
        self._last = float(x[-1])
        y = np.interp((np.arange(n) + 1) * IN_RATE / self.rate, np.arange(len(src)), src)
        return np.rint(y).astype("<i2").tobytes()

    def note(self, text: str) -> List[Dict[str, Any]]:
        if self.s.get("note_by_session"):        # 千問的對話項只收工具結果：通知改寫進說明，再請它開口
            return [{"type": "session.update", "session": {"instructions": self.system + "\n\n現在請把這則通知告訴使用者：\n" + text}},
                    {"type": "response.create"}]
        return [{"type": "conversation.item.create", "item": {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": text}]}}, {"type": "response.create"}]

    def tool_results(self, res: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = [{"type": "conversation.item.create", "item": {
            "type": "function_call_output", "call_id": r["id"], "output": json.dumps(r["result"], ensure_ascii=False)}}
            for r in res]
        return out + [{"type": "response.create"}]

    def interrupted(self, left_ms: int) -> List[Dict[str, Any]]:
        """left_ms：還沒播出來的長度。使用者插嘴：告訴服務商實際只播到哪裡，它才知道你沒聽到後面那段。"""
        if self.s.get("cancel") and self._drop:
            return [{"type": "response.cancel"}]
        if self.s.get("truncate") and self._item and left_ms > 0:
            return [{"type": "conversation.item.truncate", "item_id": self._item, "content_index": 0,
                     "audio_end_ms": int(max(0, self._item_ms - left_ms))}]
        return []

    def parse(self, m: Dict[str, Any]) -> List[Tuple]:
        t = str(m.get("type") or "")
        if t == "input_audio_buffer.speech_started":
            self._drop, self._calls = self._active, []      # 被打斷的那句，後面才到的聲音不要播
            return [("heard_start",), ("interrupted",)]
        if t == "input_audio_buffer.speech_stopped":
            return [("heard_end",)]
        if t == "conversation.item.input_audio_transcription.completed":
            return [("you_all", str(m.get("transcript") or ""))]
        if t == "conversation.item.input_audio_transcription.failed":
            return [("you_all", "")]
        if t == "response.created":
            self._active, self._drop, self._calls = True, False, []
            return []
        if t in ("response.output_audio.delta", "response.audio.delta"):
            if self._drop:
                return []
            pcm = base64.b64decode(m.get("delta") or "")
            if m.get("item_id") != self._item:
                self._item, self._item_ms = str(m.get("item_id") or ""), 0.0
            self._item_ms += len(pcm) / 48.0
            return [("audio", pcm)]
        if t in ("response.output_audio_transcript.delta", "response.audio_transcript.delta"):
            return [] if self._drop else [("said", str(m.get("delta") or ""))]
        if t in ("response.output_item.added", "response.output_item.done"):
            it = m.get("item") or {}
            if it.get("type") == "function_call" and it.get("name"):
                self._names[str(it.get("call_id") or it.get("id"))] = it["name"]
            return []
        if t == "response.function_call_arguments.done":
            cid = str(m.get("call_id") or m.get("item_id") or "")
            try:
                args = json.loads(m.get("arguments") or "{}")
            except ValueError:
                args = {}
            self._calls.append({"id": cid, "name": m.get("name") or self._names.get(cid, ""),
                                "args": args if isinstance(args, dict) else {}})
            return []
        if t in ("response.done", "response.cancelled"):
            dropped = self._drop or t == "response.cancelled" or (m.get("response") or {}).get("status") == "cancelled"
            calls, self._calls, self._active, self._drop = self._calls, [], False, False
            if dropped:                          # 被打斷的不執行工具，也不算講完
                return []
            return [("tools", calls)] if calls else [("done",)]
        if t == "error":
            return [("error", str((m.get("error") or {}).get("message") or "")[:200])]
        return []


class DoubaoProto:
    """豆包 Seeduplex 全雙工版：純 JSON、聲音 base64。
    要求聲音照實際速度送，每 20 毫秒一包，太快太慢都會被判錯；沒說話也要一直送（pace）。"""
    pace = IN_RATE * 2 // 50                     # 640 bytes＝20 毫秒
    keeps_context = True                         # 重連時帶上次的 session id，服務商記得最近 20 輪

    def __init__(self, vendor: Vendor, key: str, tools, voice: str):
        self.v, self.key, self.voice = vendor, key, voice
        self.tools = [{"parameters": {"type": "object", "properties": {}}, **_lower_types(t), "type": "function"}
                      for t in tools]
        self._drop = self._speaking = False
        self._tooling = False

    def url(self, base: str, model: str) -> str:
        return base

    def headers(self) -> Dict[str, str]:
        return {"X-Api-Key": self.key}

    def setup(self, model: str, system: str, handle: Optional[str]) -> Dict[str, Any]:
        ses: Dict[str, Any] = {
            "model": model, "instructions": system, "tools": self.tools,
            "audio": {"input": {"format": {"type": "pcm", "rate": IN_RATE}},
                      "output": {"format": {"type": "pcm_s16le", "rate": 24000}, "voice": self.voice}}}
        if handle:
            ses["id"] = handle
        return {"type": "session.create", "session": ses}

    def is_ready(self, m: Dict[str, Any]) -> bool:
        if m.get("type") == "error":
            raise ConnectionError(self._error(m) or "setup rejected")
        if m.get("type") != "session.created":
            return False
        self.session_id = str((m.get("session") or {}).get("id") or "")
        return True

    @staticmethod
    def _error(m: Dict[str, Any]) -> str:
        e = m.get("error")
        e = e if isinstance(e, dict) else m
        return " ".join(str(e.get(k)) for k in ("code", "status_code", "message") if e.get(k))[:200]

    def audio(self, pcm: bytes) -> List[Dict[str, Any]]:
        return [{"type": "input_audio_buffer.append", "audio": _b64(pcm)}]

    def note(self, text: str) -> List[Dict[str, Any]]:
        # 它沒有「請模型轉述」的事件，只能指定要念的字：去掉標記和網址，太長就只念開頭
        text = re.sub(r"^\[系統通知\]\s*", "", text)
        text = re.sub(r"https?://\S+|[*#`|>_]+", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) > 160:
            cut = max(text.rfind(x, 0, 160) for x in "。！？.!?；;")
            text = text[:cut + 1 if cut > 40 else 160] + " 其他的我放在對話裡。"
        self._drop = False
        return [{"type": "speech_text_buffer.commit", "text": text}]

    def tool_results(self, res: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [{"type": "conversation.item.create", "items": [
            {"call_id": r["id"], "role": "tool", "content": [
                {"type": "input_text", "text": json.dumps(r["result"], ensure_ascii=False)}]} for r in res]}]

    def interrupted(self, left_ms: int) -> List[Dict[str, Any]]:
        return [{"type": "response.cancel"}] if self._drop else []

    def closing(self) -> List[Dict[str, Any]]:
        return [{"type": "session.close"}]       # 沒先說再見就斷線，伺服器會記成錯誤

    def parse(self, m: Dict[str, Any]) -> List[Tuple]:
        t = str(m.get("type") or "")
        asr = "conversation.item.input_audio_transcription."
        if t == asr + "started":                 # 聽到第一個字
            self._drop, self._speaking = self._speaking, False
            return [("heard_start",), ("interrupted",)]
        if t == asr + "completed":
            self._drop = False                   # 你講完了，接下來是新的回答
            return [("heard_end",), ("you_all", str(m.get("transcript") or ""))]
        if t == asr + "failed":
            self._drop = False
            return [("heard_end",), ("you_all", "")]
        if t == "response.output_audio.delta":
            if self._drop:
                return []
            self._speaking = True
            return [("audio", base64.b64decode(m.get("delta") or ""))]
        if t == "response.output_text.delta":
            return [] if self._drop else [("said", str(m.get("delta") or ""))]
        if t == "response.function_call_arguments.done":
            calls = []
            for it in m.get("items") or []:
                try:
                    args = json.loads(it.get("arguments") or "{}")
                except ValueError:
                    args = {}
                calls.append({"id": str(it.get("call_id") or ""), "name": str(it.get("name") or ""),
                              "args": args if isinstance(args, dict) else {}})
            return [("tools", calls)] if calls else []
        if t == "response.canceled":
            self._drop = False
            return []
        if t in ("response.output_audio.done", "response.done"):
            was, self._speaking = self._speaking, False
            return [("done",)] if was and not self._drop else []
        if t == "error":
            return [("error", self._error(m))]
        if t == "session.closed":
            return [("goaway",)]
        return []


async def check_doubao(key: str, url: str = "") -> str:
    """儲存金鑰前接通一次（不送聲音）；回傳空字串＝可以用，否則是原因。"""
    import asyncio

    import websockets
    from core.egress_gateway import check_url
    v = BY_ID["doubao"]
    if not url:
        d = check_url(f"https://{DOUBAO_HOST}{v.path}", method="GET", tool="voice_transcribe")
        if not getattr(d, "allowed", False):
            return "被對外連線設定擋下"
        url = f"wss://{DOUBAO_HOST}{v.path}"
    pr = DoubaoProto(v, key, [], v.voices[0])
    try:
        async with websockets.connect(url, additional_headers=pr.headers(), max_size=None, open_timeout=8,
                                      close_timeout=1) as ws:
            await ws.send(json.dumps(pr.setup(v.models[0], "你好", None), ensure_ascii=False))

            async def ready():
                while not pr.is_ready(json.loads(await ws.recv())):
                    pass
            await asyncio.wait_for(ready(), 8)
            await ws.send(json.dumps(pr.closing()[0]))
        return ""
    except Exception as e:  # noqa: BLE001
        code = getattr(getattr(e, "response", None), "status_code", 0)
        if code in (401, 403):
            return f"金鑰不對，或帳號還沒開通「豆包實時語音 3.0」（{code}）。要用火山引擎「豆包語音」控制台的 API Key，不是方舟的。"
        return (str(e) or type(e).__name__).replace(key, "***")[:200]
