import sys
import types
import os
import logging
import boto3
import io
import asyncio
import requests
import base64
import datetime
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

# Исправление ошибки ModuleNotFoundError: No module named 'imghdr' для Python 3.13+
m = types.ModuleType('imghdr')
m.what = lambda x: None
sys.modules['imghdr'] = m

# Импорты Telegram (современный синтаксис v20+)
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
        # 1) Сначала пробуем переменные окружения (для Render)
        if os.environ.get('TELEGRAM_TOKEN'):
            for k in env_keys:
                config[k] = os.environ.get(k, '')
            return config

        # 2) Если переменных нет — читаем файл (для локального запуска)
        with open(file_path, 'r', encoding='utf-8') as f:
            lines = [line.strip() for line in f.readlines() if line.strip()]
            if len(lines) < 7:
                return None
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
logging.getLogger("httpx").setLevel(logging.WARNING) # Скрываем спам запросов getUpdates
logging.getLogger("apscheduler").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

s3_client = boto3.client(
    's3',
    endpoint_url=CONFIG['ENDPOINT_URL'],
    aws_access_key_id=CONFIG['ACCESS_KEY_ID'],
    aws_secret_access_key=CONFIG['SECRET_ACCESS_KEY']
)

# ---------------------------------------------------------------------------
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ (хранение в S3)
# ---------------------------------------------------------------------------
def load_text_from_s3(key, default=""):
    try:
        obj = s3_client.get_object(Bucket=CONFIG['BUCKET_NAME'], Key=key)
        return obj['Body'].read().decode('utf-8')
    except Exception:
        return default

def save_text_to_s3(key, text):
    try:
        s3_client.put_object(Bucket=CONFIG['BUCKET_NAME'], Key=key, Body=text.encode('utf-8'))
    except Exception as e:
        logger.error(f"Ошибка S3 ({key}): {e}")

def load_admins():
    text = load_text_from_s3('config/admins.txt', '6350798535')
    return set(line.strip() for line in text.splitlines() if line.strip())

def save_admins(admins):
    save_text_to_s3('config/admins.txt', '\n'.join(admins))

def load_read_logs():
    text = load_text_from_s3('config/read_logs.txt', '')
    return set(line.strip() for line in text.splitlines() if line.strip())

def mark_as_read(file_key):
    read = load_read_logs()
    if file_key not in read:
        read.add(file_key)
        save_text_to_s3('config/read_logs.txt', '\n'.join(read))

# ---------------------------------------------------------------------------
# ОБРАБОТЧИКИ TELEGRAM
# ---------------------------------------------------------------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Привет! Используй /menu или /list.")

async def main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("📜 Лист диалогов", callback_data="menu_list")],
        [InlineKeyboardButton("📤 Загрузить прайс", callback_data="menu_upload")],
        [InlineKeyboardButton("👥 Админы", callback_data="menu_admins")],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    if update.message:
        await update.message.reply_text("Выберите действие:", reply_markup=reply_markup)
    elif update.callback_query:
        await update.callback_query.edit_message_text("Выберите действие:", reply_markup=reply_markup)

async def list_dialogs_callback(query: CallbackQueryHandler, period="all"):
    try:
        response = s3_client.list_objects_v2(Bucket=CONFIG['BUCKET_NAME'], Prefix='dialogs/')
        if 'Contents' not in response:
            await query.edit_message_text("В бакете пока нет файлов.")
            return
        
        now = datetime.datetime.now()
        today = now.strftime("%Y-%m-%d")
        yesterday = (now - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        week_ago = (now - datetime.timedelta(days=7)).strftime("%Y-%m-%d")
        
        keyboard = []
        read_logs = load_read_logs()
        
        for obj in response['Contents']:
            file_key = obj['Key']
            if file_key.endswith('/'):
                continue
            name = file_key.replace('dialogs/', '')
            file_date = name[:10]
            
            # Фильтрация по периоду
            if period == "today" and file_date != today:
                continue
            elif period == "yesterday" and file_date != yesterday:
                continue
            elif period == "week" and file_date < week_ago:
                continue
                
            prefix = "✅ " if file_key in read_logs else "💬 "
            keyboard.append([InlineKeyboardButton(f"{prefix}{name}", callback_data=f"dl_{file_key}")])
            
        if not keyboard:
            await query.edit_message_text("За этот период диалогов нет.")
            return
            
        keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data="menu_list")])
        await query.edit_message_text(f"📜 Диалоги ({period}):", reply_markup=InlineKeyboardMarkup(keyboard))
    except Exception as e:
        logger.error(f"Ошибка списка диалогов: {e}")
        await query.edit_message_text(f"❌ Ошибка: {e}")

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    if query.data.startswith("dl_"):
        file_key = query.data.replace("dl_", "")
        try:
            response = s3_client.get_object(Bucket=CONFIG['BUCKET_NAME'], Key=file_key)
            file_content = response['Body'].read()
            file_io = io.BytesIO(file_content)
            filename = file_key.split('/')[-1]
            await query.message.reply_document(document=file_io, filename=filename)
            mark_as_read(file_key)
        except Exception as e:
            logger.error(f"Ошибка при скачивании: {e}")
            await query.message.reply_text(f"❌ Ошибка: {e}")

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
        await query.edit_message_text("Выберите период:", reply_markup=InlineKeyboardMarkup(keyboard))

    elif query.data in ["menu_today", "menu_yesterday", "menu_week", "menu_all"]:
        period_map = {
            "menu_today": "today",
            "menu_yesterday": "yesterday",
            "menu_week": "week",
            "menu_all": "all"
        }
        await list_dialogs_callback(query, period=period_map[query.data])

    elif query.data == "menu_back":
        await main_menu(update, context)

    elif query.data == "menu_upload":
        await query.edit_message_text("📤 Пришлите файл выгрузки (CSV) — я его обработаю и загружу на GitHub.")
        context.user_data['awaiting_file'] = True

    elif query.data == "menu_admins":
        admins = load_admins()
        text = "👥 Список админов:\n" + "\n".join(f"• `{a}`" for a in admins) if admins else "👥 Список админов пуст."
        keyboard = [
            [InlineKeyboardButton("➕ Добавить", callback_data="admin_add")],
            [InlineKeyboardButton("➖ Удалить", callback_data="admin_del")],
            [InlineKeyboardButton("🔙 Назад", callback_data="menu_back")],
        ]
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")

    elif query.data == "admin_add":
        await query.edit_message_text("Отправьте Telegram ID нового админа (число) следующим сообщением.")
        context.user_data['awaiting_admin_id'] = True

    elif query.data == "admin_del":
        admins = load_admins()
        keyboard = [[InlineKeyboardButton(f"❌ {a}", callback_data=f"admin_del_{a}")] for a in admins]
        keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data="menu_admins")])
        await query.edit_message_text("Выберите, кого удалить:", reply_markup=InlineKeyboardMarkup(keyboard))

    elif query.data.startswith("admin_del_"):
        admin_id = query.data.replace("admin_del_", "")
        admins = load_admins()
        admins.discard(admin_id)
        save_admins(admins)
        await query.edit_message_text(f"✅ Админ {admin_id} удалён.")

# ---------------------------------------------------------------------------
# ОБРАБОТКА ФАЙЛОВ И ТЕКСТА
# ---------------------------------------------------------------------------
def upload_to_github(local_path, repo_path):
    token = CONFIG.get('GITHUB_TOKEN')
    if not token:
        raise Exception("Нет GitHub токена в конфигурации")
    
    with open(local_path, 'rb') as f:
        content = base64.b64encode(f.read()).decode('utf-8')
        
    url = f"https://api.github.com/repos/Pavel-BLR/2612-chatbot/contents/{repo_path}"
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json"
    }
    
    r = requests.get(url, headers=headers)
    sha = r.json().get('sha') if r.status_code == 200 else None
    
    data = {"message": "Обновление базы товаров (AdminBot)", "content": content}
    if sha:
        data["sha"] = sha
        
    r = requests.put(url, headers=headers, json=data)
    if r.status_code not in [200, 201]:
        raise Exception(f"GitHub API Error: {r.status_code} {r.text}")

async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get('awaiting_file'):
        return
    
    document = update.message.document
    if not document:
        return
        
    await update.message.reply_text("⏳ Обрабатываю файл...")
    
    try:
        file = await context.bot.get_file(document.file_id)
        await file.download_to_drive('temp_export.csv')
        
        # Здесь вызывается ваш конвертер. Убедитесь, что csv_converter.py лежит рядом!
        import csv_converter
        csv_converter.convert_csv('temp_export.csv', 'base.csv')
        
        upload_to_github('base.csv', 'base.csv')
        
        await update.message.reply_text("✅ Прайс обновлен и загружен на GitHub! Render (чат-бот) перезапустится и подхватит изменения.")
        context.user_data['awaiting_file'] = False
    except Exception as e:
        logger.error(f"Ошибка загрузки прайса: {e}")
        await update.message.reply_text(f"❌ Ошибка: {e}")
        context.user_data['awaiting_file'] = False

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get('awaiting_admin_id'):
        admin_id = update.message.text.strip()
        if admin_id.isdigit():
            admins = load_admins()
            admins.add(admin_id)
            save_admins(admins)
            await update.message.reply_text(f"✅ Админ {admin_id} добавлен.")
            context.user_data['awaiting_admin_id'] = False
        else:
            await update.message.reply_text("❌ ID должен быть числом. Попробуйте снова.")

# ---------------------------------------------------------------------------
# HTTP ЗАГЛУШКА ДЛЯ RENDER (КРИТИЧЕСКИ ВАЖНО)
# ---------------------------------------------------------------------------
class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'ok')

    def log_message(self, format, *args):
        pass # Отключаем логи веб-сервера

def run_health_server():
    port = int(os.environ.get('PORT', 10000))
    server = HTTPServer(('0.0.0.0', port), HealthHandler)
    server.serve_forever()

# ---------------------------------------------------------------------------
# ЗАПУСК
# ---------------------------------------------------------------------------
if __name__ == '__main__':
    try:
        # 1. Запускаем HTTP-заглушку в отдельном потоке (чтобы Render не убивал процесс)
        threading.Thread(target=run_health_server, daemon=True).start()
        logger.info("HTTP-заглушка запущена на порту 10000")

        # 2. Создаем приложение. job_queue=None предотвращает ошибку pytz!
        application = ApplicationBuilder().token(CONFIG['TELEGRAM_TOKEN']).job_queue(None).build()

        # 3. Регистрируем обработчики
        application.add_handler(CommandHandler("start", start))
        application.add_handler(CommandHandler("menu", main_menu))
        
        application.add_handler(CallbackQueryHandler(button_handler, pattern="^dl_"))
        application.add_handler(CallbackQueryHandler(menu_handler, pattern="^(menu_|admin_)"))
        
        application.add_handler(MessageHandler(filters.Document.ALL, handle_document))
        application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

        print("✅ Бот успешно запущен и ожидает сообщений...")
        application.run_polling()

    except KeyboardInterrupt:
        print("\nБот остановлен пользователем.")
    except Exception as e:
        print(f"Критическая ошибка при запуске: {e}")