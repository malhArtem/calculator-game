"""Строит par.json — таблицу «оптимум действий + путь решения» для подсказок.

BFS как в tune_points.py (старт с цифры 0–9, операции + − × ÷ с однозначными
числами, промежуточные значения целые, потолок CAP), но с запоминанием родителей —
позволяет восстановить оптимальный путь для каждого числа.

Формат par.json: {"1493": [5, "3×7×71"], ...} — [оптимум действий, путь в формате
цепочки: первая цифра + пары «операция+цифра», например "5×9−3+7" = старт 5, ×9, −3, +7].

Запуск: python make_par.py  (~3–5 секунд, создаёт par.json рядом со скриптом).
Файл читает сервером только бэкенд (в public/ не кладётся, клиентам не отдаётся).
"""
import json
from collections import deque

CAP = 120000  # запас над максимальным числом (99999) для перелётов
RANGES = ((100, 999), (1000, 9999), (10000, 99999))


def build():
    """BFS по всем достижимым значениям; для каждого — (оптимум, родитель, шаг)."""
    par: dict[str, tuple[int, int | None, str]] = {str(v): (0, None, '') for v in range(10)}
    dq = deque(range(10))
    while dq:
        v = dq.popleft()
        c = par[str(v)][0]
        if c >= 13:
            continue
        for d in range(1, 10):
            for op, w in (('+', v + d), ('−', v - d), ('×', v * d)):
                if 0 <= w <= CAP:
                    s = str(w)
                    if s not in par:
                        par[s] = (c + 1, v, op + str(d))
                        dq.append(w)
            if v % d == 0:
                w = v // d
                s = str(w)
                if s not in par:
                    par[s] = (c + 1, v, '÷' + str(d))
                    dq.append(w)
    return par


def main() -> None:
    par = build()
    table: dict[str, list] = {}
    for lo, hi in RANGES:
        for n in range(lo, hi + 1):
            s = str(n)
            if s not in par:
                continue
            steps: list[str] = []
            cur = s
            while par[cur][1] is not None:
                steps.append(par[cur][2])
                cur = str(par[cur][1])
            steps.reverse()
            table[s] = [par[s][0], cur + ''.join(steps)]
    with open('par.json', 'w', encoding='utf-8') as f:
        json.dump(table, f, ensure_ascii=False, separators=(',', ':'))
    print(f'par.json готов: {len(table)} чисел')


if __name__ == '__main__':
    main()