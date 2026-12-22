"""Числовая битва — соревновательный сервер на FastAPI.

Запуск:
    .venv\\Scripts\\python.exe server.py
или:
    .venv\\Scripts\\python.exe -m uvicorn server:app --host 0.0.0.0 --port 3000

Порт можно задать переменной окружения PORT (по умолчанию 3000).
Данные результатов — scores.json рядом с сервером (формат совместим с Node-версией).
"""
import hashlib
import hmac
import json
import math
import os
import socket
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = BASE_DIR / 'public'
# файл результатов можно перенести переменной окружения SCORES_FILE (нужно для Docker volume)
DATA_FILE = Path(os.environ.get('SCORES_FILE', str(BASE_DIR / 'scores.json')))
# свободная игра: ключ подписи токенов и свои данные (лежат рядом с scores.json, в Docker — в томе /data)
SECRET_FILE = DATA_FILE.parent / 'secret.json'
FREE_DATA_FILE = DATA_FILE.parent / 'freedata.json'
PORT = int(os.environ.get('PORT', '3000'))

DIFFS = {'easy': (100, 999), 'medium': (1000, 9999), 'hard': (10000, 99999)}
# Балльная система: очки = POINTS[сложность] × SCORE_SCALE ÷ действия.
# Базовые баллы 50/100/200 и общий коэффициент ×5 → эффективные 250/500/1000.
# Типичное решение даёт ~70 / ~100 / ~150 очков, максимум ~125 / ~166 / ~250.
POINTS = {'easy': 50, 'medium': 100, 'hard': 200}
SCORE_SCALE = 5
# Минимально возможное число действий по статистике оптимумов (tune_points.py):
# за меньшее число действий задача из диапазона решена быть не может — анти-чит.
MIN_ACTIONS = {'easy': 2, 'medium': 3, 'hard': 4}
# Подсказки (только свободная игра): каждая выданная подсказка списывает эту сумму
# из результата за число. Таблицу оптимумов строит скрипт make_par.py (файл par.json).
HINT_COST = 25
PAR_FILE = BASE_DIR / 'par.json'
# Достижения: хранилище (игрок -> достижение -> дата получения), определения — в ACH_DEFS
ACH_FILE = DATA_FILE.parent / 'achievements.json'
MODES = ('chain', 'expr')
# Москва — постоянный UTC+3 (переход на летнее время отменён с 2014 года)
MSK = timezone(timedelta(hours=3))

app = FastAPI(title='Числовая битва')

_scores: list[dict[str, Any]] = []
_lock = threading.Lock()
# таблица оптимумов для подсказок: {"число": [оптимум_действий, путь-цепочка]}; читается при старте
_PAR: dict[str, list] = {}
# учёт подсказок по выданным числам: токен -> {'count': выдано подсказок, 'ts': момент выдачи числа}
_hint_tokens: dict[str, dict] = {}


def _load_scores() -> None:
    global _scores
    try:
        data = json.loads(DATA_FILE.read_text(encoding='utf-8'))
        _scores = data if isinstance(data, list) else []
    except (OSError, ValueError):
        _scores = []


def _load_par() -> None:
    global _PAR
    try:
        data = json.loads(PAR_FILE.read_text(encoding='utf-8'))
        _PAR = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        _PAR = {}


def _save_scores() -> None:
    # храним результаты бессрочно — на них работает топ «за всё время»
    try:
        DATA_FILE.write_text(json.dumps(_scores), encoding='utf-8')
    except OSError:
        pass


def _load_secret() -> bytes:
    try:
        s = json.loads(SECRET_FILE.read_text(encoding='utf-8'))
        if isinstance(s, str) and len(bytes.fromhex(s)) == 32:
            return bytes.fromhex(s)
    except (OSError, ValueError):
        pass
    s = os.urandom(32).hex()
    try:
        SECRET_FILE.write_text(json.dumps(s), encoding='utf-8')
    except OSError:
        pass
    return bytes.fromhex(s)


SECRET = _load_secret()

_free: list[dict[str, Any]] = []
_free_lock = threading.Lock()


def _load_free() -> None:
    global _free
    try:
        data = json.loads(FREE_DATA_FILE.read_text(encoding='utf-8'))
        _free = data if isinstance(data, list) else []
    except (OSError, ValueError):
        _free = []


def _save_free() -> None:
    # храним результаты бессрочно — на них работает топ «за всё время»
    try:
        FREE_DATA_FILE.write_text(json.dumps(_free), encoding='utf-8')
    except OSError:
        pass


_ach: dict[str, dict[str, str]] = {}
_ach_lock = threading.Lock()

# Достижение: id -> (иконка, название, описание). Выдаются сервером после решений.
ACH_DEFS = {
    'first_win': ('🎉', 'Первый шаг', 'Первая победа в цели дня'),
    'streak3': ('🔥', 'Разогрев', 'Серия 3 дня подряд (выходные серию не рвут)'),
    'streak7': ('🔥🔥', 'Неделя без пропусков', 'Серия 7 дней подряд (выходные серию не рвут)'),
    'par': ('⚡', 'Оптимум', 'Реши число за оптимум действий'),
    'par_hard': ('💎', 'Бриллиант', 'Реши сложную за оптимум действий'),
    'record': ('🏆', 'Рекордесбиватель', 'Побей рекорд дня'),
    'rank1': ('🥇', 'Первое место', 'Встань на первое место в рейтинге дня'),
    'free10': ('∞', 'Десяточка', 'Реши 10 чисел в свободной игре'),
    'free_day5': ('🌊', 'Поток', '5 чисел за день в свободной игре'),
    'triple': ('🎯', 'Три в одном', 'Реши цель дня на всех трёх сложностях за день'),
    'score100': ('📈', 'Сотня очков', 'Набери 100+ очков за день'),
    'expr_win': ('✏️', 'Выраженец', 'Первая победа в режиме «Выражение»'),
    'streak30': ('🔥🔥🔥', 'Месяц без пропусков', 'Серия 30 дней подряд (выходные серию не рвут)'),
    'par5': ('⚡⚡', 'Пять оптимумов', '5 решений за оптимум действий'),
    'par_expr': ('✏️⚡', 'Оптимум в выражении', 'Реши за оптимум в режиме «Выражение»'),
    'free50': ('∞∞', 'Марафон', 'Реши 50 чисел в свободной игре'),
    'daily10': ('🎖️', 'Десять побед', '10 дней с победой в цели дня'),
    'night_owl': ('🌙', 'Сова', 'Реши цель дня между 00:00 и 05:00'),
    'lark': ('🐦', 'Жаворонок', 'Реши цель дня между 05:00 и 08:00'),
    'hinted': ('📖', 'Любопытный', 'Реши число, воспользовавшись подсказкой'),
    'rank1_free': ('👑', 'Король свободной игры', 'Первое место в рейтинге свободной игры'),
    'score500_day': ('💰', 'Сытый день', 'Набери 500+ очков за день'),
    'points1000': ('🥉', 'Бронза очков', '1000 очков за карьеру'),
    'points2500': ('🥈', 'Серебро очков', '2500 очков за карьеру'),
    'points5000': ('🥇', 'Золото очков', '5000 очков за карьеру'),
    'points10000': ('🌟', 'Легенда очков', '10 000 очков за карьеру'),
}


def _load_ach() -> None:
    global _ach
    try:
        data = json.loads(ACH_FILE.read_text(encoding='utf-8'))
        _ach = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        _ach = {}


def _save_ach() -> None:
    try:
        ACH_FILE.write_text(json.dumps(_ach), encoding='utf-8')
    except OSError:
        pass


def _sign(payload: str) -> str:
    return hmac.new(SECRET, payload.encode('utf-8'), hashlib.sha256).hexdigest()[:32]


def free_leaderboard(date: str) -> list[dict[str, Any]]:
    # общий рейтинг свободной игры за день (все сложности вместе)
    agg: dict[str, dict[str, Any]] = {}
    for e in _free:
        if e.get('date') != date:
            continue
        key = e.get('name', '').lower()
        a = agg.setdefault(key, {'name': e.get('name', ''), 'solves': 0, 'points': 0, 'ts': e.get('ts', 0)})
        a['solves'] += 1
        a['points'] += e.get('score', 0)
        a['ts'] = min(a['ts'], e.get('ts', 0))
    rows = sorted(agg.values(), key=lambda a: (-a['points'], -a['solves'], a['ts']))
    return [
        {'rank': i + 1, 'name': a['name'], 'solves': a['solves'], 'points': a['points']}
        for i, a in enumerate(rows[:50])
    ]


def daily_alltime_leaderboard(diff: str, mode: str) -> list[dict[str, Any]]:
    # сумма очков за все дни по каждому игроку (учитывается лучший результат каждого дня)
    agg: dict[str, dict[str, Any]] = {}
    for e in _scores:
        if e.get('diff') != diff or (e.get('mode') or 'chain') != mode:
            continue
        key = e.get('name', '').lower()
        a = agg.setdefault(key, {'name': e.get('name', ''), 'score': 0, 'days': 0, 'ts': e.get('ts', 0)})
        a['score'] += e.get('score', 0)
        a['days'] += 1
        a['ts'] = min(a['ts'], e.get('ts', 0))
    rows = sorted(agg.values(), key=lambda a: (-a['score'], -a['days'], a['ts']))
    return [
        {'rank': i + 1, 'name': a['name'], 'score': a['score'], 'days': a['days']}
        for i, a in enumerate(rows[:50])
    ]


def daily_record(diff: str, mode: str) -> dict[str, Any] | None:
    best = None
    for e in _scores:
        if e.get('diff') != diff or (e.get('mode') or 'chain') != mode:
            continue
        if best is None or e.get('score', 0) > best.get('score', 0):
            best = e
    if best is None:
        return None
    return {'name': best.get('name', ''), 'score': best.get('score', 0),
            'date': best.get('date', ''), 'actions': best.get('actions', 0)}


def _dates_for(key: str) -> set:
    # даты решений игрока; вызывающий должен держать _lock
    return {e.get('date') for e in _scores
            if e.get('name', '').lower() == key and e.get('date')}


def _streak_from_dates(dates: set) -> tuple[int, int]:
    # (текущая серия, сколько всего дней играл). День засчитывается, если решал (выходные тоже);
    # непроигранные выходные серию не рвут; ещё не решённый сегодня тоже не рвёт.
    try:
        dset = {datetime.fromisoformat(s).date() for s in dates}
    except ValueError:
        return 0, 0
    today = datetime.now(MSK).date()
    streak = 0
    cur = today
    while True:
        if cur in dset:
            streak += 1
        elif cur.weekday() >= 5 or cur == today:
            pass  # выходной не сыгран или сегодня ещё не решал — не рвём
        else:
            break  # рабочий день не сыгран — серия прервана
        cur -= timedelta(days=1)
    return streak, len(dset)


def _par_solves_count(key: str) -> int:
    # сколько всего решений игрока за оптимум (ежедневные + свободные);
    # вызывающий должен держать лок того хранилища, которое читает
    n = 0
    for e in _scores:
        if e.get('name', '').lower() != key or e.get('diff') not in DIFFS:
            continue
        entry = _PAR.get(str(target_for_date(e['diff'], e.get('date', ''))))
        if entry and e.get('actions') == entry[0]:
            n += 1
    for e in _free:
        if e.get('name', '').lower() != key:
            continue
        entry = _PAR.get(str(e.get('target')))
        if entry and e.get('actions') == entry[0]:
            n += 1
    return n


def _career_points(key: str) -> int:
    # суммарные очки игрока за всё время: ежедневный режим + свободная игра
    n = sum(e.get('score', 0) for e in _scores if e.get('name', '').lower() == key)
    n += sum(e.get('score', 0) for e in _free if e.get('name', '').lower() == key)
    return n


def _award_achievements(key: str, ctx: dict) -> list[dict]:
    # проверяет все условия и возвращает НОВЫЕ полученные достижения (иконка/название/описание).
    # kind='daily' вызывается под _lock, kind='free' — под _free_lock; _ach — под своим локом.
    with _ach_lock:
        earned = _ach.setdefault(key, {})
        new_ids: list[str] = []

        def award(aid: str) -> None:
            if aid not in earned:
                earned[aid] = ctx['date']
                new_ids.append(aid)

        if ctx['kind'] == 'daily':
            # первый шаг: это первое ежедневное решение игрока вообще
            if sum(1 for e in _scores if e.get('name', '').lower() == key) == 1:
                award('first_win')
            streak, _ = _streak_from_dates(_dates_for(key))
            if streak >= 3:
                award('streak3')
            if streak >= 7:
                award('streak7')
            if streak >= 30:
                award('streak30')
            # оптимум по par.json (цель дня)
            entry = _PAR.get(str(ctx['target']))
            if entry and ctx['actions'] == entry[0]:
                award('par')
                if ctx['diff'] == 'hard':
                    award('par_hard')
                if ctx['mode'] == 'expr':
                    award('par_expr')
            if _par_solves_count(key) >= 5:
                award('par5')
            # рекорд дня: есть прежний рекорд и он побит
            if ctx.get('prev_record', 0) > 0 and ctx['score'] > ctx['prev_record']:
                award('record')
            if ctx.get('rank') == 1:
                award('rank1')
            day_diffs = {e.get('diff') for e in _scores
                         if e.get('name', '').lower() == key and e.get('date') == ctx['date']}
            if day_diffs >= {'easy', 'medium', 'hard'}:
                award('triple')
            day_sum = sum(e.get('score', 0) for e in _scores
                          if e.get('name', '').lower() == key and e.get('date') == ctx['date'])
            if day_sum >= 100:
                award('score100')
            if day_sum >= 500:
                award('score500_day')
            if len({e.get('date') for e in _scores if e.get('name', '').lower() == key}) >= 10:
                award('daily10')
            hour = datetime.fromtimestamp(ctx['ts'] / 1000, MSK).hour
            if hour < 5:
                award('night_owl')
            elif 5 <= hour < 8:
                award('lark')
            if ctx['mode'] == 'expr' and sum(
                    1 for e in _scores
                    if e.get('name', '').lower() == key and (e.get('mode') or 'chain') == 'expr') == 1:
                award('expr_win')
        else:
            # оптимум по par.json (свободная игра)
            entry = _PAR.get(str(ctx['target']))
            if entry and ctx['actions'] == entry[0]:
                award('par')
                if ctx['diff'] == 'hard':
                    award('par_hard')
            if sum(1 for e in _free if e.get('name', '').lower() == key) >= 10:
                award('free10')
            if sum(1 for e in _free if e.get('name', '').lower() == key) >= 50:
                award('free50')
            if sum(1 for e in _free
                   if e.get('name', '').lower() == key and e.get('date') == ctx['date']) >= 5:
                award('free_day5')
            if ctx.get('hints_used', 0) > 0:
                award('hinted')
            if ctx.get('rank') == 1:
                award('rank1_free')
            if _par_solves_count(key) >= 5:
                award('par5')
        # ярусы очков за карьеру (общие для обоих режимов)
        career = _career_points(key)
        if career >= 1000:
            award('points1000')
        if career >= 2500:
            award('points2500')
        if career >= 5000:
            award('points5000')
        if career >= 10000:
            award('points10000')
        if new_ids:
            _save_ach()
        return [{'id': aid, 'icon': ACH_DEFS[aid][0], 'title': ACH_DEFS[aid][1], 'desc': ACH_DEFS[aid][2]}
                for aid in new_ids]


def _backfill_achievements() -> None:
    # доначисляет достижения, которые уже истинны по истории, — для игроков,
    # игравших до системы достижений. Запускается при старте, идемпотентна.
    # Глобальные реконструкции (1-е место и рекорд) считаются по всем игрокам сразу.
    rank1_keys: set[str] = set()
    groups: dict[tuple, list] = {}
    for e in _scores:
        if e.get('name') and e.get('date'):
            groups.setdefault((e['date'], e.get('diff'), e.get('mode') or 'chain'), []).append(e)
    for grp in groups.values():
        top = max(x.get('score', 0) for x in grp)
        for x in grp:
            if x.get('score', 0) == top:
                rank1_keys.add(x['name'].lower())

    free_rank1_keys: set[str] = set()
    fday_pts: dict[str, dict[str, int]] = {}
    for e in _free:
        k = e.get('name', '').lower()
        if k:
            fday_pts.setdefault(e.get('date'), {}).setdefault(k, 0)
            fday_pts[e['date']][k] += e.get('score', 0)
    for day in fday_pts.values():
        top = max(day.values())
        for k, v in day.items():
            if v == top:
                free_rank1_keys.add(k)

    record_keys: set[str] = set()
    running: dict[tuple, int] = {}
    for e in sorted(_scores, key=lambda x: x.get('ts', 0)):
        k = (e.get('diff'), e.get('mode') or 'chain')
        nm = e.get('name', '').lower()
        if not nm or e.get('diff') not in DIFFS:
            continue
        prev = running.get(k)
        sc = e.get('score', 0)
        if prev is not None and sc > prev:
            record_keys.add(nm)
        if prev is None or sc > prev:
            running[k] = sc

    daily_by_key: dict[str, list] = {}
    for e in _scores:
        k = e.get('name', '').lower()
        if k:
            daily_by_key.setdefault(k, []).append(e)
    free_by_key: dict[str, list] = {}
    for e in _free:
        k = e.get('name', '').lower()
        if k:
            free_by_key.setdefault(k, []).append(e)

    changed = False
    today = today_key()
    for key in sorted(set(daily_by_key) | set(free_by_key)):
        with _ach_lock:
            earned = _ach.setdefault(key, {})
            daily = daily_by_key.get(key, [])
            free = free_by_key.get(key, [])

            def award(aid: str) -> None:
                nonlocal changed
                if aid not in earned:
                    earned[aid] = today
                    changed = True

            if daily:
                award('first_win')
            if any((e.get('mode') or 'chain') == 'expr' for e in daily):
                award('expr_win')
            streak, _ = _streak_from_dates({e.get('date') for e in daily if e.get('date')})
            if streak >= 3:
                award('streak3')
            if streak >= 7:
                award('streak7')
            if streak >= 30:
                award('streak30')
            if len({e.get('date') for e in daily if e.get('date')}) >= 10:
                award('daily10')
            by_day: dict[str, set] = {}
            for e in daily:
                by_day.setdefault(e.get('date'), set()).add(e.get('diff'))
            if any(ds >= {'easy', 'medium', 'hard'} for ds in by_day.values()):
                award('triple')
            par_count = 0
            for e in daily:
                if e.get('diff') in DIFFS:
                    pe = _PAR.get(str(target_for_date(e['diff'], e.get('date', ''))))
                    if pe and e.get('actions') == pe[0]:
                        par_count += 1
                        award('par')
                        if e['diff'] == 'hard':
                            award('par_hard')
                        if (e.get('mode') or 'chain') == 'expr':
                            award('par_expr')
            for e in free:
                pe = _PAR.get(str(e.get('target')))
                if pe and e.get('actions') == pe[0]:
                    par_count += 1
                    award('par')
                    if e.get('diff') == 'hard':
                        award('par_hard')
            if par_count >= 5:
                award('par5')
            if len(free) >= 10:
                award('free10')
            if len(free) >= 50:
                award('free50')
            fcnt: dict[str, int] = {}
            for e in free:
                fcnt[e.get('date')] = fcnt.get(e.get('date'), 0) + 1
            if any(v >= 5 for v in fcnt.values()):
                award('free_day5')
            dsum: dict[str, int] = {}
            for e in daily:
                dsum[e.get('date')] = dsum.get(e.get('date'), 0) + e.get('score', 0)
            if dsum:
                mx = max(dsum.values())
                if mx >= 100:
                    award('score100')
                if mx >= 500:
                    award('score500_day')
            career = sum(e.get('score', 0) for e in daily) + sum(e.get('score', 0) for e in free)
            if career >= 1000:
                award('points1000')
            if career >= 2500:
                award('points2500')
            if career >= 5000:
                award('points5000')
            if career >= 10000:
                award('points10000')
            for e in daily + free:
                ts = e.get('ts')
                if isinstance(ts, (int, float)):
                    hour = datetime.fromtimestamp(ts / 1000, MSK).hour
                    if hour < 5:
                        award('night_owl')
                    elif 5 <= hour < 8:
                        award('lark')
            if key in rank1_keys:
                award('rank1')
            if key in free_rank1_keys:
                award('rank1_free')
            if key in record_keys:
                award('record')
    if changed:
        _save_ach()


def free_alltime_leaderboard() -> list[dict[str, Any]]:
    # все сложности вместе
    agg: dict[str, dict[str, Any]] = {}
    for e in _free:
        key = e.get('name', '').lower()
        a = agg.setdefault(key, {'name': e.get('name', ''), 'points': 0, 'solves': 0, 'ts': e.get('ts', 0)})
        a['points'] += e.get('score', 0)
        a['solves'] += 1
        a['ts'] = min(a['ts'], e.get('ts', 0))
    rows = sorted(agg.values(), key=lambda a: (-a['points'], -a['solves'], a['ts']))
    return [
        {'rank': i + 1, 'name': a['name'], 'solves': a['solves'], 'points': a['points']}
        for i, a in enumerate(rows[:50])
    ]


def free_record() -> dict[str, Any] | None:
    # лучший одиночный результат за всё время (все сложности вместе)
    best = None
    for e in _free:
        if best is None or e.get('score', 0) > best.get('score', 0):
            best = e
    if best is None:
        return None
    return {'name': best.get('name', ''), 'score': best.get('score', 0),
            'date': best.get('date', ''), 'target': best.get('target', 0)}


def today_key() -> str:
    return datetime.now(MSK).strftime('%Y-%m-%d')


def target_for_date(diff: str, date: str) -> int:
    # детерминированная цель: одинакова для всех игроков и для обеих версий сервера
    lo, hi = DIFFS[diff]
    digest = hashlib.sha256(f'{date}:{diff}'.encode('utf-8')).hexdigest()
    n = int(digest[:8], 16)  # первые 4 байта как big-endian uint32
    return lo + n % (hi - lo + 1)


def target_for(diff: str) -> int:
    return target_for_date(diff, today_key())


def leaderboard_for(diff: str, date: str, mode: str) -> list[dict[str, Any]]:
    entries = [
        e for e in _scores
        if e.get('diff') == diff and e.get('date') == date and (e.get('mode') or 'chain') == mode
    ]
    entries.sort(key=lambda e: (-e.get('score', 0), e.get('actions', 0), e.get('ts', 0)))
    return [
        {'rank': i + 1, 'name': e['name'], 'actions': e['actions'], 'score': e['score'], 'ts': e['ts']}
        for i, e in enumerate(entries[:50])
    ]


def _now_ms() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)


@app.get('/')
def index() -> FileResponse:
    return FileResponse(PUBLIC_DIR / 'index.html', media_type='text/html; charset=utf-8')


@app.get('/favicon.svg')
def favicon() -> FileResponse:
    return FileResponse(PUBLIC_DIR / 'favicon.svg', media_type='image/svg+xml')


@app.get('/api/target')
def api_target(diff: str = 'medium') -> JSONResponse:
    if diff not in DIFFS:
        return JSONResponse({'error': 'unknown diff'}, status_code=400)
    return JSONResponse({'diff': diff, 'date': today_key(), 'target': target_for(diff)})


@app.get('/api/leaderboard')
def api_leaderboard(diff: str = 'medium', mode: str = 'chain', range: str = 'today') -> JSONResponse:
    if diff not in DIFFS:
        return JSONResponse({'error': 'unknown diff'}, status_code=400)
    if mode not in MODES:
        mode = 'chain'
    if range not in ('today', 'alltime'):
        range = 'today'
    date = today_key()
    with _lock:
        listing = daily_alltime_leaderboard(diff, mode) if range == 'alltime' else leaderboard_for(diff, date, mode)
        record = daily_record(diff, mode)
    return JSONResponse({'diff': diff, 'mode': mode, 'date': date, 'range': range, 'list': listing, 'record': record})


@app.get('/api/streak')
def api_streak(name: str = '') -> JSONResponse:
    # Ежедневная серия: сколько дней подряд игрок решал цель дня (любая сложность/режим)
    key = name.strip().lower()
    if not key:
        return JSONResponse({'streak': 0, 'days': 0})
    with _lock:
        streak, days = _streak_from_dates(_dates_for(key))
    return JSONResponse({'streak': streak, 'days': days})


@app.get('/api/achievements')
def api_achievements(name: str = '') -> JSONResponse:
    # все достижения + статус получения для игрока
    key = name.strip().lower()
    with _ach_lock:
        earned = dict(_ach.get(key, {})) if key else {}
        items = [{'id': aid, 'icon': icon, 'title': title, 'desc': desc,
                  'earned': aid in earned, 'date': earned.get(aid)}
                 for aid, (icon, title, desc) in ACH_DEFS.items()]
    return JSONResponse({'list': items})


@app.get('/api/mybest')
def api_mybest(name: str = '', diff: str = '') -> JSONResponse:
    # личный лучший результат за сегодня (сложность фиксирована, режим любой)
    key = name.strip().lower()
    if not key or diff not in DIFFS:
        return JSONResponse({'best': None})
    date = today_key()
    with _lock:
        mine = [e for e in _scores
                if e.get('name', '').lower() == key and e.get('diff') == diff and e.get('date') == date]
    if not mine:
        return JSONResponse({'best': None})
    best = max(mine, key=lambda e: e.get('score', 0))
    return JSONResponse({'best': {'score': best.get('score', 0),
                                  'actions': best.get('actions', 0),
                                  'mode': best.get('mode') or 'chain'}})


@app.get('/api/free/number')
def api_free_number(diff: str = 'medium') -> JSONResponse:
    # выдаёт случайное число с подписанным токеном (защита от подделки результатов)
    if diff not in DIFFS:
        return JSONResponse({'error': 'unknown diff'}, status_code=400)
    lo, hi = DIFFS[diff]
    target = lo + int.from_bytes(os.urandom(4), 'big') % (hi - lo + 1)
    issued = _now_ms()
    payload = f'{diff}|{target}|{issued}'
    token = payload + '|' + _sign(payload)
    with _free_lock:
        # чистим токены старше 2 часов и регистрируем новый для учёта подсказок
        for old in [k for k, v in _hint_tokens.items() if issued - v['ts'] > 2 * 3600 * 1000]:
            del _hint_tokens[old]
        _hint_tokens[token] = {'count': 0, 'ts': issued}
    return JSONResponse({'diff': diff, 'date': today_key(), 'target': target, 'token': token})


@app.post('/api/hint')
async def api_hint(request: Request) -> JSONResponse:
    # подсказка по выданному числу (только свободная игра): каждая выдача стоит HINT_COST очков
    body = await request.body()
    if len(body) > 10_000:
        return JSONResponse({'error': 'некорректный запрос'}, status_code=400)
    try:
        data = json.loads(body)
    except ValueError:
        return JSONResponse({'error': 'некорректный запрос'}, status_code=400)
    if not isinstance(data, dict):
        return JSONResponse({'error': 'некорректный запрос'}, status_code=400)
    token = data.get('token')
    diff = data.get('diff')
    if diff not in DIFFS:
        return JSONResponse({'error': 'неизвестная сложность'}, status_code=400)
    if not _PAR:
        return JSONResponse({'error': 'подсказки недоступны: нет таблицы par.json (запусти make_par.py)'}, status_code=503)
    target, err = _check_token(token, diff)
    if err:
        return JSONResponse({'error': err}, status_code=400)
    entry = _PAR.get(str(target))
    if not entry:
        return JSONResponse({'error': 'для этого числа подсказки нет'}, status_code=404)
    par, path = entry[0], entry[1]
    n_steps = (len(path) - 1) // 2
    with _free_lock:
        rec = _hint_tokens.get(token)
        if rec is None:
            rec = {'count': 0, 'ts': _now_ms()}
            _hint_tokens[token] = rec
        # весь путь уже открыт — дальше бесплатно и без списаний
        if rec['count'] >= n_steps + 1:
            return JSONResponse({'ok': True, 'hint': 'Подсказок больше нет — путь весь открыт.',
                                 'hintsUsed': rec['count'], 'costSoFar': rec['count'] * HINT_COST})
        rec['count'] += 1
        count = rec['count']
    if count == 1:
        hint = f'Оптимум: {par} действий. Начни с цифры {path[0]}.'
    else:
        k = count - 1
        hint = f'Дальше: {path[1 + 2 * (k - 1):1 + 2 * k]}.'
    return JSONResponse({'ok': True, 'hint': hint, 'hintsUsed': count, 'costSoFar': count * HINT_COST})


@app.get('/api/free/leaderboard')
def api_free_leaderboard(range: str = 'today') -> JSONResponse:
    # общий рейтинг свободной игры: все сложности вместе
    if range not in ('today', 'alltime'):
        range = 'today'
    date = today_key()
    with _free_lock:
        listing = free_alltime_leaderboard() if range == 'alltime' else free_leaderboard(date)
        record = free_record()
    return JSONResponse({'date': date, 'range': range, 'list': listing, 'record': record})


def _check_token(token: str, diff: str):
    """Проверяет токен выданного числа; возвращает (target, None) или (None, текст_ошибки)."""
    if not isinstance(token, str):
        return None, 'некорректный токен'
    parts = token.split('|')
    if len(parts) != 4 or parts[0] != diff:
        return None, 'некорректный токен — запроси новое число'
    try:
        target = int(parts[1])
        issued = int(parts[2])
    except ValueError:
        return None, 'некорректный токен'
    if not hmac.compare_digest(_sign(f'{parts[0]}|{parts[1]}|{parts[2]}'), parts[3]):
        return None, 'некорректный токен — запроси новое число'
    if _now_ms() - issued > 2 * 3600 * 1000:
        return None, 'число устарело — запроси новое'
    return target, None


@app.post('/api/free/solve')
async def api_free_solve(request: Request) -> JSONResponse:
    body = await request.body()
    if len(body) > 10_000:
        return JSONResponse({'error': 'некорректный запрос'}, status_code=400)
    try:
        data = json.loads(body)
    except ValueError:
        return JSONResponse({'error': 'некорректный запрос'}, status_code=400)
    if not isinstance(data, dict):
        return JSONResponse({'error': 'некорректный запрос'}, status_code=400)

    raw_name = data.get('name')
    name = raw_name.strip() if isinstance(raw_name, str) else ''
    diff = data.get('diff')
    actions = data.get('actions')
    elapsed = data.get('elapsed')
    token = data.get('token')

    if not name or len(name) > 24:
        return JSONResponse({'error': 'имя от 1 до 24 символов'}, status_code=400)
    if diff not in DIFFS:
        return JSONResponse({'error': 'неизвестная сложность'}, status_code=400)
    if isinstance(actions, bool) or not isinstance(actions, int) or not (1 <= actions <= 1000):
        return JSONResponse({'error': 'некорректное число действий'}, status_code=400)
    if isinstance(elapsed, bool) or not isinstance(elapsed, (int, float)) or elapsed < 3000:
        return JSONResponse({'error': 'слишком быстро — результат не засчитан'}, status_code=400)
    if actions < MIN_ACTIONS[diff]:
        return JSONResponse({'error': f'невозможное число действий (минимум {MIN_ACTIONS[diff]})'}, status_code=400)
    target, err = _check_token(token, diff)
    if err:
        return JSONResponse({'error': err}, status_code=400)

    base_score = max(1, math.floor(POINTS[diff] * SCORE_SCALE / actions + 0.5))
    date = today_key()
    key = name.lower()

    with _free_lock:
        # списываем стоимость подсказок, использованных к этому числу
        hints_used = _hint_tokens.pop(token, {'count': 0})['count']
        penalty = hints_used * HINT_COST
        score = max(1, base_score - penalty)
        duplicate = any(
            e.get('name', '').lower() == key and e.get('diff') == diff
            and e.get('date') == date and e.get('target') == target
            for e in _free
        )
        if not duplicate:
            _free.append({'name': name, 'diff': diff, 'date': date, 'target': target,
                          'actions': actions, 'score': score, 'ts': _now_ms()})
            _save_free()
        mine = [e for e in _free
                if e.get('name', '').lower() == key and e.get('date') == date]
        points = sum(e.get('score', 0) for e in mine)
        solves = len(mine)
        listing = free_leaderboard(date)
        rank = next((e['rank'] for e in listing if e['name'].lower() == key), None)
        new_ach = _award_achievements(key, {
            'kind': 'free', 'diff': diff, 'actions': actions, 'target': target, 'date': date,
            'rank': rank, 'hints_used': hints_used,
        })

    return JSONResponse({'ok': True, 'duplicate': duplicate, 'score': score,
                         'points': points, 'solves': solves, 'rank': rank, 'target': target,
                         'date': date, 'hintsUsed': hints_used, 'penalty': penalty, 'achievements': new_ach})


@app.post('/api/submit')
async def api_submit(request: Request) -> JSONResponse:
    body = await request.body()
    if len(body) > 10_000:
        return JSONResponse({'error': 'некорректный запрос'}, status_code=400)
    try:
        data = json.loads(body)
    except ValueError:
        return JSONResponse({'error': 'некорректный запрос'}, status_code=400)
    if not isinstance(data, dict):
        return JSONResponse({'error': 'некорректный запрос'}, status_code=400)

    raw_name = data.get('name')
    name = raw_name.strip() if isinstance(raw_name, str) else ''
    diff = data.get('diff')
    actions = data.get('actions')
    elapsed = data.get('elapsed')
    mode = 'expr' if data.get('mode') == 'expr' else 'chain'

    if not name or len(name) > 24:
        return JSONResponse({'error': 'имя от 1 до 24 символов'}, status_code=400)
    if diff not in DIFFS:
        return JSONResponse({'error': 'неизвестная сложность'}, status_code=400)
    if isinstance(actions, bool) or not isinstance(actions, int) or not (1 <= actions <= 1000):
        return JSONResponse({'error': 'некорректное число действий'}, status_code=400)
    if isinstance(elapsed, bool) or not isinstance(elapsed, (int, float)) or elapsed < 3000:
        return JSONResponse({'error': 'слишком быстро — результат не засчитан'}, status_code=400)
    if actions < MIN_ACTIONS[diff]:
        return JSONResponse({'error': f'невозможное число действий (минимум {MIN_ACTIONS[diff]})'}, status_code=400)

    target = target_for(diff)
    score = max(1, math.floor(POINTS[diff] * SCORE_SCALE / actions + 0.5))  # балл сложности × коэффициент ÷ действия
    date = today_key()
    key = name.lower()

    with _lock:
        # личный рекорд дня: лучшее за сегодня на этой сложности (любой режим) до этого решения
        day_scores = [e.get('score', 0) for e in _scores
                      if e.get('name', '').lower() == key and e.get('diff') == diff and e.get('date') == date]
        prev_best = max(day_scores) if day_scores else 0
        personal_best = prev_best > 0 and score > prev_best
        # рекорд дня ДО этого решения (для достижения «Рекордесбиватель»)
        prev_rec = daily_record(diff, mode)
        prev_record = prev_rec['score'] if prev_rec else 0
        existing = next(
            (e for e in _scores
             if e.get('name', '').lower() == key and e.get('diff') == diff
             and e.get('date') == date and (e.get('mode') or 'chain') == mode),
            None,
        )
        if existing is not None:
            # храним лучший результат игрока за день
            if score > existing.get('score', 0) or (score == existing.get('score', 0) and actions < existing.get('actions', 0)):
                existing['score'] = max(existing.get('score', 0), score)
                existing['actions'] = min(existing.get('actions', actions), actions)
                existing['ts'] = _now_ms()
                _save_scores()
        else:
            _scores.append({
                'name': name, 'diff': diff, 'date': date, 'mode': mode,
                'actions': actions, 'score': score, 'ts': _now_ms(),
            })
            _save_scores()
        listing = leaderboard_for(diff, date, mode)
        rank = next((e['rank'] for e in listing if e['name'].lower() == key), None)
        new_ach = _award_achievements(key, {
            'kind': 'daily', 'diff': diff, 'mode': mode, 'actions': actions,
            'score': score, 'target': target, 'rank': rank, 'date': date,
            'prev_record': prev_record, 'ts': _now_ms(),
        })

    return JSONResponse({'ok': True, 'score': score, 'rank': rank, 'target': target, 'date': date, 'personalBest': personal_best, 'achievements': new_ach})


def _migrate_scores() -> None:
    # пересчёт старых очков по новой формуле: POINTS[сложность] ÷ действия
    changed = False
    for e in _scores:
        try:
            new = max(1, math.floor(POINTS[e['diff']] * SCORE_SCALE / e['actions'] + 0.5))
        except (KeyError, TypeError, ValueError):
            continue
        if e.get('score') != new:
            e['score'] = new
            changed = True
    for e in _free:
        try:
            new = max(1, math.floor(POINTS[e['diff']] * SCORE_SCALE / e['actions'] + 0.5))
        except (KeyError, TypeError, ValueError):
            continue
        if e.get('score') != new:
            e['score'] = new
            changed = True
    if changed:
        _save_scores()
        _save_free()
        print('Очки пересчитаны по новой формуле (POINTS ÷ действия)')


_load_scores()
_load_free()
_load_par()
_load_ach()
_migrate_scores()
_backfill_achievements()

if __name__ == '__main__':
    import uvicorn

    print(f'Числовая битва запущена: http://localhost:{PORT}')
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not ip.startswith('127.'):
                print(f'В локальной сети:  http://{ip}:{PORT}')
    except OSError:
        pass
    print(f"Цели сегодня: easy={target_for('easy')} medium={target_for('medium')} hard={target_for('hard')}")
    uvicorn.run(app, host='0.0.0.0', port=PORT)
