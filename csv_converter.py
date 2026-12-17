import csv
import re
import sys

def clean_html(text):
    """Убираем HTML-теги из описаний"""
    if not text:
        return ""
    text = re.sub(r'<[^>]+>', ' ', text)
    text = text.replace('&nbsp;', ' ').replace('&mdash;', '—').replace('&laquo;', '«').replace('&raquo;', '»')
    text = re.sub(r'\s+', ' ', text).strip()
    return text

def read_file(input_file):
    """Пробуем прочитать файл в разных кодировках"""
    for enc in ['utf-8-sig', 'cp1251', 'utf-8', 'latin-1']:
        try:
            with open(input_file, 'r', encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
    raise Exception("Не удалось определить кодировку файла")

def convert_csv(input_file, output_file):
    content = read_file(input_file)
    lines = content.splitlines()
    reader = csv.reader(lines, delimiter=';')
    
    # Читаем заголовок
    headers = next(reader)
    # Находим индексы нужных колонок (по первому вхождению)
    idx = {}
    for i, h in enumerate(headers):
        h_clean = h.strip().strip('"')
        if h_clean not in idx:
            idx[h_clean] = i

    rows_out = []
    for row in reader:
        if len(row) < 5:
            continue
        
        # Видим (индекс 4 или ищем по имени)
        visible = row[idx.get('Видим', 4)] if 'Видим' in idx else '1'
        if visible == '0':
            continue
            
        # Адрес (первая колонка с именем "Адрес")
        slug = row[idx.get('Адрес', 3)].strip() if 'Адрес' in idx else ''
        link = f"https://2612.by/products/{slug}" if slug else ''
        
        def get(col_name):
            i = idx.get(col_name)
            if i is not None and i < len(row):
                return row[i]
            return ''
        
        new_row = {
            'Категория': get('Категория'),
            'Товар': get('Товар'),
            'Цена': get('Цена'),
            'Артикул': get('Артикул'),
            'Ссылка на товар': link,
            'Аннотация': clean_html(get('Аннотация')),
            'Описание': clean_html(get('Описание')),
            'Производитель': get('Производитель'),
            'Модель': get('Модель'),
            'Тип печати': get('Тип печати'),
            'Цвет': get('Цвет'),
            'Предназначен для устройств:': get('Предназначен для устройств:'),
            'Ресурс': get('Ресурс')
        }
        rows_out.append(new_row)
    
    with open(output_file, 'w', encoding='utf-8-sig', newline='') as f:
        fieldnames = list(rows_out[0].keys()) if rows_out else []
        writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter=';')
        writer.writeheader()
        writer.writerows(rows_out)
    
    print(f"Готово! Обработано товаров: {len(rows_out)}. Файл: {output_file}")

if __name__ == "__main__":
    input_file = sys.argv[1] if len(sys.argv) > 1 else "export (1).csv"
    output_file = sys.argv[2] if len(sys.argv) > 2 else "base.csv"
    convert_csv(input_file, output_file)