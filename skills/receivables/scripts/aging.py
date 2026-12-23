"""Дебиторка по срокам просрочки из CSV. Исходный файл не меняется."""
import argparse
import csv
import io
import math
import sys
from datetime import date, datetime
from pathlib import Path

BUCKETS = ['Не наступил', '1–30', '31–60', '61–90', '90+']


def read_table(path):
    raw = Path(path).read_bytes()
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('cp1251')
    header = text.split('\n', 1)[0]
    delimiter = max(';,\t', key=header.count)
    return list(csv.DictReader(io.StringIO(text, newline=''), delimiter=delimiter))


def number(text):
    """1 234,50 и 1,234.50 -> 1234.5. Пустое или непонятное значение даёт ValueError."""
    s = (text or '').strip()
    for junk in ('\u00a0', '\u202f', ' ', '₽', "'"):
        s = s.replace(junk, '')
    if ',' in s and '.' in s:
        s = s.replace('.', '').replace(',', '.') if s.rfind(',') > s.rfind('.') else s.replace(',', '')
    else:
        s = s.replace(',', '.')
    value = float(s)
    if not math.isfinite(value):
        raise ValueError('не число')
    return value


def day(text):
    for fmt in ('%Y-%m-%d', '%d.%m.%Y', '%d.%m.%y'):
        try:
            return datetime.strptime((text or '').strip(), fmt).date()
        except ValueError:
            pass
    raise ValueError(f'непонятная дата «{text or ""}»')


def bucket(late):
    if late <= 0:
        return 0
    return 1 if late <= 30 else 2 if late <= 60 else 3 if late <= 90 else 4


def analyse(rows, today, client, amount, due):
    table, credits, errors = {}, [], []
    for line, row in enumerate(rows, 2):
        name = (row.get(client) or '').strip()
        try:
            if not name:
                raise ValueError('нет клиента')
            value = number(row.get(amount))
            if value < 0:
                credits.append((line, name, value))
                continue
            late = (today - day(row.get(due))).days
        except ValueError as exc:
            errors.append((line, name or '—', str(exc)))
            continue
        sums = table.setdefault(name, [0.0] * 5)
        sums[bucket(late)] += value
    ordered = sorted(table.items(), key=lambda kv: (-sum(kv[1][1:]), kv[0]))
    return ordered, credits, errors


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('file')
    p.add_argument('--date', required=True, type=date.fromisoformat, help='дата расчёта ГГГГ-ММ-ДД')
    p.add_argument('--client', required=True)
    p.add_argument('--amount', required=True)
    p.add_argument('--due', required=True)
    args = p.parse_args()
    rows = read_table(args.file)
    missing = [c for c in (args.client, args.amount, args.due) if not rows or c not in rows[0]]
    if missing:
        p.error('нет данных или столбцов: ' + ', '.join(missing))
    table, credits, errors = analyse(rows, args.date, args.client, args.amount, args.due)
    out = csv.writer(sys.stdout, delimiter=';', lineterminator='\n')
    out.writerow(['Клиент', *BUCKETS, 'Просрочено', 'Всего'])
    for name, sums in table:
        out.writerow([name, *(f'{v:.2f}' for v in sums), f'{sum(sums[1:]):.2f}', f'{sum(sums):.2f}'])
    totals = [sum(s[i] for _, s in table) for i in range(5)]
    out.writerow(['ИТОГО', *(f'{v:.2f}' for v in totals), f'{sum(totals[1:]):.2f}', f'{sum(totals):.2f}'])
    for line, name, value in credits:
        print(f'Аванс или возврат, не вычтен из долга: запись {line}, {name}, {value:.2f}', file=sys.stderr)
    for line, name, why in errors:
        print(f'Не посчитана запись {line}, {name}: {why}', file=sys.stderr)
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
