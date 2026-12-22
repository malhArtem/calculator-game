"""Пересчёт очков в scores.json и freedata.json по текущим константам server.py.

Формула та же, что у сервера: очки = POINTS[сложность] × SCORE_SCALE ÷ действия.
Константы читаются прямо из server.py — единственного источника истины, поэтому
файл не устареет при смене баллов (только стандартная библиотека, fastapi не нужен).

Запуск (из папки проекта):
    python rescore.py             # пересчитать и записать
    python rescore.py --dry-run   # только показать изменения, ничего не записывать

ВНИМАНИЕ: если сервер запущен, перезапусти его после пересчёта — иначе он
перезапишет файлы своими устаревшими данными из памяти. При старте сервер
пересчитывает очки сам, так что этот файл нужен для превью и ручного ремонта.
"""
import ast
import json
import math
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
FILES = [BASE / 'scores.json', BASE / 'freedata.json']


def load_constants():
    """Достаёт POINTS и SCORE_SCALE из server.py (единственный источник истины)."""
    src = (BASE / 'server.py').read_text(encoding='utf-8')
    m = re.search(r'^POINTS\s*=\s*(\{[^}]*\})', src, re.M)
    s = re.search(r'^SCORE_SCALE\s*=\s*(\d+)', src, re.M)
    if not m or not s:
        raise SystemExit('Не нашёл POINTS / SCORE_SCALE в server.py — проверь файл.')
    return ast.literal_eval(m.group(1)), int(s.group(1))


def new_score(entry, points, scale):
    """Очки записи по формуле сервера; None — если запись без diff/actions."""
    try:
        return max(1, math.floor(points[entry['diff']] * scale / entry['actions'] + 0.5))
    except (KeyError, TypeError, ValueError):
        return None


def process(path, points, scale, dry):
    if not path.exists():
        print(f'{path.name}: файла нет — пропуск')
        return
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        print(f'{path.name}: не удалось прочитать ({e}) — пропуск')
        return
    if not isinstance(data, list):
        print(f'{path.name}: неожиданный формат — пропуск')
        return
    changed = 0
    for e in data:
        if not isinstance(e, dict):
            continue
        ns = new_score(e, points, scale)
        if ns is None:
            continue
        old = e.get('score')
        if old != ns:
            changed += 1
            print(f"  {e.get('name', '?')}: {e.get('diff', '?')} · {e.get('actions', '?')} д. → было {old}, стало {ns}")
            if not dry:
                e['score'] = ns
    if not dry and changed:
        path.write_text(json.dumps(data), encoding='utf-8')
    suffix = ' (dry-run — файл не изменён)' if dry else ''
    print(f'{path.name}: записей {len(data)}, изменено {changed}{suffix}')


def main():
    dry = '--dry-run' in sys.argv
    points, scale = load_constants()
    eff = ', '.join(f'{k}: {v}×{scale}={v * scale}' for k, v in points.items())
    print(f'Константы из server.py: POINTS={points}, SCORE_SCALE={scale}')
    print(f'Эффективные баллы: {eff}')
    if dry:
        print('РЕЖИМ DRY-RUN: ничего не записываем')
    print()
    for f in FILES:
        process(f, points, scale, dry)
    print()
    if dry:
        print('Превью готово. Запусти без --dry-run, чтобы записать изменения.')
    else:
        print('Пересчёт завершён. Если сервер был запущен — перезапусти его, '
              'иначе он перезапишет файлы старыми данными из памяти.')


if __name__ == '__main__':
    main()