# Универсальный ИИ-Агент (Qwen2.5-VL)

ИИ-помощник на базе Qwen2.5-VL-7B-Instruct с поиском в интернете, генерацией картинок, считыванием текста с фото (OCR) и работой с документами (PDF, DOCX, TXT).

## Быстрый запуск в Google Colab
1. Откройте Google Colab и включите видеокарту **T4 GPU** (`Среда выполнения` -> `Сменить среду выполнения`).
2. Выполните в ячейке:
```bash
!git clone https://github.com
%cd ВАШ_РЕПОЗИТОРИЙ
!pip install -q -r requirements.txt
!python app.py
```
