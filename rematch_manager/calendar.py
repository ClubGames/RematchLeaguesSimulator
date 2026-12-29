"""Календарь: круговой метод (circle method). Форматы:
- conference: каждый с каждым в конференции дважды (дом/гость) -> 38 туров при 20 командах.
- division: только внутри дивизиона (исторический ранний формат ЗПЛР) -> 10 туров при 5 командах.
- single: одна таблица, двойной круг (формат ПЛР)."""
from __future__ import annotations
import itertools

def round_robin(ids: list[int]) -> list[list[tuple[int, int]]]:
    """Однокруговой турнир: список туров [(home, away), ...]. При нечётном числе — bye."""
    teams = list(ids)
    if len(teams) % 2 == 1:
        teams.append(None)  # bye
    n = len(teams)
    rounds = []
    rotating = teams[1:]
    for r in range(n - 1):
        lineup = [teams[0]] + rotating
        pairs = []
        for i in range(n // 2):
            a, b = lineup[i], lineup[n - 1 - i]
            if a is None or b is None:
                continue
            pairs.append((a, b) if r % 2 == 0 else (b, a))
        rounds.append(pairs)
        rotating = [rotating[-1]] + rotating[:-1]
    return rounds

def double_round_robin(ids: list[int]) -> list[list[tuple[int, int]]]:
    """Дом+гость: второй круг — зеркальный с обменом полей. Гарантирует баланс дом/гость 19/19."""
    first = round_robin(ids)
    second = [[(a, h) for (h, a) in rnd] for rnd in first]
    # второй круг в обратном порядке туров — красивее чередование
    return first + list(reversed(second))

def build_fixtures(group_ids: list[int]) -> list[tuple[int, int, int]]:
    """(round_no, home, away) для двойного круга группы."""
    out = []
    for ri, pairs in enumerate(double_round_robin(group_ids), start=1):
        for h, a in pairs:
            out.append((ri, h, a))
    return out

def validate(groups: dict[str, list[int]], fixtures: list[tuple[int, int, int]]) -> list[str]:
    """Проверка календаря против требований ТЗ. Возвращает список проблем (пусто = ОК)."""
    problems = []
    pairs = {}
    for rnd, h, a in fixtures:
        if h == a: problems.append(f"Матч клуба с самим собой: {h}")
        key = tuple(sorted((h, a)))
        pairs.setdefault(key, []).append((rnd, h))
    # каждая пара дважды, один раз дома у каждого
    all_ids = [i for g in groups.values() for i in g]
    for gname, g in groups.items():
        for x, y in itertools.combinations(sorted(g), 2):
            ms = pairs.get((x, y), [])
            if len(ms) != 2:
                problems.append(f"Пара {x}-{y} ({gname}): {len(ms)} матчей вместо 2")
            elif {m[1] for m in ms} != {x, y}:
                problems.append(f"Пара {x}-{y}: нет баланса дом/гость")
    # межконференционные матчи запрещены (группы = конференции)
    id2group = {i: g for g, ids in groups.items() for i in ids}
    for rnd, h, a in fixtures:
        if id2group.get(h) != id2group.get(a):
            problems.append(f"Межконференционный матч в туре {rnd}: {h}-{a}")
    return problems
