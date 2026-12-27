import os
import re
import json
import uuid
import time
import shutil
import ctypes
import ctypes.wintypes
import asyncio
import base64
import threading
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

try:
    import pyautogui
    pyautogui.FAILSAFE = True
    HAS_PYAUTOGUI = True
except Exception:
    HAS_PYAUTOGUI = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(BASE_DIR, "api_key.txt")
HF_KEY_FILE = os.path.join(BASE_DIR, "hf_key.txt")
CHATS_FILE = os.path.join(BASE_DIR, "chats_db.json")
MEMORY_FILE = os.path.join(BASE_DIR, "memory.json")
IMAGES_DIR = os.path.join(BASE_DIR, "generated_images")
DOWNLOADS_DIR = os.path.join(os.path.expanduser("~"), "Downloads")

os.makedirs(IMAGES_DIR, exist_ok=True)

GROQ_URL = "https://" + "api." + "groq.com" + "/openai/v1/chat/completions"
MODELS_URL = "https://" + "api." + "groq.com" + "/openai/v1/models"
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

def get_hf_key():
    if os.path.exists(HF_KEY_FILE):
        try:
            with open(HF_KEY_FILE, "r", encoding="utf-8") as f:
                return f.read().strip()
        except Exception:
            pass
    return os.environ.get("HF_TOKEN", "").strip()

def fetch_all_groq_models():
    api_key = get_groq_key()
    models_map = {}
    if api_key:
        try:
            res = requests.get(
                MODELS_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=15
            )
            res.raise_for_status()
            data = res.json().get("data", list())
            skip_words = ("whisper", "tts", "guard", "safeguard", "orpheus")
            ids = sorted([
                m["id"] for m in data
                if m.get("id") and not any(w in m["id"].lower() for w in skip_words)
            ])
            for mid in ids:
                models_map[f"☁️ Groq: {mid}"] = ("groq", mid)
        except Exception as e:
            print(f"[Ошибка загрузки моделей Groq]: {e}")

    fallback_models = [
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "moonshotai/kimi-k2-instruct",
        "meta-llama/llama-4-maverick-17b-128e-instruct",
        "meta-llama/llama-4-scout-17b-16e-instruct",
        "qwen/qwen3-32b",
        "qwen/qwen3.8-27b",
        "llama-3.3-70b-versatile",
        "llama-3.1-8b-instant",
        "gemma2-9b-it",
        "mixtral-8x7b-32768",
        "deepseek-r1-distill-llama-70b"
    ]
    for mid in fallback_models:
        label = f"☁️ Groq: {mid}"
        if label not in models_map:
            models_map[label] = ("groq", mid)

    models_map["💻 Локальная Qwen 2.5 VL 3B (Ollama, офлайн)"] = ("ollama", OLLAMA_VISION_MODEL)
    return models_map

AVAILABLE_MODELS = fetch_all_groq_models()
DEFAULT_MODEL_LABEL = (
    "☁️ Groq: openai/gpt-oss-120b"
    if "☁️ Groq: openai/gpt-oss-120b" in AVAILABLE_MODELS
    else next(iter(AVAILABLE_MODELS.keys()))
)

def load_memory():
    if os.path.exists(MEMORY_FILE):
        try:
            with open(MEMORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
        except Exception:
            pass
    return list()

def save_memory(memories):
    try:
        with open(MEMORY_FILE, "w", encoding="utf-8") as f:
            json.dump(memories, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def add_to_memory(fact):
    memories = load_memory()
    clean_fact = fact.strip().strip('"\'.')
    if clean_fact and clean_fact.upper() != "NONE" and clean_fact not in memories:
        memories.append(clean_fact)
        save_memory(memories)
        return True, len(memories)
    return False, len(memories)

def auto_learn_from_message(user_text):
    if len(user_text.strip()) < 12:
        return
    memories = load_memory()
    existing = "\n".join(f"- {m}" for m in memories) if memories else "Пока пусто"
    prompt = (
        "Проанализируй сообщение пользователя. Содержит ли оно новый важный факт о пользователе, "
        "его предпочтениях, имени, работе, оборудовании или постоянное правило для ассистента?\n"
        f"Уже сохранено в памяти:\n{existing}\n\n"
        f"Сообщение пользователя: «{user_text}»\n\n"
        "Если есть новый важный факт или правило — запиши его одним коротким предложением от третьего лица (без лишних слов). "
        "Если это обычный вопрос, команда (нарисуй, открой, найди) или факт уже есть в памяти — ответь строго одним словом: NONE"
    )
    extracted = ask_ai([{"role": "user", "content": prompt}], max_tokens=80, temp=0.1, use_memory=False).strip()
    if extracted and "NONE" not in extracted.upper() and len(extracted) < 200:
        add_to_memory(extracted)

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
    return {first_id: {"title": "Новый диалог", "messages": list()}}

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

SILERO_MODEL = None
def text_to_speech(text):
    clean_text = re.sub(r"[*#\`_\[\]]", "", text)
    clean_text = re.sub(r"https?://\S+", "ссылка на экране", clean_text).strip()
    if not clean_text:
        return None
    temp_audio = os.path.join(tempfile.gettempdir(), f"tts_{os.urandom(4).hex()}.mp3")
    async def _save_tts():
        communicate = edge_tts.Communicate(clean_text[:1500], VOICE_NAME)
        await communicate.save(temp_audio)
    try:
        asyncio.run(_save_tts())
        if os.path.exists(temp_audio) and os.path.getsize(temp_audio) > 500:
            return temp_audio
    except Exception:
        pass
    try:
        global SILERO_MODEL
        from silero_tts.silero_tts import SileroTTS
        if SILERO_MODEL is None:
            SILERO_MODEL = SileroTTS(model_id="v4_ru", language="ru", speaker="aidar", sample_rate=48000, device="cpu")
        spk = "kseniya" if "Svetlana" in VOICE_NAME else "aidar"
        wav_path = temp_audio.replace(".mp3", ".wav")
        SILERO_MODEL.tts(clean_text[:800], wav_path, speaker=spk)
        return wav_path
    except Exception:
        return None

def _unused_old_tts(text):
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
            return "", list()
        blocks = list()
        links = list()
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
        return f"[Ошибка поиска: {e}]", list()

def save_pil_image(pil_img):
    filename = f"img_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}.png"
    save_path = os.path.join(IMAGES_DIR, filename)
    pil_img.save(save_path, format="PNG")
    return save_path

def generate_image(english_prompt, width=768, height=768):
    hf_token = get_hf_key()
    prompt_clean = english_prompt.strip()

    if hf_token:
        try:
            hf_url = "https://" + "router.huggingface.co" + "/hf-inference/models/black-forest-labs/FLUX.1-dev"
            headers = {"Authorization": f"Bearer {hf_token}"}
            response = requests.post(hf_url, headers=headers, json={"inputs": prompt_clean}, timeout=60)
            response.raise_for_status()
            pil_img = Image.open(BytesIO(response.content))
            return save_pil_image(pil_img)
        except Exception:
            pass

    try:
        encoded = urllib.parse.quote(prompt_clean)
        seed = int(datetime.now().timestamp()) % 100000
        base_url = "https://" + "image.pollinations.ai" + "/prompt/"
        url = f"{base_url}{encoded}?model=flux&width={width}&height={height}&seed={seed}&nologo=true"
        response = requests.get(url, timeout=60)
        response.raise_for_status()
        pil_img = Image.open(BytesIO(response.content))
        return save_pil_image(pil_img)
    except Exception as e:
        return f"Не удалось сгенерировать картинку: {e}"

def edit_image_local(image_path, russian_instruction):
    global LOCAL_EDIT_PIPE
    eng_edit = ask_ai(
        [{"role": "user", "content": f"Translate this photo editing instruction to a short, clear English command (e.g. 'make the sky starry night', 'remove the person in the background'). Output ONLY the English command: {russian_instruction}"}],
        max_tokens=80,
        temp=0.2,
        use_memory=False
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
        return save_pil_image(edited_pil)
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

def ask_ai(messages, max_tokens=1500, temp=0.3, use_vision=False, use_memory=True, selected_model=DEFAULT_MODEL_LABEL):
    api_key = get_groq_key()
    final_messages = list(messages)

    if use_memory:
        memories = load_memory()
        if memories:
            mem_block = (
                "Важные факты и правила, которые пользователь просил тебя запомнить навсегда:\n"
                + "\n".join(f"- {m}" for m in memories)
            )
            if final_messages and final_messages[0].get("role") == "system":
                final_messages[0] = {
                    "role": "system",
                    "content": final_messages[0]["content"] + "\n\n" + mem_block
                }
            else:
                final_messages.insert(0, {"role": "system", "content": mem_block})

    provider, model_id = AVAILABLE_MODELS.get(selected_model, ("groq", GROQ_MODEL))

    if not use_vision and provider == "groq" and api_key:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": model_id,
            "messages": final_messages,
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
        "messages": final_messages,
        "stream": False,
        "options": {"num_predict": max_tokens, "temperature": temp}
    }
    try:
        res = requests.post(OLLAMA_URL, json=payload, timeout=120)
        res.raise_for_status()
        return res.json()["message"]["content"]
    except Exception as e:
        return f"Ошибка связи с ИИ (проверьте интернет/VPN для Groq или запустите Ollama): {e}"

def run_pilot_action(user_text):
    if not HAS_PYAUTOGUI:
        return "Для режима пилота установите библиотеку: выполните в cmd команду `pip install pyautogui`."

    lower = user_text.lower()
    if lower.startswith(("напиши текст ", "введи текст ", "напечатай ")):
        txt_to_type = user_text.split(" ", 2)[-1] if len(user_text.split(" ")) > 2 else ""
        if txt_to_type:
            time.sleep(0.5)
            ctypes.windll.user32.OpenClipboard(0)
            ctypes.windll.user32.EmptyClipboard()
            h_mem = ctypes.windll.kernel32.GlobalAlloc(0x2000, (len(txt_to_type) + 1) * 2)
            p_mem = ctypes.windll.kernel32.GlobalLock(h_mem)
            ctypes.cdll.msvcrt.wcscpy(ctypes.c_wchar_p(p_mem), txt_to_type)
            ctypes.windll.kernel32.GlobalUnlock(h_mem)
            ctypes.windll.user32.SetClipboardData(13, h_mem)
            ctypes.windll.user32.CloseClipboard()
            pyautogui.hotkey("ctrl", "v")
            return f"🤖 **Режим пилота:** вставил текст «{txt_to_type}» в активное поле."

    if "нажми enter" in lower or "нажми ввод" in lower:
        pyautogui.press("enter")
        return "🤖 **Режим пилота:** нажал Enter."

    if "прокрути вниз" in lower or "листай вниз" in lower:
        pyautogui.scroll(-600)
        return "🤖 **Режим пилота:** прокрутил страницу вниз."

    if "прокрути вверх" in lower or "листай вверх" in lower:
        pyautogui.scroll(600)
        return "🤖 **Режим пилота:** прокрутил страницу вверх."

    if "кликни" in lower or "нажми мышкой" in lower:
        pyautogui.click()
        return "🤖 **Режим пилота:** выполнил клик левой кнопкой мыши."

    return None

def control_pc(user_text):
    lower = user_text.lower()

    pilot_res = run_pilot_action(user_text)
    if pilot_res:
        return pilot_res

    if any(w in lower for w in ("на вирусы", "проверь пк", "проверь компьютер", "антивирус", "на майнеры", "подозрительные процессы")):
        if any(w in lower for w in ("процессы", "майнер", "автозагрузк", "удали", "отключи", "убей")):
            try:
                tasks = subprocess.check_output(["tasklist"], text=True, encoding="cp866", errors="ignore")
                audit_prompt = (
                    "Ты — эксперт по кибербезопасности Windows. Проанализируй список запущенных процессов ниже. "
                    "Найди ТОЛЬКО явно вредоносные процессы (майнеры, трояны, скрытые загрузчики, рекламное ПО), которые маскируются или не относятся к стандартным программам. "
                    "НИКОГДА не включай системные процессы Windows (svchost.exe, explorer.exe, csrss.exe, dwm.exe, winlogon.exe, lsass.exe, System, Registry, Memory Compression, RuntimeBroker.exe, SearchHost.exe, StartMenuExperienceHost.exe, conhost.exe, python.exe, ollama.exe, browser.exe, chrome.exe, Telegram.exe). "
                    "Ответь СТРОГО в формате JSON без markdown-обёрток: "
                    '{"kill": ["virus.exe"], "report": "Краткий отчёт на русском языке, что найдено и почему"}'
                    "\nЕсли угроз нет, верни: "
                    '{"kill": [], "report": "Подозрительных процессов и майнеров не обнаружено, система чиста."}'
                    "\n\nСписок процессов:\n" + tasks[:6500]
                )
                raw_ans = ask_ai([{"role": "user", "content": audit_prompt}], max_tokens=600, temp=0.1, use_memory=False).strip()
                raw_ans = re.sub(r'^```(?:json)?|```$', '', raw_ans, flags=re.MULTILINE).strip()

                protected = {
                    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "services.exe",
                    "lsass.exe", "svchost.exe", "winlogon.exe", "explorer.exe", "dwm.exe",
                    "taskmgr.exe", "conhost.exe", "cmd.exe", "powershell.exe", "python.exe",
                    "pythonw.exe", "ollama.exe", "browser.exe", "chrome.exe", "notepad.exe"
                }

                parsed = json.loads(raw_ans)
                to_kill = parsed.get("kill", list())
                report = parsed.get("report", "Проверка завершена.")
                killed_list = list()

                for proc in to_kill:
                    clean_proc = os.path.basename(str(proc).strip())
                    if clean_proc and clean_proc.lower() not in protected and clean_proc.lower().endswith(".exe"):
                        res_kill = subprocess.run(
                            ["taskkill", "/f", "/im", clean_proc],
                            capture_output=True,
                            text=True
                        )
                        if res_kill.returncode == 0:
                            killed_list.append(clean_proc)

                if killed_list:
                    killed_str = ", ".join(f"`{p}`" for p in killed_list)
                    return f"🛡️ **Аудит процессов завершён!**\n\n{report}\n\n✅ **Принудительно отключены процессы:** {killed_str}"
                elif to_kill:
                    return f"🛡️ **Аудит процессов завершён:**\n\n{report}\n*(Завершение заблокировано защитой системных файлов или требуются права администратора).*"
                else:
                    return f"🛡️ **Аудит процессов завершён:**\n\n{report}"
            except Exception as e:
                return f"Не удалось провести аудит процессов: {e}"

        defender_paths = [
            r"C:\Program Files\Windows Defender\MpCmdRun.exe",
            r"C:\ProgramData\Microsoft\Windows Defender\Platform"
        ]
        mp_exe = defender_paths[0] if os.path.exists(defender_paths[0]) else None
        if not mp_exe and os.path.exists(defender_paths[1]):
            versions = sorted(os.listdir(defender_paths[1]))
            if versions:
                cand = os.path.join(defender_paths[1], versions[-1], "MpCmdRun.exe")
                if os.path.exists(cand):
                    mp_exe = cand

        if not mp_exe:
            return "Не удалось найти встроенный сканер Microsoft Defender (`MpCmdRun.exe`)."

        try:
            if "загрузки" in lower or "downloads" in lower:
                cmd = [mp_exe, "-Scan", "-ScanType", "3", "-File", DOWNLOADS_DIR]
                label = "папки «Загрузки»"
            else:
                cmd = [mp_exe, "-Scan", "-ScanType", "1"]
                label = "системы (быстрая проверка Microsoft Defender)"

            res = subprocess.run(cmd, capture_output=True, text=True, encoding="cp866", errors="ignore", timeout=180)
            out = (res.stdout + "\n" + res.stderr).strip()
            if res.returncode == 0:
                return f"🛡️ **Проверка {label} завершена:** угроз не обнаружено! Система чиста."
            elif res.returncode == 2:
                return f"⚠️ **Внимание! При проверке {label} обнаружены угрозы!**\nОткройте «Безопасность Windows» -> «Журнал защиты», чтобы удалить их.\n\nДетали:\n`{out[:800]}`"
            else:
                return f"🛡️ Проверка {label} завершилась с кодом {res.returncode}:\n`{out[:800]}`"
        except subprocess.TimeoutExpired:
            return "⏳ Проверка заняла больше 3 минут и продолжается в фоне в службе «Безопасность Windows»."
        except Exception as e:
            return f"Ошибка запуска антивирусной проверки: {e}"

    if any(w in lower for w in ("нагрузка пк", "нагрузка на пк", "температура", "загрузка процессора", "состояние пк", "мониторинг")):
        import psutil
        cpu=psutil.cpu_percent(interval=0.5)
        ram=psutil.virtual_memory()
        ram_used=round(ram.used/(1024**3),1)
        ram_tot=round(ram.total/(1024**3),1)
        disk=psutil.disk_usage("C:/")
        d_free=round(disk.free/(1024**3),1)
        d_tot=round(disk.total/(1024**3),1)
        return f"📊 **Состояние и нагрузка ПК:**\n\n- **Процессор (CPU):** {cpu}%\n- **Оперативная память (RAM):** {ram_used} / {ram_tot} ГБ ({ram.percent}%)\n- **Диск C:** свободно {d_free} ГБ из {d_tot} ГБ"

    if any(w in lower for w in ("отключи интернет", "отключи сеть", "выключи интернет", "выключи вайфай", "выключи wi-fi")):
        subprocess.run(["ipconfig", "/release"], capture_output=True)
        return "🔌 **Сетевое соединение ПК с роутером разорвано!** Интернет отключён (работаю в офлайн-режиме). Чтобы вернуть связь, напишите «Включи интернет»."

    if any(w in lower for w in ("включи интернет", "включи сеть", "верни интернет", "включи вайфай", "включи wi-fi")):
        subprocess.run(["ipconfig", "/renew"], capture_output=True)
        return "🟢 **Сетевое соединение с роутером восстановлено!** Интернет снова работает."

    if any(w in lower for w in ("сброс dns", "сбрось dns", "ускорь интернет", "ускорение сети", "кэш dns")):
        subprocess.run(["ipconfig", "/flushdns"], capture_output=True)
        t0=time.time()
        try:
            requests.get("https://ya.ru", timeout=5)
            ping_ms=round((time.time()-t0)*1000)
            net_msg=f"Отклик сети отличный: **{ping_ms} мс**."
        except Exception:
            net_msg="Кэш DNS очищен (проверьте подключение к интернету)."
        return f"🌐 **Сброс DNS-кэша и обновление сети выполнены!**\n\nСтарые сетевые маршруты очищены. {net_msg}"

    if any(w in lower for w in ("очисти кэш", "очисти временные файлы", "почисти пк", "очистка кэша", "удали временные файлы")):
        temp_dirs = [tempfile.gettempdir(), r"C:\Windows\Temp"]
        freed_bytes = 0
        deleted_count = 0
        for d in temp_dirs:
            if not os.path.exists(d):
                continue
            try:
                entries = os.listdir(d)
            except Exception:
                continue
            for entry in entries:
                full_p = os.path.join(d, entry)
                try:
                    if os.path.isfile(full_p) or os.path.islink(full_p):
                        sz = os.path.getsize(full_p)
                        os.unlink(full_p)
                        freed_bytes += sz
                        deleted_count += 1
                    elif os.path.isdir(full_p):
                        sz = sum(
                            os.path.getsize(os.path.join(dp, f))
                            for dp, _, fn in os.walk(full_p) for f in fn
                            if os.path.exists(os.path.join(dp, f))
                        )
                        shutil.rmtree(full_p, ignore_errors=False)
                        freed_bytes += sz
                        deleted_count += 1
                except Exception:
                    pass
        try:
            ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 1 | 2 | 4)
        except Exception:
            pass
        freed_mb = round(freed_bytes / (1024 * 1024), 2)
        return f"🧹 **Очистка ПК завершена!**\n\nУдалено временных объектов: **{deleted_count}**\nОсвобождено места: **{freed_mb} МБ** (+ очищена Корзина)."

    if any(w in lower for w in ("скриншот", "снимок экрана", "сфоткай экран", "заскринь")):
        try:
            shot = ImageGrab.grab()
            filename = f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
            save_path = os.path.join(DOWNLOADS_DIR, filename)
            shot.save(save_path)
            return [f"Скриншот сделан и сохранён в Загрузки (`{filename}`):", {"path": save_path}]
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
                temp=0.1,
                use_memory=False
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
            temp=0.1,
            use_memory=False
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
            temp=0.1,
            use_memory=False
        ).strip().strip('`"\'.')

        if cmd.upper() == "WEB":
            return open_site_in_browser(target)

        try:
            subprocess.Popen(f'start "" "{cmd}"', shell=True)
            return f"Запускаю {cmd}"
        except Exception:
            return open_site_in_browser(target)

    return None

def process_turn(user_text, files, chat_history, selected_model=DEFAULT_MODEL_LABEL):
    image_exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
    audio_exts = {".wav", ".mp3", ".ogg", ".webm", ".m4a", ".flac"}
    images_b64 = list()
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

    mem_triggers = ("запомни", "запиши в память", "выучи", "учти на будущее")
    if not images_b64 and not docs_text and any(lower_text.startswith(t) for t in mem_triggers):
        fact_to_learn = ask_ai(
            [{"role": "user", "content": f"Сформулируй из этой фразы пользователя чёткий и короткий факт или правило для долгосрочной памяти (от третьего лица, без лишних слов): '{user_text}'"}],
            max_tokens=100,
            temp=0.1,
            use_memory=False
        ).strip().strip('"\'.')
        _, total = add_to_memory(fact_to_learn)
        reply = f"🧠 Запомнил: **{fact_to_learn}**\n*(Всего записей в памяти: {total})*"
        return user_text, prefix + reply, wrap_audio("Хорошо, я это запомнил.")

    if not images_b64 and not docs_text and any(w in lower_text for w in ("что ты помнишь", "покажи память", "твоя память", "список памяти")):
        memories = load_memory()
        if not memories:
            reply = "Моя долгосрочная память пока пуста. Скажи «Запомни, что...», чтобы научить меня чему-нибудь."
        else:
            items = "\n".join(f"{i}. {m}" for i, m in enumerate(memories, 1))
            reply = f"🧠 **Вот что я помню:**\n{items}"
        return user_text, prefix + reply, wrap_audio("Вывел список моей памяти на экран.")

    if not images_b64 and not docs_text and any(w in lower_text for w in ("очисти память", "забудь всё", "удали память")):
        save_memory(list())
        reply = "🗑️ Долгосрочная память полностью очищена."
        return user_text, prefix + reply, wrap_audio("Память очищена.")

    if not images_b64 and not docs_text and re.search(r'\b(время|времени|час|число|дата|день недели)\b', lower_text):
        if not any(bad in lower_text for bad in ("нарисуй", "создай", "файл", "истори", "прошло", "погод", "курс")):
            now = datetime.now()
            months = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
            days = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
            dt_reply = f"Сегодня {now.day} {months[now.month - 1]} {now.year} года ({days[now.weekday()]}), текущее время — {now.strftime('%H:%M')}."
            return user_text, prefix + dt_reply, wrap_audio(dt_reply)

    screen_triggers = ("посмотри на экран", "что на экране", "куда нажать", "помоги с экраном", "глянь на экран")
    if not images_b64 and not docs_text and any(t in lower_text for t in screen_triggers):
        try:
            shot = ImageGrab.grab()
            shot.thumbnail((1280, 720), Image.Resampling.LANCZOS)
            buf = BytesIO()
            shot.save(buf, format="JPEG", quality=80)
            screen_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

            ans = None
            api_key = get_groq_key()
            if api_key:
                try:
                    groq_vis_payload = {
                        "model": "meta-llama/llama-4-scout-17b-16e-instruct",
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": f"Ты — ассистент на Windows. Ответь кратко и по делу на русском языке: {user_text}"},
                                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{screen_b64}"}}
                                ]
                            }
                        ],
                        "max_tokens": 500,
                        "temperature": 0.2
                    }
                    r = requests.post(
                        GROQ_URL,
                        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                        json=groq_vis_payload,
                        timeout=15
                    )
                    r.raise_for_status()
                    ans = r.json()["choices"][0]["message"]["content"]
                except Exception:
                    ans = None

            if not ans:
                vision_messages = [
                    {"role": "system", "content": "Ответь максимально кратко и по делу на русском языке."},
                    {"role": "user", "content": user_text, "images": [screen_b64]}
                ]
                ans = ask_ai(vision_messages, max_tokens=400, temp=0.2, use_vision=True)

            return user_text, prefix + ans, wrap_audio(ans)
        except Exception as e:
            return user_text, prefix + f"Не удалось проанализировать экран: {e}", None

    if not images_b64 and not docs_text:
        pc_result = control_pc(user_text)
        if pc_result:
            if isinstance(pc_result, list):
                return user_text, [prefix + pc_result[0], pc_result[1]], wrap_audio(pc_result[0])
            return user_text, prefix + pc_result, wrap_audio(pc_result)

    draw_triggers = ("нарисуй", "сгенерируй картинку", "сгенерируй фото", "создай картинку", "создай изображение", "изобрази")
    if not images_b64 and not docs_text and any(lower_text.startswith(t) for t in draw_triggers):
        clean_subject = user_text
        for t in draw_triggers:
            if lower_text.startswith(t):
                clean_subject = user_text[len(t):].strip()
                break
        eng_prompt = ask_ai(
            [{"role": "user", "content": f"Translate to English and add photorealistic details (8k, detailed). Output ONLY the English prompt, nothing else: {clean_subject}"}],
            max_tokens=100,
            temp=0.3,
            use_memory=False
        ).strip().strip('"\'.')
        if not eng_prompt:
            eng_prompt = "Moscow Kremlin, Red Square, photorealistic, 8k" if "кремл" in lower_text else clean_subject
        img_result = generate_image(eng_prompt)
        if img_result.startswith("Не удалось"):
            return user_text, prefix + img_result, wrap_audio("Не удалось сгенерировать картинку.")
        return user_text, [f"Картинка по запросу: *{eng_prompt}*", {"path": img_result}], wrap_audio("Готово, я нарисовал картинку.")

    file_triggers = ("сохрани в файл", "создай файл", "сгенерируй файл", "дай скачать", "в формате ")
    if any(t in lower_text for t in file_triggers):
        match = re.search(r'[\w\-.]+\.(txt|py|html|css|js|md|docx|csv|json)', lower_text)
        filename = match.group(0) if match else ("result.docx" if "docx" in lower_text or "ворд" in lower_text else "result.txt")
        file_messages = [
            {"role": "system", "content": f"Выдай исключительно готовое содержимое для файла '{filename}' без комментариев и обёрток ```."},
            {"role": "user", "content": f"{user_text}\n{docs_text}"}
        ]
        file_content = ask_ai(file_messages, max_tokens=3000, temp=0.3, selected_model=selected_model)
        saved_path = create_downloadable_file(filename, file_content)
        msg_txt = f"Готово! Файл **{os.path.basename(saved_path)}** создан:"
        return user_text, [msg_txt, {"path": saved_path}], wrap_audio("Файл готов к скачиванию.")

    if images_b64 or docs_text:
        edit_triggers = (
            "убери", "удали", "замени", "измени", "поменяй", "отредактируй", "перерисуй",
            "сделай", "добавь", "перекрась", "улучши фото", "обработай", "нарисуй на"
        )
        image_paths = [p for p in files if os.path.splitext(p).lower() in image_exts]
        if image_paths and any(t in lower_text for t in edit_triggers):
            edited_result = edit_image_local(image_paths, user_text)
            if edited_result.startswith("Ошибка"):
                return user_text, prefix + edited_result, wrap_audio(edited_result)
            return (
                user_text,
                [f"Готово! Отредактировал ваше фото («{user_text}»):", {"path": edited_result}],
                wrap_audio("Готово, я отредактировал ваше фото.")
            )

        prompt_text = user_text if user_text else "Считай весь текст и сделай подробный разбор."
        if docs_text:
            prompt_text += f"\n\nДокументы:\n{docs_text}"
        user_msg = {"role": "user", "content": prompt_text}
        if images_b64:
            user_msg["images"] = images_b64
        messages = [
            {"role": "system", "content": "Ты — прямой, полезный ИИ-помощник. Точно считывай текст с фото и документов, отвечай подробно на русском языке."},
            user_msg
        ]
        ans = ask_ai(messages, max_tokens=1500, temp=0.3, use_vision=bool(images_b64), selected_model=selected_model)
        return user_text or "Анализ файла", prefix + ans, wrap_audio(ans)

    auto_learn_from_message(user_text)

    today_str = datetime.now().strftime("%d.%m.%Y")
    search_triggers = (
        "погода", "курс", "доллар", "евро", "новости", "сегодня", "сейчас", "цена", "сколько",
        "кто такой", "что такое", "когда", "где", "в каком году", "почему", "зачем", "какой",
        "найди", "поищи", "узнай", "посмотри", "загугли", "информацию", "стоит", "купить", "жк", "2025", "2026"
    )
    need_search = any(t in lower_text for t in search_triggers)
    web_context, source_links = search_web(user_text) if need_search else ("", list())

    messages = [{
        "role": "system",
        "content": (
            f"Ты — прямой, умный и максимально полезный персональный ИИ-помощник. Текущая дата: {today_str}. "
            "У тебя УЖЕ ЕСТЬ прямой доступ в интернет через встроенный поисковый модуль — никогда не пиши фразы вроде «я не могу выполнять запросы на интернет-серверы». "
            "Если ниже приведены результаты поиска из интернета — сразу дай точный, полезный ответ на русском языке на основе этих данных (цены, цифры, факты)."
        )
    }]

    for m in chat_history[-16:]:
        if isinstance(m.get("content"), str):
            messages.append({"role": m["role"], "content": m["content"]})

    user_prompt = f"Вопрос (на {today_str}): {user_text}\n\nСвежие результаты из интернета:\n{web_context}" if web_context else user_text
    messages.append({"role": "user", "content": user_prompt})

    ans = ask_ai(messages, max_tokens=2048, temp=0.2, selected_model=selected_model)
    if source_links:
        ans += "\n\n**Источники:**\n" + "\n".join(source_links)
    return user_text, prefix + ans, wrap_audio(ans)

def speak_text_aloud(text):
    clean = re.sub(r'[*#`_\[\]]', '', str(text))
    clean = re.sub(r'https?://\S+', 'ссылка на экране', clean).strip()[:800]
    if not clean:
        return
    mp3_path = text_to_speech(clean)
    if mp3_path and os.path.exists(mp3_path):
        uri_path = "file:///" + mp3_path.replace("\\", "/")
        ps_cmd = (
            f"Add-Type -AssemblyName presentationCore; "
            f"$p = New-Object System.Windows.Media.MediaPlayer; "
            f"$p.Open([uri]'{uri_path}'); $p.Play(); "
            f"Start-Sleep -Seconds 15"
        )
        subprocess.Popen(["powershell", "-WindowStyle", "Hidden", "-Command", ps_cmd])
    else:
        g_hint = "Female" if "Svetlana" in VOICE_NAME else "Male"
        ps_tts = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"try {{ $s.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::{g_hint}) }} catch {{}}; "
            "$s.Volume = 100; "
            "$text = [Console]::In.ReadToEnd(); "
            "$s.Speak($text);"
        )
        p = subprocess.Popen(
            ["powershell", "-WindowStyle", "Hidden", "-Command", ps_tts],
            stdin=subprocess.PIPE,
            text=True,
            encoding="cp866",
            errors="ignore"
        )
        p.communicate(input=clean)

def ask_screen_command_popup():
    ps_input = (
        "Add-Type -AssemblyName Microsoft.VisualBasic; "
        "[Microsoft.VisualBasic.Interaction]::InputBox('Введите команду или вопрос по текущему экрану:', 'Супер-ИИ Агент (Зрение экрана)', 'Что здесь происходит и куда нажать?')"
    )
    try:
        res = subprocess.check_output(
            ["powershell", "-WindowStyle", "Hidden", "-Command", ps_input],
            text=True,
            encoding="cp866",
            errors="ignore"
        ).strip()
        return res
    except Exception:
        return ""

def global_hotkey_worker():
    user32 = ctypes.windll.user32
    MOD_NOREPEAT = 0x4000
    VK_F9 = 0x78
    VK_F8 = 0x77
    user32.RegisterHotKey(None, 1, MOD_NOREPEAT, VK_F9)
    user32.RegisterHotKey(None, 2, MOD_NOREPEAT, VK_F8)
    msg = ctypes.wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
        if msg.message == 0x0312:
            if msg.wParam == 1:
                webbrowser.open("http://127.0.0.1:7860")
            elif msg.wParam == 2:
                user_cmd = ask_screen_command_popup()
                if user_cmd:
                    _, reply_text, _ = process_turn(
                        f"Посмотри на экран: {user_cmd}",
                        list(),
                        list()
                    )
                    if isinstance(reply_text, list):
                        reply_text = reply_text
                    speak_text_aloud(reply_text)
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))

threading.Thread(target=global_hotkey_worker, daemon=True).start()

initial_db = load_chats()
initial_chat_id = list(initial_db.keys())[-1]

def get_chat_choices(db):
    return [(f"💬 {data['title']}", cid) for cid, data in reversed(list(db.items()))]

with gr.Blocks(title="Супер-ИИ Агент (Агент + Groq + Ollama)") as demo:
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
        gr.Markdown("---")
        auto_tts_checkbox = gr.Checkbox(label="🔊 Озвучивать все ответы", value=True)
        voice_radio = gr.Radio(choices=["👨 Мужской (Дмитрий)", "👩 Женский (Светлана)"], value="👨 Мужской (Дмитрий)", label="Голос диктора", interactive=True)
        def on_change_voice(v):
            global VOICE_NAME
            VOICE_NAME = "ru-RU-SvetlanaNeural" if "Женский" in str(v) else "ru-RU-DmitryNeural"
        voice_radio.change(on_change_voice, inputs=[voice_radio], outputs=[])
        gr.Markdown("⌨️ **Горячие клавиши:**\n- **`F9`** — открыть чат агента\n- **`F8`** — команда по экрану + голос")
        gr.Markdown("---")
        gr.Markdown("### 🛡️ Быстрая защита")
        scan_pc_btn = gr.Button("🛡️ Проверить на вирусы", variant="secondary", size="sm")
        scan_miner_btn = gr.Button("⛏️ Проверить на майнеров", variant="secondary", size="sm")
        scan_file_btn = gr.UploadButton("📁 Проверить файл", file_count="single", size="sm")
        clean_cache_btn = gr.Button("🧹 Очистить кэш ПК", variant="secondary", size="sm")
        flush_dns_btn = gr.Button("🌐 Сброс DNS / Сеть", variant="secondary", size="sm")
        net_off_btn = gr.Button("🔌 Отключить сеть ПК", variant="secondary", size="sm")
        net_on_btn = gr.Button("🟢 Включить сеть ПК", variant="secondary", size="sm")
        sys_mon_btn = gr.Button("📊 Нагрузка ПК", variant="secondary", size="sm")

    with gr.Row():
        gr.Markdown("## 🧠 Супер-ИИ Агент (Агент + Зрение экрана + Пилот)")
        model_dropdown = gr.Dropdown(
            choices=list(AVAILABLE_MODELS.keys()),
            value=DEFAULT_MODEL_LABEL,
            label="Модель нейросети",
            interactive=True
        )
        refresh_models_btn = gr.Button("🔄 Обновить список", size="sm")

    def on_refresh_models():
        global AVAILABLE_MODELS
        AVAILABLE_MODELS = fetch_all_groq_models()
        keys = list(AVAILABLE_MODELS.keys())
        first_key = next(iter(keys))
        default_val = "☁️ Groq: openai/gpt-oss-120b" if "☁️ Groq: openai/gpt-oss-120b" in keys else first_key
        return gr.update(choices=keys, value=default_val)

    refresh_models_btn.click(on_refresh_models, outputs=[model_dropdown])

    chatbot = gr.Chatbot(
        value=initial_db[initial_chat_id]["messages"],
        height=540,
        label="Чат"
    )
    audio_out = gr.Audio(label="Голосовой ответ", autoplay=True, visible=True)
    msg_box = gr.MultimodalTextbox(
        sources=["microphone", "upload"],
        placeholder="Напишите запрос, скажите «Проверь процессы на майнеры и отключи» или нажмите F9/F8...",
        show_label=False
    )
    def run_quick_command(cmd_text, current_id, db, selected_model, auto_tts):
        return on_submit({"text": cmd_text, "files": list()}, current_id, db, selected_model, auto_tts)

    def on_scan_uploaded_file(file_path, current_id, db, auto_tts):
        if not file_path:
            return db[current_id]["messages"], db, None
        if current_id not in db:
            db[current_id] = {"title": "Проверка файла", "messages": list()}
        hist = db[current_id]["messages"]
        fname = os.path.basename(file_path)
        hist.append({"role": "user", "content": f"📁 Проверить файл на вирусы: **{fname}**"})

        defender_paths = [
            r"C:\Program Files\Windows Defender\MpCmdRun.exe",
            r"C:\ProgramData\Microsoft\Windows Defender\Platform"
        ]
        mp_exe = defender_paths[0] if os.path.exists(defender_paths[0]) else None
        if not mp_exe and os.path.exists(defender_paths[1]):
            versions = sorted(os.listdir(defender_paths[1]))
            if versions:
                cand = os.path.join(defender_paths[1], versions[-1], "MpCmdRun.exe")
                if os.path.exists(cand):
                    mp_exe = cand

        if not mp_exe:
            reply = "Не удалось найти сканер Microsoft Defender (`MpCmdRun.exe`)."
        else:
            try:
                res = subprocess.run(
                    [mp_exe, "-Scan", "-ScanType", "3", "-File", file_path],
                    capture_output=True, text=True, encoding="cp866", errors="ignore", timeout=60
                )
                if res.returncode == 0:
                    reply = f"🛡️ **Проверка файла `{fname}` завершена:** угроз не обнаружено! Файл безопасен."
                elif res.returncode == 2:
                    reply = f"⚠️ **Внимание! В файле `{fname}` обнаружена угроза!** Откройте «Безопасность Windows» -> «Журнал защиты»."
                else:
                    reply = f"🛡️ Проверка `{fname}` завершилась с кодом {res.returncode}."
            except Exception as e:
                reply = f"Ошибка проверки файла: {e}"

        hist.append({"role": "assistant", "content": reply})
        save_chats(db)
        audio_p = text_to_speech(reply) if auto_tts else None
        if auto_tts and not audio_p:
            speak_text_aloud(reply)
        return hist, db, audio_p

    def on_submit(message, current_id, db, selected_model, auto_tts):
        user_text = message.get("text", "").strip() if isinstance(message, dict) else str(message)
        files = message.get("files", list()) if isinstance(message, dict) else list()

        if auto_tts and user_text and "озвучь" not in user_text.lower():
            turn_text = f"{user_text} (озвучь)"
        else:
            turn_text = user_text

        if current_id not in db:
            db[current_id] = {"title": "Новый диалог", "messages": list()}

        hist = db[current_id]["messages"]
        recognized_text, bot_reply, audio_path = process_turn(turn_text, files, hist, selected_model)

        display_user = user_text if user_text else "📎 Прикреплённый файл"
        if files:
            display_user = f"🖼 [Файл прикреплён] {display_user}"

        if db[current_id]["title"] == "Новый диалог" and display_user:
            db[current_id]["title"] = display_user[:35] + ("..." if len(display_user) > 35 else "")

        hist.append({"role": "user", "content": display_user})
        if isinstance(bot_reply, list):
            for part in bot_reply:
                hist.append({"role": "assistant", "content": part})
        else:
            hist.append({"role": "assistant", "content": bot_reply})

        if auto_tts and not audio_path:
            plain_reply = bot_reply[0] if isinstance(bot_reply, list) else bot_reply
            speak_text_aloud(plain_reply)

        save_chats(db)
        return (
            {"text": "", "files": list()},
            hist,
            db,
            gr.update(choices=get_chat_choices(db), value=current_id),
            audio_path
        )

    def on_select_chat(selected_id, db):
        if selected_id and selected_id in db:
            return selected_id, db[selected_id]["messages"]
        return selected_id, list()

    def on_new_chat(db):
        new_id = str(uuid.uuid4())[:8]
        db[new_id] = {"title": "Новый диалог", "messages": list()}
        save_chats(db)
        return new_id, list(), db, gr.update(choices=get_chat_choices(db), value=new_id)

    def on_delete_chat(current_id, db):
        if current_id in db:
            del db[current_id]
        if not db:
            new_id = str(uuid.uuid4())[:8]
            db[new_id] = {"title": "Новый диалог", "messages": list()}
        next_id = list(db.keys())[-1]
        save_chats(db)
        return next_id, db[next_id]["messages"], db, gr.update(choices=get_chat_choices(db), value=next_id)

    scan_pc_btn.click(
        lambda cid, db, mod, tts: run_quick_command("Проверь ПК на вирусы", cid, db, mod, tts),
        inputs=[current_id_state, chats_state, model_dropdown, auto_tts_checkbox],
        outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out]
    )
    scan_miner_btn.click(
        lambda cid, db, mod, tts: run_quick_command("Проверь процессы на майнеры и отключи", cid, db, mod, tts),
        inputs=[current_id_state, chats_state, model_dropdown, auto_tts_checkbox],
        outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out]
    )
    scan_file_btn.upload(
        on_scan_uploaded_file,
        inputs=[scan_file_btn, current_id_state, chats_state, auto_tts_checkbox],
        outputs=[chatbot, chats_state, audio_out]
    )
    clean_cache_btn.click(
        lambda cid, db, mod, tts: run_quick_command("Очисти кэш ПК", cid, db, mod, tts),
        inputs=[current_id_state, chats_state, model_dropdown, auto_tts_checkbox],
        outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out]
    )
    flush_dns_btn.click(
        lambda cid, db, mod, tts: run_quick_command("Сброс DNS", cid, db, mod, tts),
        inputs=[current_id_state, chats_state, model_dropdown, auto_tts_checkbox],
        outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out]
    )
    net_off_btn.click(
        lambda cid, db, mod, tts: run_quick_command("Отключи интернет", cid, db, mod, tts),
        inputs=[current_id_state, chats_state, model_dropdown, auto_tts_checkbox],
        outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out]
    )
    net_on_btn.click(
        lambda cid, db, mod, tts: run_quick_command("Включи интернет", cid, db, mod, tts),
        inputs=[current_id_state, chats_state, model_dropdown, auto_tts_checkbox],
        outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out]
    )
    sys_mon_btn.click(
        lambda cid, db, mod, tts: run_quick_command("Нагрузка ПК", cid, db, mod, tts),
        inputs=[current_id_state, chats_state, model_dropdown, auto_tts_checkbox],
        outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out]
    )

    msg_box.submit(
        on_submit,
        inputs=[msg_box, current_id_state, chats_state, model_dropdown, auto_tts_checkbox],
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

