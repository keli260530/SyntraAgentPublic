"""產生 14 個辨識語言包（speech_packs/syntra-dlc-speech-<語言>.json）與程式內建的指紋清單。

改內容後：把該語言的 VERSION 加一，再執行 python scripts/build_speech_packs.py。
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core.speech_packs import LANGS, file_name, parse  # noqa: E402

VERSION = {k: "1.0.0" for k in LANGS}

# 各語言共用：拼錯的名稱（這些寫法本身幾乎不會是使用者真正要說的字）
_COMMON = {
    "Cintra": "Syntra", "Sintra": "Syntra", "Syntre": "Syntra", "Sintre": "Syntra", "Cyntra": "Syntra",
    "Geminon": "Gemini", "Jeminai": "Gemini", "Geminai": "Gemini", "Jemini": "Gemini", "Gemynon": "Gemini",
    "Chat GPT": "ChatGPT", "Chat G P T": "ChatGPT", "ChatGBT": "ChatGPT", "Chat GBT": "ChatGPT", "ChatJPT": "ChatGPT",
    "Deep Seek": "DeepSeek", "DeepSeq": "DeepSeek", "Deepsik": "DeepSeek", "Open AI": "OpenAI", "O Lama": "Ollama",
    "Power Point": "PowerPoint", "You Tube": "YouTube", "Git Hub": "GitHub",
}
_APPS = ["Word", "Outlook", "Teams", "Notepad", "Windows", "Telegram", "LINE", "Spotify", "Steam", "VS Code",
         "Python", "PDF", "Wi-Fi", "API"]

DATA = {
    "zh_TW": {
        "hint": "以下是台灣使用者對電腦助理說的話，可能提到 Gemini、Claude、Syntra 等名稱，請用繁體字，名稱保留英文。",
        "terms": ["代理", "排程", "截圖", "記事本", "小算盤", "檔案總管", "資料夾", "試算表", "簡報", "行事曆", "隨身碟",
                  "瀏覽器", "剪貼簿", "工作管理員", "控制台", "解除安裝", "藍牙", "雲端硬碟"],
        "fixes": {"傑米奈": "Gemini", "傑米尼": "Gemini", "杰米奈": "Gemini", "杰米尼": "Gemini", "潔米尼": "Gemini", "姐米奈": "Gemini", "界面奈": "Gemini",
                  "雙子星AI": "Gemini", "克勞德": "Claude", "克拉多": "Claude", "你是Cloud": "你是Claude",
                  "你是 Cloud": "你是 Claude", "用Cloud模型": "用Claude模型", "辛特拉": "Syntra", "新傳AI": "Syntra",
                  "深度求索": "DeepSeek", "查GPT": "ChatGPT", "恰GPT": "ChatGPT", "米斯特拉": "Mistral",
                  "記事簿程式": "記事本", "屏幕截图": "螢幕截圖", "屏幕": "螢幕", "鼠標": "滑鼠", "軟件": "軟體",
                  "藍芽": "藍牙", "U盤": "隨身碟"},
        "noise": ["謝謝大家", "謝謝觀看", "謝謝收看", "請不吝點贊訂閱轉發打賞支持明鏡與點點欄目", "字幕由Amara.org社群提供",
                  "我們下次再見", "下集再見"]},
    "zh_CN": {
        "hint": "以下是用户对电脑助手说的话，可能提到 Gemini、Claude、Syntra 等名称，请用简体字，名称保留英文。",
        "terms": ["代理", "定时任务", "截图", "记事本", "计算器", "文件资源管理器", "文件夹", "表格", "幻灯片", "日历", "U盘",
                  "浏览器", "剪贴板", "任务管理器", "控制面板", "卸载", "蓝牙", "网盘"],
        "fixes": {"杰米奈": "Gemini", "杰米尼": "Gemini", "洁米尼": "Gemini", "克劳德": "Claude", "克拉多": "Claude",
                  "你是Cloud": "你是Claude", "你是 Cloud": "你是 Claude", "用Cloud模型": "用Claude模型",
                  "辛特拉": "Syntra", "深度求索": "DeepSeek", "查GPT": "ChatGPT", "米斯特拉": "Mistral",
                  "剪切板": "剪贴板", "蓝芽": "蓝牙"},
        "noise": ["谢谢大家", "谢谢观看", "谢谢收看", "请不吝点赞订阅转发打赏支持明镜与点点栏目", "字幕由Amara.org社区提供", "我们下期再见"]},
    "en": {
        "hint": "A user is talking to a computer assistant and may mention Gemini, Claude, Syntra or DeepSeek.",
        "terms": ["agent", "screenshot", "Notepad", "File Explorer", "spreadsheet", "slides", "Task Manager",
                  "clipboard", "Bluetooth", "uninstall"],
        "fixes": {"are you Cloud": "are you Claude", "ask Cloud to": "ask Claude to", "Claude A I": "Claude AI",
                  "Jim and I model": "Gemini model", "Miss Trial": "Mistral", "note pad": "Notepad",
                  "blue tooth": "Bluetooth", "screen shot": "screenshot"},
        "noise": ["Thanks for watching", "Thank you for watching", "Please subscribe", "Subtitles by the Amara.org community",
                  "Thank you very much for watching"]},
    "en_GB": {
        "hint": "A British user is talking to a computer assistant and may mention Gemini, Claude, Syntra or DeepSeek. "
                "Use British spelling.",
        "terms": ["agent", "screenshot", "Notepad", "File Explorer", "spreadsheet", "slides", "Task Manager",
                  "clipboard", "Bluetooth", "uninstall", "diary", "colour", "organise", "favourite"],
        "fixes": {"are you Cloud": "are you Claude", "ask Cloud to": "ask Claude to", "Miss Trial": "Mistral",
                  "note pad": "Notepad", "blue tooth": "Bluetooth", "screen shot": "screenshot", "color": "colour",
                  "colors": "colours", "favorite": "favourite", "favorites": "favourites", "organize": "organise",
                  "organized": "organised"},
        "noise": ["Thanks for watching", "Thank you for watching", "Please subscribe",
                  "Subtitles by the Amara.org community"]},
    "en_AU": {
        "hint": "An Australian user is talking to a computer assistant and may mention Gemini, Claude, Syntra or DeepSeek. "
                "Use Australian spelling.",
        "terms": ["agent", "screenshot", "Notepad", "File Explorer", "spreadsheet", "slides", "Task Manager",
                  "clipboard", "Bluetooth", "uninstall", "arvo", "colour", "organise", "favourite"],
        "fixes": {"are you Cloud": "are you Claude", "ask Cloud to": "ask Claude to", "Miss Trial": "Mistral",
                  "note pad": "Notepad", "blue tooth": "Bluetooth", "screen shot": "screenshot", "this avo": "this arvo",
                  "color": "colour", "colors": "colours", "favorite": "favourite", "favorites": "favourites",
                  "organize": "organise", "organized": "organised"},
        "noise": ["Thanks for watching", "Thank you for watching", "Please subscribe",
                  "Subtitles by the Amara.org community"]},
    "ja": {
        "hint": "パソコンのアシスタントへの話しかけです。Gemini、Claude、Syntra などの名前が出ることがあります。名前は英字で書きます。",
        "terms": ["エージェント", "スケジュール", "スクリーンショット", "メモ帳", "電卓", "エクスプローラー", "フォルダー",
                  "表計算", "スライド", "カレンダー", "ブラウザー", "クリップボード", "タスクマネージャー", "アンインストール"],
        "fixes": {"ジェミニ": "Gemini", "ジェミナイ": "Gemini", "クロード": "Claude", "シントラ": "Syntra",
                  "チャットGPT": "ChatGPT", "チャットジーピーティー": "ChatGPT", "ディープシーク": "DeepSeek",
                  "ミストラル": "Mistral", "グロック": "Grok", "オープンAI": "OpenAI", "ユーチューブ": "YouTube",
                  "ディスコード": "Discord", "ギットハブ": "GitHub", "パワーポイント": "PowerPoint", "エクセル": "Excel"},
        "noise": ["ご視聴ありがとうございました", "ご視聴ありがとうございます", "チャンネル登録お願いします",
                  "チャンネル登録をお願いいたします", "最後までご視聴いただきありがとうございます"]},
    "ko": {
        "hint": "컴퓨터 도우미에게 하는 말입니다. Gemini, Claude, Syntra 같은 이름이 나올 수 있으며 이름은 영어로 적습니다.",
        "terms": ["에이전트", "예약 작업", "스크린샷", "메모장", "계산기", "파일 탐색기", "폴더", "스프레드시트", "슬라이드",
                  "캘린더", "브라우저", "클립보드", "작업 관리자", "블루투스"],
        "fixes": {"제미나이": "Gemini", "제미니": "Gemini", "재미나이": "Gemini", "클로드": "Claude", "신트라": "Syntra",
                  "챗GPT": "ChatGPT", "챗지피티": "ChatGPT", "딥시크": "DeepSeek", "미스트랄": "Mistral", "그록": "Grok",
                  "오픈AI": "OpenAI", "유튜브": "YouTube", "디스코드": "Discord", "깃허브": "GitHub",
                  "파워포인트": "PowerPoint", "엑셀": "Excel"},
        "noise": ["시청해주셔서 감사합니다", "시청해 주셔서 감사합니다", "구독과 좋아요 부탁드립니다", "다음 영상에서 만나요",
                  "MBC 뉴스 이덕영입니다"]},
    "de": {
        "hint": "Jemand spricht mit einem Computer-Assistenten und erwähnt vielleicht Gemini, Claude, Syntra oder DeepSeek.",
        "terms": ["Agent", "Zeitplan", "Bildschirmfoto", "Editor", "Taschenrechner", "Datei-Explorer", "Ordner", "Tabelle",
                  "Folien", "Kalender", "Browser", "Zwischenablage", "Task-Manager", "Bluetooth"],
        "fixes": {"bist du Klot": "bist du Claude", "bist du Cloud": "bist du Claude", "bist du Klaut": "bist du Claude",
                  "Zintra": "Syntra", "Züntra": "Syntra", "Dschemini": "Gemini", "Tschemini": "Gemini",
                  "Tief Seek": "DeepSeek", "Dipsik": "DeepSeek"},
        "noise": ["Untertitel im Auftrag des ZDF für funk, 2017", "Untertitel der Amara.org-Community",
                  "Vielen Dank fürs Zuschauen", "Danke fürs Zuschauen"]},
    "fr": {
        "hint": "Quelqu'un parle à un assistant informatique et peut mentionner Gemini, Claude, Syntra ou DeepSeek.",
        "terms": ["agent", "planification", "capture d'écran", "Bloc-notes", "calculatrice", "Explorateur de fichiers",
                  "dossier", "tableur", "diapositives", "calendrier", "navigateur", "presse-papiers",
                  "Gestionnaire des tâches", "Bluetooth"],
        "fixes": {"es-tu Clode": "es-tu Claude", "es-tu Cloud": "es-tu Claude", "Saintra": "Syntra", "Cinetra": "Syntra",
                  "Géminy": "Gemini", "Gémini": "Gemini", "Djemini": "Gemini", "J'ai mini": "Gemini",
                  "Dip Sic": "DeepSeek", "Dipsic": "DeepSeek"},
        "noise": ["Sous-titres réalisés par la communauté d'Amara.org", "Sous-titrage Société Radio-Canada",
                  "Merci d'avoir regardé cette vidéo", "Merci d'avoir regardé", "Sous-titrage ST' 501"]},
    "es": {
        "hint": "Alguien habla con un asistente de ordenador y puede mencionar Gemini, Claude, Syntra o DeepSeek.",
        "terms": ["agente", "programación", "captura de pantalla", "Bloc de notas", "calculadora", "Explorador de archivos",
                  "carpeta", "hoja de cálculo", "diapositivas", "calendario", "navegador", "portapapeles",
                  "Administrador de tareas", "Bluetooth"],
        "fixes": {"eres Clot": "eres Claude", "eres Cloud": "eres Claude", "eres Clod": "eres Claude",
                  "Géminis de Google": "Gemini de Google", "Yemini": "Gemini", "Yéminai": "Gemini",
                  "Dipsic": "DeepSeek", "Dip Sik": "DeepSeek"},
        "noise": ["Subtítulos realizados por la comunidad de Amara.org", "Gracias por ver el video", "Gracias por ver el vídeo",
                  "¡Suscríbete al canal!", "Suscríbete"]},
    "pt": {
        "hint": "Alguém fala com um assistente de computador e pode mencionar Gemini, Claude, Syntra ou DeepSeek.",
        "terms": ["agente", "agendamento", "captura de tela", "Bloco de Notas", "calculadora", "Explorador de Arquivos",
                  "pasta", "planilha", "slides", "calendário", "navegador", "área de transferência",
                  "Gerenciador de Tarefas", "Bluetooth"],
        "fixes": {"você é o Cloud": "você é o Claude", "você é o Clode": "você é o Claude", "Gêmini": "Gemini",
                  "Jêmini": "Gemini", "Dipsique": "DeepSeek", "Dip Sique": "DeepSeek"},
        "noise": ["Legendas pela comunidade Amara.org", "Obrigado por assistir", "Inscreva-se no canal",
                  "Legenda Adriana Zanotto"]},
    "it": {
        "hint": "Qualcuno parla con un assistente per computer e può nominare Gemini, Claude, Syntra o DeepSeek.",
        "terms": ["agente", "pianificazione", "schermata", "Blocco note", "calcolatrice", "Esplora file", "cartella",
                  "foglio di calcolo", "diapositive", "calendario", "browser", "appunti", "Gestione attività", "Bluetooth"],
        "fixes": {"sei Clod": "sei Claude", "sei Cloud": "sei Claude", "sei Clode": "sei Claude", "Gemignai": "Gemini",
                  "Dipsic": "DeepSeek", "Dip Sick": "DeepSeek"},
        "noise": ["Sottotitoli creati dalla comunità Amara.org", "Sottotitoli e revisione a cura di QTSS",
                  "Grazie per aver guardato il video", "Iscriviti al canale"]},
    "nl": {
        "hint": "Iemand praat met een computerassistent en noemt misschien Gemini, Claude, Syntra of DeepSeek.",
        "terms": ["agent", "planning", "schermafbeelding", "Kladblok", "rekenmachine", "Verkenner", "map", "spreadsheet",
                  "dia's", "agenda", "browser", "klembord", "Taakbeheer", "Bluetooth"],
        "fixes": {"ben jij Cloud": "ben jij Claude", "ben je Cloud": "ben je Claude", "ben jij Klote": "ben jij Claude",
                  "Zintra": "Syntra", "Dipsiek": "DeepSeek", "Diep Seek": "DeepSeek"},
        "noise": ["Ondertitels ingediend door de Amara.org gemeenschap", "Bedankt voor het kijken",
                  "TV GELDERLAND 2021", "Ondertiteld door de Amara.org gemeenschap"]},
    "ru": {
        "hint": "Пользователь говорит с компьютерным помощником и может назвать Gemini, Claude, Syntra или DeepSeek. "
                "Названия пишите латиницей.",
        "terms": ["агент", "расписание", "снимок экрана", "Блокнот", "калькулятор", "Проводник", "папка", "таблица",
                  "слайды", "календарь", "браузер", "буфер обмена", "Диспетчер задач", "Bluetooth"],
        "fixes": {"Джемини": "Gemini", "Джеминай": "Gemini", "Гемини": "Gemini", "Клод": "Claude", "Синтра": "Syntra",
                  "Чат GPT": "ChatGPT", "ЧатГПТ": "ChatGPT", "Чат ГПТ": "ChatGPT", "Дипсик": "DeepSeek",
                  "Мистраль": "Mistral", "Ютуб": "YouTube", "Дискорд": "Discord", "Гитхаб": "GitHub", "Эксель": "Excel",
                  "Пауэрпойнт": "PowerPoint"},
        "noise": ["Продолжение следует...", "Субтитры сделал DimaTorzok", "Субтитры создавал DimaTorzok",
                  "Спасибо за просмотр", "Редактор субтитров А.Семкин Корректор А.Егорова"]},
}


def main() -> None:
    out = ROOT / "speech_packs"
    out.mkdir(exist_ok=True)
    packs = {}
    for lang, name in LANGS.items():
        d = DATA[lang]
        doc = {"kind": "syntra_speech_pack", "id": f"syntra.dlc.speech.{lang}", "lang": lang, "name": name,
               "version": VERSION[lang], "free": True, "hint": d["hint"], "terms": d["terms"] + _APPS,
               "fixes": {**_COMMON, **d["fixes"]}, "noise": d["noise"]}
        raw = (json.dumps(doc, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
        parse(raw, lang)
        (out / file_name(lang)).write_bytes(raw)
        packs[lang] = {"version": VERSION[lang], "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}
    (ROOT / "core" / "speech_packs_index.json").write_bytes(
        (json.dumps({"packs": packs}, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    print(len(packs), "packs", sum(p["size"] for p in packs.values()), "bytes")


if __name__ == "__main__":
    main()
