"""Инструмент подбора баллов (только для настройки, в рантайме не используется).

Считает полным поиском (BFS) «оптимум действий» par(n) для каждого числа:
старт с цифры 0–9 (0 действий), затем операции с однозначными числами (+ − × ÷),
промежуточные значения целые неотрицательные.

Печатает статистику по диапазонам сложности — по ней подбираются коэффициенты
POINTS и SCORE_SCALE в server.py так, чтобы более сложная задача давала больше очков
(сейчас: POINTS 50/100/200 и коэффициент ×5; типичное решение ≈ 70 / 100 / 150 очков).

Запуск: python tune_points.py  (~2 секунды, файлов не создаёт)
"""
from collections import deque
from statistics import median

CAP = 120000  # запас над максимальным числом (99999) для перелётов
RANGES = {'easy': (100, 999), 'medium': (1000, 9999), 'hard': (10000, 99999)}


def build_par() -> dict[str, int]:
    par: dict[str, int] = {str(v): 0 for v in range(10)}
    dq = deque(range(10))
    while dq:
        v = dq.popleft()
        c = par[str(v)]
        if c >= 13:
            continue
        for d in range(1, 10):
            for w in (v + d, v - d, v * d):
                if 0 <= w <= CAP:
                    s = str(w)
                    if s not in par:
                        par[s] = c + 1
                        dq.append(w)
            if v % d == 0:
                w = v // d
                s = str(w)
                if s not in par:
                    par[s] = c + 1
                    dq.append(w)
    return par


def main() -> None:
    par = build_par()
    for name, (lo, hi) in RANGES.items():
        vals = sorted(par.get(str(n), 13) for n in range(lo, hi + 1))
        n = len(vals)
        pct = lambda q: vals[min(n - 1, int(n * q))]
        hist: dict[int, int] = {}
        for v in vals:
            hist[v] = hist.get(v, 0) + 1
        print(f'{name} ({lo}–{hi}): медиана={median(vals)}, среднее={sum(vals) / n:.2f}, '
              f'p10={pct(0.10)}, p25={pct(0.25)}, p75={pct(0.75)}, p90={pct(0.90)}, max={vals[-1]}')
        print('   гистограмма (оптимум -> сколько чисел):', dict(sorted(hist.items())))


if __name__ == '__main__':
    main()