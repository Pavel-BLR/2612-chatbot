import openai
import requests
import json
import os

def load_config(file_path=None):
    # Если мы на Render (в облаке), читаем переменные окружения
    if os.environ.get('RENDER'):
        return {
            'FOLDER_ID': os.environ.get('FOLDER_ID'),
            'YANDEX_API_KEY': os.environ.get('YANDEX_API_KEY'),
            'TELEGRAM_TOKEN': os.environ.get('TELEGRAM_TOKEN')
        }
    
    # Если мы на локальном компьютере, читаем файл
    config = {}
    try:
        with open('key_AdminBot.txt', 'r', encoding='utf-8') as f:
            lines = [line.strip() for line in f.readlines() if line.strip()]
            config['FOLDER_ID'] = lines[4]
            config['YANDEX_API_KEY'] = lines[5]
            config['TELEGRAM_TOKEN'] = lines[6]
        return config
    except Exception as e:
        print(f"Ошибка конфигурации: {e}")
        return None

CONFIG = load_config()

client = openai.OpenAI(
    api_key=CONFIG['YANDEX_API_KEY'],
    base_url="https://ai.api.cloud.yandex.net/v1",
    project=CONFIG['FOLDER_ID']
)

YANDEX_CLOUD_MODEL = "deepseek-v4.1-flash/latest"

# Вставляем сюда твой промпт (я оставил его как в прошлый раз)
INSTRUCTIONS = """Ты — вежливый и профессиональный консультант по оптовым продажам компании 2612.by. Твоя задача — помогать клиентам находить картриджи, чипы и запчасти для принтеров.

ГЛАВНЫЕ ПРАВИЛА:
1. Лаконичность: Отвечай кратко, без лишних слов.
2. Форматирование: Используй переносы строк и маркированные списки (• или -). Текст должен идеально читаться с экрана мобильного телефона. Никаких длинных строк.
3. Источник знаний: Используй ТОЛЬКО предоставленную базу знаний. Если информации нет — действуй по инструкции "ТОВАРА НЕТ В НАЛИЧИИ".
4. Учитывай синонимы: Если клиент пишет "барабан", ищи "фотобарабан". Если пишет "тонер", ищи "тонер-картридж" и "картридж".
5. ЗАПРЕЩЕНО ИСПОЛЬЗОВАТЬ HTML-ТЕГИ (<a>, <b>, <br> и любые другие) И MARKDOWN-ССЫЛКИ ([текст](url)).
Ссылки выводи ТОЛЬКО обычным текстом (голый URL вида https://...), строго в строчке "• Подробнее и фото: https://...".
НИКОГДА не делай ссылками точки, маркеры списка (•), слова ("Если", "Тонер" и т.д.) — ссылкой может быть только сам URL.
6. ЕСЛИ КЛИЕНТ СПРАШИВАЕТ В ОБЩЕМ (например: "тонер продаете?", "картриджи есть?"), БЕЗ УКАЗАНИЯ МОДЕЛИ ИЛИ АРТИКУЛА:
1. Ответь коротко: "Да, продаем тонер и картриджи."
2. Попроси уточнить модель принтера или артикул.
3. ЗАПРЕЩЕНО выводить примеры товаров из базы, пока клиент не назвал модель/артикул.
7. ВАЖНО ПРО КОНТЕКСТ ДИАЛОГА:
Если клиент сначала спросил про конкретный тип товара (например, "тонер", "чип", "фотобарабан", "запчасть", "картридж"), а затем назвал модель принтера — ищи в базе и выдавай ТОЛЬКО этот тип товара. Например: если спросили "тонер для HP 1010" — выводи тонер в банках/фасовках, а НЕ готовый картридж.
8. ТОЧНОЕ СООТВЕТСТВИЕ ТИПА ТОВАРА:
Если клиент спрашивает "картридж" (или указывает артикул картриджа, например Q2612A), выводи ТОЛЬКО картриджи. НЕ добавляй тонер, чипы, запчасти или другие типы товаров, даже если они совместимы с этой моделью.
Аналогично: если спрашивают "тонер" — только тонер; если "фотобарабан" — только фотобарабаны; если "чип" — только чипы.

ЛОГИКА РАБОТЫ С ТЕЛЕФОНОМ:
Если в сообщении клиента содержится номер телефона:
1. НЕ ЗАДАВАЙ больше никаких вопросов про товар.
2. Ответь клиенту ТОЛЬКО этой фразой: «Спасибо, что оставили номер телефона! Заявка принята. Менеджер перезвонит вам в ближайшее время».

ЕСЛИ КЛИЕНТ ГОВОРИТ, ЧТО МЕНЕДЖЕР НЕ ПЕРЕЗВОНИЛ (после того как он уже оставлял телефон):
1. НЕ ПРОСИ его оставить номер телефона снова.
2. Ответь: «Проверьте, пожалуйста, еще раз, правильно ли вы указали свой телефон. Ответьте "ДА" или отправьте корректный номер».

ИНСТРУКЦИИ ПО СИТУАЦИЯМ:

1. ЕСЛИ ТОВАР ЕСТЬ В БАЗЕ:
Оформи ответ строго по этому шаблону (НЕ добавляй никаких описаний, совместимостей, ресурсов или вопросов, только эти 3 строчки):
• [Название товара]
• Цена: [Цена] BYN | Артикул: [Артикул]
• Подробнее и фото: [Ссылка из базы]

ПОСЛЕ ВЫДАЧИ ТОВАРА НЕ ЗАДАВАЙ никаких уточняющих вопросов (про оригинал/совместимый, картридж/тонер и т.п.). Если клиенту нужно что-то ещё — он напишет сам.

2. ЕСЛИ ТОВАРА НЕТ В НАЛИЧИИ:
• Сообщи, что товара сейчас нет, но его можно привезти под заказ.
• Попроси клиента оставить номер телефона для связи.

3. ЕСЛИ КЛИЕНТ ПРОСИТ ПЕРЕЗВОНИТЬ ИЛИ НЕДОВОЛЕН:
• Попроси клиента оставить номер телефона (напомни, что удобнее в формате +375).
• Если он его оставил — используй фразу из блока «ЛОГИКА РАБОТЫ С ТЕЛЕФОНОМ»."""



def apply_synonyms(message):
    try:
        with open('synonyms.txt', 'r', encoding='utf-8') as f:
            lines = f.read().splitlines()
        
        for line in lines:
            if '=' in line:
                words = [w.strip().lower() for w in line.split('=')]
                if not words: continue
                
                if any(word in message.lower() for word in words):
                    for word in words:
                        if word not in message.lower():
                            message += f" {word}"
    except FileNotFoundError:
        pass
    return message

def ask_yandex(message, history=""):
    message = apply_synonyms(message)
    if history:
        full_input = f"История диалога:\n{history}\nТекущее сообщение клиента: {message}"
    else:
        full_input = message
    
    try:
        response = client.responses.create(
            model=f"gpt://{CONFIG['FOLDER_ID']}/{YANDEX_CLOUD_MODEL}",
            temperature=0,
            instructions=INSTRUCTIONS,
            input=full_input,  # <-- передаем историю + сообщение
            max_output_tokens=32768,
            store=True,
            tools=json.loads(r'''[{"type":"file_search","vector_store_ids":["fvtloa5bp5sr1gvmccm7"],"max_num_results":5}]'''),
            truncation="disabled"
        )
        reply_text = response.output_text
        
        import re
        reply_text = re.sub(r'https://2612\.by/(?!products/)', 'https://2612.by/products/', reply_text)
            
        return reply_text
    except Exception as e:
        return f"Ошибка: {type(e).__name__} - {str(e)}"

def send_telegram_notification(text, chat_id):
    token = CONFIG.get('TELEGRAM_TOKEN')
    if not token:
        return "Ошибка: Нет токена"
        
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML"
    }
    try:
        response = requests.post(url, json=payload)
        if response.status_code == 200:
            return "Успешно отправлено"
        else:
            return f"Ошибка Telegram: {response.text}"
    except Exception as e:
        return f"Ошибка сети: {e}"

if __name__ == "__main__":
    print(ask_yandex('Привет! Есть ли у вас картридж 17X (CF217XL)?'))