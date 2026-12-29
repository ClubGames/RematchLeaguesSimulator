"""Плей-ин и плей-офф ЗПЛР (настраиваемые форматы серий).
Дефолт по ТЗ/истории: плей-ин 2–3 дивизиона — 2 матча по сумме (+решающий при равенстве);
1/8 и 1/4 — 2 матча по сумме; 1/2 — до 2 побед; финал — 1 матч."""
from __future__ import annotations

STAGES = ["qualifying", "playin", "round16", "quarter", "semi", "final"]
STAGE_RU = {"qualifying": "Квалификация ЛЧ", "playin": "Плей-ин", "round16": "1/8 финала", "quarter": "1/4 финала",
            "semi": "1/2 финала", "final": "Финал"}
DEFAULT_FORMATS = {"qualifying": "two_leg", "playin": "two_leg", "round16": "two_leg", "quarter": "two_leg",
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


def lc_group_direct(divisions_tables: list[list[dict]]) -> list[int]:
    """ЛЧ по файлам: из группы в плей-офф выходят 1-е и 2-е места напрямую (1/4 финала);
    3-е место сезона 12 («Реал», 9 очков) вылетело на групповом этапе."""
    direct = []
    for t in divisions_tables:
        direct += [r["club_id"] for r in t[:2]]
    return direct

def distribute_lc_groups(ordered: list[int], ngroups: int = 4) -> list[list[int]]:
    """Распределение 16 участников по группам ЛЧ «змейкой» по корзинам:
    ordered — сид-порядок (чемпионы/прямые первыми, победители квалификации — последними);
    корзины по 4, в каждой группе по одному клубу из каждой корзины."""
    pots = [ordered[i:i + ngroups] for i in range(0, len(ordered), ngroups)]
    groups = [[] for _ in range(ngroups)]
    for pi, pot in enumerate(pots):
        seq = pot if pi % 2 == 0 else list(reversed(pot))
        for gi, cid in enumerate(seq):
            if gi < ngroups:
                groups[gi].append(cid)
    return groups
