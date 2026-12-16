from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from collections import defaultdict
import time
import sqlite3
import uuid
import re
import os
import datetime
import boto3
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
    allow_origins=["https://2612.by", "https://www.2612.by", "http://127.0.0.1:8000", "http://localhost:8000", "null"],,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Хранилище запросов по IP (в памяти)
request_times = defaultdict(list)

def check_rate_limit(ip: str, limit=10, window=60):
    """Не больше limit запросов за window секунд с одного IP"""
    now = time.time()
    request_times[ip] = [t for t in request_times[ip] if now - t < window]
    if len(request_times[ip]) >= limit:
        return False
    request_times[ip].append(now)
    return True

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

    # 2. Сохраняем в текстовый файл (для локальных логов)
    os.makedirs('logs', exist_ok=True)
    log_file = f"logs/{session_id}.txt"
    role_name = "Клиент" if role == "user" else "ИИ"
    
    with open(log_file, 'a', encoding='utf-8') as f:
        f.write(f"{role_name}: {text}\n\n")

def get_history(session_id, limit=10):
    """Получает последние сообщения диалога из базы данных"""
    conn = sqlite3.connect('chat.db')
    cursor = conn.cursor()
    cursor.execute(
        "SELECT role, text FROM messages WHERE session_id=? ORDER BY id DESC LIMIT ?",
        (session_id, limit)
    )
    rows = cursor.fetchall()
    conn.close()
    
    rows.reverse()  # Ставим в хронологическом порядке (сверху вниз)
    history = ""
    for role, text in rows:
        role_name = "Клиент" if role == "user" else "ИИ"
        history += f"{role_name}: {text}\n"
    return history

def save_to_s3(session_id, role, text):
    try:
        # Читаем ключи из переменных окружения (Render) или файла (локально)
        if os.environ.get('RENDER'):
            bucket = os.environ.get('BUCKET_NAME')
            access_key = os.environ.get('ACCESS_KEY_ID')
            secret_key = os.environ.get('SECRET_ACCESS_KEY')
            endpoint = os.environ.get('ENDPOINT_URL')
        else:
            # Локально
            with open('key_AdminBot.txt', 'r', encoding='utf-8') as f:
                lines = [l.strip() for l in f.readlines() if l.strip()]
            bucket = lines[0]
            access_key = lines[1]
            secret_key = lines[2]
            endpoint = lines[3]

        s3 = boto3.client(
            's3',
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key
        )
        
        file_key = f"dialogs/{session_id}.txt"
        role_name = "Клиент" if role == "user" else "ИИ"
        
        # Дописываем строку в файл (или создаем новый)
        try:
            obj = s3.get_object(Bucket=bucket, Key=file_key)
            existing = obj['Body'].read().decode('utf-8')
        except Exception:
            existing = ""
        
        new_content = existing + f"{role_name}: {text}\n\n"
        
        s3.put_object(
            Bucket=bucket,
            Key=file_key,
            Body=new_content.encode('utf-8')
        )
    except Exception as e:
        print(f"Ошибка сохранения в S3: {e}")

@app.get("/health")
def health_check():
    return {"status": "ok", "message": "Сервер работает!"}

@app.post("/api/chat")
def chat_endpoint(request: ChatRequest):
    # 1. Проверка длины сообщения
    if len(request.message) > 500:
        return {"session_id": None, "reply": "Сообщение слишком длинное. Пожалуйста, сократите его до 500 символов."}
    
    # 2. Проверка rate limit по IP
    client_ip = request.client.host if hasattr(request, 'client') else 'unknown'
    if not check_rate_limit(client_ip):
        return {"session_id": None, "reply": "Слишком много сообщений. Подождите минуту, пожалуйста."}

    # Генерируем ID сессии, если его не передали
    session_id = request.session_id or datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    
    # 1. Получаем историю ДО того, как сохранили новое сообщение
    history = get_history(session_id)
    
    # 2. Сохраняем вопрос клиента
    save_message(session_id, "user", request.message)
    save_to_s3(session_id, "user", request.message)
    
    # 3. Проверяем, есть ли телефон в сообщении клиента
    phone_match = re.search(r'(\+?375[\s\-]?\(?(17|25|29|33|44)\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2})', request.message)
    
    if phone_match:
        phone = phone_match.group(0)
        tg_text = f"🔔 <b>Новая заявка с сайта!</b>\n\n📞 Телефон: {phone}\n💬 Сообщение: {request.message}"
        send_telegram_notification(tg_text, '6350798535')
    
    # 4. Передаем вопрос и историю в Яндекс
    reply = ask_yandex(request.message, history)
    
    # 5. Сохраняем ответ ИИ
    save_message(session_id, "assistant", reply)
    save_to_s3(session_id, "assistant", reply)
    
    return {"session_id": session_id, "reply": reply}