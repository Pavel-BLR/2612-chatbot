from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from fastapi import FastAPI, Request
import sqlite3
import uuid
import re
import os
import datetime
import boto3
from collections import defaultdict
import time
from yandex_client import ask_yandex, send_telegram_notification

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
    allow_origins=["https://2612.by", "https://www.2612.by", "http://127.0.0.1:8000", "http://localhost:8000", "null"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

request_times = defaultdict(list)

def check_rate_limit(ip: str, limit=10, window=60):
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
    conn = sqlite3.connect('chat.db')
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO messages (session_id, role, text) VALUES (?, ?, ?)", 
        (session_id, role, text)
    )
    conn.commit()
    conn.close()

    os.makedirs('logs', exist_ok=True)
    log_file = f"logs/{session_id}.txt"
    role_name = "👤 Клиент" if role == "user" else "🤖 ИИ"
    clean_text = text.strip()
    with open(log_file, 'a', encoding='utf-8') as f:
        f.write(f"{role_name}:\n{clean_text}\n{'─' * 30}\n\n")

def get_history(session_id, limit=10):
    conn = sqlite3.connect('chat.db')
    cursor = conn.cursor()
    cursor.execute(
        "SELECT role, text FROM messages WHERE session_id=? ORDER BY id DESC LIMIT ?",
        (session_id, limit)
    )
    rows = cursor.fetchall()
    conn.close()
    rows.reverse()
    history = ""
    for role, text in rows:
        role_name = "Клиент" if role == "user" else "ИИ"
        history += f"{role_name}: {text}\n"
    return history

def save_to_s3(session_id, role, text):
    try:
        if os.environ.get('RENDER'):
            bucket = os.environ.get('BUCKET_NAME')
            access_key = os.environ.get('ACCESS_KEY_ID')
            secret_key = os.environ.get('SECRET_ACCESS_KEY')
            endpoint = os.environ.get('ENDPOINT_URL')
        else:
            with open('key_AdminBot.txt', 'r', encoding='utf-8') as f:
                lines = [l.strip() for l in f.readlines() if l.strip()]
            bucket = lines[0]
            access_key = lines[1]
            secret_key = lines[2]
            endpoint = lines[3]

        s3 = boto3.client('s3', endpoint_url=endpoint, aws_access_key_id=access_key, aws_secret_access_key=secret_key)
        file_key = f"dialogs/{session_id}.txt"
        role_name = "👤 Клиент" if role == "user" else "🤖 ИИ"
        try:
            obj = s3.get_object(Bucket=bucket, Key=file_key)
            existing = obj['Body'].read().decode('utf-8')
        except Exception:
            existing = ""
        clean_text = text.strip()
        new_content = existing + f"{role_name}:\n{clean_text}\n{'─' * 30}\n\n"
        s3.put_object(Bucket=bucket, Key=file_key, Body=new_content.encode('utf-8'))
    except Exception as e:
        print(f"Ошибка сохранения в S3: {e}")

@app.get("/health")
def health_check():
    return {"status": "ok", "message": "Сервер работает!"}

@app.post("/api/chat")
def chat_endpoint(chat_request: ChatRequest, request: Request):
    try:
        if len(chat_request.message) > 500:
            return {"session_id": None, "reply": "Сообщение слишком длинное. Пожалуйста, сократите его до 500 символов."}

        client_ip = request.headers.get("X-Forwarded-For", "")
        if client_ip:
            client_ip = client_ip.split(",")[0].strip()
        else:
            client_ip = request.client.host if request.client else "unknown"
        if not check_rate_limit(client_ip):
            return {"session_id": None, "reply": "Слишком много сообщений. Подождите минуту, пожалуйста."}

        session_id = chat_request.session_id or datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        history = get_history(session_id)
        save_message(session_id, "user", chat_request.message)
        save_to_s3(session_id, "user", chat_request.message)

        phone_match = re.search(r'(\+?375[\s\-]?\(?\d{2}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2})', chat_request.message)
        if phone_match:
                phone = phone_match.group(0)
                digits = re.sub(r'\D', '', phone)
                if digits.startswith('375'):
                    phone = '+' + digits
                tg_text = f"🔔 <b>Новая заявка с сайта!</b>\n\n📞 Телефон: {phone}\n💬 Сообщение: {chat_request.message}"
                send_telegram_notification(tg_text, '6350798535')

        reply = ask_yandex(chat_request.message, history)
        save_message(session_id, "assistant", reply)
        save_to_s3(session_id, "assistant", reply)

        return {"session_id": session_id, "reply": reply}

    except Exception as e:
        import traceback
        return {
            "session_id": None,
            "reply": f"DEBUG ERROR: {type(e).__name__}: {e}\n\n{traceback.format_exc()}"
        }