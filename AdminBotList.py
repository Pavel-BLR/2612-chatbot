import sys
import types

# Исправление ошибки ModuleNotFoundError: No module named 'imghdr' для Python 3.14+
m = types.ModuleType('imghdr')
m.what = lambda x: None
sys.modules['imghdr'] = m
import os
import logging
import boto3
import io
import csv_converter
import datetime
import threading
import asyncio
import requests
import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes, CallbackQueryHandler, MessageHandler, filters

# ---------------------------------------------------------------------------
# ЗАГРУЗКА КОНФИГУРАЦИИ
# ---------------------------------------------------------------------------
def load_config(file_path):
    config = {}
    try:
        env_keys = [
            'BUCKET_NAME', 'ACCESS_KEY_ID', 'SECRET_ACCESS_KEY',
            'ENDPOINT_URL', 'FOLDER_ID', 'YANDEX_API_KEY',
            'TELEGRAM_TOKEN', 'GITHUB_TOKEN'
        ]
        if os.environ.get('TELEGRAM_TOKEN'):
            for k in env_keys:
                config[k] = os.environ.get(k, '')
            return config

        with open(file_path, 'r', encoding='utf-8') as f:
            lines = [line.strip() for line in f.readlines() if line.strip()]
            config['BUCKET_NAME'] = lines[0]
            config['ACCESS_KEY_ID'] = lines[1]
            config['SECRET_ACCESS_KEY'] = lines[2]
            config['ENDPOINT_URL'] = lines[3]
            config['FOLDER_ID'] = lines[4]
            config['YANDEX_API_KEY'] = lines[5]
            config['TELEGRAM_TOKEN'] = lines[6]
            config['GITHUB_TOKEN'] = lines[7] if len(lines) > 7 else ''
        return config
    except Exception as e:
        print(f"Ошибка при чтении файла конфигурации: {e}")
        return None

CONFIG = load_config('key_AdminBot.txt')

if not CONFIG:
    print("Критическая ошибка: Не удалось загрузить ключи!")
    exit()

logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

s3_client = boto3.client(
    's3',
    endpoint_url=CONFIG['ENDPOINT_URL'],
    aws_access_key_id=CONFIG['ACCESS_KEY_ID'],
    aws_secret_access_key=CONFIG['SECRET_ACCESS_KEY']
)

# ---------------------------------------------------------------------------
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ (БЕЗ ASYNC, Т.К. ЭТО РАБОТА С ФАЙЛАМИ/API)
# ---------------------------------------------------------------------------
def load_admins():
    try:
        with open('admins.txt', 'r', encoding='utf-8') as f:
            return set(line.strip() for line in f if line.strip())
    except FileNotFoundError:
        return set()

def save_admins(admins):
    with open('admins.txt', 'w', encoding='utf-8') as f:
        f.write('\n'.join(admins))

def load_read_logs():
    try:
        with open('read_logs.txt', 'r', encoding='utf-8') as f:
            return set(line.strip() for line in f if line.strip())
    except FileNotFoundError:
        return set()

def mark_as_read(file_key):
    read = load_read_logs()
    if file_key not in read:
        read.add(file_key)
        with open('read_logs.txt', 'w', encoding='utf-8') as f:
            f.write('\n'.join(read))

def upload_to_github(local_path, repo_path):
    token = CONFIG.get('GITHUB_TOKEN')
    if not token:
        raise Exception("Нет GitHub токена")
    with open(local_path, 'rb') as f:
        content = base64.b64encode(f.read()).decode('utf-8')
    url = f"https://api.github.com/repos/Pavel-BLR/2612-chatbot/contents/{repo_path}"
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json"
    }
    r = requests.get(url, headers=headers)
    sha = r.json().get('sha') if r.status_code == 200 else None
    data = {"message": "Обновление базы товаров", "content": content}
    if sha:
        data["sha"] = sha
    r = requests.put(url, headers=headers, json=data)
    if r.status_code not in [200, 201]:
        raise Exception(f"GitHub API: {r.status_code} {r.text}")

# ---------------------------------------------------------------------------
# ОБРАБОТЧИКИ TELEGRAM (ASYNC)
# ---------------------------------------------------------------------------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Привет! Используй /menu или /list.")

async def list_dialogs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        response = s3_client.list_objects_v2(Bucket=CONFIG['BUCKET_NAME'], Prefix='dialogs/')
        if 'Contents' not in response:
            await update.message.reply_text("В бакете пока нет файлов.")
            return
        keyboard = []
        for obj in response['Contents']:
            file_key = obj['Key']
            if file_key.endswith('/'):
                continue
            name = file_key.replace('dialogs/', '')
            keyboard.append([InlineKeyboardButton(f"💬 {name}", callback_data=f"dl_{file_key}")])
        reply_markup = InlineKeyboardMarkup(keyboard)
        await update.message.reply_text("📜 Выберите диалог для выгрузки:", reply_markup=reply_markup)
    except Exception as e:
        logger.error(f"Ошибка при получении списка: {e}")
        await update.message.reply_text(f"❌ Ошибка: {e}")

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    if query.data.startswith("dl_"):
        file_key = query.data.replace("dl_", "")
        try:
            response = s3_client.get_object(Bucket=CONFIG['BUCKET_NAME'], Key=file_key)
            file_content = response['Body'].read()
            file_io = io.BytesIO(file_content)
            file_io.name = file_key
            await query.message.reply_document(document=file_io, filename=file_key)
            mark_as_read(file_key)
        except Exception as e:
            logger.error(f"Ошибка при скачивании: {e}")
            await query.message.reply_text(f"❌ Ошибка: {e}")

async def main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("📜 Лист диалогов", callback_data="menu_list")],
        [InlineKeyboardButton("📤 Загрузить прайс", callback_data="menu_upload")],
        [InlineKeyboardButton("👥 Админы", callback_data="menu_admins")],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    if update.message:
        await update.message.reply_text("Выберите действие:", reply_markup=reply_markup)
    else:
        await query.edit_message_text("Выберите действие:", reply_markup=reply_markup)

async def menu_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "menu_list":
        keyboard = [
            [InlineKeyboardButton("📅 За сегодня", callback_data="menu_today")],
            [InlineKeyboardButton("📅 За вчера", callback_data="menu_yesterday")],
            [InlineKeyboardButton("📅 За неделю", callback_data="menu_week")],
            [InlineKeyboardButton("📚 Всё", callback_data="menu_all")],
            [InlineKeyboardButton("🔙 Назад", callback_data="menu_back")],
        ]
        # Исправлено: добавлена полная команда и правильный отступ
        await query.edit_message_text("Выберите период:", reply_markup=InlineKeyboardMarkup(keyboard))

    elif query.data == "menu_back":
        # Этот блок теперь на одном уровне с 'if', как и положено
        keyboard = [
            [InlineKeyboardButton("📜 Лист диалогов", callback_data="menu_list")],
            [InlineKeyboardButton("📤 Загрузить прайс", callback_data="menu_upload")],
            [InlineKeyboardButton("👥 Админы", callback_data="menu_admins")],
        ]
        await query.edit_message_text("Выберите действие:", reply_markup=InlineKeyboardMarkup(keyboard))
    
    # Здесь можно будет добавить обработку остальных кнопок (menu_today и т.д.)

# Здесь можно добавить логику для menu_today, menu_yesterday и т.д.
# ...