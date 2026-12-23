"""ABC/XYZ-анализ CSV. Только стандартная библиотека; исходный файл не меняется."""
import argparse
import csv
import io
import math
import statistics
import sys
from pathlib import Path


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


def analyse(rows, sku, value, periods=(), a=80, b=95, x=10, y=25):
    totals, series, errors = {}, {}, []
    for line, row in enumerate(rows, 2):
        key = (row.get(sku) or '').strip()
        try:
            if not key:
                raise ValueError('нет артикула')
            amount = number(row.get(value))
            months = [number(row.get(p)) for p in periods]
        except ValueError as exc:
            errors.append((line, key or '—', str(exc)))
            continue
        totals[key] = totals.get(key, 0) + amount
        old = series.get(key, [0] * len(periods))
        series[key] = [m + n for m, n in zip(old, months)]
    positive = {k: v for k, v in totals.items() if v > 0}
    total = sum(positive.values())
    result, before = [], 0.0
    for key, amount in sorted(positive.items(), key=lambda kv: (-kv[1], kv[0])):
        # Группа по накопленной доле ДО товара: самый крупный SKU всегда A.
        share_before = before / total * 100
        before += amount
        group = 'A' if share_before < a - 1e-9 else 'B' if share_before < b - 1e-9 else 'C'
        cv = None
        if periods:
            mean = statistics.fmean(series[key])
            cv = statistics.pstdev(series[key]) / mean * 100 if mean > 0 else None
            group += '?' if cv is None else 'X' if cv <= x else 'Y' if cv <= y else 'Z'
        result.append((key, amount, amount / total * 100, before / total * 100, cv, group))
    return result, {k: v for k, v in totals.items() if v <= 0}, errors


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('file')
    p.add_argument('--sku', required=True)
    p.add_argument('--value', required=True)
    p.add_argument('--periods', default='', help='столбцы периодов через запятую')
    for name, default in (('a', 80), ('b', 95), ('x', 10), ('y', 25)):
        p.add_argument('--' + name, type=float, default=default)
    args = p.parse_args()
    if not (0 < args.a < args.b < 100 and 0 <= args.x < args.y):
        p.error('нужно 0 < a < b < 100 и 0 <= x < y')
    periods = [c.strip() for c in args.periods.split(',') if c.strip()]
    if len(periods) == 1:
        p.error('для XYZ нужно хотя бы два периода')
    rows = read_table(args.file)
    missing = [c for c in [args.sku, args.value, *periods] if not rows or c not in rows[0]]
    if missing:
        p.error('нет данных или столбцов: ' + ', '.join(missing))
    result, bad, errors = analyse(rows, args.sku, args.value, periods, args.a, args.b, args.x, args.y)
    out = csv.writer(sys.stdout, delimiter=';', lineterminator='\n')
    out.writerow(['SKU', args.value, 'Доля, %', 'Накопленная доля, %', 'Вариация, %', 'Группа'])
    for key, amount, share, cum, cv, group in result:
        out.writerow([key, f'{amount:.2f}', f'{share:.1f}', f'{cum:.1f}', '' if cv is None else f'{cv:.1f}', group])
    print(f'Строк: {len(rows)}; SKU в расчёте: {len(result)}; сумма: {sum(r[1] for r in result):.2f}', file=sys.stderr)
    for key, amount in bad.items():
        print(f'Вне групп (ноль или минус): {key} = {amount:.2f}', file=sys.stderr)
    for line, key, why in errors:
        print(f'Не посчитана запись {line}, SKU {key}: {why}', file=sys.stderr)
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
