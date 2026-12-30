"""語音輸入：用講的下指令、做到一半用講的插話。

- 錄音：直接用 Windows 內建的 winmm（不用另外裝套件），16kHz、16 位元、單聲道。
- 說完自動停：偵測到開始講話後，安靜超過一段時間就停（也可以再按一次手動停）。
- 辨識（engine）：
  * "local"：Windows 內建的離線語音辨識（.NET System.Speech），不用網路、不用金鑰，聲音不會離開電腦。
  * "cloud"：使用者自己接的服務商裡有語音辨識的（OpenAI、Groq、Gemini），比較準；聲音會送到那家服務商。
  * "auto"（預設）：有接雲端就用雲端（比較準），沒網路／沒接／失敗才用本機；第一次送雲端前會先問。
- 聲音只放在記憶體／暫存檔，辨識完就刪，不留錄音檔。
- 錄音中一定要讓使用者看得到（介面負責顯示），不做背景偷聽、不做喚醒詞常駐監聽。
"""
from __future__ import annotations

import ctypes
import io
import re
import json
import os
import struct
import tempfile
import threading
import time
import wave
from ctypes import wintypes
from typing import Any, Callable, Dict, List, Optional, Tuple

from core import speech_packs

RATE = 16000
CHANNELS = 1
BITS = 16
_BUF_MS = 100                       # 每塊 0.1 秒
_BUF_BYTES = RATE * CHANNELS * BITS // 8 * _BUF_MS // 1000

# ─────────────────────────── 錄音（winmm） ───────────────────────────

WAVE_MAPPER = 0xFFFFFFFF
WAVE_FORMAT_PCM = 1
CALLBACK_NULL = 0
WHDR_DONE = 0x00000001
MMSYSERR_NOERROR = 0


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD), ("nSamplesPerSec", wintypes.DWORD),
                ("nAvgBytesPerSec", wintypes.DWORD), ("nBlockAlign", wintypes.WORD), ("wBitsPerSample", wintypes.WORD),
                ("cbSize", wintypes.WORD)]


class WAVEHDR(ctypes.Structure):
    pass


WAVEHDR._fields_ = [("lpData", ctypes.c_void_p), ("dwBufferLength", wintypes.DWORD),
                    ("dwBytesRecorded", wintypes.DWORD), ("dwUser", ctypes.c_size_t), ("dwFlags", wintypes.DWORD),
                    ("dwLoops", wintypes.DWORD), ("lpNext", ctypes.POINTER(WAVEHDR)), ("reserved", ctypes.c_size_t)]


def _winmm():
    w = ctypes.windll.winmm
    w.waveInOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), wintypes.UINT, ctypes.POINTER(WAVEFORMATEX),
                             ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD]
    w.waveInOpen.restype = wintypes.UINT
    for name in ("waveInPrepareHeader", "waveInUnprepareHeader", "waveInAddBuffer"):
        f = getattr(w, name)
        f.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT]
        f.restype = wintypes.UINT
    for name in ("waveInStart", "waveInStop", "waveInReset", "waveInClose"):
        f = getattr(w, name)
        f.argtypes = [ctypes.c_void_p]
        f.restype = wintypes.UINT
    w.waveInGetNumDevs.restype = wintypes.UINT
    return w


def microphone_count() -> int:
    try:
        return int(_winmm().waveInGetNumDevs())
    except Exception:
        return 0


class _WAVEINCAPS(ctypes.Structure):
    _fields_ = [("wMid", wintypes.WORD), ("wPid", wintypes.WORD), ("vDriverVersion", wintypes.UINT),
                ("szPname", wintypes.WCHAR * 32), ("dwFormats", wintypes.DWORD), ("wChannels", wintypes.WORD),
                ("wReserved1", wintypes.WORD)]


def list_microphones() -> List[Tuple[int, str]]:
    """電腦上的錄音裝置 [(編號, 名稱)]。名稱是 Windows 給的（最多 31 字）。"""
    out = []
    try:
        w = ctypes.windll.winmm
        for i in range(int(w.waveInGetNumDevs())):
            c = _WAVEINCAPS()
            if w.waveInGetDevCapsW(i, ctypes.byref(c), ctypes.sizeof(c)) == MMSYSERR_NOERROR:
                out.append((i, c.szPname))
    except Exception:
        pass
    return out


# 數位靜音：沒接麥克風的音效卡、被靜音的裝置會送來全 0（或只有 ±1 的雜訊）；真的麥克風就算很安靜也有底噪
DEAD_LEVEL = 0.0008


def probe_level(device: int, seconds: float = 0.5) -> float:
    """錄一小段（不保存）量這支麥克風的最大音量；打不開回傳 -1。
    用最大值不用中位數：很多麥克風剛打開的前幾百毫秒送的是 0，中位數會把好的麥克風誤判成沒聲音。"""
    w = _winmm()
    fmt = WAVEFORMATEX(WAVE_FORMAT_PCM, CHANNELS, RATE, RATE * CHANNELS * BITS // 8, CHANNELS * BITS // 8, BITS, 0)
    h = ctypes.c_void_p()
    if w.waveInOpen(ctypes.byref(h), device, ctypes.byref(fmt), 0, 0, CALLBACK_NULL) != MMSYSERR_NOERROR:
        return -1.0
    hdrs, bufs, lv = [], [], []
    try:
        for _ in range(max(2, int(seconds * 1000 / _BUF_MS))):
            b = ctypes.create_string_buffer(_BUF_BYTES)
            hd = WAVEHDR()
            hd.lpData = ctypes.cast(b, ctypes.c_void_p)
            hd.dwBufferLength = _BUF_BYTES
            w.waveInPrepareHeader(h, ctypes.byref(hd), ctypes.sizeof(WAVEHDR))
            w.waveInAddBuffer(h, ctypes.byref(hd), ctypes.sizeof(WAVEHDR))
            hdrs.append(hd)
            bufs.append(b)
        w.waveInStart(h)
        t0 = time.time()
        for hd in hdrs:
            while not (hd.dwFlags & WHDR_DONE) and time.time() - t0 < seconds + 1.0:
                time.sleep(0.01)
            if hd.dwFlags & WHDR_DONE:
                lv.append(level_of(ctypes.string_at(hd.lpData, hd.dwBytesRecorded)))
    finally:
        try:
            w.waveInReset(h)
            for hd in hdrs:
                w.waveInUnprepareHeader(h, ctypes.byref(hd), ctypes.sizeof(WAVEHDR))
            w.waveInClose(h)
        except Exception:
            pass
    return max(lv) if lv else 0.0


def pick_microphone(preferred: str = "") -> Dict[str, Any]:
    """挑一支真的有聲音的麥克風。

    先用使用者在設定選的那支（preferred＝名稱）；沒選就用 Windows 預設。
    如果那支送來的是數位靜音（沒接麥克風的 USB 音效卡、被靜音），就換成其他有聲音的裡面音量最大的。
    回傳 {device, name, switched_from, dead}；dead=True 表示每一支都沒聲音。
    """
    mics = list_microphones()
    names = dict(mics)
    first = WAVE_MAPPER
    first_name = "Windows 預設麥克風"
    if preferred:
        for i, n in mics:
            if n == preferred:
                first, first_name = i, n
                break
    missing = preferred if first == WAVE_MAPPER else ""      # 設定選的那支現在不在：會改用別支，要讓使用者知道
    lv = probe_level(first)
    if lv >= DEAD_LEVEL:
        return {"device": first, "name": names.get(first, first_name), "switched_from": missing, "dead": False}
    best = None
    for i, n in mics:
        if i == first:
            continue
        x = probe_level(i)
        if x >= DEAD_LEVEL and (best is None or x > best[2]):
            best = (i, n, x)
    if best is not None:
        return {"device": best[0], "name": best[1], "switched_from": missing or first_name, "dead": False}
    return {"device": first, "name": names.get(first, first_name), "switched_from": "", "dead": True}


def level_of(chunk: bytes) -> float:
    """這一小段聲音的音量（0～1，RMS）。"""
    n = len(chunk) // 2
    if n <= 0:
        return 0.0
    vals = struct.unpack("<%dh" % n, chunk[: n * 2])
    s = 0
    for v in vals[:: max(1, n // 400)]:          # 抽樣算就夠了
        s += v * v
    cnt = len(vals[:: max(1, n // 400)])
    return min(1.0, (s / max(1, cnt)) ** 0.5 / 8000.0)


# ─────────────────────────── 麥克風串流：斷線自動接回 ───────────────────────────

LOST_ASK_S = 10.0           # 斷線這麼久還沒回來：問要不要先改用別支
LOST_MAX_S = 120.0          # 等這麼久都沒回來就停下來，不要一直掛著


class MicLost(Exception):
    """麥克風不再送聲音（USB 斷線、被拔掉、驅動重啟）。"""


def default_microphone() -> Tuple[int, str]:
    """Windows 目前預設的麥克風 (編號, 名稱)；查不到回 (WAVE_MAPPER, "")。"""
    try:
        dev, flags = wintypes.DWORD(WAVE_MAPPER), wintypes.DWORD(0)
        f = ctypes.windll.winmm.waveInMessage
        f.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p]
        f.restype = wintypes.UINT
        # 0x2015 = DRVM_MAPPER_PREFERRED_GET
        if f(ctypes.c_void_p(-1), 0x2015, ctypes.byref(dev), ctypes.byref(flags)) == MMSYSERR_NOERROR:
            for i, n in list_microphones():
                if i == dev.value:
                    return i, n
    except Exception:
        pass
    return WAVE_MAPPER, ""


class MicStream:
    """開一支麥克風，每次 read() 拿一塊 0.1 秒的聲音。

    記的是「名稱」不是編號：USB 裝置重新出現後編號可能會變，照舊編號開會開到別支。"""

    def __init__(self, device: int = WAVE_MAPPER, name: str = ""):
        self.device, self.name = device, name
        self._default = device == WAVE_MAPPER and not name      # 沒指定哪一支：Windows 可以改用替代的
        self._w: Any = None
        self._h: Optional[ctypes.c_void_p] = None
        self._hdrs: List[Any] = []
        self._bufs: List[Any] = []
        self._i = 0

    def locate(self) -> bool:
        """依名稱找出現在的編號；這支不在線上回 False。沒有名稱時記下 Windows 預設是哪一支。"""
        if not self.name:
            if self.device == WAVE_MAPPER:
                self.device, self.name = default_microphone()
            else:
                self.name = dict(list_microphones()).get(self.device, "")
            return True
        mics = list_microphones()
        if (self.device, self.name) in mics:
            return True
        for i, n in mics:
            if n == self.name:
                self.device = i
                return True
        return False

    def open(self) -> int:
        """開始收音；回傳 0 或 Windows 錯誤碼。"""
        self.close()
        w = self._w = _winmm()
        fmt = WAVEFORMATEX(WAVE_FORMAT_PCM, CHANNELS, RATE, RATE * CHANNELS * BITS // 8, CHANNELS * BITS // 8, BITS, 0)
        h = ctypes.c_void_p()
        rc = w.waveInOpen(ctypes.byref(h), self.device, ctypes.byref(fmt), 0, 0, CALLBACK_NULL)
        if rc != MMSYSERR_NOERROR and self._default and self.device != WAVE_MAPPER:
            # 預設那支在線上卻打不開（USB 麥克風偶爾會卡住）：交給 Windows 找替代的
            self.device, self.name = WAVE_MAPPER, ""
            rc = w.waveInOpen(ctypes.byref(h), self.device, ctypes.byref(fmt), 0, 0, CALLBACK_NULL)
        if rc != MMSYSERR_NOERROR:
            return int(rc)
        self._h, self._i = h, 0
        for _ in range(6):
            b = ctypes.create_string_buffer(_BUF_BYTES)
            hd = WAVEHDR()
            hd.lpData, hd.dwBufferLength = ctypes.cast(b, ctypes.c_void_p), _BUF_BYTES
            w.waveInPrepareHeader(h, ctypes.byref(hd), ctypes.sizeof(WAVEHDR))
            w.waveInAddBuffer(h, ctypes.byref(hd), ctypes.sizeof(WAVEHDR))
            self._bufs.append(b)
            self._hdrs.append(hd)
        return int(w.waveInStart(h))

    def read(self, stop: threading.Event) -> Optional[bytes]:
        """下一塊聲音；stop 被設定時回 None；裝置不見了丟 MicLost。"""
        w, h, hd, size = self._w, self._h, self._hdrs[self._i], ctypes.sizeof(WAVEHDR)
        t0 = time.time()
        while not (hd.dwFlags & WHDR_DONE):
            if stop.is_set():
                return None
            if time.time() - t0 > 2.0:
                raise MicLost()                 # 2 秒都沒送來聲音
            time.sleep(0.01)
        if stop.is_set():
            return None
        chunk = ctypes.string_at(hd.lpData, hd.dwBytesRecorded)
        if not chunk:
            raise MicLost()                     # 裝置消失時，Windows 會把緩衝區空著退回來
        w.waveInUnprepareHeader(h, ctypes.byref(hd), size)
        hd.dwFlags = 0
        w.waveInPrepareHeader(h, ctypes.byref(hd), size)
        if w.waveInAddBuffer(h, ctypes.byref(hd), size) != MMSYSERR_NOERROR:
            raise MicLost()
        self._i = (self._i + 1) % len(self._hdrs)
        return chunk

    def close(self) -> None:
        h, self._h = self._h, None
        if h is not None:
            try:
                self._w.waveInReset(h)
                for hd in self._hdrs:
                    self._w.waveInUnprepareHeader(h, ctypes.byref(hd), ctypes.sizeof(WAVEHDR))
                self._w.waveInClose(h)
            except Exception:
                pass
        self._hdrs, self._bufs = [], []


def best_other(name: str) -> str:
    """除了 name 以外，真的有聲音、音量最大的那支；都沒有回空字串。"""
    best = ("", 0.0)
    for i, n in list_microphones():
        if n and n != name:
            lv = probe_level(i)
            if lv >= DEAD_LEVEL and lv > best[1]:
                best = (n, lv)
    return best[0]


def reconnect(mic: MicStream, stop: threading.Event, on_mic: Callable[[str, Dict[str, Any]], None],
              switch_to: Callable[[], str]) -> bool:
    """麥克風斷線後等它回來，回來就重新開始收音。True＝接好了；False＝被停止，或等太久放棄。

    on_mic(狀態, 資料)：lost {name}｜ask {name, other}（太久沒回來，問要不要改用 other）｜
    back {device, name, switched}。switch_to() 回傳使用者答應改用的麥克風名稱，沒有就空字串。
    只有使用者答應才會換成別支，不會自己偷偷改用另一支麥克風收音。"""
    mic.close()
    lost = mic.name
    on_mic("lost", {"name": lost})
    t0, next_ask = time.time(), LOST_ASK_S
    while not stop.is_set():
        gone = time.time() - t0
        if gone >= LOST_MAX_S:
            return False
        target = switch_to() or lost
        cand = MicStream(mic.device, target)
        try:
            # 找得到、打得開、真的有送聲音來，三項都過才算接回（剛插上時常常還沒準備好）
            if cand.locate() and cand.open() == MMSYSERR_NOERROR and cand.read(stop) is not None:
                mic.device, mic.name = cand.device, cand.name
                mic._w, mic._h, mic._hdrs, mic._bufs, mic._i = cand._w, cand._h, cand._hdrs, cand._bufs, cand._i
                cand._h = None
                on_mic("back", {"device": mic.device, "name": mic.name, "switched": bool(lost) and mic.name != lost})
                return True
        except MicLost:
            pass
        finally:
            cand.close()
        if gone >= next_ask and not switch_to():
            other = best_other(lost)
            if other:
                on_mic("ask", {"name": lost, "other": other})
                next_ask = LOST_MAX_S
            else:
                next_ask = gone + LOST_ASK_S
        stop.wait(0.5)
    return False


class Recorder:
    """按一下開始、說完自動停（或再按一次停）。on_level(0~1) 給介面畫音量；結束時一定會呼叫 on_done(wav 或 None, 原因)。

    原因：silence（說完）／manual（再按一次）／max（講太久）／no_speech（一直沒聽到講話）／
    dead_mic（麥克風送來的是數位靜音）／stalled（麥克風不再送聲音，例如被拔掉）／mic_gone（斷線等太久沒回來）／open_failed:碼／error:訊息
    """

    def __init__(self, on_level: Optional[Callable[[float], None]] = None,
                 on_done: Optional[Callable[[Optional[bytes], str], None]] = None,
                 silence_stop_s: float = 1.2, max_s: float = 30.0, start_timeout_s: float = 8.0,
                 speech_level: float = 0.0, device: int = WAVE_MAPPER,
                 gate: Optional[Callable[[float, float], Optional[bool]]] = None,
                 on_speech_start: Optional[Callable[[], None]] = None,
                 hold: Optional[Callable[[], bool]] = None, listener=None,
                 on_partial: Optional[Callable[[bytes], None]] = None, mic_name: str = "",
                 on_mic: Optional[Callable[[str, Dict[str, Any]], None]] = None):
        self.on_level, self.on_done = on_level, on_done
        # gate(音量, 時間)：念回答時用來扣掉喇叭回音；回傳 None 就照一般門檻
        self.gate, self.on_speech_start = gate, on_speech_start
        # hold()：True 的時候（例如還在念回答）不算「一直沒講話」的等待時間
        self.hold = hold
        # listener（core/voice_front.Listener）：停頓時先辨識、決定安靜多久算講完
        self.listener = listener
        # on_partial(到目前為止的 wav)：講話途中每隔一下給一次，介面拿去先辨識、用灰字顯示（要馬上返回）
        self.on_partial = on_partial
        self.silence_stop_s, self.max_s, self.start_timeout_s = silence_stop_s, max_s, start_timeout_s
        self.speech_level = speech_level            # 0＝依環境噪音自動決定
        self.device = device
        # on_mic(狀態, 資料)：有給才會在斷線時自動接回（狀態見 reconnect，另有 open＝開好了）；沒給就照舊回報 stalled
        self.mic_name, self.on_mic = mic_name, on_mic
        self.switch_to = ""                         # 使用者答應改用的麥克風
        self._stop = threading.Event()
        self._th: Optional[threading.Thread] = None
        self._done_sent = False
        self.running = False

    def start(self) -> bool:
        if self.running:
            return False
        if microphone_count() <= 0 and not (self.on_mic and self.mic_name):
            self._finish(None, "no_mic")
            return False
        self._stop.clear()
        self._done_sent = False
        self.running = True
        self._th = threading.Thread(target=self._safe_loop, name="Syntra-VoiceRec", daemon=True)
        self._th.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    def _finish(self, wav: Optional[bytes], why: str) -> None:
        self.running = False
        if self._done_sent:
            return
        self._done_sent = True
        if self.on_done:
            try:
                self.on_done(wav, why)
            except Exception:
                pass

    def _safe_loop(self) -> None:
        try:
            self._loop()
        except Exception as e:  # noqa: BLE001  任何錯誤都要讓介面知道，不能卡在「正在聽」
            self._finish(None, f"error:{e}")
        finally:
            if not self._done_sent:
                self._finish(None, "error:錄音意外結束")

    def _tell(self, kind: str, info: Dict[str, Any]) -> None:
        if self.on_mic is not None:
            try:
                self.on_mic(kind, info)
            except Exception:
                pass

    def _reconnect(self, mic: MicStream) -> bool:
        """斷線後接回；接不回來時（不是使用者按停）已經回報完成。"""
        if reconnect(mic, self._stop, self._tell, lambda: self.switch_to):
            return True
        if not self._stop.is_set():
            self._finish(None, "mic_gone")
        return False

    @staticmethod
    def threshold_for(noise: float) -> float:
        """依環境噪音決定「算是在講話」的音量：安靜的房間要求低一點，吵的地方要明顯比噪音大。"""
        return min(0.2, max(0.02, noise * 3.0))

    def _loop(self) -> None:
        mic = MicStream(self.device, self.mic_name)
        if self.on_mic is not None and not mic.locate():
            if not self._reconnect(mic):            # 通話中兩句話之間斷線：一樣等它回來
                self._finish(None, "manual")        # 已經回報過的話這行不會重複送
                return
        else:
            rc = mic.open()
            if rc != MMSYSERR_NOERROR:
                # 常見原因：Windows「隱私權 → 麥克風」沒允許桌面應用程式使用麥克風，或被別的程式獨佔
                mic.close()
                self._finish(None, f"open_failed:{rc}")
                return
            self._tell("open", {"device": mic.device, "name": mic.name})
        pcm = bytearray()
        heard = False
        why = "manual"
        try:
            t0 = time.time()
            last_voice = t0
            first_levels: List[float] = []
            thr = self.speech_level or 0.02
            peak = 0.0
            wait_base = t0                  # 「一直沒講話」從這個時間開始算（念回答期間會往後推）
            speech_t0 = last_part = t0
            keep_from = 0                   # 開口前的錄音（多半是喇叭回音）只留最後 0.4 秒
            paused = False
            from core.noise_filter import Denoiser, VoiceGate
            clean, human = Denoiser(), VoiceGate()
            while True:
                try:
                    chunk = mic.read(self._stop)
                except MicLost:
                    if self.on_mic is None:
                        why = "stalled"
                        break
                    gone = time.time()
                    if not self._reconnect(mic):
                        if self._done_sent:
                            return
                        why = "manual"
                        break
                    now = time.time()
                    wait_base += now - gone         # 斷線那段時間不算
                    speech_t0 += now - gone
                    last_voice = now + 2.0          # 多給 2 秒：剛接回來，話可能只講到一半
                    t0, peak = now, 0.0
                    continue
                if chunk is None:
                    why = "manual"
                    break
                quiet = clean(chunk)                    # 壓掉底噪再拿去辨識；音量表和靜音檢查還是看原音
                pcm += quiet
                if not heard and len(pcm) > RATE * 2 * 3:       # 等開口時只留最後 1.5 秒（通話時可能等很久）
                    del pcm[: len(pcm) - RATE * 3]
                lv = level_of(chunk)
                peak = max(peak, lv)
                if self.on_level:
                    try:
                        self.on_level(lv)
                    except Exception:
                        pass
                now = time.time()
                if not self.speech_level and len(first_levels) < 4:
                    first_levels.append(lv)             # 前 0.4 秒當作環境噪音（取最小，避免一按就講話被算進去）
                    thr = self.threshold_for(min(first_levels))
                g = None
                if self.gate is not None:
                    try:
                        g = self.gate(lv, now)
                    except Exception:
                        g = None
                is_voice = (lv >= thr) if g is None else bool(g)
                # 夠大聲還不算，要真的是人聲：鍵盤、敲桌子不會被當成開口，風扇一直響也不會等不到你講完
                is_voice = human.is_voice(quiet) and clean.loud > 1.6 and is_voice
                if self.hold is not None:
                    try:
                        if self.hold():
                            wait_base = now
                    except Exception:
                        pass
                if is_voice:
                    if not heard:
                        keep_from = max(0, len(pcm) - int(RATE * 0.4) * 2 - len(chunk))
                        if self.on_speech_start:
                            try:
                                self.on_speech_start()
                            except Exception:
                                pass
                    if not heard:
                        speech_t0 = now
                        last_part = now - 0.6
                    heard = True
                    last_voice = now
                    if paused:
                        paused = False
                        self.listener.on_resume()
                if now - t0 >= 2.0 and peak < DEAD_LEVEL:
                    why = "dead_mic"                    # 2 秒都是數位靜音：這支麥克風根本沒聲音
                    break
                # 講越久隔越開：每次都是整段重新辨識，太密會浪費額度
                if self.on_partial is not None and heard and now - last_part >= 1.5 + 0.15 * (now - speech_t0):
                    last_part = now
                    try:
                        self.on_partial(pcm_to_wav(bytes(pcm[keep_from:])))
                    except Exception:
                        pass
                need = self.silence_stop_s
                if self.listener is not None and heard:
                    from core.voice_front import PAUSE_S
                    if not paused and now - last_voice >= PAUSE_S:
                        paused = True
                        self.listener.on_pause(pcm_to_wav(bytes(pcm[keep_from:])))
                    need = self.listener.silence_needed()
                if heard and now - last_voice >= need:
                    why = "silence"
                    break
                if not heard and now - wait_base >= self.start_timeout_s:
                    why = "no_speech"
                    break
                if heard and now - speech_t0 >= self.max_s:      # 一句話最長 max_s 秒（從開口算）
                    why = "max"
                    break
        finally:
            mic.close()
        if why in ("dead_mic", "stalled"):
            self._finish(None, why)
            return
        if why == "no_speech" or not heard:
            self._finish(None, "no_speech")
            return
        self._finish(pcm_to_wav(bytes(pcm[keep_from:])), why)


def pcm_to_wav(pcm: bytes) -> bytes:
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(BITS // 8)
        wf.setframerate(RATE)
        wf.writeframes(pcm)
    return bio.getvalue()


# ─────────────────────────── 辨識 ───────────────────────────

# UI 語言 → (Windows 辨識語言代碼 hex, ISO 語言, 地區文化名稱, 給模型看的語言名)
_LANGS = {
    "zh_TW": ("404", "zh", "zh-TW", "繁體中文（台灣）"), "zh_CN": ("804", "zh", "zh-CN", "简体中文"),
    "en": ("409", "en", "en-US", "English"), "en_GB": ("809", "en", "en-GB", "British English"),
    "en_AU": ("c09", "en", "en-AU", "Australian English"), "ja": ("411", "ja", "ja-JP", "日本語"),
    "ko": ("412", "ko", "ko-KR", "한국어"), "de": ("407", "de", "de-DE", "Deutsch"),
    "fr": ("40c", "fr", "fr-FR", "Français"), "es": ("c0a", "es", "es-ES", "Español"),
    "pt": ("416", "pt", "pt-BR", "Português"), "it": ("410", "it", "it-IT", "Italiano"),
    "nl": ("413", "nl", "nl-NL", "Nederlands"), "ru": ("419", "ru", "ru-RU", "Русский"),
}


def _lang(lang: str):
    lang = (lang or "zh_TW").replace("-", "_")
    return _LANGS.get(lang) or _LANGS.get(lang.split("_")[0]) or _LANGS["en"]


def _lang_code(lang: str) -> Tuple[str, str]:
    """UI 語言 → (Windows 辨識語言代碼 hex, ISO 語言)。"""
    x = _lang(lang)
    return x[0], x[1]



# Windows 內建的 .NET System.Speech（每台 Windows 都有，不用另外裝、沒有授權問題）
_PS_SCRIPT = r"""
param([string]$wav, [string]$culture, [string]$words = "")
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech
$all = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers()
if ($wav -eq "LISTLANGS") { foreach ($x in $all) { Write-Output ("LANG:" + $x.Culture.Name) }; exit 0 }
$info = $all | Where-Object { $_.Culture.Name -eq $culture } | Select-Object -First 1
if (-not $info) { Write-Output "ERR:no_recognizer"; exit 2 }
function Read-Speech($list) {
  $r = New-Object System.Speech.Recognition.SpeechRecognitionEngine($info)
  try {
    $dict = New-Object System.Speech.Recognition.DictationGrammar
    if ($list) { $dict.Weight = 0.5 }
    $r.LoadGrammar($dict)
    if ($list) {
      # 語言包的名稱：Windows 的聽寫字典裡沒有，另外告訴它句子裡可能出現這些字（最多兩個）
      foreach ($shape in @("w", "dw", "wd", "dwd", "dwdw", "wdw", "dwdwd")) {
        $b = New-Object System.Speech.Recognition.GrammarBuilder
        $b.Culture = $info.Culture
        foreach ($c in $shape.ToCharArray()) {
          if ($c -eq "w") { $b.Append((New-Object System.Speech.Recognition.Choices(,$list))) } else { $b.AppendDictation() }
        }
        $r.LoadGrammar((New-Object System.Speech.Recognition.Grammar($b)))
      }
    }
    $r.SetInputToWaveFile($wav)
    $parts = @()
    while ($true) {
      try { $res = $r.Recognize() } catch { break }
      if ($res -eq $null) { break }
      $parts += $res.Text
    }
    return ($parts -join " ")
  } finally { $r.Dispose() }
}
$text = ""
if ($words -and (Test-Path -LiteralPath $words)) {
  $list = [string[]]@([IO.File]::ReadAllLines($words, [Text.Encoding]::UTF8) | Where-Object { $_ })
  try { $text = Read-Speech $list } catch { $text = "" }
}
if (-not $text) { $text = Read-Speech $null }      # 沒裝語言包，或加了名稱反而聽不出來
Write-Output ("OK:" + $text)
"""


def _script_path() -> str:
    from core.runtime_paths import user_data_root
    d = os.path.join(str(user_data_root()), "cache", "voice")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "recognize.ps1")
    want = _PS_SCRIPT.strip() + "\n"
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            if f.read() == want:
                return path
    except OSError:
        pass
    with open(path, "w", encoding="utf-8-sig") as f:      # 帶 BOM：Windows PowerShell 5.1 才認得中文
        f.write(want)
    return path


def _run_ps(args: List[str], timeout: float) -> Tuple[int, str]:
    import subprocess
    flags = 0x08000000 if os.name == "nt" else 0      # CREATE_NO_WINDOW：不跳黑色視窗
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-File", _script_path(), *args],
                       capture_output=True, timeout=timeout, creationflags=flags)
    out = r.stdout.decode("utf-8", errors="replace")
    return r.returncode, out


def local_languages() -> List[str]:
    """電腦上有的離線辨識語言（例如 zh-TW、en-US）。"""
    try:
        _rc, out = _run_ps(["LISTLANGS", "x"], 20)
        return [ln[5:].strip() for ln in out.splitlines() if ln.startswith("LANG:")]
    except Exception:
        return []


def transcribe_local(wav: bytes, lang: str = "zh_TW", timeout: float = 30.0) -> Dict[str, Any]:
    """Windows 內建離線辨識。聲音不離開電腦。回傳 {ok, text, engine, error}。"""
    culture = _lang(lang)[2]
    path = words = None
    try:
        fd, path = tempfile.mkstemp(prefix="syntra_voice_", suffix=".wav")
        with os.fdopen(fd, "wb") as f:
            f.write(wav)
        pack = speech_packs.installed(lang)
        if pack:                                            # 有裝語言包才加：名稱和它們念起來的寫法
            fd, words = tempfile.mkstemp(prefix="syntra_words_", suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("\n".join(dict.fromkeys([*speech_packs.terms(lang), *pack["fixes"]])))
        _rc, out = _run_ps([path, culture, words or ""], timeout)
        line = next((ln for ln in out.splitlines() if ln.startswith(("OK:", "ERR:"))), "")
        if line.startswith("ERR:no_recognizer"):
            return {"ok": False, "text": "", "engine": "local",
                    "error": "這台電腦沒有這個語言的離線語音辨識（Windows 設定 → 時間與語言 → 語音 可以加裝），"
                             "或到設定改用雲端辨識"}
        if line.startswith("OK:"):
            text = line[3:].strip()
            if culture[:2] in ("zh", "ja"):
                text = re.sub(r"(?<=[\u3000-\u9fff\uff00-\uffef]) (?=[\u3000-\u9fff\uff00-\uffef])", "", text)
            return {"ok": bool(text), "text": text, "engine": "local", "error": "" if text else "沒聽清楚，再說一次"}
        return {"ok": False, "text": "", "engine": "local", "error": "本機語音辨識沒有回應"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "text": "", "engine": "local", "error": f"本機語音辨識失敗：{e}"}
    finally:
        for x in (path, words):
            if x:
                try:
                    os.remove(x)
                except OSError:
                    pass


# ─────────── 繁簡：辨識模型常把中文寫成簡體，介面是繁體就轉成繁體（反之亦然） ───────────
_PROMPT_HINT = {"zh-TW": "以下是繁體中文（台灣）的句子，請用繁體字。", "zh-CN": "以下是简体中文的句子。"}
# Windows 是一個字一個字換：一個簡體字對到好幾個繁體字的，常見詞先換好
_TW_WORDS = {"然后": "然後", "之后": "之後", "以后": "以後", "最后": "最後", "后来": "後來", "后面": "後面",
             "背后": "背後", "前后": "前後", "老板": "老闆", "里面": "裡面", "这里": "這裡", "那里": "那裡",
             "哪里": "哪裡", "头发": "頭髮", "理发": "理髮", "干净": "乾淨", "干嘛": "幹嘛", "能干": "能幹",
             "面条": "麵條", "吃面": "吃麵", "只有": "只有", "一只": "一隻", "钟头": "鐘頭", "几点钟": "幾點鐘",
             "闹钟": "鬧鐘", "准备": "準備", "标准": "標準", "复制": "複製", "重复": "重複", "回复": "回覆",
             "台风": "颱風", "等于": "等於", "对于": "對於", "关于": "關於", "由于": "由於", "至于": "至於",
             "属于": "屬於", "位于": "位於", "于是": "於是", "终于": "終於", "在于": "在於", "表格": "表格", "制作": "製作", "制定": "制定", "系统": "系統", "关系": "關係"}
_CJK_PUNCT = {",": "，", "?": "？", "!": "！", ":": "：", ";": "；"}


def _lcmap(text: str, flag: int) -> str:
    try:
        f = ctypes.windll.kernel32.LCMapStringEx
        f.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPCWSTR, ctypes.c_int, wintypes.LPWSTR, ctypes.c_int,
                      ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        f.restype = ctypes.c_int
        n = f("zh-CN", flag, text, len(text), None, 0, None, None, None)
        if n <= 0:
            return text
        buf = ctypes.create_unicode_buffer(n + 1)
        f("zh-CN", flag, text, len(text), buf, n, None, None, None)
        return buf.value or text
    except Exception:
        return text


def _tidy(text: str) -> str:
    """辨識模型偶爾在句尾多吐一個沒關的括號（「幾度（」）。"""
    return (text or "").strip().rstrip("（(「『[").strip()


def fix_script(text: str, lang: str) -> str:
    """把辨識結果換成介面用的字體：zh_TW → 繁體、zh_CN → 簡體；中文句子裡的半形標點改全形。"""
    culture = _lang(lang)[2]
    if not text or culture[:2] != "zh":
        return text
    if culture == "zh-TW":
        for a, b in _TW_WORDS.items():
            text = text.replace(a, b)
        text = _lcmap(text, 0x04000000)       # LCMAP_TRADITIONAL_CHINESE（Windows 內建）
    else:
        text = _lcmap(text, 0x02000000)       # LCMAP_SIMPLIFIED_CHINESE
    return re.sub(r"(?<=[\u3400-\u9fff])[,?!:;](?=\s*[\u3400-\u9fff]|\s*$)",
                  lambda m: _CJK_PUNCT[m.group(0)], text)


# 雲端：只用使用者自己接的服務商；認得出的才用（不猜網址）
# 依速度排：Groq（約 1 秒）→ Mistral → OpenAI → Gemini（一般模型聽聲音，要 4～10 秒）
_CLOUD = (
    ("api.groq.com", "openai", "whisper-large-v3-turbo"),
    ("api.mistral.ai", "mistral", "voxtral-mini-latest"),
    ("api.openai.com", "openai", "gpt-4o-mini-transcribe"),
    ("generativelanguage.googleapis.com", "gemini", "gemini-2.5-flash"),
)
_NO_NEW_MODEL: Dict[str, float] = {}
_ORDER = {host: i for i, (host, _k, _m) in enumerate(_CLOUD)}


def cloud_candidates(api_manager) -> List[Dict[str, Any]]:
    out = []
    try:
        provs = api_manager.get_providers(mask_keys=False)
    except Exception:
        return out
    for p in provs:
        base = str(p.get("base_url") or "")
        key = str(p.get("api_key") or "")
        if not key or p.get("enabled") is False:
            continue
        for host, kind, model in _CLOUD:
            if host in base:
                mine = [str(m) for m in (p.get("models") or [])]
                if kind == "gemini":       # 用使用者自己清單裡的 flash 模型（便宜、聽得懂聲音）
                    model = next((m for m in mine if "flash" in m and "image" not in m and "tts" not in m),
                                 mine[0] if mine else model)
                elif kind == "mistral":   # 第 3 代才聽得懂名稱提示；帳號沒有的話會自動退回舊版
                    model = next((m for m in mine if "transcribe-3" in m), "voxtral-mini-transcribe-3")
                    if _NO_NEW_MODEL.get(key, 0) > time.time():
                        model = "voxtral-mini-latest"
                else:                     # 清單裡有語音辨識模型就用它
                    model = next((m for m in mine if "transcribe" in m or "whisper" in m or "voxtral" in m), model)
                out.append({"name": p.get("name") or host, "kind": kind, "base_url": base.rstrip("/"),
                            "key": key, "model": model, "host": host})
                break
    return sorted(out, key=lambda c: _ORDER.get(c["host"], 99))   # 同一家多把金鑰：失敗才換下一把


_client = None
_client_lock = threading.Lock()


def _http():
    """共用連線：不用每句話都重新做一次加密握手。不跟著轉址（避免金鑰被帶去別的地方）。"""
    global _client
    with _client_lock:
        if _client is None:
            import httpx
            _client = httpx.Client(follow_redirects=False)
        return _client


def _post(url: str, body: bytes, headers: Dict[str, str], timeout: float = 30.0) -> Tuple[int, bytes]:
    from core.egress_gateway import check_url
    # 只送到使用者自己接、而且認得的語音辨識服務商（_CLOUD 清單），跟一般呼叫模型一樣是使用者授權的連線；
    # 閘道「AI 工具只准 GET」那條是給 AI 自己上網用的，這裡只借它檢查網址本身（內網、雲端中繼資料、怪 IP）。
    from urllib.parse import urlparse
    if (urlparse(url).hostname or "") not in {h for h, _k, _m in _CLOUD}:
        return 0, b"not a known speech-to-text provider"
    d = check_url(url, method="GET", tool="voice_transcribe")
    if not getattr(d, "allowed", False):
        return 0, ("blocked by egress gateway: " + str(getattr(d, "reason", ""))).encode("utf-8", "replace")
    headers = dict(headers)
    headers.setdefault("User-Agent", "Syntra-Desktop/1.0")    # 沒帶的話 Groq 前面的防護會直接回 403
    headers.setdefault("Accept", "application/json")
    try:
        r = _http().post(url, content=body, headers=headers, timeout=timeout)
        return r.status_code, r.content
    except Exception as e:  # noqa: BLE001
        return 0, str(e).encode("utf-8", "replace")


def transcribe_cloud(wav: bytes, cand: Dict[str, Any], lang: str = "zh_TW", timeout: float = 20.0) -> Dict[str, Any]:
    _code, iso = _lang_code(lang)
    if cand["kind"] in ("openai", "mistral"):
        boundary = "----syntra" + os.urandom(8).hex()
        parts = []
        fields = [("model", cand["model"]), ("language", iso)]
        names = speech_packs.terms(lang)
        if cand["kind"] == "mistral":                       # 一個名稱一欄；舊版模型只收沒有空格的
            fields += [("context_bias", n) for n in names if "transcribe-3" in cand["model"] or " " not in n]
        if cand["kind"] == "openai":
            fields.append(("response_format", "json"))
            pack = speech_packs.installed(lang) or {}
            hint = pack.get("hint") or _PROMPT_HINT.get(_lang(lang)[2]) or ""
            hint = (hint + " " + "、".join(names[:24])).strip()   # Whisper 的提示最多約 224 個 token
            if hint:
                fields.append(("prompt", hint))     # Whisper 會照提示的字體寫（不給的話中文一律寫成簡體）
        for k, v in fields:
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="voice.wav"\r\n'
                     'Content-Type: audio/wav\r\n\r\n'.encode() + wav + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        status, raw = _post(cand["base_url"] + "/audio/transcriptions", b"".join(parts),
                            {"Authorization": "Bearer " + cand["key"],
                             "Content-Type": f"multipart/form-data; boundary={boundary}"}, timeout=timeout)
        if status in (400, 404) and cand["host"] == "api.openai.com" and cand["model"] != "whisper-1":
            return transcribe_cloud(wav, dict(cand, model="whisper-1"), lang)   # 舊帳號沒有新模型
        if status in (400, 402, 403, 404, 422, 429) and cand["kind"] == "mistral" and cand["model"] != "voxtral-mini-latest":
            _NO_NEW_MODEL[cand["key"]] = time.time() + 3600     # 免費帳號常不能用第 3 代：這一小時直接用舊版，不要每句都多等一次
            return transcribe_cloud(wav, dict(cand, model="voxtral-mini-latest"), lang, timeout)
        if status == 200:
            try:
                text = fix_script(_tidy(json.loads(raw.decode("utf-8")).get("text")), lang)
                return {"ok": bool(text), "text": text, "engine": f"cloud:{cand['name']}", "error": ""}
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "text": "", "engine": "cloud", "error": f"回應看不懂：{e}"}
        return {"ok": False, "text": "", "engine": "cloud", "error": f"{cand['name']} 語音辨識失敗（{status}）"}
    # Gemini：把聲音直接交給模型，請它只回逐字稿
    import base64
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/{cand['model']}:generateContent")
    lang_name = _lang(lang)[3]
    body = {"contents": [{"parts": [
        {"text": f"把這段語音逐字轉成文字（{lang_name}），只輸出逐字稿，不要加任何說明。"
                 "可能提到這些名稱（真的聽到才寫）：" + "、".join(speech_packs.terms(lang)[:40])},
        {"inline_data": {"mime_type": "audio/wav", "data": base64.b64encode(wav).decode("ascii")}}]}]}
    status, raw = _post(url, json.dumps(body).encode("utf-8"),
                        {"Content-Type": "application/json", "x-goog-api-key": cand["key"]}, timeout=timeout)
    if status == 200:
        try:
            d = json.loads(raw.decode("utf-8"))
            text = fix_script("".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"]).strip(), lang)
            return {"ok": bool(text), "text": text, "engine": f"cloud:{cand['name']}", "error": ""}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "text": "", "engine": "cloud", "error": f"回應看不懂：{e}"}
    return {"ok": False, "text": "", "engine": "cloud", "error": f"{cand['name']} 語音辨識失敗（{status}）"}


_HALLUCINATION = re.compile(
    r"^(謝謝(大家|您|你)?(的)?(觀看|收看|收聽|聆聽)|感謝(大家|您|你)?(的)?(觀看|收看|收聽)|(請)?(不吝|記得)?.{0,4}點[讚赞].{0,12}|"
    r".{0,6}訂閱.{0,8}頻道.{0,6}|字幕(由|製作|提供|志願者|by).{0,30}|.{0,10}Amara\.org.{0,10}|"
    r"thank(s| you) for watching|please subscribe.{0,20})[。.!！~～]*$", re.I)


def voiced_seconds(wav: bytes) -> float:
    """這段聲音裡有幾秒是人聲：人講話時聲帶會規律振動（每秒 80～400 次），鍵盤、風扇、敲擊聲不會。"""
    import numpy as np
    with wave.open(io.BytesIO(wav), "rb") as wf:
        rate = wf.getframerate()
        x = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").astype(np.float32)
    if not len(x):
        return 0.0
    from core.noise_filter import voiced_frames
    n = int(rate * 0.04)                                    # 太小聲的不算（遠處的人聲、底噪）
    top = max((float(np.sqrt((x[i:i + n] ** 2).mean())) for i in range(0, len(x), n)), default=0.0)
    return float(voiced_frames(x, rate, max(60.0, top * 0.08)).sum()) * 0.02


def transcribe(wav: bytes, engine: str = "local", lang: str = "zh_TW", api_manager=None,
               deadline_s: float = 35.0) -> Dict[str, Any]:
    """先確定錄到的是人聲才辨識：雜音送去辨識，模型會自己編出「謝謝」這種字。"""
    try:
        if voiced_seconds(wav) < 0.12:
            return {"ok": False, "text": "", "engine": "noise", "error": "沒聽到人聲，再說一次"}
    except Exception:
        pass                                                # 判斷不了就照常辨識
    r = _transcribe(wav, engine, lang, api_manager, deadline_s)
    if r.get("ok"):
        r["text"] = speech_packs.correct(str(r.get("text") or ""), lang)
    if r.get("ok") and (_HALLUCINATION.match(r["text"].strip()) or speech_packs.is_noise(r["text"], lang)):
        return {"ok": False, "text": "", "engine": "noise", "error": "沒聽清楚，再說一次"}
    return r


def _transcribe(wav: bytes, engine: str = "local", lang: str = "zh_TW", api_manager=None,
               deadline_s: float = 35.0) -> Dict[str, Any]:
    """engine：local（預設，聲音不離開電腦）／cloud（用使用者接的服務商）／auto（雲端優先、失敗改本機）。
    全部加起來最多 deadline_s 秒：一家沒回應就換下一家，時間到就改用本機辨識，不會一直轉圈。"""
    t0 = time.time()
    if engine in ("cloud", "auto") and api_manager is not None:
        errs = []
        for cand in cloud_candidates(api_manager):
            left = deadline_s - (time.time() - t0) - 3.0      # 留 3 秒給本機辨識當備援
            if left < 4.0:
                errs.append("雲端辨識太久沒回應")
                break
            try:
                r = transcribe_cloud(wav, cand, lang, timeout=min(20.0, left))
            except Exception as e:  # noqa: BLE001
                r = {"ok": False, "error": f"{cand['name']} 語音辨識失敗：{e}"}
            if r["ok"]:
                return r
            errs.append(r["error"])
        if engine == "auto":
            r = transcribe_local(wav, lang, timeout=max(5.0, deadline_s - (time.time() - t0)))
            if not r["ok"] and errs:
                r["error"] = r["error"] + "（雲端：" + "；".join(errs) + "）"
            return r
        if engine == "cloud":
            if not errs:
                return {"ok": False, "text": "", "engine": "cloud",
                        "error": "沒有接可以語音辨識的服務商（Groq、Mistral、OpenAI、Gemini），先改用本機辨識"} | \
                    {k: v for k, v in transcribe_local(wav, lang).items() if k in ("ok", "text")} | {"engine": "local"}
            return {"ok": False, "text": "", "engine": "cloud", "error": "；".join(errs)}
    return transcribe_local(wav, lang)


# ─────────────────────────── 講的話怎麼處理 ───────────────────────────

_STOP_WORDS = ("停", "停止", "停下來", "先停", "暫停", "取消", "別做了", "不要做了", "stop", "cancel")


def classify(text: str, agent_busy: bool) -> Tuple[str, str]:
    """('stop', '') 停下正在做的那一輪；('steer', 文字) 做到一半改方向；('send', 文字) 當新指令送出；('empty','')。"""
    t = (text or "").strip().strip("。.!！?？,，")
    if not t:
        return "empty", ""
    low = t.lower()
    if agent_busy and (low in _STOP_WORDS or any(low == w or low.startswith(w + " ") for w in _STOP_WORDS)):
        return "stop", ""
    if agent_busy:
        return "steer", t
    return "send", t
