import logging
import boto3
import io
import csv_converter
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Updater, CommandHandler, CallbackContext, CallbackQueryHandler, MessageHandler, Filters

def load_config(file_path):
    config = {}
    try:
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

def list_dialogs(update: Update, context: CallbackContext):
    try:
        response = s3_client.list_objects_v2(Bucket=CONFIG['BUCKET_NAME'], Prefix='dialogs/')
        if 'Contents' not in response:
            update.message.reply_text("В бакете пока нет файлов.")
            return
        keyboard = []
        for obj in response['Contents']:
            file_key = obj['Key']
            if file_key.endswith('/'): continue
            keyboard.append([InlineKeyboardButton(f"💬 {file_key.replace('dialogs/', '')}", callback_data=f"dl_{file_key}")])
        reply_markup = InlineKeyboardMarkup(keyboard)
        update.message.reply_text("📜 Выберите диалог для выгрузки:", reply_markup=reply_markup)
    except Exception as e:
        logger.error(f"Ошибка при получении списка: {e}")
        update.message.reply_text(f"❌ Ошибка: {e}")

def button_handler(update: Update, context: CallbackContext):
    query = update.callback_query
    query.answer()
    if query.data.startswith("dl_"):
        file_key = query.data.replace("dl_", "")
        try:
            response = s3_client.get_object(Bucket=CONFIG['BUCKET_NAME'], Key=file_key)
            file_content = response['Body'].read()
            file_io = io.BytesIO(file_content)
            file_io.name = file_key
            query.message.reply_document(document=file_io, filename=file_key)
        except Exception as e:
            logger.error(f"Ошибка при скачивании: {e}")
            query.message.reply_text(f"❌ Ошибка: {e}")

def start(update: Update, context: CallbackContext):
    update.message.reply_text("Привет! Используй /list или /menu.")

def main_menu(update: Update, context: CallbackContext):
    keyboard = [
        [InlineKeyboardButton("📜 Лист диалогов", callback_data="menu_list")],
        [InlineKeyboardButton("📤 Загрузить прайс", callback_data="menu_upload")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    update.message.reply_text("Выберите действие:", reply_markup=reply_markup)

def menu_handler(update: Update, context: CallbackContext):
    query = update.callback_query
    query.answer()
    if query.data == "menu_list":
        list_dialogs_callback(query)
    elif query.data == "menu_upload":
        query.edit_message_text("📤 Пришлите файл выгрузки — я его обработаю и загружу на GitHub.")
        context.user_data['awaiting_file'] = True

def list_dialogs_callback(query):
    try:
        response = s3_client.list_objects_v2(Bucket=CONFIG['BUCKET_NAME'], Prefix='dialogs/')
        if 'Contents' not in response:
            query.edit_message_text("В бакете пока нет файлов.")
            return
        keyboard = []
        for obj in response['Contents']:
            file_key = obj['Key']
            if file_key.endswith('/'): continue
            keyboard.append([InlineKeyboardButton(f"💬 {file_key.replace('dialogs/', '')}", callback_data=f"dl_{file_key}")])
        reply_markup = InlineKeyboardMarkup(keyboard)
        query.edit_message_text("📜 Выберите диалог:", reply_markup=reply_markup)
    except Exception as e:
        query.edit_message_text(f"❌ Ошибка: {e}")

def handle_document(update: Update, context: CallbackContext):
    if not context.user_data.get('awaiting_file'):
        return
    document = update.message.document
    if not document:
        return
    try:
        file = context.bot.get_file(document.file_id)
        file.download('temp_export.csv')
        csv_converter.convert_csv('temp_export.csv', 'base.csv')
        upload_to_github('base.csv', 'base.csv')
        update.message.reply_text("✅ Прайс обновлен и загружен на GitHub! Render перезапустится через минуту.")
        context.user_data['awaiting_file'] = False
    except Exception as e:
        update.message.reply_text(f"❌ Ошибка: {e}")

def upload_to_github(local_path, repo_path):
    import requests
    import base64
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

def main():
    updater = Updater(token=CONFIG['TELEGRAM_TOKEN'])
    dp = updater.dispatcher
    dp.add_handler(CommandHandler("start", start))
    dp.add_handler(CommandHandler("list", list_dialogs))
    dp.add_handler(CommandHandler("menu", main_menu))
    dp.add_handler(CallbackQueryHandler(button_handler, pattern="^dl_"))
    dp.add_handler(CallbackQueryHandler(menu_handler, pattern="^menu_"))
    dp.add_handler(MessageHandler(Filters.document, handle_document))
    print("Бот запущен с поддержкой кнопок!")
    updater.start_polling()
    updater.idle()

if __name__ == '__main__':
    main()