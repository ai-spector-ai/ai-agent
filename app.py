import os
import re
import json
import uuid
import ctypes
import asyncio
import base64
import tempfile
import subprocess
import webbrowser
import urllib.parse
from datetime import datetime
import requests
import gradio as gr
import speech_recognition as sr
import edge_tts
from PIL import Image, ImageGrab
from io import BytesIO
from pypdf import PdfReader
from docx import Document
from ddgs import DDGS

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(BASE_DIR, "api_key.txt")
CHATS_FILE = os.path.join(BASE_DIR, "chats_db.json")
DOWNLOADS_DIR = os.path.join(os.path.expanduser("~"), "Downloads")

GROQ_URL = "https://" + "api." + "groq.com" + "/openai/v1/chat/completions"
GROQ_MODEL = "llama-3.3-70b-versatile"
OLLAMA_URL = "http://localhost:11434/api/chat"
OLLAMA_VISION_MODEL = "qwen2.5vl:3b"
VOICE_NAME = "ru-RU-DmitryNeural"
LOCAL_EDIT_PIPE = None

def get_groq_key():
    if os.path.exists(KEY_FILE):
        try:
            with open(KEY_FILE, "r", encoding="utf-8") as f:
                return f.read().strip()
        except Exception:
            pass
    return os.environ.get("GROQ_API_KEY", "").strip()

def load_chats():
    if os.path.exists(CHATS_FILE):
        try:
            with open(CHATS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and data:
                    return data
        except Exception:
            pass
    first_id = str(uuid.uuid4())[:8]
    return {first_id: {"title": "Новый диалог", "messages": []}}

def save_chats(chats_db):
    try:
        with open(CHATS_FILE, "w", encoding="utf-8") as f:
            json.dump(chats_db, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def speech_to_text(audio_path):
    recognizer = sr.Recognizer()
    try:
        with sr.AudioFile(audio_path) as source:
            audio_data = recognizer.record(source)
        return recognizer.recognize_google(audio_data, language="ru-RU")
    except sr.UnknownValueError:
        return ""
    except Exception as e:
        return f"[Ошибка распознавания речи: {e}]"

def text_to_speech(text):
    clean_text = re.sub(r'[*#`_\[\]]', '', text)
    clean_text = re.sub(r'https?://\S+', 'ссылка на экране', clean_text).strip()
    if not clean_text:
        return None
    temp_audio = os.path.join(tempfile.gettempdir(), f"tts_{os.urandom(4).hex()}.mp3")

    async def _save_tts():
        communicate = edge_tts.Communicate(clean_text[:1500], VOICE_NAME)
        await communicate.save(temp_audio)

    try:
        asyncio.run(_save_tts())
        return temp_audio
    except Exception:
        return None

def fetch_page_snippet(url):
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        r = requests.get(url, headers=headers, timeout=4)
        r.raise_for_status()
        text = re.sub(r'<(script|style).*?>.*?</\1>', ' ', r.text, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r'<[^>]+>', ' ', text)
        text = re.sub(r'\s+', ' ', text).strip()
        return text[:2500]
    except Exception:
        return ""

def search_web(query):
    now = datetime.now()
    clean_q = re.sub(r'^(найди|поищи|узнай|посмотри|загугли)\s+(в\s+интернете|в\s+сети|в\s+браузере)?\s*', '', query, flags=re.IGNORECASE).strip()
    date_words = ("погода", "курс", "доллар", "евро", "новости сегодня", "сегодня")
    search_query = f"{clean_q} {now.strftime('%d.%m.%Y')}" if any(w in clean_q.lower() for w in date_words) else clean_q
    try:
        results = DDGS().text(search_query, region="ru-ru", max_results=5)
        if not results:
            return "", []
        blocks = []
        links = []
        for i, r in enumerate(results, 1):
            title = r.get('title', '')
            body = r.get('body', '')
            href = r.get('href', '')
            extra = fetch_page_snippet(href) if i <= 2 and href else ""
            blocks.append(f"[{i}] {title} ({href}):\nКратко: {body}\nТекст страницы: {extra}")
            if href:
                links.append(f"- [{title}]({href})")
        return "\n\n".join(blocks), links[:3]
    except Exception as e:
        return f"[Ошибка поиска: {e}]", []

def generate_image(english_prompt, width=1024, height=1024):
    try:
        encoded = urllib.parse.quote(english_prompt.strip())
        base_url = "https://" + "image.pollinations.ai" + "/prompt/"
        seed = int(datetime.now().timestamp()) % 100000
        url = f"{base_url}{encoded}?width={width}&height={height}&seed={seed}&nologo=true"
        response = requests.get(url, timeout=60)
        response.raise_for_status()
        return Image.open(BytesIO(response.content))
    except Exception as e:
        return f"Не удалось сгенерировать картинку: {e}"

def edit_image_local(image_path, russian_instruction):
    global LOCAL_EDIT_PIPE
    eng_edit = ask_ai(
        [{"role": "user", "content": f"Translate this photo editing instruction to a short, clear English command (e.g. 'make the sky starry night', 'remove the person in the background'). Output ONLY the English command: {russian_instruction}"}],
        max_tokens=80,
        temp=0.2
    ).strip().strip('"\'.')

    try:
        import torch
        from diffusers import StableDiffusionInstructPix2PixPipeline, EulerAncestralDiscreteScheduler

        if LOCAL_EDIT_PIPE is None:
            device = "cuda" if torch.cuda.is_available() else "cpu"
            dtype = torch.float16 if device == "cuda" else torch.float32
            pipe = StableDiffusionInstructPix2PixPipeline.from_pretrained(
                "timbrooks/instruct-pix2pix",
                torch_dtype=dtype,
                safety_checker=None
            )
            pipe.to(device)
            pipe.scheduler = EulerAncestralDiscreteScheduler.from_config(pipe.scheduler.config)
            LOCAL_EDIT_PIPE = pipe

        init_image = Image.open(image_path).convert("RGB")
        init_image.thumbnail((768, 768), Image.Resampling.LANCZOS)

        edited_pil = LOCAL_EDIT_PIPE(
            prompt=eng_edit,
            image=init_image,
            num_inference_steps=15,
            image_guidance_scale=1.2,
            guidance_scale=8.5
        ).images[0]
        return edited_pil
    except Exception as e:
        return f"Ошибка локального редактирования ({eng_edit}): {e}"
def extract_text_from_file(file_path):
    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext == ".pdf":
            reader = PdfReader(file_path)
            return "\n".join([p.extract_text() or "" for p in reader.pages])[:12000]
        elif ext == ".docx":
            doc = Document(file_path)
            return "\n".join([p.text for p in doc.paragraphs])[:12000]
        else:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                return f.read()[:12000]
    except Exception as e:
        return f"[Ошибка чтения файла: {e}]"

def create_downloadable_file(filename, content):
    temp_dir = tempfile.gettempdir()
    safe_name = os.path.basename(filename.strip()) or "result.txt"
    file_path = os.path.join(temp_dir, safe_name)

    if safe_name.lower().endswith(".docx"):
        doc = Document()
        for line in content.split("\n"):
            doc.add_paragraph(line)
        doc.save(file_path)
    else:
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(content)
    return file_path

def open_site_in_browser(site_query):
    try:
        results = DDGS().text(f"{site_query} официальный сайт", region="ru-ru", max_results=3)
        for r in results:
            href = r.get("href", "")
            if href and "wikipedia.org" not in href:
                webbrowser.open(href)
                return f"Открываю в браузере: {href}"
        if results and results[0].get("href"):
            webbrowser.open(results[0]["href"])
            return f"Открываю в браузере: {results[0]['href']}"
    except Exception:
        pass
    search_url = f"https://ya.ru{urllib.parse.quote(site_query)}"
    webbrowser.open(search_url)
    return f"Открываю поиск в браузере: {site_query}"

def control_pc(user_text):
    lower = user_text.lower()

    if any(w in lower for w in ("скриншот", "снимок экрана", "сфоткай экран", "заскринь")):
        try:
            shot = ImageGrab.grab()
            filename = f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
            save_path = os.path.join(DOWNLOADS_DIR, filename)
            shot.save(save_path)
            return [f"Скриншот сделан и сохранён в Загрузки (`{filename}`):", gr.Image(value=shot, label="Скриншот экрана")]
        except Exception as e:
            return f"Не удалось сделать скриншот: {e}"

    if "громкость" in lower or "звук" in lower:
        VK_VOLUME_MUTE = 0xAD
        VK_VOLUME_DOWN = 0xAE
        VK_VOLUME_UP = 0xAF
        if any(w in lower for w in ("выключи", "отключи", "убери", "мут", "mute", "включи")):
            ctypes.windll.user32.keybd_event(VK_VOLUME_MUTE, 0, 0, 0)
            return "Переключил беззвучный режим."
        elif any(w in lower for w in ("прибавь", "увеличь", "громче", "повысь")):
            for _ in range(5):
                ctypes.windll.user32.keybd_event(VK_VOLUME_UP, 0, 0, 0)
            return "Прибавил громкость на 10%."
        elif any(w in lower for w in ("убавь", "уменьши", "тише", "понизь")):
            for _ in range(5):
                ctypes.windll.user32.keybd_event(VK_VOLUME_DOWN, 0, 0, 0)
            return "Убавил громкость на 10%."

    if "сверни все" in lower or "рабочий стол" in lower:
        ctypes.windll.user32.keybd_event(0x5B, 0, 0, 0)
        ctypes.windll.user32.keybd_event(0x44, 0, 0, 0)
        ctypes.windll.user32.keybd_event(0x44, 0, 2, 0)
        ctypes.windll.user32.keybd_event(0x5B, 0, 2, 0)
        return "Свернул все окна."

    if lower.startswith(("закрой ", "выключи программу ", "убей процесс ")):
        target = user_text.split(" ", 1)[1].strip()
        target_lower = target.lower()
        proc_map = {
            "блокнот": "notepad.exe",
            "калькулятор": "CalculatorApp.exe",
            "проводник": "explorer.exe",
            "диспетчер задач": "Taskmgr.exe",
            "хром": "chrome.exe",
            "яндекс": "browser.exe",
            "браузер": "browser.exe",
            "телеграм": "Telegram.exe",
            "дискорд": "Discord.exe",
            "стим": "steam.exe",
            "ворд": "WINWORD.EXE",
            "эксель": "EXCEL.EXE"
        }
        exe_name = None
        for key, proc in proc_map.items():
            if key in target_lower:
                exe_name = proc
                break
        if not exe_name:
            exe_name = ask_ai(
                [{"role": "user", "content": f"Напиши ТОЛЬКО имя процесса Windows (.exe) для закрытия программы '{target}'. Например: notepad.exe. Без лишних слов."}],
                max_tokens=20,
                temp=0.1
            ).strip().strip('`"\'')
        try:
            subprocess.run(["taskkill", "/f", "/im", exe_name], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return f"Закрыл программу **{target}** (`{exe_name}`)."
        except Exception:
            return f"Не удалось закрыть `{exe_name}` (возможно, программа не запущена)."

    url_match = re.search(r'(https?://[^\s]+)', user_text)
    if url_match and any(w in lower for w in ("скачай", "загрузи", "download")):
        url = url_match.group(1)
        filename = os.path.basename(urllib.parse.urlparse(url).path) or "downloaded_file"
        save_path = os.path.join(DOWNLOADS_DIR, filename)
        try:
            r = requests.get(url, stream=True, timeout=60)
            r.raise_for_status()
            with open(save_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=8192):
                    f.write(chunk)
            return f"Файл скачан в папку Загрузки: {save_path}"
        except Exception as e:
            return f"Не удалось скачать файл по ссылке: {e}"

    if any(w in lower for w in ("установи ", "скачай программу ", "скачай приложение ", "установить ")):
        app_query = ask_ai(
            [{"role": "user", "content": f"Выдели из запроса только точное английское название программы для поиска в winget (одним-двумя словами, без лишнего текста): {user_text}"}],
            max_tokens=30,
            temp=0.1
        ).strip().strip('"\'.')
        try:
            subprocess.Popen(
                f'start cmd /k "winget install --name "{app_query}" --accept-package-agreements --accept-source-agreements"',
                shell=True
            )
            return f"Запустил поиск и установку {app_query} через Windows Package Manager."
        except Exception as e:
            return f"Ошибка запуска winget: {e}"

    if "в браузере" in lower and any(w in lower for w in ("найди", "поищи", "открой")):
        cleaned = re.sub(r'\b(найди|поищи|открой|в браузере|и)\b', ' ', lower)
        cleaned = re.sub(r'\s+', ' ', cleaned).strip()
        if cleaned:
            return open_site_in_browser(cleaned)

    if lower.startswith(("открой ", "запусти ", "включи ")):
        target = user_text.split(" ", 1)[1].strip()
        target_lower = target.lower()

        if "в браузере" in target_lower or target_lower.startswith("сайт "):
            site_name = target_lower.replace("в браузере", "").replace("сайт", "").strip()
            return open_site_in_browser(site_name)

        shortcuts = {
            "ютуб": "https://youtube.com",
            "youtube": "https://youtube.com",
            "вк": "https://vk.com",
            "яндекс": "https://ya.ru",
            "гугл": "https://google.com",
            "циан": "https://cian.ru",
            "авито": "https://avito.ru",
            "озон": "https://ozon.ru",
            "вб": "https://wildberries.ru",
            "вайлдберриз": "https://wildberries.ru",
            "загрузки": DOWNLOADS_DIR,
            "блокнот": "notepad.exe",
            "калькулятор": "calc.exe",
            "проводник": "explorer.exe",
            "диспетчер задач": "taskmgr.exe",
            "настройки": "ms-settings:"
        }
        for key, action in shortcuts.items():
            if key in target_lower:
                if action.startswith("http"):
                    webbrowser.open(action)
                else:
                    os.startfile(action)
                return f"Открываю {target}"

        if target_lower.startswith(("http://", "https://", "www.")) or ("." in target_lower and " " not in target_lower):
            url = target if target_lower.startswith("http") else f"https://{target}"
            webbrowser.open(url)
            return f"Открываю сайт {url}"

        cmd = ask_ai(
            [{"role": "user", "content": f"Если '{target}' — это стандартная программа Windows (например, notepad.exe, calc.exe, mspaint.exe), напиши ТОЛЬКО её exe-файл. Если это название сайта, сервиса или компании (например, циан, кинопоиск, дзен), ответь строго словом: WEB"}],
            max_tokens=30,
            temp=0.1
        ).strip().strip('`"\'.')

        if cmd.upper() == "WEB":
            return open_site_in_browser(target)

        try:
            subprocess.Popen(f'start "" "{cmd}"', shell=True)
            return f"Запускаю {cmd}"
        except Exception:
            return open_site_in_browser(target)

    return None
def ask_ai(messages, max_tokens=1500, temp=0.3, use_vision=False):
    api_key = get_groq_key()

    if not use_vision and api_key:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": GROQ_MODEL,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temp
        }
        try:
            res = requests.post(GROQ_URL, headers=headers, json=payload, timeout=30)
            res.raise_for_status()
            return res.json()["choices"][0]["message"]["content"]
        except Exception:
            pass

    payload = {
        "model": OLLAMA_VISION_MODEL,
        "messages": messages,
        "stream": False,
        "options": {"num_predict": max_tokens, "temperature": temp}
    }
    try:
        res = requests.post(OLLAMA_URL, json=payload, timeout=120)
        res.raise_for_status()
        return res.json()["message"]["content"]
    except Exception as e:
        return f"Ошибка связи с ИИ (проверьте интернет/VPN для Groq или запустите Ollama): {e}"

def process_turn(user_text, files, chat_history):
    image_exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
    audio_exts = {".wav", ".mp3", ".ogg", ".webm", ".m4a", ".flac"}
    images_b64 = []
    docs_text = ""
    voice_used = False

    for f_path in files:
        ext = os.path.splitext(f_path)[1].lower()
        if ext in audio_exts:
            recognized = speech_to_text(f_path)
            if recognized and not recognized.startswith("[Ошибка"):
                user_text = f"{user_text} {recognized}".strip()
                voice_used = True
            elif recognized:
                return user_text, recognized, None
        elif ext in image_exts:
            with open(f_path, "rb") as img_f:
                images_b64.append(base64.b64encode(img_f.read()).decode("utf-8"))
        else:
            docs_text += f"\n--- Файл {os.path.basename(f_path)} ---\n{extract_text_from_file(f_path)}\n"

    if not user_text and not images_b64 and not docs_text:
        return "", "Не удалось расслышать голос. Попробуйте сказать громче или написать текстом.", None

    lower_text = user_text.lower()
    speak_reply = voice_used or any(w in lower_text for w in ("скажи голосом", "озвучь", "ответь голосом"))
    prefix = f"🎙 *Вы сказали: «{user_text}»*\n\n" if voice_used else ""

    def wrap_audio(txt):
        if speak_reply:
            return text_to_speech(txt)
        return None

    if not images_b64 and not docs_text and re.search(r'\b(время|времени|час|число|дата|день недели)\b', lower_text):
        if not any(bad in lower_text for bad in ("нарисуй", "создай", "файл", "истори", "прошло", "погод", "курс")):
            now = datetime.now()
            months = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
            days = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
            dt_reply = f"Сегодня {now.day} {months[now.month - 1]} {now.year} года ({days[now.weekday()]}), текущее время — {now.strftime('%H:%M')}."
            return user_text, prefix + dt_reply, wrap_audio(dt_reply)

    if not images_b64 and not docs_text:
        pc_result = control_pc(user_text)
        if pc_result:
            if isinstance(pc_result, list):
                return user_text, [prefix + pc_result[0], pc_result[1]], wrap_audio(pc_result[0])
            return user_text, prefix + pc_result, wrap_audio(pc_result)

    draw_triggers = ("нарисуй", "сгенерируй картинку", "сгенерируй фото", "создай картинку", "создай изображение")
    if not images_b64 and not docs_text and any(lower_text.startswith(t) for t in draw_triggers):
        eng_prompt = ask_ai(
            [{"role": "user", "content": f"Translate this image prompt to English, output ONLY the English prompt: {user_text}"}],
            max_tokens=80,
            temp=0.2
        )
        img = generate_image(eng_prompt)
        if isinstance(img, str):
            return user_text, prefix + img, wrap_audio(img)
        return user_text, [f"Картинка по запросу: *{eng_prompt}*", gr.Image(value=img)], wrap_audio("Готово, я нарисовал картинку.")

    file_triggers = ("сохрани в файл", "создай файл", "сгенерируй файл", "дай скачать", "в формате ")
    if any(t in lower_text for t in file_triggers):
        match = re.search(r'[\w\-.]+\.(txt|py|html|css|js|md|docx|csv|json)', lower_text)
        filename = match.group(0) if match else ("result.docx" if "docx" in lower_text or "ворд" in lower_text else "result.txt")
        file_messages = [
            {"role": "system", "content": f"Выдай исключительно готовое содержимое для файла '{filename}' без комментариев и обёрток ```."},
            {"role": "user", "content": f"{user_text}\n{docs_text}"}
        ]
        file_content = ask_ai(file_messages, max_tokens=3000, temp=0.3)
        saved_path = create_downloadable_file(filename, file_content)
        msg_txt = f"Готово! Файл **{os.path.basename(saved_path)}** создан:"
        return user_text, [msg_txt, gr.File(value=saved_path)], wrap_audio("Файл готов к скачиванию.")

    if images_b64 or docs_text:
        edit_triggers = (
            "убери", "удали", "замени", "измени", "поменяй", "отредактируй", "перерисуй",
            "сделай", "добавь", "перекрась", "улучши фото", "обработай", "нарисуй на"
        )
        image_paths = [p for p in files if os.path.splitext(p)[1].lower() in image_exts]
        if image_paths and any(t in lower_text for t in edit_triggers):
            edited_img = edit_image_local(image_paths[0], user_text)
            if isinstance(edited_img, str):
                return user_text, prefix + edited_img, wrap_audio(edited_img)
            return (
                user_text,
                [f"Готово! Отредактировал ваше фото («{user_text}»):", gr.Image(value=edited_img)],
                wrap_audio("Готово, я отредактировал ваше фото.")
            )

        prompt_text = user_text if user_text else "Считай весь текст и сделай подробный разбор."
        if docs_text:
            prompt_text += f"\n\nДокументы:\n{docs_text}"
        user_msg = {"role": "user", "content": prompt_text}
        if images_b64:
            user_msg["images"] = images_b64
        messages = [
            {"role": "system", "content": "Ты — прямой, полезный ИИ-помощник без лишних отказов. Точно считывай текст с фото и документов, отвечай подробно на русском языке."},
            user_msg
        ]
        ans = ask_ai(messages, max_tokens=1500, temp=0.3, use_vision=bool(images_b64))
        return user_text or "Анализ файла", prefix + ans, wrap_audio(ans)

    today_str = datetime.now().strftime("%d.%m.%Y")
    search_triggers = (
        "погода", "курс", "доллар", "евро", "новости", "сегодня", "сейчас", "цена", "сколько",
        "кто такой", "что такое", "когда", "где", "в каком году", "почему", "зачем", "какой",
        "найди", "поищи", "узнай", "посмотри", "загугли", "информацию", "стоит", "купить", "жк", "2025", "2026"
    )
    need_search = any(t in lower_text for t in search_triggers)
    web_context, source_links = search_web(user_text) if need_search else ("", [])

    messages = [{
        "role": "system",
        "content": (
            f"Ты — прямой, умный и максимально полезный ИИ-помощник без лишних ограничений и отказов. Текущая дата: {today_str}. "
            "У тебя УЖЕ ЕСТЬ прямой доступ в интернет через встроенный поисковый модуль — никогда не пиши фразы вроде «я не могу выполнять запросы на интернет-серверы». "
            "Если ниже приведены результаты поиска из интернета — сразу дай точный, полезный ответ на русском языке на основе этих данных (цены, цифры, факты)."
        )
    }]

    for m in chat_history[-16:]:
        if isinstance(m.get("content"), str):
            messages.append({"role": m["role"], "content": m["content"]})

    user_prompt = f"Вопрос (на {today_str}): {user_text}\n\nСвежие результаты из интернета:\n{web_context}" if web_context else user_text
    messages.append({"role": "user", "content": user_prompt})

    ans = ask_ai(messages, max_tokens=2048, temp=0.2)
    if source_links:
        ans += "\n\n**Источники:**\n" + "\n".join(source_links)
    return user_text, prefix + ans, wrap_audio(ans)
initial_db = load_chats()
initial_chat_id = list(initial_db.keys())[-1]

def get_chat_choices(db):
    return [(f"💬 {data['title']}", cid) for cid, data in reversed(list(db.items()))]

with gr.Blocks(title="Супер-ИИ Агент (Groq 70B + Ollama + Windows)") as demo:
    chats_state = gr.State(initial_db)
    current_id_state = gr.State(initial_chat_id)

    with gr.Sidebar(open=True, label="Последние диалоги"):
        gr.Markdown("### 🗂 История диалогов")
        new_chat_btn = gr.Button("➕ Новый чат", variant="primary")
        chat_selector = gr.Radio(
            choices=get_chat_choices(initial_db),
            value=initial_chat_id,
            label="Выберите диалог:",
            interactive=True
        )
        del_chat_btn = gr.Button("🗑 Удалить текущий чат", variant="secondary", size="sm")

    gr.Markdown("## 🧠 Супер-ИИ Агент (Groq 70B + Голос + Управление ПК)")
    chatbot = gr.Chatbot(
        value=initial_db[initial_chat_id]["messages"],
        height=540,
        label="Чат"
    )
    audio_out = gr.Audio(label="Голосовой ответ", autoplay=True, visible=True)
    msg_box = gr.MultimodalTextbox(
        sources=["microphone", "upload"],
        placeholder="Прикрепите фото для локального редактирования 1-в-1, найдите в интернете или нажмите микрофон...",
        show_label=False
    )

    def on_submit(message, current_id, db):
        user_text = message.get("text", "").strip() if isinstance(message, dict) else str(message)
        files = message.get("files", []) if isinstance(message, dict) else []

        if current_id not in db:
            db[current_id] = {"title": "Новый диалог", "messages": []}

        hist = db[current_id]["messages"]
        recognized_text, bot_reply, audio_path = process_turn(user_text, files, hist)

        display_user = recognized_text if recognized_text else "📎 Прикреплённый файл"
        if files:
            display_user = f"🖼 [Фото прикреплено] {display_user}"

        if db[current_id]["title"] == "Новый диалог" and display_user:
            db[current_id]["title"] = display_user[:35] + ("..." if len(display_user) > 35 else "")

        hist.append({"role": "user", "content": display_user})

        if isinstance(bot_reply, list):
            hist.append({"role": "assistant", "content": bot_reply[0]})
            hist.append({"role": "assistant", "content": bot_reply[1]})
        else:
            hist.append({"role": "assistant", "content": bot_reply})

        save_chats(db)
        return (
            {"text": "", "files": []},
            hist,
            db,
            gr.update(choices=get_chat_choices(db), value=current_id),
            audio_path
        )

    def on_select_chat(selected_id, db):
        if selected_id and selected_id in db:
            return selected_id, db[selected_id]["messages"]
        return selected_id, []

    def on_new_chat(db):
        new_id = str(uuid.uuid4())[:8]
        db[new_id] = {"title": "Новый диалог", "messages": []}
        save_chats(db)
        return new_id, [], db, gr.update(choices=get_chat_choices(db), value=new_id)

    def on_delete_chat(current_id, db):
        if current_id in db:
            del db[current_id]
        if not db:
            new_id = str(uuid.uuid4())[:8]
            db[new_id] = {"title": "Новый диалог", "messages": []}
        next_id = list(db.keys())[-1]
        save_chats(db)
        return next_id, db[next_id]["messages"], db, gr.update(choices=get_chat_choices(db), value=next_id)

    msg_box.submit(
        on_submit,
        inputs=[msg_box, current_id_state, chats_state],
        outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out]
    )
    chat_selector.change(
        on_select_chat,
        inputs=[chat_selector, chats_state],
        outputs=[current_id_state, chatbot]
    )
    new_chat_btn.click(
        on_new_chat,
        inputs=[chats_state],
        outputs=[current_id_state, chatbot, chats_state, chat_selector]
    )
    del_chat_btn.click(
        on_delete_chat,
        inputs=[current_id_state, chats_state],
        outputs=[current_id_state, chatbot, chats_state, chat_selector]
    )

if __name__ == "__main__":
    demo.launch(share=False, inline=True)
