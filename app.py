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
from concurrent.futures import ThreadPoolExecutor, as_completed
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
SILERO_MODEL = None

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
    models_map = {
        "🤝 Совет всех нейросетей (Мульти-агент)": ("council", "multi")
    }
    if api_key:
        try:
            res = requests.get(
                MODELS_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=10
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
        "llama-3.3-70b-versatile",
        "llama-3.1-8b-instant"
    ]
    for mid in fallback_models:
        label = f"☁️ Groq: {mid}"
        if label not in models_map:
            models_map[label] = ("groq", mid)

    models_map["💻 Локальная Qwen 2.5 VL 3B (Ollama, офлайн)"] = ("ollama", OLLAMA_VISION_MODEL)
    return models_map

AVAILABLE_MODELS = fetch_all_groq_models()
DEFAULT_MODEL_LABEL = "🤝 Совет всех нейросетей (Мульти-агент)"

SKILLS_DIR = os.path.join(DOWNLOADS_DIR, "awesome-free-astra-6.3-main", "awesome-free-astra-6.3-main", "skills")
def load_astra_skills():
    skills = {"🧠 Авто-выбор навыка (Умный)": "AUTO", "⚡ Универсальный гений": "Используй системное мышление: разбей задачу на этапы, проверь граничные случаи, дай точный и проверенный результат без воды."}
    if os.path.isdir(SKILLS_DIR):
        for sd in sorted(os.listdir(SKILLS_DIR)):
            sm = os.path.join(SKILLS_DIR, sd, "SKILL.md")
            if os.path.isfile(sm):
                try:
                    txt = open(sm, encoding="utf-8").read()
                    body = txt.split("---", 2)[-1].strip() if txt.startswith("---") else txt
                    skills[f"🎯 Astra: {sd}"] = body[:2500]
                except Exception: pass
    skills["💻 Senior Архитектор и Кодер"] = "Проектируй чистую, отказоустойчивую архитектуру. Пиши полный рабочий код с обработкой ошибок, без заглушек."
    skills["🐞 Охотник за багами (Debug)"] = "Найди корневую причину ошибки, объясни почему она возникла и дай точное исправление с проверкой."
    skills["🛡️ Эксперт по безопасности"] = "Проверяй код, ссылки и систему на уязвимости, скрытые угрозы, утечки ключей и вредоносную активность."
    return skills
ASTRA_SKILLS = load_astra_skills()

SKILLS_DIR = os.path.join(DOWNLOADS_DIR, "awesome-free-astra-6.3-main", "awesome-free-astra-6.3-main", "skills")
def load_astra_skills():
    skills = {"🧠 Авто-выбор навыка (Умный)": "AUTO", "⚡ Универсальный гений": "Мысли системно, проверяй логику, отвечай точно и без воды."}
    if os.path.isdir(SKILLS_DIR):
        for sd in sorted(os.listdir(SKILLS_DIR)):
            sm = os.path.join(SKILLS_DIR, sd, "SKILL.md")
            if os.path.isfile(sm):
                try:
                    txt = open(sm, encoding="utf-8").read()
                    parts = txt.split("---", 2)
                    body = parts[2].strip() if len(parts) > 2 else txt
                    skills[f"🎯 Astra: {sd}"] = body[:2500]
                except Exception: pass
    skills["💻 Senior Архитектор и Кодер"] = "Проектируй чистую архитектуру и пиши полный рабочий код."
    skills["🛡️ Эксперт по безопасности"] = "Проверяй код и систему на угрозы и уязвимости."
    return skills
ASTRA_SKILLS = load_astra_skills()

SKILLS_DIR = os.path.join(DOWNLOADS_DIR, "awesome-free-astra-6.3-main", "awesome-free-astra-6.3-main", "skills")
def load_astra_skills():
    skills = {"🧠 Авто-выбор навыка (Умный)": "AUTO", "⚡ Универсальный гений": "Мысли системно, проверяй логику, отвечай точно и без воды."}
    if os.path.isdir(SKILLS_DIR):
        for sd in sorted(os.listdir(SKILLS_DIR)):
            sm = os.path.join(SKILLS_DIR, sd, "SKILL.md")
            if os.path.isfile(sm):
                try:
                    txt = open(sm, encoding="utf-8").read()
                    parts = txt.split("---", 2)
                    body = parts[2].strip() if len(parts) > 2 else txt
                    skills[f"🎯 Astra: {sd}"] = body[:2500]
                except Exception: pass
    skills["💻 Senior Архитектор и Кодер"] = "Проектируй чистую архитектуру и пиши полный рабочий код."
    skills["🛡️ Эксперт по безопасности"] = "Проверяй код и систему на угрозы и уязвимости."
    return skills
ASTRA_SKILLS = load_astra_skills()

SKILLS_DIR = os.path.join(DOWNLOADS_DIR, "awesome-free-astra-6.3-main", "awesome-free-astra-6.3-main", "skills")
def load_astra_skills():
    skills = {"🧠 Авто-выбор навыка (Умный)": "AUTO", "⚡ Универсальный гений": "Мысли системно, проверяй логику, отвечай точно и без воды."}
    if os.path.isdir(SKILLS_DIR):
        for sd in sorted(os.listdir(SKILLS_DIR)):
            sm = os.path.join(SKILLS_DIR, sd, "SKILL.md")
            if os.path.isfile(sm):
                try:
                    txt = open(sm, encoding="utf-8").read()
                    parts = txt.split("---", 2)
                    body = parts[2].strip() if len(parts) > 2 else txt
                    skills[f"🎯 Astra: {sd}"] = body[:2500]
                except Exception: pass
    skills["💻 Senior Архитектор и Кодер"] = "Проектируй чистую архитектуру и пиши полный рабочий код."
    skills["🛡️ Эксперт по безопасности"] = "Проверяй код и систему на угрозы и уязвимости."
    return skills
ASTRA_SKILLS = load_astra_skills()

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
    if len(user_text.strip()) < 15:
        return
    memories = load_memory()
    existing = "\n".join(f"- {m}" for m in memories) if memories else "Пока пусто"
    prompt = (
        "Содержит ли это сообщение новый важный факт о пользователе или постоянное правило для ассистента?\n"
        f"Уже в памяти:\n{existing}\n\nСообщение: «{user_text}»\n\n"
        "Если есть новый факт — запиши его одним коротким предложением от третьего лица. Иначе ответь строго: NONE"
    )
    extracted = ask_ai([{"role": "user", "content": prompt}], max_tokens=80, temp=0.1, use_memory=False, selected_model="☁️ Groq: llama-3.1-8b-instant").strip()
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
            json.dump(chats_db, f, ensure_ascii=False, indent=2, default=str)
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
    clean_text = clean_text.replace("Ответ может быть неверным — это незаконченная модель.", "").strip()
    if not clean_text:
        return None
    temp_audio = os.path.join(tempfile.gettempdir(), f"tts_{os.urandom(4).hex()}.mp3")

    async def _save_tts():
        communicate = edge_tts.Communicate(clean_text[:1500], VOICE_NAME)
        await communicate.save(temp_audio)

    try:
        asyncio.run(asyncio.wait_for(_save_tts(), timeout=2.5))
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
def fetch_page_snippet(url):
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        r = requests.get(url, headers=headers, timeout=3)
        r.raise_for_status()
        text = re.sub(r'<(script|style).*?>.*?</\1>', ' ', r.text, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r'<[^>]+>', ' ', text)
        text = re.sub(r'\s+', ' ', text).strip()
        return text[:2000]
    except Exception:
        return ""

def search_web(query):
    now = datetime.now()
    clean_q = re.sub(r'^(найди|поищи|узнай|посмотри|загугли)\s+(в\s+интернете|в\s+сети|в\s+браузере)?\s*', '', query, flags=re.IGNORECASE).strip()
    date_words = ("погода", "курс", "доллар", "евро", "новости сегодня", "сегодня")
    search_query = f"{clean_q} {now.strftime('%d.%m.%Y')}" if any(w in clean_q.lower() for w in date_words) else clean_q
    try:
        results = DDGS().text(search_query, region="ru-ru", max_results=4)
        if not results:
            return "", list()
        blocks = list()
        links = list()
        for i, r in enumerate(results, 1):
            title = r.get('title', '')
            body = r.get('body', '')
            href = r.get('href', '')
            extra = fetch_page_snippet(href) if i == 1 and href else ""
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
            response = requests.post(hf_url, headers=headers, json={"inputs": prompt_clean}, timeout=45)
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
        response = requests.get(url, timeout=45)
        response.raise_for_status()
        pil_img = Image.open(BytesIO(response.content))
        return save_pil_image(pil_img)
    except Exception as e:
        return f"Не удалось сгенерировать картинку: {e}"
def edit_image_local(image_path, russian_instruction):
    global LOCAL_EDIT_PIPE
    eng_edit = ask_ai(
        [{"role": "user", "content": f"Translate this photo editing instruction to a short English command. Output ONLY the English command: {russian_instruction}"}],
        max_tokens=80,
        temp=0.2,
        use_memory=False,
        selected_model="☁️ Groq: llama-3.1-8b-instant"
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
    clean_q = site_query.strip()
    direct_url = ask_ai(
        [{"role": "user", "content": f"Напиши ТОЛЬКО прямой официальный URL (начинающийся с https://) для запроса: '{clean_q}'. Например: https://youtube.com или https://github.com. Никакого лишнего текста!"}],
        max_tokens=40,
        temp=0.1,
        use_memory=False,
        selected_model="☁️ Groq: llama-3.1-8b-instant"
    ).strip().strip('`"\'.')

    url_match = re.search(r'(https?://[^\s\)\]]+)', direct_url)
    if url_match:
        target_url = url_match.group(1)
        webbrowser.open(target_url)
        return f"🌐 Открываю в браузере: **{target_url}**"

    try:
        results = DDGS().text(f"{clean_q} официальный сайт", region="ru-ru", max_results=2)
        if results and results[0].get("href"):
            webbrowser.open(results[0]["href"])
            return f"🌐 Открываю в браузере: **{results[0]['href']}**"
    except Exception:
        pass

    search_url = f"https://ya.ru{urllib.parse.quote(clean_q)}"
    webbrowser.open(search_url)
    return f"🌐 Открываю поиск в браузере: **{clean_q}**"
def call_single_groq_model(model_id, messages, max_tokens=1500, temp=0.25):
    api_key = get_groq_key()
    if not api_key:
        return None
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": model_id,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temp
    }
    try:
        res = requests.post(GROQ_URL, headers=headers, json=payload, timeout=20)
        res.raise_for_status()
        return res.json()["choices"][0]["message"]["content"]
    except Exception:
        return None

def ask_council_ai(messages, max_tokens=2000, temp=0.25):
    council_models = [
        ("GPT-OSS 120B", "openai/gpt-oss-120b"),
        ("Llama 3.3 70B", "llama-3.3-70b-versatile"),
        ("Qwen 3 32B", "qwen/qwen3-32b"),
        ("Kimi K2", "moonshotai/kimi-k2-instruct")
    ]
    opinions = {}

    def _worker(name_and_id):
        name, mid = name_and_id
        ans = call_single_groq_model(mid, messages, max_tokens=1000, temp=temp)
        return name, ans

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(_worker, item) for item in council_models]
        for fut in as_completed(futures, timeout=6):
            try:
                name, ans = fut.result()
                if ans and len(ans.strip()) > 10:
                    opinions[name] = ans.strip()
            except Exception:
                pass

    if not opinions:
        return ask_ai(messages, max_tokens=max_tokens, temp=temp, selected_model="💻 Локальная Qwen 2.5 VL 3B (Ollama, офлайн)")

    if len(opinions) == 1:
        only_name, only_ans = next(iter(opinions.items()))
        return f"{only_ans}\n\n*(Ответила модель: {only_name})*"

    opinions_block = "\n\n".join(f"--- Мнение {name} ---\n{text}" for name, text in opinions.items())
    user_q = messages[-1].get("content", "")
    synth_prompt = [
        {
            "role": "system",
            "content": (
                "Ты — Главный координатор Совета нейросетей. Несколько сильных моделей независимо ответили на запрос пользователя. "
                "Проанализируй все их ответы, отбрось ошибки, объедини самые точные факты, лучший код и лучшие идеи в ОДИН максимально умный, "
                "структурированный и чёткий ответ на русском языке. Не пиши лишних вступлений."
            )
        },
        {
            "role": "user",
            "content": f"Запрос пользователя:\n{user_q}\n\nОтветы участников совета:\n{opinions_block}"
        }
    ]
    final_ans = call_single_groq_model("openai/gpt-oss-120b", synth_prompt, max_tokens=max_tokens, temp=0.2)
    if not final_ans:
        final_ans = next(iter(opinions.values()))

    participants = ", ".join(opinions.keys())
    return f"{final_ans}\n\n---\n🤝 *В совете участвовали: {participants}*"

def ask_ai(messages, max_tokens=1500, temp=0.25, use_vision=False, use_memory=True, selected_model=DEFAULT_MODEL_LABEL):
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

    provider, model_id = AVAILABLE_MODELS.get(selected_model, ("council", "multi"))

    if not use_vision and provider == "council":
        return ask_council_ai(final_messages, max_tokens=max_tokens, temp=temp)

    if not use_vision and provider == "groq":
        ans = call_single_groq_model(model_id, final_messages, max_tokens=max_tokens, temp=temp)
        if ans:
            return ans

    payload = {
        "model": OLLAMA_VISION_MODEL,
        "messages": final_messages,
        "stream": False,
        "options": {"num_predict": max_tokens, "temperature": temp}
    }
    try:
        res = requests.post(OLLAMA_URL, json=payload, timeout=90)
        res.raise_for_status()
        return res.json()["message"]["content"]
    except Exception as e:
        return f"Ошибка связи с ИИ (проверьте интернет для Groq или запустите Ollama): {e}"

def set_clipboard_text(text):
    ctypes.windll.user32.OpenClipboard(0)
    ctypes.windll.user32.EmptyClipboard()
    h_mem = ctypes.windll.kernel32.GlobalAlloc(0x2000, (len(text) + 1) * 2)
    p_mem = ctypes.windll.kernel32.GlobalLock(h_mem)
    ctypes.cdll.msvcrt.wcscpy(ctypes.c_wchar_p(p_mem), text)
    ctypes.windll.kernel32.GlobalUnlock(h_mem)
    ctypes.windll.user32.SetClipboardData(13, h_mem)
    ctypes.windll.user32.CloseClipboard()

def run_pilot_action(user_text):
    lower = user_text.lower()

    # 1. Прямая замена кода в браузере/редакторе сайта (Ctrl+A -> Ctrl+V)
    code_edit_triggers = ("замени код", "измени код", "перепиши код", "обнови код на сайте", "вставь новый код")
    if any(lower.startswith(t) for t in code_edit_triggers):
        if not HAS_PYAUTOGUI:
            return "Для замены кода в браузере установите `pyautogui` (`pip install pyautogui`)."
        task = user_text.split(":", 1)[1].strip() if ":" in user_text else user_text
        new_code = ask_ai(
            [
                {"role": "system", "content": "Ты — Senior Fullstack разработчик. Напиши ТОЛЬКО чистый готовый код без пояснений, без слов 'Вот код' и БЕЗ markdown-обёрток ```."},
                {"role": "user", "content": task}
            ],
            max_tokens=3000,
            temp=0.2,
            selected_model="☁️ Groq: openai/gpt-oss-120b"
        ).strip()
        new_code = re.sub(r'^```[\w]*\n|```\$', '', new_code, flags=re.MULTILINE).strip()

        set_clipboard_text(new_code)
        time.sleep(3.0)
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.2)
        pyautogui.hotkey("ctrl", "v")
        return f"🤖 **Режим пилота (Замена кода):** код сгенерирован ({len(new_code)} симв.), выделено старое содержимое (`Ctrl+A`) и вставлен новый код (`Ctrl+V`)!"

    # 2. Автооткрытие cmd и выполнение задачи (например: «создай ии...» или «выполни в cmd...»)
    cmd_triggers = ("открой cmd", "запусти в cmd", "выполни в cmd", "в командной строке")
    if any(t in lower for t in cmd_triggers) or (lower.startswith("создай ии") or lower.startswith("создай проект")):
        cmd_instruction = ask_ai(
            [
                {"role": "system", "content": "Сгенерируй ОДНУ безопасную команду Windows CMD (можно через &&), которая выполнит задачу пользователя в папке %USERPROFILE%\\Desktop. Ответь ТОЛЬКО самой командой без пояснений и кавычек ```."},
                {"role": "user", "content": user_text}
            ],
            max_tokens=200,
            temp=0.1,
            use_memory=False,
            selected_model="☁️ Groq: llama-3.3-70b-versatile"
        ).strip().strip('`')
        subprocess.Popen(f'start cmd /k "{cmd_instruction}"', shell=True)
        return f"💻 **Открыл командную строку (`cmd`) и запустил выполнение:**\n`{cmd_instruction}`"

    if not HAS_PYAUTOGUI:
        return None

    if lower.startswith(("напиши текст ", "введи текст ", "напечатай ")):
        txt_to_type = user_text.split(" ", 2)[-1] if len(user_text.split(" ")) > 2 else ""
        if txt_to_type:
            time.sleep(0.5)
            set_clipboard_text(txt_to_type)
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
                raw_ans = ask_ai([{"role": "user", "content": audit_prompt}], max_tokens=600, temp=0.1, use_memory=False, selected_model="☁️ Groq: openai/gpt-oss-120b").strip()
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

    if any(w in lower for w in ("нагрузка пк", "нагрузка на пк", "температура", "загрузка процессора", "состояние пк", "мониторинг")):
        import psutil
        cpu = psutil.cpu_percent(interval=0.4)
        ram = psutil.virtual_memory()
        ram_used = round(ram.used / (1024 ** 3), 1)
        ram_tot = round(ram.total / (1024 ** 3), 1)
        disk = psutil.disk_usage("C:/")
        d_free = round(disk.free / (1024 ** 3), 1)
        d_tot = round(disk.total / (1024 ** 3), 1)
        return (
            f"📊 **Состояние и нагрузка ПК:**\n\n"
            f"- **Процессор (CPU):** {cpu}%\n"
            f"- **Оперативная память (RAM):** {ram_used} / {ram_tot} ГБ ({ram.percent}%)\n"
            f"- **Диск C:** свободно {d_free} ГБ из {d_tot} ГБ"
        )

    if any(w in lower for w in ("отключи интернет", "отключи сеть", "выключи интернет", "выключи вайфай", "выключи wi-fi")):
        subprocess.run(["ipconfig", "/release"], capture_output=True)
        return "🔌 **Сетевое соединение ПК с роутером разорвано!** Интернет отключён (работаю в офлайн-режиме). Чтобы вернуть связь, напишите «Включи интернет»."

    if any(w in lower for w in ("включи интернет", "включи сеть", "верни интернет", "включи вайфай", "включи wi-fi")):
        subprocess.run(["ipconfig", "/renew"], capture_output=True)
        return "🟢 **Сетевое соединение с роутером восстановлено!** Интернет снова работает."

    if any(w in lower for w in ("сброс dns", "сбрось dns", "ускорь интернет", "ускорение сети", "кэш dns")):
        subprocess.run(["ipconfig", "/flushdns"], capture_output=True)
        t0 = time.time()
        try:
            requests.get("https://ya.ru", timeout=5)
            ping_ms = round((time.time() - t0) * 1000)
            net_msg = f"Отклик сети отличный: **{ping_ms} мс**."
        except Exception:
            net_msg = "Кэш DNS очищен (проверьте подключение к интернету)."
        return f"🌐 **Сброс DNS-кэша и обновление сети выполнены!**\n\nСтарые сетевые маршруты очищены. {net_msg}"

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
                [{"role": "user", "content": f"Напиши ТОЛЬКО имя процесса Windows (.exe) для закрытия программы '{target}'. Без лишних слов."}],
                max_tokens=20,
                temp=0.1,
                use_memory=False,
                selected_model="☁️ Groq: llama-3.1-8b-instant"
            ).strip().strip('`"\'')
        try:
            subprocess.run(["taskkill", "/f", "/im", exe_name], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return f"Закрыл программу **{target}** (`{exe_name}`)."
        except Exception:
            return f"Не удалось закрыть `{exe_name}` (возможно, программа не запущена)."

    url_match = re.search(r'(https?://[^\s]+)', user_text)
    if url_match and "github.com" in url_match.group(1) and any(w in lower for w in ("скачай", "загрузи", "download")):
        gh_url = url_match.group(1).rstrip("/")
        if gh_url.endswith(".git"): gh_url = gh_url[:-4]
        if "/blob/" in gh_url:
            raw_url = gh_url.replace("https://github.com", "https://githubusercontent.com").replace("/blob/", "/")
            fname = os.path.basename(raw_url)
        else:
            parts = gh_url.replace("https://github.com", "").split("/")
            repo_base = f"https://github.com/{parts[1]}/{parts[2]}" if len(parts) >= 3 else gh_url
            raw_url = repo_base + "/archive/refs/heads/main.zip"
            fname = (parts[2] if len(parts) >= 3 else "repo") + ".zip"
        save_path = os.path.join(DOWNLOADS_DIR, fname)
        try:
            r = requests.get(raw_url, stream=True, timeout=60)
            if r.status_code == 404 and raw_url.endswith("/main.zip"):
                r = requests.get(raw_url.replace("/main.zip", "/master.zip"), stream=True, timeout=60)
            r.raise_for_status()
            with open(save_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=8192):
                    f.write(chunk)
            return [f"📥 **Скачал с GitHub (`{fname}`) в папку Загрузки:**", {"path": save_path}]
        except Exception as e:
            return f"Не удалось скачать с GitHub: {e}"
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
            use_memory=False,
            selected_model="☁️ Groq: llama-3.1-8b-instant"
        ).strip().strip('"\'.')
        try:
            subprocess.Popen(
                f'start cmd /k "winget install --name "{app_query}" --accept-package-agreements --accept-source-agreements"',
                shell=True
            )
            return f"Запустил поиск и установку {app_query} через Windows Package Manager."
        except Exception as e:
            return f"Ошибка запуска winget: {e}"

    # 100% открытие любых сайтов и программ по любым формулировкам
    open_pattern = re.match(
        r'^(?:пожалуйста\s+|можешь\s+|быстро\s+)?(?:открой|запусти|включи|зайди\s+на|перейди\s+на|перейди\s+в|покажи\s+сайт|открой\s+сайт)\s+(.+)$',
        lower
    )
    if open_pattern or lower.startswith(("http://", "https://", "www.")):
        target = open_pattern.group(1).strip() if open_pattern else user_text.strip()
        target_lower = target.lower().replace("сайт ", "").replace("в браузере", "").strip()

        shortcuts = {
            "ютуб": "https://youtube.com",
            "youtube": "https://youtube.com",
            "вк": "https://vk.com",
            "вконтакте": "https://vk.com",
            "яндекс": "https://ya.ru",
            "гугл": "https://google.com",
            "гитхаб": "https://github.com",
            "github": "https://github.com",
            "телеграм веб": "https://telegram.org",
            "рутуб": "https://rutube.ru",
            "кинопоиск": "https://kinopoisk.ru",
            "циан": "https://cian.ru",
            "авито": "https://avito.ru",
            "озон": "https://ozon.ru",
            "вб": "https://wildberries.ru",
            "вайлдберриз": "https://wildberries.ru",
            "госуслуги": "https://gosuslugi.ru",
            "почта": "https://yandex.ru",
            "загрузки": DOWNLOADS_DIR,
            "блокнот": "notepad.exe",
            "калькулятор": "calc.exe",
            "проводник": "explorer.exe",
            "диспетчер задач": "taskmgr.exe",
            "настройки": "ms-settings:"
        }
        for key, action in shortcuts.items():
            if key == target_lower or key in target_lower:
                if action.startswith("http"):
                    webbrowser.open(action)
                else:
                    os.startfile(action)
                return f"🌐 Открываю **{target}**"

        if target_lower.startswith(("http://", "https://", "www.")) or ("." in target_lower and " " not in target_lower):
            url = target if target_lower.startswith("http") else f"https://{target}"
            webbrowser.open(url)
            return f"🌐 Открываю сайт **{url}**"

        local_apps = {
            "paint": "mspaint.exe",
            "пейнт": "mspaint.exe",
            "ворд": "winword.exe",
            "эксель": "excel.exe",
            "дискорд": "Discord.exe",
            "стим": "steam.exe"
        }
        for app_k, app_exe in local_apps.items():
            if app_k in target_lower:
                try:
                    subprocess.Popen(f'start "" "{app_exe}"', shell=True)
                    return f"🚀 Запускаю **{target}**"
                except Exception:
                    pass

        return open_site_in_browser(target)

    return None


def process_turn(user_text, files, chat_history, selected_model=DEFAULT_MODEL_LABEL, selected_skill="🧠 Авто-выбор навыка (Умный)"):
    image_exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
    audio_exts = {".wav", ".mp3", ".ogg", ".webm", ".m4a", ".flac"}
    images_b64 = list()
    docs_text = ""
    voice_used = False

    for raw_f in files:
        f_path = raw_f.get("path", "") if isinstance(raw_f, dict) else str(raw_f)
        if not f_path: continue
        ext = os.path.splitext(f_path)[1].lower()
        if ext in audio_exts:
            recognized = speech_to_text(f_path)
            if recognized and not recognized.startswith("[Ошибка"):
                user_text = f"{user_text} {recognized}".strip()
                voice_used = True
            elif recognized:
                return user_text, recognized, None
        elif ext in image_exts:
            im = Image.open(f_path).convert("RGB")
            im.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
            b = BytesIO()
            im.save(b, format="JPEG", quality=82)
            images_b64.append(base64.b64encode(b.getvalue()).decode("utf-8"))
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
            use_memory=False,
            selected_model="☁️ Groq: llama-3.1-8b-instant"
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
                        timeout=6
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
            use_memory=False,
            selected_model="☁️ Groq: llama-3.1-8b-instant"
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

    if files and any(w in lower_text for w in ("скачай", "сохрани в загрузки", "загрузи к себе")):
        saved_names = []
        for fp in files:
            dst = os.path.join(DOWNLOADS_DIR, os.path.basename(fp))
            shutil.copy2(fp, dst)
            saved_names.append(os.path.basename(fp))
        res_msg = "📥 **Сохранил прикреплённые файлы в папку Загрузки:** " + ", ".join(f"`{n}`" for n in saved_names)
        return user_text, prefix + res_msg, wrap_audio("Файлы сохранены в папку Загрузки.")

    if images_b64 or docs_text:
        edit_triggers = (
            "убери", "удали", "замени", "измени", "поменяй", "отредактируй", "перерисуй",
            "сделай", "добавь", "перекрась", "улучши фото", "обработай", "нарисуй на"
        )
        image_paths = [p for p in files if os.path.splitext(p)[1].lower() in image_exts]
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
            {"role": "system", "content": "Ты — умный, внимательный ИИ-помощник. Точно считывай текст с фото и документов, рассуждай логично и отвечай подробно на русском языке."},
            user_msg
        ]
        ans = None
        if images_b64 and get_groq_key():
            try:
                r = requests.post(GROQ_URL, headers={"Authorization": f"Bearer {get_groq_key()}", "Content-Type": "application/json"}, json={"model": "meta-llama/llama-4-scout-17b-16e-instruct", "messages": [{"role": "user", "content": [{"type": "text", "text": prompt_text}, {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{images_b64[0]}"}}]}], "max_tokens": 1500, "temperature": 0.2}, timeout=25)
                r.raise_for_status()
                ans = r.json()["choices"][0]["message"]["content"]
            except Exception: ans = None
        if not ans:
            ans = ask_ai(messages, max_tokens=1800, temp=0.25, use_vision=bool(images_b64), selected_model=selected_model)
        return user_text or "Анализ файла", prefix + ans, wrap_audio(ans)

    auto_learn_from_message(user_text)
    skill_instruction = ASTRA_SKILLS.get(selected_skill, "")
    if skill_instruction == "AUTO":
        if any(w in lower_text for w in ("код", "ошибк", "баг", "скрипт", "python", "html", "сайт", "функц")):
            skill_instruction = ASTRA_SKILLS.get("💻 Senior Архитектор и Кодер", "")
        elif any(w in lower_text for w in ("вирус", "взлом", "безопасн", "майнер", "защит")):
            skill_instruction = ASTRA_SKILLS.get("🛡️ Эксперт по безопасности", "")
        else:
            skill_instruction = ASTRA_SKILLS.get("⚡ Универсальный гений", "")
    skill_instruction = ASTRA_SKILLS.get(selected_skill, "")
    if skill_instruction == "AUTO":
        if any(w in lower_text for w in ("код", "ошибк", "баг", "скрипт", "python", "html", "сайт", "функц")):
            skill_instruction = ASTRA_SKILLS.get("💻 Senior Архитектор и Кодер", "")
        elif any(w in lower_text for w in ("вирус", "взлом", "безопасн", "майнер", "защит")):
            skill_instruction = ASTRA_SKILLS.get("🛡️ Эксперт по безопасности", "")
        else:
            skill_instruction = ASTRA_SKILLS.get("⚡ Универсальный гений", "")
    skill_instruction = ASTRA_SKILLS.get(selected_skill, "")
    if skill_instruction == "AUTO":
        if any(w in lower_text for w in ("код", "ошибк", "баг", "скрипт", "python", "html", "сайт", "функц")):
            skill_instruction = ASTRA_SKILLS.get("💻 Senior Архитектор и Кодер", "")
        elif any(w in lower_text for w in ("вирус", "взлом", "безопасн", "майнер", "защит")):
            skill_instruction = ASTRA_SKILLS.get("🛡️ Эксперт по безопасности", "")
        else:
            skill_instruction = ASTRA_SKILLS.get("⚡ Универсальный гений", "")
    skill_instruction = ASTRA_SKILLS.get(selected_skill, "")
    if skill_instruction == "AUTO":
        if any(w in lower_text for w in ("код", "ошибк", "баг", "скрипт", "python", "html", "сайт", "функц")):
            skill_instruction = ASTRA_SKILLS.get("💻 Senior Архитектор и Кодер", "")
        elif any(w in lower_text for w in ("вирус", "взлом", "безопасн", "майнер", "защит")):
            skill_instruction = ASTRA_SKILLS.get("🛡️ Эксперт по безопасности", "")
        else:
            skill_instruction = ASTRA_SKILLS.get("⚡ Универсальный гений", "")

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
            f"Ты — сверхразумный, проницательный и максимально полезный персональный ИИ-помощник на Windows. Текущая дата: {today_str}. "
            "Правила мышления:\n"
            "1. Сначала мысленно разбей задачу пользователя на шаги, проверь логику и только потом выдавай чёткий, глубокий и практичный ответ.\n"
            "2. Никогда не лей воду, не отказывайся писать обычный код (Python-ботов, локальные нейросети, терминальные скрипты — это стандартная разработка, здесь нет нарушения авторских прав) и не говори, что у тебя нет доступа в интернет.\n"
            "3. Если пользователь просит написать или исправить код — выдавай полностью рабочий, проверенный код без обрезков.\n"
            "4. Если ниже приведены свежие результаты поиска из интернета — опирайся строго на их факты и цифры.\n" + f"Активный профессиональный навык: {skill_instruction}"
        )
    }]

    for m in chat_history[-30:]:
        if isinstance(m.get("content"), str):
            clean_hist = m["content"].replace("\n\n> ⚠️ *Ответ может быть неверным — это незаконченная модель.*", "")
            messages.append({"role": m["role"], "content": clean_hist})

    user_prompt = f"Вопрос (на {today_str}): {user_text}\n\nСвежие результаты из интернета:\n{web_context}" if web_context else user_text
    messages.append({"role": "user", "content": user_prompt})

    ans = ask_ai(messages, max_tokens=2200, temp=0.2, selected_model=selected_model)
    if source_links:
        ans += "\n\n**Источники:**\n" + "\n".join(source_links)
    return user_text, prefix + ans, wrap_audio(ans)

def speak_text_aloud(text):
    clean = re.sub(r'[*#`_\[\]]', '', str(text))
    clean = re.sub(r'https?://\S+', 'ссылка на экране', clean)
    clean = clean.replace("Ответ может быть неверным — это незаконченная модель.", "").strip()[:800]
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

LOG_F="screen_log.json"
def save_screen_log(q_txt,ans_txt):
    import json,datetime
    logs=json.load(open(LOG_F,encoding="utf-8")) if os.path.exists(LOG_F) else []
    ts=datetime.datetime.now().strftime(chr(37)+"H:"+chr(37)+"M:"+chr(37)+"S")
    logs.insert(0,"### "+ts+" - "+q_txt+nl+str(ans_txt))
    json.dump(logs[:20],open(LOG_F,"w",encoding="utf-8"),ensure_ascii=False,indent=2)
def get_screen_log():
    try:
        import json
        fp=os.path.join(BASE_DIR,"screen_log.json")
        if not os.path.exists(fp): return "Журнал пуст (нажмите F8)"
        logs=json.load(open(fp,encoding="utf-8"))
        return (chr(10)+"---"+chr(10)).join(logs) if logs else "Журнал пуст"
    except Exception as ex: return str(ex)

F8_BUSY = False
def on_f8_pressed():
    global F8_BUSY
    import io,base64,requests,winsound,json,time
    if F8_BUSY:
        try: winsound.Beep(350, 120)
        except Exception: pass
        return
    F8_BUSY = True
    try:
        from PIL import ImageGrab
        print(">>> F8 PRESSED! <<<", flush=True)
        winsound.Beep(800, 120)
        def wlog(txt):
            json.dump([time.ctime()+chr(10)+str(txt)], open(os.path.join(BASE_DIR,"screen_log.json"),"w",encoding="utf-8"), ensure_ascii=False)
        wlog("⏳ Делаю снимок и думаю...")
        try:
            img=ImageGrab.grab().convert("RGB")
            img.thumbnail((1024,1024))
            buf=io.BytesIO(); img.save(buf,format="JPEG",quality=75)
            b64=base64.b64encode(buf.getvalue()).decode("utf-8")
            pr="Отвечай строго на русском языке! Опиши, что изображено на этом скриншоте, и реши любую видимую на нём задачу или вопрос по шагам."
            d=dict(model="meta-llama/llama-4-scout-17b-16e-instruct",messages=[dict(role="user",content=[dict(type="text",text=pr),dict(type="image_url",image_url=dict(url="data:image/jpeg;base64,"+b64))])],max_tokens=1200,temperature=0.2)
            ans=None
            try:
                r=requests.post(GROQ_URL,headers=dict(Authorization="Bearer "+get_groq_key()),json=d,timeout=5)
                if r.ok: ans=r.json()["choices"][0]["message"]["content"]
            except Exception: pass
            if not ans:
                r2=requests.post(OLLAMA_URL,json=dict(model="llava",messages=[dict(role="user",content=pr,images=[b64])],stream=False),timeout=120)
                ans=r2.json()["message"]["content"] if r2.ok else "Ошибка Ollama: "+str(r2.status_code)
            wlog(ans)
            winsound.Beep(1100, 150)
            speak_text_aloud(ans)
        except Exception as ex:
            wlog("Сбой F8: "+str(ex))
    finally:
        F8_BUSY = False


def global_hotkey_worker():
    import ctypes, ctypes.wintypes
    u32 = ctypes.windll.user32
    u32.RegisterHotKey(None, 1, 0x0000, 0x77)
    u32.RegisterHotKey(None, 2, 0x0003, 0x53)
    u32.RegisterHotKey(None, 3, 0x0000, 0x73)
    u32.RegisterHotKey(None, 4, 0x0000, 0x78)
    msg = ctypes.wintypes.MSG()
    while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
        if msg.message == 0x0312:
            if msg.wParam in (1, 2, 3): threading.Thread(target=on_f8_pressed, daemon=True).start()
            elif msg.wParam == 4: webbrowser.open("http://127.0.0.1:7860")

threading.Thread(target=global_hotkey_worker, daemon=True).start()

initial_db = load_chats()
initial_chat_id = list(initial_db.keys())[-1]

def get_chat_choices(db):
    return [(f"💬 {data['title']}", cid) for cid, data in reversed(list(db.items()))]

def make_css(bg, fg, acc, font="inherit", rad="8px"):
    return f"body,.gradio-container{{background:{bg}!important;color:{fg}!important;font-family:{font}!important}} label,span,p,h1,h2,h3,textarea,input{{color:{fg}!important}} .block,.form{{background:rgba(255,255,255,0.03)!important;border-color:{acc}!important;border-radius:{rad}!important}} .steel-btn{{background:rgba(255,255,255,0.05)!important;border:1px solid {acc}!important;color:{acc}!important;border-radius:{rad}!important}}"
THEMES_CSS={"1. Perplexity":make_css("#191a1a","#ececec","#20b8cd"),"2. Matrix":make_css("#000000","#00ff41","#00ff41","monospace","4px"),"3. Obsidian":make_css("#13111c","#f3e8ff","#8b5cf6","inherit","10px"),"4. Carbon Gold":make_css("#141414","#fef3c7","#d97706"),"5. Nordic":make_css("#2e3440","#eceff4","#88c0d0"),"6. Crimson":make_css("#0f0f11","#ffe4e6","#e11d48","inherit","6px"),"7. Spotify":make_css("#121212","#ffffff","#1db954","inherit","20px"),"8. Minimal Zen":make_css("#18181b","#e4e4e7","#52525b"),"9. Glass":make_css("linear-gradient(135deg,#0f172a,#1e1b4b)","#e2e8f0","#38bdf8","inherit","12px"),"10. Retro 80s":make_css("#1a120b","#ffb000","#ffb000","monospace","2px")}
CUSTOM_CSS=THEMES_CSS["8. Minimal Zen"]+" .gradio-container{max-width:100%!important;padding:10px 18px!important} aside, .sidebar{zoom:1!important} body,.gradio-container,p,li,span,label,button,textarea,input{font-weight:600!important} h1,h2,h3,strong,b{font-weight:700!important} #resizable-chat{resize:vertical!important;overflow:auto!important;min-height:220px!important;max-height:85vh!important}"
with gr.Blocks(title="Супер-ИИ Агент",theme=gr.themes.Base(primary_hue="zinc",neutral_hue="zinc"),css=CUSTOM_CSS) as demo:
    chats_state=gr.State(initial_db)
    current_id_state=gr.State(initial_chat_id)
    theme_html=gr.HTML("")
    with gr.Sidebar(open=True,label="Меню",width=285):
        with gr.Row():
            new_chat_btn=gr.Button("➕ Новый чат",scale=4,elem_classes="steel-btn")
            del_chat_btn=gr.Button("🗑",scale=1,min_width=42,elem_classes="steel-btn")
        chat_selector=gr.Radio(choices=get_chat_choices(initial_db),value=initial_chat_id,show_label=False,interactive=True)
        with gr.Accordion("🛡️ Инструменты ПК",open=False):
            with gr.Row():
                scan_pc_btn=gr.Button("🛡️ Вирусы",size="sm",elem_classes="steel-btn")
                scan_miner_btn=gr.Button("⛏️ Майнеры",size="sm",elem_classes="steel-btn")
            with gr.Row():
                clean_cache_btn=gr.Button("🧹 Кэш",size="sm",elem_classes="steel-btn")
                sys_mon_btn=gr.Button("📊 ПК",size="sm",elem_classes="steel-btn")
            with gr.Row():
                flush_dns_btn=gr.Button("🌐 DNS",size="sm",elem_classes="steel-btn")
                scan_file_btn=gr.UploadButton("📁 Файл",file_count="single",size="sm",elem_classes="steel-btn")
            with gr.Row():
                net_off_btn=gr.Button("🔌 Сеть Off",size="sm",elem_classes="steel-btn")
                net_on_btn=gr.Button("🟢 Сеть On",size="sm",elem_classes="steel-btn")
        with gr.Accordion("⚙️ Настройки",open=False):
            theme_dropdown=gr.Dropdown(choices=list(THEMES_CSS.keys()),value="8. Minimal Zen",label="🎨 Тема",interactive=True)
            font_slider=gr.Slider(minimum=13,maximum=20,value=17,step=1,label="🔠 Размер шрифта",interactive=True)
            voice_radio=gr.Dropdown(choices=["👨 Мужской (Айдар)","👩 Женский (Ксения)"],value="👨 Мужской (Айдар)",label="🗣 Диктор",interactive=True)
            def on_change_voice(v):
                global VOICE_NAME
                VOICE_NAME="ru-RU-SvetlanaNeural" if "Женский" in str(v) else "ru-RU-DmitryNeural"
            voice_radio.change(on_change_voice,inputs=[voice_radio],outputs=[])
            auto_tts_checkbox=gr.Checkbox(label="🔊 Озвучка ответов",value=True)
            height_slider=gr.Slider(minimum=250,maximum=850,value=440,step=20,label="📏 Высота чата",interactive=True)
            gr.Markdown("`F9` чат • `F8` экран")
        with gr.Accordion("👁️ Журнал экрана (F8)",open=True):
            with gr.Row():
                snap_now_btn=gr.Button("📸 Экран (2с)",size="sm",elem_classes="steel-btn")
                refresh_log_btn=gr.Button("🔄 Обновить",size="sm",elem_classes="steel-btn")
                import time
                time.sleep(2)
            screen_log_md=gr.Markdown(get_screen_log())
            refresh_log_btn.click(get_screen_log,outputs=[screen_log_md])
    def solve_screen_btn():
        try:
            import time,io,base64,requests
            from PIL import ImageGrab
            time.sleep(2)
            img=ImageGrab.grab().convert("RGB")
            img.thumbnail((1024,1024))
            buf=io.BytesIO(); img.save(buf,format="JPEG",quality=70)
            b64=base64.b64encode(buf.getvalue()).decode("utf-8")
            pr="Отвечай строго на русском языке! Опиши, что изображено на этом скриншоте, и реши любую видимую на нём задачу или вопрос по шагам."
            d=dict(model="meta-llama/llama-4-scout-17b-16e-instruct",messages=[dict(role="user",content=[dict(type="text",text=pr),dict(type="image_url",image_url=dict(url="data:image/jpeg;base64,"+b64))])],max_tokens=1200,temperature=0.2)
            r=requests.post(GROQ_URL,headers=dict(Authorization="Bearer "+get_groq_key()),json=d,timeout=5)
            ans=r.json()["choices"][0]["message"]["content"] if r.ok else "API "+str(r.status_code)+" "+r.text[:150]
        except Exception:
            try:
                r2=requests.post(OLLAMA_URL,json=dict(model="llava",messages=[dict(role="user",content=pr,images=[b64])],stream=False),timeout=120)
                ans=r2.json()["message"]["content"] if r2.ok else "Groq SSL сбой (выключи VPN) и Ollama не запущена"
            except Exception as ex2: ans="Groq SSL сбой (попробуй без VPN) / Ollama: "+str(ex2)
        try: save_screen_log("Ekran",ans)
        except Exception: pass
        try: speak_text_aloud(ans)
        except Exception: pass
        return ans
    snap_now_btn.click(solve_screen_btn, outputs=[screen_log_md])

    def solve_screen_btn():
        try:
            import time,io,base64,requests
            from PIL import ImageGrab
            time.sleep(2)
            img=ImageGrab.grab().convert("RGB")
            img.thumbnail((1024,1024))
            buf=io.BytesIO(); img.save(buf,format="JPEG",quality=70)
            b64=base64.b64encode(buf.getvalue()).decode("utf-8")
            pr="Отвечай строго на русском языке! Опиши, что изображено на этом скриншоте, и реши любую видимую на нём задачу или вопрос по шагам."
            d=dict(model="meta-llama/llama-4-scout-17b-16e-instruct",messages=[dict(role="user",content=[dict(type="text",text=pr),dict(type="image_url",image_url=dict(url="data:image/jpeg;base64,"+b64))])],max_tokens=1200,temperature=0.2)
            r=requests.post(GROQ_URL,headers=dict(Authorization="Bearer "+get_groq_key()),json=d,timeout=5)
            ans=r.json()["choices"][0]["message"]["content"] if r.ok else "API "+str(r.status_code)+" "+r.text[:150]
        except Exception:
            try:
                r2=requests.post(OLLAMA_URL,json=dict(model="llava",messages=[dict(role="user",content=pr,images=[b64])],stream=False),timeout=120)
                ans=r2.json()["message"]["content"] if r2.ok else "Groq SSL сбой (выключи VPN) и Ollama не запущена"
            except Exception as ex2: ans="Groq SSL сбой (попробуй без VPN) / Ollama: "+str(ex2)
        try: save_screen_log("Ekran",ans)
        except Exception: pass
        try: speak_text_aloud(ans)
        except Exception: pass
        return ans


    with gr.Row():
        model_dropdown=gr.Dropdown(choices=list(AVAILABLE_MODELS.keys()),value=DEFAULT_MODEL_LABEL,label="Модель / Совет ИИ",scale=4,interactive=True)
        skill_dropdown=gr.Dropdown(choices=list(ASTRA_SKILLS.keys()),value="🧠 Авто-выбор навыка (Умный)",label="Навык ИИ",scale=4,interactive=True)
        refresh_models_btn=gr.Button("🔄",scale=1,min_width=50,elem_classes="steel-btn")
    def on_refresh_models():
        global AVAILABLE_MODELS
        AVAILABLE_MODELS = fetch_all_groq_models()
        keys = list(AVAILABLE_MODELS.keys())
        return gr.update(choices=keys, value=DEFAULT_MODEL_LABEL)

    refresh_models_btn.click(on_refresh_models, outputs=[model_dropdown])

    chatbot = gr.Chatbot(elem_id="resizable-chat",
        value=initial_db[initial_chat_id]["messages"],
        height=440,
        label="Чат"
    )
    msg_box = gr.MultimodalTextbox(
        sources=["microphone", "upload"],
        placeholder="Напишите запрос, «Замени код: ...», «Открой ютуб», «Создай ИИ...» или нажмите F9/F8...",
        show_label=False
    )
    audio_out = gr.Audio(label="Голосовой ответ", autoplay=True, visible=False)

    DISCLAIMER = "\n\n> ⚠️ *Ответ может быть неверным — это незаконченная модель.*"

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
        mp_exe = defender_paths if os.path.exists(defender_paths) else None
        if not mp_exe and os.path.exists(defender_paths):
            versions = sorted(os.listdir(defender_paths))
            if versions:
                cand = os.path.join(defender_paths, versions[-1], "MpCmdRun.exe")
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

        hist.append({"role": "assistant", "content": reply + DISCLAIMER})
        save_chats(db)
        audio_p = text_to_speech(reply) if auto_tts else None
        if auto_tts and not audio_p:
            speak_text_aloud(reply)
        return hist, db, audio_p

    def on_submit(message, current_id, db, selected_model, auto_tts, selected_skill="🧠 Авто-выбор навыка (Умный)"):
        try:
            user_text = message.get("text", "").strip() if isinstance(message, dict) else str(message)
            raw_files = message.get("files", list()) if isinstance(message, dict) else list()
            files = [f.get("path", "") if isinstance(f, dict) else str(f) for f in raw_files if f]
            turn_text = f"{user_text} (озвучь)" if (auto_tts and user_text and "озвучь" not in user_text.lower()) else user_text
            if current_id not in db:
                db[current_id] = {"title": "Новый диалог", "messages": list()}
            hist = db[current_id]["messages"]
            _, bot_reply, audio_path = process_turn(turn_text, files, hist, selected_model, selected_skill)
            display_user = f"🖼 [Файл] {user_text}" if files else (user_text or "📎 Файл")
            if db[current_id]["title"] == "Новый диалог" and display_user:
                db[current_id]["title"] = display_user[:35] + ("..." if len(display_user) > 35 else "")
            hist.append({"role": "user", "content": display_user})
            if isinstance(bot_reply, list):
                for part in bot_reply:
                    hist.append({"role": "assistant", "content": part})
                hist.append({"role": "assistant", "content": DISCLAIMER.strip()})
            else:
                hist.append({"role": "assistant", "content": str(bot_reply) + DISCLAIMER})
            if auto_tts and not audio_path:
                plain_r = bot_reply[0] if isinstance(bot_reply, list) else bot_reply
                speak_text_aloud(plain_r)
            save_chats(db)
            return {"text": "", "files": list()}, hist, db, gr.update(choices=get_chat_choices(db), value=current_id), audio_path
        except Exception as err:
            if current_id not in db: db[current_id] = {"title": "Диалог", "messages": list()}
            db[current_id]["messages"].append({"role": "assistant", "content": f"⚠️ Ошибка обработки: {err}"})
            return {"text": "", "files": list()}, db[current_id]["messages"], db, gr.update(choices=get_chat_choices(db), value=current_id), None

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

    scan_pc_btn.click(lambda cid, db, mod, tts: run_quick_command("Проверь ПК на вирусы", cid, db, mod, tts), inputs=[current_id_state, chats_state, model_dropdown, auto_tts_checkbox], outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out])
    scan_miner_btn.click(lambda cid, db, mod, tts: run_quick_command("Проверь процессы на майнеры и отключи", cid, db, mod, tts), inputs=[current_id_state, chats_state, model_dropdown, auto_tts_checkbox], outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out])
    scan_file_btn.upload(on_scan_uploaded_file, inputs=[scan_file_btn, current_id_state, chats_state, auto_tts_checkbox], outputs=[chatbot, chats_state, audio_out])
    clean_cache_btn.click(lambda cid, db, mod, tts: run_quick_command("Очисти кэш ПК", cid, db, mod, tts), inputs=[current_id_state, chats_state, model_dropdown, auto_tts_checkbox], outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out])
    flush_dns_btn.click(lambda cid, db, mod, tts: run_quick_command("Сброс DNS", cid, db, mod, tts), inputs=[current_id_state, chats_state, model_dropdown, auto_tts_checkbox], outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out])
    net_off_btn.click(lambda cid, db, mod, tts: run_quick_command("Отключи интернет", cid, db, mod, tts), inputs=[current_id_state, chats_state, model_dropdown, auto_tts_checkbox], outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out])
    net_on_btn.click(lambda cid, db, mod, tts: run_quick_command("Включи интернет", cid, db, mod, tts), inputs=[current_id_state, chats_state, model_dropdown, auto_tts_checkbox], outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out])
    sys_mon_btn.click(lambda cid, db, mod, tts: run_quick_command("Нагрузка ПК", cid, db, mod, tts), inputs=[current_id_state, chats_state, model_dropdown, auto_tts_checkbox], outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out])

    height_slider.change(lambda h:gr.update(height=int(h)),inputs=[height_slider],outputs=[chatbot])
    msg_box.submit(on_submit, inputs=[msg_box, current_id_state, chats_state, model_dropdown, auto_tts_checkbox, skill_dropdown], outputs=[msg_box, chatbot, chats_state, chat_selector, audio_out])
    chat_selector.change(on_select_chat, inputs=[chat_selector, chats_state], outputs=[current_id_state, chatbot])
    new_chat_btn.click(on_new_chat, inputs=[chats_state], outputs=[current_id_state, chatbot, chats_state, chat_selector])
    del_chat_btn.click(on_delete_chat, inputs=[current_id_state, chats_state], outputs=[current_id_state, chatbot, chats_state, chat_selector])

    font_slider.change(None,inputs=[font_slider],outputs=[],js="(fs)=>{let z=(fs/16);let c=document.getElementById('resizable-chat');if(c){c.style.zoom=z.toFixed(2);}document.querySelectorAll('span,label,button,p,textarea,input').forEach(el=>{if(!c||!c.contains(el)){el.style.setProperty('font-size',(fs-2)+'px','important');}});return [];}")
    theme_dropdown.change(lambda th:lt+"style"+gt+THEMES_CSS.get(th,"")+lt+"/style"+gt,inputs=[theme_dropdown],outputs=[theme_html])
    demo.load(None, js="""() => { if(document.getElementById('ai-splash')) return; let ov=document.createElement('div'); ov.id='ai-splash'; ov.style.cssText='position:fixed;inset:0;z-index:999999;background:radial-gradient(circle,#1e1a36 0%,#090910 100%);display:flex;flex-direction:column;align-items:center;justify-content:center;color:#fff;transition:opacity 0.8s ease;'; ov.innerHTML='<div style="font-size:64px;margin-bottom:16px;animation:pulse 1.5s infinite;">🧠</div><h1 style="font-size:28px;letter-spacing:3px;color:#38bdf8;">СУПЕР-ИИ АГЕНТ</h1><p style="color:#a1a1aa;font-size:15px;margin-top:10px;">Инициализация нейросетей и защиты ПК...</p><style>@keyframes pulse{0%,100%{transform:scale(1)}50%{transform:scale(1.15)}}</style>'; document.body.appendChild(ov); ov.onclick=()=>{ov.style.opacity='0';setTimeout(()=>ov.remove(),800);}; setTimeout(()=>{ov.style.opacity='0';setTimeout(()=>ov.remove(),800);},900); }""")

def _preload_tts():
    try:
        global SILERO_MODEL
        from silero_tts.silero_tts import SileroTTS
        if SILERO_MODEL is None:
            SILERO_MODEL = SileroTTS(model_id="v4_ru", language="ru", speaker="aidar", sample_rate=48000, device="cpu")
    except Exception: pass
threading.Thread(target=_preload_tts, daemon=True).start()

if __name__ == "__main__":
    import keyboard
    keyboard.add_hotkey("f8", lambda: threading.Thread(target=on_f8_pressed, daemon=True).start())
    keyboard.add_hotkey("ctrl+alt+s", lambda: threading.Thread(target=on_f8_pressed, daemon=True).start())
    keyboard.add_hotkey("f4", lambda: threading.Thread(target=on_f8_pressed, daemon=True).start())
    demo.launch(share=False, inline=True)

