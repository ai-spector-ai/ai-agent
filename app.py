import os
import re
import tempfile
import urllib.parse
import requests
import torch
import gradio as gr
from PIL import Image
from io import BytesIO
from pypdf import PdfReader
from docx import Document
from transformers import Qwen2_5_VLForConditionalGeneration, AutoProcessor, BitsAndBytesConfig
from qwen_vl_utils import process_vision_info
from ddgs import DDGS

# 1. Загружаем быструю мультимодальную модель Qwen2.5-VL-3B-Instruct
model_id = "Qwen/Qwen2.5-VL-3B-Instruct"
has_cuda = torch.cuda.is_available()

print(f"Загружаю быструю модель {model_id} ({'GPU' if has_cuda else 'CPU'})...")
processor = AutoProcessor.from_pretrained(model_id, min_pixels=256*28*28, max_pixels=512*28*28)

if has_cuda:
    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_compute_dtype=torch.float16,
        bnb_4bit_quant_type="nf4"
    )
    model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
        model_id,
        quantization_config=bnb_config,
        torch_dtype=torch.float16,
        device_map="auto"
    )
else:
    # На процессоре работаем в float32 без тормозящего bitsandbytes
    model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
        model_id,
        torch_dtype=torch.float32,
        device_map="cpu"
    )

# 2. Поиск в интернете
def search_web(query):
    try:
        results = DDGS().text(query, region="ru-ru", max_results=4)
        if not results:
            return ""
        context = ""
        for i, res in enumerate(results, 1):
            context += f"[{i}] {res.get('title', '')}: {res.get('body', '')}\n"
        return context
    except Exception:
        return ""

# 3. Генерация картинок через Pollinations
def generate_image(english_prompt):
    try:
        encoded = urllib.parse.quote(english_prompt.strip())
        url = f"https://pollinations.ai{encoded}?width=1024&height=1024&nologo=true"
        response = requests.get(url, timeout=45)
        response.raise_for_status()
        return Image.open(BytesIO(response.content))
    except Exception as e:
        return f"Не удалось сгенерировать картинку: {e}"

# 4. Чтение текста из документов
def extract_text_from_file(file_path):
    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext == ".pdf":
            reader = PdfReader(file_path)
            return "\n".join([page.extract_text() or "" for page in reader.pages])[:12000]
        elif ext == ".docx":
            doc = Document(file_path)
            return "\n".join([p.text for p in doc.paragraphs])[:12000]
        else:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                return f.read()[:12000]
    except Exception as e:
        return f"[Ошибка чтения файла: {e}]"

# 5. Создание файла для скачивания на ПК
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

# 6. Вызов модели (один проход)
def ask_vlm(messages, max_tokens=700, temp=0.5):
    text = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    image_inputs, video_inputs = process_vision_info(messages)
    inputs = processor(
        text=[text],
        images=image_inputs,
        videos=video_inputs,
        padding=True,
        return_tensors="pt"
    ).to("cuda" if has_cuda else "cpu")

    with torch.no_grad():
        generated_ids = model.generate(
            **inputs,
            max_new_tokens=max_tokens,
            temperature=temp,
            top_p=0.9,
            do_sample=True
        )
    response_ids = generated_ids[0][len(inputs.input_ids[0]):]
    return processor.decode(response_ids, skip_special_tokens=True)

# 7. Быстрая логика агента без лишних прогонов
def chat_agent(message, history):
    user_text = message.get("text", "").strip() if isinstance(message, dict) else str(message)
    files = message.get("files", []) if isinstance(message, dict) else []
    lower_text = user_text.lower()

    image_exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
    images = []
    docs_text = ""

    for f_path in files:
        ext = os.path.splitext(f_path)[1].lower()
        if ext in image_exts:
            images.append(f_path)
        else:
            extracted = extract_text_from_file(f_path)
            docs_text += f"\n--- Файл {os.path.basename(f_path)} ---\n{extracted}\n"

    # Сценарий 1: Генерация картинки (по ключевым словам)
    draw_triggers = ("нарисуй", "сгенерируй картинку", "сгенерируй фото", "создай картинку", "создай изображение")
    if not images and not docs_text and any(lower_text.startswith(t) for t in draw_triggers):
        # Переводим запрос на английский одним коротким вызовом
        eng_prompt = ask_vlm(
            [{"role": "user", "content": f"Translate this image prompt to English, output ONLY the English prompt: {user_text}"}],
            max_tokens=80,
            temp=0.2
        )
        img = generate_image(eng_prompt)
        if isinstance(img, str):
            return img
        return gr.Image(value=img, label=f"Промпт: {eng_prompt}")

    # Сценарий 2: Создание файла для скачивания (по ключевым словам)
    file_triggers = ("сохрани в файл", "создай файл", "сгенерируй файл", "дай скачать", "в формате ")
    if any(t in lower_text for t in file_triggers):
        match = re.search(r'[\w\-.]+\.(txt|py|html|css|js|md|docx|csv|json)', lower_text)
        filename = match.group(0) if match else ("result.docx" if "docx" in lower_text or "ворд" in lower_text else "result.txt")
        file_gen_messages = [
            {
                "role": "system",
                "content": f"Выдай исключительно готовое содержимое для файла '{filename}' без комментариев и обёрток ```."
            },
            {"role": "user", "content": f"{user_text}\n{docs_text}"}
        ]
        file_content = ask_vlm(file_gen_messages, max_tokens=1500, temp=0.4)
        saved_path = create_downloadable_file(filename, file_content)
        return [
            f"Готово! Файл **{os.path.basename(saved_path)}** создан — нажмите ниже, чтобы скачать:",
            gr.File(value=saved_path)
        ]

    # Сценарий 3: Анализ картинок или документов
    if images or docs_text:
        content = []
        for img_path in images:
            content.append({"type": "image", "image": img_path})
        prompt_text = user_text if user_text else "Считай весь текст с изображения и сделай подробный разбор."
        if docs_text:
            prompt_text += f"\n\nДокументы:\n{docs_text}"
        content.append({"type": "text", "text": prompt_text})

        messages = [
            {"role": "system", "content": "Ты — умный ИИ-помощник. Точно считывай текст с фото и документов, отвечай по-русски."},
            {"role": "user", "content": content}
        ]
        return ask_vlm(messages, max_tokens=1000, temp=0.3)

    # Сценарий 4: Обычный чат (лезем в интернет только если вопрос про свежие данные/новости/погоду/курс)
    search_triggers = ("погода", "курс", "новости", "сегодня", "сейчас", "цена", "сколько стоит", "кто такой", "что такое", "найди", "поищи", "2025", "2026")
    web_context = search_web(user_text) if any(t in lower_text for t in search_triggers) else ""

    system_prompt = "Ты — умный, быстрый ИИ-помощник. Отвечай чётко, по делу и на русском языке."
    messages = [{"role": "system", "content": system_prompt}]
    for msg in history[-4:]:
        content_val = msg.get("content")
        if isinstance(content_val, str):
            messages.append({"role": msg["role"], "content": content_val})

    user_prompt = f"{user_text}\n\nСвежие данные из сети:\n{web_context}" if web_context else user_text
    messages.append({"role": "user", "content": user_prompt})

    return ask_vlm(messages, max_tokens=700, temp=0.5)

# 8. Запуск интерфейса
demo = gr.ChatInterface(
    fn=chat_agent,
    multimodal=True,
    title="Быстрый ИИ-Агент (Qwen2.5-VL-3B)",
    description="Отвечает на вопросы, ищет в интернете, читает текст с фото/документов, рисует картинки и сохраняет файлы."
)

if __name__ == "__main__":
    demo.launch(share=False, inline=True, height=700)
