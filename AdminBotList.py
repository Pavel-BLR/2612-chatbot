import os
import logging
import boto3
import io
import csv_converter
import datetime
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Updater, CommandHandler, CallbackContext, CallbackQueryHandler, MessageHandler, Filters

# ---------------------------------------------------------------------------
# ЗАГРУЗКА КОНФИГУРАЦИИ
# ---------------------------------------------------------------------------
# Функция читает секретные ключи.
# Сначала пробует взять их из переменных окружения (так работает на Render).
# Если переменных нет — читает из файла key_AdminBot.txt (так работает на компе).
def load_config(file_path):
    config = {}
    try:
        # 1) Пробуем переменные окружения (Render)
        env_keys = [
            'BUCKET_NAME', 'ACCESS_KEY_ID', 'SECRET_ACCESS_KEY',
            'ENDPOINT_URL', 'FOLDER_ID', 'YANDEX_API_KEY',
            'TELEGRAM_TOKEN', 'GITHUB_TOKEN'
        ]
        if os.environ.get('TELEGRAM_TOKEN'):
            for k in env_keys:
                config[k] = os.environ.get(k, '')
            return config

        # 2) Если переменных нет — читаем файл (локальный запуск)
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

# Настраиваем логирование: все сообщения будут с датой и уровнем важности.
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

# Подключаемся к облачному хранилищу (Object Storage), где лежат диалоги.
s3_client = boto3.client(
    's3',
    endpoint_url=CONFIG['ENDPOINT_URL'],
    aws_access_key_id=CONFIG['ACCESS_KEY_ID'],
    aws_secret_access_key=CONFIG['SECRET_ACCESS_KEY']
)

# ---------------------------------------------------------------------------
# РАБОТА СО СПИСКОМ АДМИНОВ
# ---------------------------------------------------------------------------
# Читает список ID админов из файла admins.txt.
# Если файла нет — возвращает пустой список.
def load_admins():
    try:
        with open('admins.txt', 'r', encoding='utf-8') as f:
            return set(line.strip() for line in f if line.strip())
    except FileNotFoundError:
        return set()

# Сохраняет список ID админов в файл admins.txt.
def save_admins(admins):
    with open('admins.txt', 'w', encoding='utf-8') as f:
        f.write('\n'.join(admins))

# ---------------------------------------------------------------------------
# РАБОТА С ПРОЧИТАННЫМИ ДИАЛОГАМИ
# ---------------------------------------------------------------------------
# Читает список уже прочитанных диалогов из файла read_logs.txt.
# Нужно, чтобы в меню ставить галочку ✅ напротив прочитанных.
def load_read_logs():
    try:
        with open('read_logs.txt', 'r', encoding='utf-8') as f:
            return set(line.strip() for line in f if line.strip())
    except FileNotFoundError:
        return set()

# Помечает диалог как прочитанный и сохраняет в файл read_logs.txt.
def mark_as_read(file_key):
    read = load_read_logs()
    if file_key not in read:
        read.add(file_key)
        with open('read_logs.txt', 'w', encoding='utf-8') as f:
            f.write('\n'.join(read))

# ---------------------------------------------------------------------------
# КОМАНДА /list — ПРОСТОЙ СПИСОК ДИАЛОГОВ
# ---------------------------------------------------------------------------
# Показывает список всех диалогов из облачного хранилища.
# Пользователь нажимает на диалог — бот присылает файл.
def list_dialogs(update: Update, context: CallbackContext):
    try:
        response = s3_client.list_objects_v2(Bucket=CONFIG['BUCKET_NAME'], Prefix='dialogs/')
        if 'Contents' not in response:
            update.message.reply_text("В бакете пока нет файлов.")
            return
        keyboard = []
        for obj in response['Contents']:
            file_key = obj['Key']
            if file_key.endswith('/'):
                continue
            name = file_key.replace('dialogs/', '')
            keyboard.append([InlineKeyboardButton(f"💬 {name}", callback_data=f"dl_{file_key}")])
        reply_markup = InlineKeyboardMarkup(keyboard)
        update.message.reply_text("📜 Выберите диалог для выгрузки:", reply_markup=reply_markup)
    except Exception as e:
        logger.error(f"Ошибка при получении списка: {e}")
        update.message.reply_text(f"❌ Ошибка: {e}")

# ---------------------------------------------------------------------------
# ОБРАБОТЧИК НАЖАТИЯ НА КНОПКУ ДИАЛОГА (dl_...)
# ---------------------------------------------------------------------------
# Когда пользователь выбрал диалог — скачивает файл из облака и присылает его.
# После отправки помечает диалог как прочитанный.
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
            mark_as_read(file_key)
        except Exception as e:
            logger.error(f"Ошибка при скачивании: {e}")
            query.message.reply_text(f"❌ Ошибка: {e}")

# ---------------------------------------------------------------------------
# КОМАНДА /start — ПРИВЕТСТВИЕ
# ---------------------------------------------------------------------------
# Просто отвечает пользователю приветствием и подсказывает команды.
def start(update: Update, context: CallbackContext):
    update.message.reply_text("Привет! Используй /menu или /list.")

# ---------------------------------------------------------------------------
# КОМАНДА /menu — ГЛАВНОЕ МЕНЮ
# ---------------------------------------------------------------------------
# Показывает главное меню с кнопками:
#  - Лист диалогов
#  - Загрузить прайс
#  - Админы
def main_menu(update: Update, context: CallbackContext):
    keyboard = [
        [InlineKeyboardButton("📜 Лист диалогов", callback_data="menu_list")],
        [InlineKeyboardButton("📤 Загрузить прайс", callback_data="menu_upload")],
        [InlineKeyboardButton("👥 Админы", callback_data="menu_admins")],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    update.message.reply_text("Выберите действие:", reply_markup=reply_markup)

# ---------------------------------------------------------------------------
# ОБРАБОТЧИК ВСЕХ КНОПОК МЕНЮ (menu_... и admin_...)
# ---------------------------------------------------------------------------
# Здесь описано, что происходит при нажатии каждой кнопки меню.
# Это "мозг" навигации по кнопкам.
def menu_handler(update: Update, context: CallbackContext):
    query = update.callback_query
    query.answer()

    # Нажали "Лист диалогов" -> показываем выбор периода
    if query.data == "menu_list":
        keyboard = [
            [InlineKeyboardButton("📅 За сегодня", callback_data="menu_today")],
            [InlineKeyboardButton("📅 За вчера", callback_data="menu_yesterday")],
            [InlineKeyboardButton("📅 За неделю", callback_data="menu_week")],
            [InlineKeyboardButton("📚 Всё", callback_data="menu_all")],
            [InlineKeyboardButton("🔙 Назад", callback_data="menu_back")],
        ]
        query.edit_message_text("Выберите период:", reply_markup=InlineKeyboardMarkup(keyboard))

    # Выбрали период -> показываем список диалогов за этот период
    elif query.data == "menu_today":
        list_dialogs_callback(query, period="today")
    elif query.data == "menu_yesterday":
        list_dialogs_callback(query, period="yesterday")
    elif query.data == "menu_week":
        list_dialogs_callback(query, period="week")
    elif query.data == "menu_all":
        list_dialogs_callback(query, period="all")

    # Нажали "Назад" -> возвращаемся в главное меню
    elif query.data == "menu_back":
        keyboard = [
            [InlineKeyboardButton("📜 Лист диалогов", callback_data="menu_list")],
            [InlineKeyboardButton("📤 Загрузить прайс", callback_data="menu_upload")],
            [InlineKeyboardButton("👥 Админы", callback_data="menu_admins")],
        ]
        query.edit_message_text("Выберите действие:", reply_markup=InlineKeyboardMarkup(keyboard))

    # Нажали "Загрузить прайс" -> ждём от пользователя файл
    elif query.data == "menu_upload":
        query.edit_message_text("📤 Пришлите файл выгрузки — я его обработаю и загружу на GitHub.")
        context.user_data['awaiting_file'] = True

    # Нажали "Админы" -> показываем список админов и кнопки добавления/удаления
    elif query.data == "menu_admins":
        admins = load_admins()
        text = "👥 Список админов:\n" + "\n".join(f"• `{a}`" for a in admins)
        keyboard = [
            [InlineKeyboardButton("➕ Добавить", callback_data="admin_add")],
            [InlineKeyboardButton("➖ Удалить", callback_data="admin_del")],
            [InlineKeyboardButton("🔙 Назад", callback_data="menu_back")],
        ]
        query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")

    # Нажали "Добавить" -> ждём ID нового админа текстом
    elif query.data == "admin_add":
        query.edit_message_text("Отправьте Telegram ID нового админа (число).")
        context.user_data['awaiting_admin_id'] = True

    # Нажали "Удалить" -> показываем список админов кнопками
    elif query.data == "admin_del":
        admins = load_admins()
        keyboard = [[InlineKeyboardButton(f"❌ {a}", callback_data=f"admin_del_{a}")] for a in admins]
        keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data="menu_admins")])
        query.edit_message_text("Выберите, кого удалить:", reply_markup=InlineKeyboardMarkup(keyboard))

    # Нажали на конкретного админа для удаления (admin_del_<ID>)
    elif query.data.startswith("admin_del_"):
        admin_id = query.data.replace("admin_del_", "")
        admins = load_admins()
        admins.discard(admin_id)
        save_admins(admins)
        query.edit_message_text(f"✅ Админ {admin_id} удалён.")

# ---------------------------------------------------------------------------
# СПИСОК ДИАЛОГОВ С ФИЛЬТРОМ ПО ПЕРИОДУ
# ---------------------------------------------------------------------------
# Показывает кнопки-диалоги за выбранный период: today / yesterday / week / all.
# Уже прочитанные помечает галочкой ✅, новые — значком 💬.
def list_dialogs_callback(query, period="all"):
    try:
        response = s3_client.list_objects_v2(Bucket=CONFIG['BUCKET_NAME'], Prefix='dialogs/')
        if 'Contents' not in response:
            query.edit_message_text("В бакете пока нет файлов.")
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
            if period == "today" and file_date != today:
                continue
            elif period == "yesterday" and file_date != yesterday:
                continue
            elif period == "week" and file_date < week_ago:
                continue
            prefix = "✅ " if file_key in read_logs else "💬 "
            keyboard.append([InlineKeyboardButton(f"{prefix}{name}", callback_data=f"dl_{file_key}")])
        if not keyboard:
            query.edit_message_text("За этот период диалогов нет.")
            return
        keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data="menu_list")])
        query.edit_message_text(f"📜 Диалоги ({period}):", reply_markup=InlineKeyboardMarkup(keyboard))
    except Exception as e:
        query.edit_message_text(f"❌ Ошибка: {e}")

# ---------------------------------------------------------------------------
# ОБРАБОТКА ПРИСЛАННОГО ФАЙЛА (ПРАЙСА)
# ---------------------------------------------------------------------------
# Пользователь прислал CSV-файл -> скачиваем, конвертируем, заливаем на GitHub.
# После этого Render (чат-бот) перезапустится и подхватит новую базу.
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

# ---------------------------------------------------------------------------
# ОБРАБОТКА ТЕКСТОВЫХ СООБЩЕНИЙ (ID НОВОГО АДМИНА)
# ---------------------------------------------------------------------------
# Если бот ждёт ID админа — проверяет, что это число, и добавляет в admins.txt.
def handle_text(update: Update, context: CallbackContext):
    if context.user_data.get('awaiting_admin_id'):
        admin_id = update.message.text.strip()
        if admin_id.isdigit():
            admins = load_admins()
            admins.add(admin_id)
            save_admins(admins)
            update.message.reply_text(f"✅ Админ {admin_id} добавлен.")
            context.user_data['awaiting_admin_id'] = False
        else:
            update.message.reply_text("❌ ID должен быть числом. Попробуйте снова.")

# ---------------------------------------------------------------------------
# ЗАГРУЗКА ФАЙЛА НА GITHUB (ЧЕРЕЗ API)
# ---------------------------------------------------------------------------
# Берёт локальный файл (base.csv) и обновляет его в репозитории GitHub.
# Нужно, чтобы Render при следующем деплое взял новую версию прайса.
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
    # Сначала узнаём SHA текущего файла (нужно для обновления)
    r = requests.get(url, headers=headers)
    sha = r.json().get('sha') if r.status_code == 200 else None
    data = {"message": "Обновление базы товаров", "content": content}
    if sha:
        data["sha"] = sha
    r = requests.put(url, headers=headers, json=data)
    if r.status_code not in [200, 201]:
        raise Exception(f"GitHub API: {r.status_code} {r.text}")

# ---------------------------------------------------------------------------
# HTTP-ЗАГЛУШКА ДЛЯ RENDER (чтобы сервис не выключался)
# ---------------------------------------------------------------------------
# Render требует, чтобы программа открыла HTTP-порт.
# Telegram-бот порт не открывает, поэтому мы поднимаем маленький веб-сервер,
# который просто отвечает "ok" на запросы с правильным секретным токеном.
# Если токен не совпадает — отвечает 403 (доступ запрещён).
class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        secret = os.environ.get('ADMIN_WEB_SECRET', '')
        # Если секрет задан — проверяем заголовок X-Admin-Secret
        if secret and self.headers.get('X-Admin-Secret') != secret:
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'Forbidden')
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'ok')

    # Отключаем лишние логи, чтобы не засорять вывод
    def log_message(self, format, *args):
        pass

# Запускает HTTP-заглушку в отдельном потоке (чтобы не мешать боту).
# Порт берётся из переменной окружения PORT (Render её сам подставляет).
def run_health_server():
    port = int(os.environ.get('PORT', 10000))
    server = HTTPServer(('0.0.0.0', port), HealthHandler)
    server.serve_forever()

# ---------------------------------------------------------------------------
# ГЛАВНАЯ ФУНКЦИЯ — ЗАПУСК БОТА
# ---------------------------------------------------------------------------
# Регистрирует все команды и кнопки, запускает HTTP-заглушку (в отдельном потоке)
# и запускает самого Telegram-бота.
def main():
    # Сначала запускаем HTTP-заглушку в фоне (для Render)
    threading.Thread(target=run_health_server, daemon=True).start()
    logger.info("HTTP-заглушка запущена")

    updater = Updater(token=CONFIG['TELEGRAM_TOKEN'], use_context=True)
    dp = updater.dispatcher

    # Команды
    dp.add_handler(CommandHandler("start", start))
    dp.add_handler(CommandHandler("list", list_dialogs))
    dp.add_handler(CommandHandler("menu", main_menu))

    # Кнопки диалогов (dl_...)
    dp.add_handler(CallbackQueryHandler(button_handler, pattern="^dl_"))

    # Кнопки меню и админов (menu_..., admin_...)
    dp.add_handler(CallbackQueryHandler(menu_handler, pattern="^menu_|^admin_"))

    # Присланные файлы (прайс)
    dp.add_handler(MessageHandler(Filters.document, handle_document))

    # Текстовые сообщения (ID админа)
    dp.add_handler(MessageHandler(Filters.text & ~Filters.command, handle_text))

    logger.info("Бот запущен с поддержкой кнопок!")
    updater.start_polling()
    updater.idle()

if __name__ == '__main__':
    main()