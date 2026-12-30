"""即時語音對話的核心（沒有介面）：邊想邊念、開口就能打斷。

- SentenceStream：模型一個字一個字吐出來時，湊滿一句就交出去念（不用等整段回答寫完）。
- Speaker：常駐一個 Windows 內建語音（System.Speech）程序把句子轉成聲音檔，另一條執行緒依序播放；
  下一句在播上一句時就先合成好，所以句子之間幾乎沒有停頓。隨時 stop() 立刻安靜。
- EchoGate：念的時候麥克風一定會收到喇叭的聲音。Speaker 知道自己正在播什麼、每 0.1 秒多大聲，
  EchoGate 先量出「喇叭 → 麥克風」的回音比例，只有麥克風明顯比回音大、而且持續 0.3 秒，才算是使用者開口插嘴。
  戴耳機時回音幾乎是 0，一開口就會被聽到；用喇叭時也不會把自己念的話當成使用者在講。

全部只用 Windows 內建功能＋Python 標準函式庫，沒有新的套件、沒有授權問題；聲音檔播完就刪。
"""
from __future__ import annotations

import base64
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import wave
from typing import Callable, List, Optional, Tuple

from core import voice_input

# ─────────────────────────── 句子切分 ───────────────────────────

_SENT_END = re.compile(r"([。！？!?；;…]+|\.(?=\s)|\n+)")
_CLAUSE_END = re.compile(r"([。！？!?；;…，、：]+|[.,:](?=\s)|\n+)")


class SentenceStream:
    """餵進串流文字，吐出可以念的完整句子（程式碼區塊整段跳過）。"""

    def __init__(self, min_chars: int = 6, max_chars: int = 160, quick_start: bool = False):
        """quick_start：第一段講到逗號就先交出去（通話時早一點開口），之後照整句切，語氣才自然。"""
        self.buf = ""
        self.quick_start = quick_start
        self.min_chars, self.max_chars = min_chars, max_chars
        self.spoken_any = False

    def feed(self, chunk: str) -> List[str]:
        self.buf += chunk or ""
        out: List[str] = []
        while True:
            if self.buf.count("```") % 2 == 1:      # 程式碼區塊還沒結束：等它寫完
                break
            if "```" in self.buf:                  # 寫完的程式碼區塊整段不念
                self.buf = re.sub(r"```[\s\S]*?```", "\n", self.buf)
            m = None
            for mm in (_CLAUSE_END if self.quick_start and not self.spoken_any and not out else _SENT_END).finditer(self.buf):
                if len(self.buf[: mm.end()].strip()) >= self.min_chars:
                    m = mm
                    break
            if m is None:
                if len(self.buf) >= self.max_chars:      # 一直沒有標點：在逗號或空白處切
                    cut = max(self.buf.rfind(c, 0, self.max_chars) for c in "，,、 ")
                    cut = cut + 1 if cut > self.max_chars // 3 else self.max_chars
                    out.append(self.buf[:cut])
                    self.buf = self.buf[cut:]
                    continue
                break
            out.append(self.buf[: m.end()])
            self.buf = self.buf[m.end():]
        return self._clean(out)

    def flush(self) -> List[str]:
        rest, self.buf = self.buf, ""
        return self._clean([rest])

    def _clean(self, parts: List[str]) -> List[str]:
        out = _clean_parts(parts)
        if out:
            self.spoken_any = True
        return out


def _speakable_piece(text: str) -> str:
    """把一句話整理成適合念的樣子（沿用介面那邊的規則，但不截斷）。"""
    try:
        from ui.voice_ui import speakable
        return speakable(text, limit=10_000)
    except Exception:
        return re.sub(r"[`*_#>|]+", "", text or "").strip()


def _clean_parts(parts: List[str]) -> List[str]:
    out = []
    for p in parts:
        t = _speakable_piece(p)
        if t and re.search(r"[\w\u3400-\u9fff]", t):
            out.append(t)
    return out



# ─────────────────────────── 合成＋播放 ───────────────────────────

_SYNTH_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech
$c = $env:SYNTRA_SAY_CULTURE
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$v = $s.GetInstalledVoices() | ? { $_.Enabled -and $_.VoiceInfo.Culture.Name -eq $c } | select -First 1
if (-not $v) { $v = $s.GetInstalledVoices() | ? { $_.Enabled -and $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq $c.Substring(0,2) } | select -First 1 }
if (-not $v -and @('zh','ja','ko') -notcontains $c.Substring(0,2)) { $v = $s.GetInstalledVoices() | ? { $_.Enabled -and $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq 'en' } | select -First 1 }
if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
[Console]::Out.WriteLine('READY'); [Console]::Out.Flush()
while ($true) {
  $line = [Console]::In.ReadLine()
  if ($line -eq $null) { break }
  $parts = $line.Split("`t")
  if ($parts.Length -lt 2) { continue }
  try {
    $f = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($parts[0]))
    $t = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($parts[1]))
    $s.SetOutputToWaveFile($f, $fmt); $s.Speak($t); $s.SetOutputToNull()
    [Console]::Out.WriteLine('OK')
  } catch { [Console]::Out.WriteLine('ERR') }
  [Console]::Out.Flush()
}
$s.Dispose()
"""

BIN_S = 0.1          # 回音參考的時間格（0.1 秒一格）


def wav_levels(path: str) -> Tuple[List[float], float]:
    """聲音檔每 0.1 秒的音量＋總長度（秒）。"""
    with wave.open(path, "rb") as wf:
        rate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
    step = int(rate * BIN_S) * 2
    lv = [voice_input.level_of(frames[i:i + step]) for i in range(0, len(frames), step)]
    return lv, len(frames) / 2 / max(1, rate)


class _Synth:
    """常駐的 PowerShell 語音合成程序（省掉每句都重開 PowerShell 的 1 秒）。"""

    def __init__(self, culture: str):
        env = dict(os.environ, SYNTRA_SAY_CULTURE=culture)
        self.p = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SYNTH_PS],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  env=env, text=True, encoding="utf-8", errors="replace",
                                  creationflags=0x08000000 if os.name == "nt" else 0)
        self.culture = culture
        self.ready = self._readline(15.0) == "READY"

    def _readline(self, timeout: float) -> str:
        box: List[str] = []
        th = threading.Thread(target=lambda: box.append(self.p.stdout.readline()), daemon=True)
        th.start()
        th.join(timeout)
        return box[0].strip() if box else ""

    def synth(self, text: str, timeout: float = 30.0) -> Optional[str]:
        if not self.alive():
            return None
        fd, path = tempfile.mkstemp(prefix="syntra_tts_", suffix=".wav")
        os.close(fd)
        try:
            # 路徑也用 base64：Windows 帳號名稱是中文時，暫存路徑直接送過去會變亂碼、整段念不出來
            self.p.stdin.write("\t".join(base64.b64encode(x.encode("utf-8")).decode("ascii") for x in (path, text)) + "\n")
            self.p.stdin.flush()
        except Exception:
            _rm(path)
            return None
        ans = self._readline(timeout)
        if ans == "OK" and os.path.getsize(path) > 100:
            return path
        if not ans:
            self.close()                # 逾時：晚到的回覆會被當成下一句的，整個換新的程序
        _rm(path)
        return None

    def alive(self) -> bool:
        return self.p is not None and self.p.poll() is None

    def close(self) -> None:
        try:
            if self.alive():
                self.p.stdin.close()
                self.p.wait(timeout=2)
        except Exception:
            pass
        try:
            if self.alive():
                self.p.kill()
        except Exception:
            pass


def _rm(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _play_async(path: Optional[str]) -> None:
    import winsound
    if path is None:
        winsound.PlaySound(None, 0)
    else:
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)


_WARM = -1


class Speaker:
    """依序念句子：say(句子) 可以一直丟；stop() 立刻安靜並清掉還沒念的。"""

    def __init__(self, culture: str = "zh-TW", on_state: Optional[Callable[[bool], None]] = None,
                 synth_factory=None, player=None):
        self.culture = culture
        self.on_state = on_state                    # True＝開始出聲、False＝全部念完／被停
        self._synth_factory = synth_factory or _Synth
        self._play = player or _play_async
        self._synth: Optional[_Synth] = None
        self._texts: "queue.Queue[Optional[Tuple[int, str]]]" = queue.Queue()
        self._wavs: "queue.Queue[Optional[Tuple[int, str]]]" = queue.Queue()
        self._gen = 0                               # stop() 一次加 1：舊的句子全部作廢
        self._stop_evt = threading.Event()
        self._lock = threading.Lock()
        self._now: Optional[Tuple[float, List[float], float]] = None   # (開始時間, 每 0.1 秒音量, 長度)
        self._pending = 0
        self.speaking = False
        self._closed = False
        threading.Thread(target=self._synth_loop, name="Syntra-TTS", daemon=True).start()
        threading.Thread(target=self._play_loop, name="Syntra-TTSPlay", daemon=True).start()

    # ── 對外 ──
    def say(self, text: str) -> None:
        text = (text or "").strip()
        if not text or self._closed:
            return
        with self._lock:
            self._pending += 1
        self._texts.put((self._gen, text))

    def warm(self) -> None:
        """先把合成程序開好（通話一開始就做，第一句才不用等它啟動）。"""
        self._texts.put((_WARM, ""))

    def stop(self) -> None:
        with self._lock:
            self._gen += 1
            self._pending = 0
            self._now = None                        # 已經沒聲音了：不然 EchoGate 還以為喇叭在響，把使用者的話當回音
        self._stop_evt.set()
        try:
            self._play(None)
        except Exception:
            pass
        self._set_speaking(False)

    def busy(self) -> bool:
        with self._lock:
            return self._pending > 0 or self.speaking

    def ref_level(self, at: Optional[float] = None, window: float = 0.45) -> float:
        """喇叭在 at 之前 window 秒內最大的音量（給 EchoGate 用；沒在念就是 0）。"""
        now = self._now
        if now is None:
            return 0.0
        t0, lv, dur = now
        at = time.time() if at is None else at
        a, b = at - window - t0, at - t0
        if b < 0 or a > dur + 0.3:
            return 0.0
        i0, i1 = max(0, int(a / BIN_S)), min(len(lv), int(b / BIN_S) + 1)
        return max(lv[i0:i1], default=0.0)

    def close(self) -> None:
        self._closed = True
        self.stop()
        self._texts.put(None)
        self._wavs.put(None)
        if self._synth is not None:
            self._synth.close()

    # ── 內部 ──
    def _set_speaking(self, on: bool) -> None:
        if on == self.speaking:
            return
        self.speaking = on
        if self.on_state:
            try:
                self.on_state(on)
            except Exception:
                pass

    def _synth_loop(self) -> None:
        while True:
            item = self._texts.get()
            if item is None:
                return
            gen, text = item
            if gen != self._gen and gen != _WARM:
                continue
            if self._synth is None or not self._synth.alive():
                try:
                    self._synth = self._synth_factory(self.culture)
                except Exception:
                    self._synth = None
            if gen == _WARM:
                continue
            path = self._synth.synth(text) if self._synth is not None else None
            if gen != self._gen:
                if path is not None:
                    _rm(path)
                continue
            if path is None:
                self._done_one()
                continue
            self._wavs.put((gen, path))

    def _done_one(self) -> None:
        with self._lock:
            self._pending = max(0, self._pending - 1)
            idle = self._pending == 0
        if idle:
            self._now = None
            self._set_speaking(False)

    def _play_loop(self) -> None:
        while True:
            item = self._wavs.get()
            if item is None:
                return
            gen, path = item
            if gen != self._gen:
                _rm(path)
                continue
            try:
                lv, dur = wav_levels(path)
            except Exception:
                _rm(path)
                self._done_one()
                continue
            with self._lock:
                if gen != self._gen:                # 量音量的時候剛好被按停
                    live = False
                else:
                    live = True
                    self._stop_evt.clear()
                    self._now = (time.time(), lv, dur)
            if not live:
                _rm(path)
                continue
            self._set_speaking(True)
            try:
                self._play(path)
            except Exception:
                pass
            end = time.time() + dur
            while time.time() < end and not self._stop_evt.is_set() and gen == self._gen:
                time.sleep(0.02)
            if gen != self._gen:                    # stop() 剛好卡在開始播的那一瞬間：再停一次，狀態也收回來
                try:
                    self._play(None)
                except Exception:
                    pass
                self._set_speaking(False)
            time.sleep(0.05)
            _rm(path)
            if gen == self._gen:
                self._done_one()


# ─────────────────────────── 開口打斷（扣掉回音） ───────────────────────────

class EchoGate:
    """給 Recorder 的 gate：念回答的時候，只有麥克風明顯比喇叭回音大才算使用者在講話。

    gate(音量, 時間) 回傳 None＝喇叭沒在出聲（照一般門檻）；True／False＝是不是使用者開口。
    """

    def __init__(self, speaker: Speaker, need_chunks: int = 3, margin: float = 2.5):
        self.speaker = speaker
        self.need, self.margin = need_chunks, margin
        self.ratios: List[float] = []      # 麥克風音量／喇叭音量（量回音有多大）
        self.noise = 0.004
        self.hits = 0

    def echo_ratio(self) -> float:
        if len(self.ratios) < 4:
            return 1.0                      # 還沒量好：先保守，假設回音跟喇叭一樣大
        r = sorted(self.ratios)[len(self.ratios) // 2]
        return min(3.0, max(0.03, r))

    def __call__(self, level: float, now: float) -> Optional[bool]:
        ref = self.speaker.ref_level(now)
        if ref < 0.004:
            self.hits = 0
            self.noise = 0.9 * self.noise + 0.1 * min(level, 0.05)
            return None
        g = self.echo_ratio()
        expect = g * ref
        if level <= expect * self.margin + self.noise * 2:
            # 看起來只是回音：拿來修正回音比例（只取沒被判成講話的那些）
            if ref > 0.01:
                self.ratios.append(level / ref)
                self.ratios = self.ratios[-40:]
            self.hits = 0
            return False
        self.hits += 1
        return self.hits >= self.need
