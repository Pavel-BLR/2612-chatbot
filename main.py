from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import sqlite3
import uuid
import re
import os
import datetime
from yandex_client import ask_yandex, send_telegram_notification

# Создаем таблицу, если ее нет
def init_db():
    conn = sqlite3.connect('chat.db')
    cursor = conn.cursor()
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT,
        role TEXT,
        text TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    conn.commit()
    conn.close()

init_db()

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class ChatRequest(BaseModel):
    message: str
    session_id: str = None

def save_message(session_id, role, text):
    # 1. Сохраняем в базу данных SQLite
    conn = sqlite3.connect('chat.db')
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO messages (session_id, role, text) VALUES (?, ?, ?)", 
        (session_id, role, text)
    )
    conn.commit()
    conn.close()

    # 2. Сохраняем в текстовый файл (для выгрузки в облако)
    os.makedirs('logs', exist_ok=True)
    log_file = f"logs/{session_id}.txt"
    role_name = "Клиент" if role == "user" else "ИИ"
    
    with open(log_file, 'a', encoding='utf-8') as f:
        f.write(f"{role_name}: {text}\n\n")

@app.get("/health")
def health_check():
    return {"status": "ok", "message": "Сервер работает!"}

@app.post("/api/chat")
def chat_endpoint(request: ChatRequest):
    # Генерируем ID сессии в формате: Год-Месяц-День_Часы-Минуты-Секунды
    session_id = request.session_id or datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    
    save_message(session_id, "user", request.message)
    
    # Проверяем, есть ли телефон в сообщении клиента
    phone_match = re.search(r'(\+?375[\s\-]?\(?(17|25|29|33|44)\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2})', request.message)
    
    if phone_match:
        phone = phone_match.group(0)
        # Отправляем в Telegram
        tg_text = f"🔔 <b>Новая заявка с сайта!</b>\n\n📞 Телефон: {phone}\n💬 Сообщение: {request.message}"
        send_telegram_notification(tg_text, '6350798535')
    
    reply = ask_yandex(request.message)
    save_message(session_id, "assistant", reply)
    
    return {"session_id": session_id, "reply": reply}