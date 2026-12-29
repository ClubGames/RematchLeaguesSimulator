"""Плей-ин и плей-офф ЗПЛР (настраиваемые форматы серий).
Дефолт по ТЗ/истории: плей-ин 2–3 дивизиона — 2 матча по сумме (+решающий при равенстве);
1/8 и 1/4 — 2 матча по сумме; 1/2 — до 2 побед; финал — 1 матч."""
from __future__ import annotations

STAGES = ["playin", "round16", "quarter", "semi", "final"]
STAGE_RU = {"playin": "Плей-ин", "round16": "1/8 финала", "quarter": "1/4 финала",
            "semi": "1/2 финала", "final": "Финал"}
DEFAULT_FORMATS = {"playin": "two_leg", "round16": "two_leg", "quarter": "two_leg",
                   "semi": "best_of_3", "final": "single"}

def tie_winner(scores: list[tuple[int, int]], team_a: int, team_b: int, decider_winner: int | None = None) -> int | None:
    """scores: [(goals_a, goals_b), ...] в порядке матчей (a может быть гостем во 2-м неважно — сумма)."""
    if not scores: return None
    sa = sum(s[0] for s in scores); sb = sum(s[1] for s in scores)
    if sa > sb: return team_a
    if sb > sa: return team_b
    return decider_winner

def series_winner(wins_a: int, wins_b: int, needed: int = 2) -> int | None:
    if wins_a >= needed: return "a"
    if wins_b >= needed: return "b"
    return None

def seed_bracket(divisions_tables: list[list[dict]]) -> dict:
    """divisions_tables: таблицы дивизионов (отсортированы). Возвращает участников:
    прямых (1-е места) и пары плей-ин (2 vs 3)."""
    direct = []
    playin_pairs = []
    for t in divisions_tables:
        if len(t) >= 1: direct.append(t[0]["club_id"])
        if len(t) >= 3: playin_pairs.append((t[1]["club_id"], t[2]["club_id"]))
    return {"direct": direct, "playin": playin_pairs}

def make_round16(direct: list[int], playin_winners: list[int]) -> list[tuple[int, int]]:
    """8 чемпионов дивизионов + 8 победителей плей-ин = 16. Пары: чемпион vs победитель плей-ин
    (по возможности из другого дивизиона — упрощённо по порядку, без повторных соседних пар)."""
    pool = list(playin_winners)
    pairs = []
    for champ in direct:
        opp = pool.pop(0) if pool else None
        if opp is not None:
            pairs.append((champ, opp))
    if pool:  # если прямых меньше — добить парами из оставшихся
        while len(pool) >= 2:
            pairs.append((pool.pop(0), pool.pop(0)))
    return pairs

def next_stage_pairs(winners: list[int]) -> list[tuple[int, int]]:
    pairs = []
    for i in range(0, len(winners) - 1, 2):
        pairs.append((winners[i], winners[i + 1]))
    return pairs
