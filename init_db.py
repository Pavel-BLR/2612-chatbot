import sqlite3

# Подключаемся к базе (файл chat.db создастся автоматически)
conn = sqlite3.connect('chat.db')
cursor = conn.cursor()

# Создаем таблицу для истории сообщений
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
print("База данных chat.db и таблица messages успешно созданы!")