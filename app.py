import os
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

# 1. Загружаем модель со зрением Qwen2.5-VL-7B-Instruct (4-bit)
if "model" not in globals() or "processor" not in globals():
    model_id = "Qwen/Qwen2.5-VL-7B-Instruct"
    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_compute_dtype=torch.float16,
        bnb_4bit_quant_type="nf4"
    )
    print("Загружаю нейросеть в видеокарту... Подождите пару минут.")
    processor = AutoProcessor.from_pretrained(model_id, min_pixels=256*28*28, max_pixels=768*28*28)
    model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
        model_id,
        quantization_config=bnb_config,
        torch_dtype=torch.float16,
        device_map="auto"
    )

# 2. Поиск в интернете
def search_web(query):
    try:
        results = DDGS().text(query, region="ru-ru", max_results=5)
        if not results:
            return "Ничего не найдено."
        context = ""
        for i, res in enumerate(results, 1):
            context += f"[{i}] {res.get('title', '')}: {res.get('body', '')} (Источник: {res.get('href', '')})\n"
        return context
    except Exception as e:
        return f"Ошибка поиска: {e}"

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

# 4. Чтение текста из загруженных документов
def extract_text_from_file(file_path):
    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext == ".pdf":
            reader = PdfReader(file_path)
            text = "\n".join([page.extract_text() or "" for page in reader.pages])
            return text[:15000]
        elif ext == ".docx":
            doc = Document(file_path)
            text = "\n".join([p.text for p in doc.paragraphs])
            return text[:15000]
        else:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                return f.read()[:15000]
    except Exception as e:
        return f"[Ошибка чтения файла {os.path.basename(file_path)}: {e}]"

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

# 6. Вызов модели
def ask_vlm(messages, max_tokens=1500, temp=0.6):
    text = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    image_inputs, video_inputs = process_vision_info(messages)
    inputs = processor(
        text=[text],
        images=image_inputs,
        videos=video_inputs,
        padding=True,
        return_tensors="pt"
    ).to("cuda" if torch.cuda.is_available() else "cpu")
    
    with torch.no_grad():
        generated_ids = model.generate(
            **inputs,
            max_new_tokens=max_tokens,
            temperature=temp,
            top_p=0.9
        )
    response_ids = generated_ids[0][len(inputs.input_ids[0]):]
    return processor.decode(response_ids, skip_special_tokens=True)

# 7. Главная логика агента
def chat_agent(message, history):
    user_text = message.get("text", "").strip() if isinstance(message, dict) else str(message)
    files = message.get("files", []) if isinstance(message, dict) else []

    image_exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
    images = []
    docs_text = ""

    for f_path in files:
        ext = os.path.splitext(f_path)[1].lower()
        if ext in image_exts:
            images.append(f_path)
        else:
            extracted = extract_text_from_file(f_path)
            docs_text += f"\n--- Содержимое файла {os.path.basename(f_path)} ---\n{extracted}\n"

    router_messages = [
        {
            "role": "system",
            "content": (
                "Определи намерение пользователя:\n"
                "1. Если пользователь просит нарисовать/сгенерировать картинку — ответь строго: IMAGE: <описание картинки на английском>\n"
                "2. Если пользователь просит создать/сохранить/сгенерировать файл для скачивания (txt, py, html, md, docx, csv, json и т.д.) — ответь строго: FILE: <имя_файла.расширение>\n"
                "3. Во всех остальных случаях — ответь строго: CHAT"
            )
        },
        {"role": "user", "content": user_text or "Анализ файла"}
    ]
    decision = ask_vlm(router_messages, max_tokens=100, temp=0.1).strip()

    if decision.startswith("IMAGE:") and not images and not docs_text:
        eng_prompt = decision.replace("IMAGE:", "").strip()
        img = generate_image(eng_prompt)
        if isinstance(img, str):
            return img
        return gr.Image(value=img, label=f"Промпт: {eng_prompt}")

    if decision.startswith("FILE:"):
        filename = decision.replace("FILE:", "").strip()
        full_prompt = f"Запрос пользователя: {user_text}\n{docs_text}"
        file_gen_messages = [
            {
                "role": "system",
                "content": (
                    f"Сгенерируй исключительно содержимое для файла '{filename}' по запросу пользователя. "
                    "Не пиши вступительных слов, комментариев от себя или обёрток ``` — выдай только чистый готовый текст/код для сохранения в файл."
                )
            },
            {"role": "user", "content": full_prompt}
        ]
        file_content = ask_vlm(file_gen_messages, max_tokens=2048, temp=0.4)
        saved_path = create_downloadable_file(filename, file_content)
        return [
            f"Готово! Файл **{os.path.basename(saved_path)}** создан — нажмите на него ниже, чтобы скачать:",
            gr.File(value=saved_path)
        ]

    if images or docs_text:
        content = []
        for img_path in images:
            content.append({"type": "image", "image": img_path})
        prompt_text = user_text if user_text else "Изучи прикреплённые материалы, считай текст и сделай подробный разбор."
        if docs_text:
            prompt_text += f"\n\nПрикреплённые документы:\n{docs_text}"
        content.append({"type": "text", "text": prompt_text})

        messages = [
            {"role": "system", "content": "Ты — умный ИИ-помощник. Анализируй фото, скриншоты и документы, отвечай подробно на русском языке."},
            {"role": "user", "content": content}
        ]
        return ask_vlm(messages, max_tokens=1500, temp=0.3)

    web_context = search_web(user_text)
    system_prompt = (
        "Ты — умный ИИ-помощник с доступом в интернет. Отвечай подробно, логично и на русском языке. "
        "Используй предоставленные свежие результаты поиска, если вопрос касается текущих событий, фактов, погоды, курсов или новостей."
    )
    messages = [{"role": "system", "content": system_prompt}]
    for msg in history:
        content_val = msg.get("content")
        if isinstance(content_val, str):
            messages.append({"role": msg["role"], "content": content_val})

    user_prompt = f"Вопрос пользователя: {user_text}\n\nСвежие данные из интернета:\n{web_context}"
    messages.append({"role": "user", "content": user_prompt})

    return ask_vlm(messages, max_tokens=1024, temp=0.6)

# 8. Запуск интерфейса (открывается прямо внутри окна без блокировок gradio.live)
demo = gr.ChatInterface(
    fn=chat_agent,
    multimodal=True,
    title="Универсальный ИИ-Агент (Файлы + Зрение + Поиск + Генерация)",
    description="Загружайте фото, PDF, Word или код для анализа, просите сохранить ответ в файл для скачивания или нарисовать картинку."
)

if __name__ == "__main__":
    demo.launch(share=False, inline=True, height=700)
