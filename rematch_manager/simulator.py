"""Симулятор матча Rematch 3×3: 4 минуты, вратарь ротируется после каждого гола,
овертайм до золотого гола. Вероятностная модель от рейтингов + seed."""
from __future__ import annotations
import random
from dataclasses import dataclass, field as dc_field

ATTACK_W = {"shooting": .28, "accuracy": .20, "dribbling": .20, "passing": .18, "speed": .14}
MATCH_SECONDS = 240
CHUNK = 15  # секунд на «игровой эпизод»

@dataclass
class PlayerView:
    id: int; name: str; position: str; attrs: dict; club_id: int

@dataclass
class GoalEvent:
    minute: float; team: int; scorer_id: int; scorer_name: str
    assist_id: int | None; golden: bool = False

@dataclass
class MatchResult:
    home_id: int; away_id: int
    home_goals: int = 0; away_goals: int = 0
    regular_home: int = 0; regular_away: int = 0
    overtime: bool = False; winner_id: int | None = None
    goals: list = dc_field(default_factory=list)          # list[GoalEvent]
    events: list = dc_field(default_factory=list)         # dicts: minute,type,team,player,player2,text
    player_stats: dict = dc_field(default_factory=dict)   # pid -> {goals,assists,saves,conceded,shots}
    keeper_log: list = dc_field(default_factory=list)     # (minute, club_id, player_id)
    seed: int | None = None

def _attack_rating(players: list[PlayerView], keeper: PlayerView, club_strength: int) -> float:
    field = [p for p in players if p.id != keeper.id] or players
    s = 0.0
    for p in field:
        s += sum(p.attrs.get(k, 50) * w for k, w in ATTACK_W.items())
    avg = s / max(1, len(field))
    return 0.82 * avg + 0.18 * club_strength

def _defense_rating(players: list[PlayerView], keeper: PlayerView, club_strength: int) -> float:
    vals = []
    for p in players:
        vals.append(0.55 * p.attrs.get("defense", 50) + 0.45 * p.attrs.get("reaction", 50))
    vals.append(0.6 * keeper.attrs.get("goalkeeping", 40) + 0.4 * keeper.attrs.get("reaction", 50))
    return 0.86 * (sum(vals) / len(vals)) + 0.14 * club_strength

def _pick(rng: random.Random, players: list[PlayerView], key: str) -> PlayerView:
    weights = [max(1.0, p.attrs.get(key, 50)) for p in players]
    return rng.choices(players, weights=weights, k=1)[0]

def simulate_match(home: list[PlayerView], away: list[PlayerView],
                   home_strength: int = 70, away_strength: int = 70,
                   seed: int | None = None, home_advantage: bool = True) -> MatchResult:
    """home/away — по 3 игрока на поле. Стартовый вратарь = первый в списке (подбирается выше)."""
    if len(home) != 3 or len(away) != 3:
        raise ValueError("В матче Rematch на поле ровно 3 игрока каждой команды")
    rng = random.Random(seed)
    res = MatchResult(home[0].club_id, away[0].club_id, seed=seed)
    teams = {home[0].club_id: home, away[0].club_id: away}
    strengths = {home[0].club_id: home_strength, away[0].club_id: away_strength}
    keeper = {home[0].club_id: home[0], away[0].club_id: away[0]}
    stats = {}
    for p in home + away:
        stats[p.id] = {"goals": 0, "assists": 0, "saves": 0, "conceded": 0, "shots": 0}
    for cid in teams:
        res.keeper_log.append((0.0, cid, keeper[cid].id))

    def rotate_keeper(conceding_id: int, minute: float):
        squad = teams[conceding_id]
        cur = keeper[conceding_id]
        idx = next((i for i, p in enumerate(squad) if p.id == cur.id), -1)
        nxt = squad[(idx + 1) % len(squad)]
        keeper[conceding_id] = nxt
        res.keeper_log.append((minute, conceding_id, nxt.id))
        res.events.append({"minute": minute, "type": "keeper_change", "team_id": conceding_id,
                             "player_id": nxt.id, "player2_id": None,
                             "text": f"{minute:.0f}' Смена вратаря: {nxt.name}"})

    def play_chunk(t_sec: float, golden: bool) -> bool:
        """Один 15-секундный эпизод. True = забит гол (для ОТ)."""
        minute = t_sec / 60.0
        for att_id, def_id in ((res.home_id, res.away_id), (res.away_id, res.home_id)):
            att_p = teams[att_id]; def_p = teams[def_id]
            gk = keeper[def_id]
            att = _attack_rating(att_p, keeper[att_id], strengths[att_id])
            dfn = _defense_rating(def_p, gk, strengths[def_id])
            adv = 1.5 if (home_advantage and att_id == res.home_id) else 0.0
            p_chance = max(0.05, min(0.38, 0.24 + (att - dfn) * 0.0026 + adv * 0.01))
            if rng.random() > p_chance:
                if rng.random() < 0.35:  # перехват / потеря — хроника
                    lose = _pick(rng, att_p, "passing")
                    res.events.append({"minute": minute, "type": "turnover", "team_id": att_id,
                                        "player_id": lose.id, "player2_id": None,
                                        "text": f"{minute:.0f}' Потеря мяча: {lose.name}"})
                continue
            shooter = _pick(rng, att_p, "shooting")
            stats[shooter.id]["shots"] += 1
            on_target = rng.random() < max(0.25, min(0.9, 0.45 + (shooter.attrs.get("accuracy", 50) - 50) * 0.008))
            if not on_target:
                res.events.append({"minute": minute, "type": "chance", "team_id": att_id,
                                     "player_id": shooter.id, "player2_id": None,
                                     "text": f"{minute:.0f}' Удар мимо ворот: {shooter.name}"})
                continue
            save_p = max(0.15, min(0.75, 0.42 + ((gk.attrs.get("goalkeeping", 40) + gk.attrs.get("reaction", 50)) / 2 - 50) * 0.008
                                   - (shooter.attrs.get("shooting", 50) - 50) * 0.004))
            if rng.random() < save_p:
                stats[gk.id]["saves"] += 1
                res.events.append({"minute": minute, "type": "save", "team_id": def_id,
                                     "player_id": gk.id, "player2_id": shooter.id,
                                     "text": f"{minute:.0f}' Сейв вратаря {gk.name} (удар: {shooter.name})"})
                continue
            # ГОЛ
            others = [p for p in att_p if p.id != shooter.id]
            assist = _pick(rng, others, "passing") if others and rng.random() < 0.85 else None
            stats[shooter.id]["goals"] += 1
            if assist: stats[assist.id]["assists"] += 1
            stats[gk.id]["conceded"] += 1
            if att_id == res.home_id: res.home_goals += 1
            else: res.away_goals += 1
            ge = GoalEvent(minute, att_id, shooter.id, shooter.name,
                           assist.id if assist else None, golden)
            res.goals.append(ge)
            res.events.append({"minute": minute, "type": "goal", "team_id": att_id,
                                 "player_id": shooter.id, "player2_id": assist.id if assist else None,
                                 "text": f"{minute:.0f}' ГОЛ: {shooter.name}" + (f" (пас: {assist.name})" if assist else "")
                                       + (" — золотой гол!" if golden else "")})
            rotate_keeper(def_id, minute)  # после гола вратарская роль переходит
            return True
        return False

    t = 0
    while t < MATCH_SECONDS:
        play_chunk(t, golden=False)
        t += CHUNK
    res.regular_home, res.regular_away = res.home_goals, res.away_goals
    if res.home_goals == res.away_goals:
        res.overtime = True
        res.events.append({"minute": 4.0, "type": "overtime", "team_id": None, "player_id": None,
                             "player2_id": None, "text": "4' Основное время — ничья. Овертайм до золотого гола!"})
        ot_t = MATCH_SECONDS
        scored = False
        while ot_t < MATCH_SECONDS + CHUNK * 60 and not scored:
            scored = play_chunk(ot_t, golden=True)
            ot_t += CHUNK
        if res.home_goals == res.away_goals:  # страховка: решает сила (не должно случаться)
            res.home_goals += 1
    res.winner_id = res.home_id if res.home_goals > res.away_goals else res.away_id
    res.player_stats = stats
    res.events.sort(key=lambda e: e["minute"])
    return res

def pick_lineup(players: list[PlayerView]) -> list[PlayerView]:
    """Авто-подбор тройки: лучший вратарь первым (стартовый вратарь) + два лучших полевых
    по суммарному вкладу (атака/оборона), с балансом позиций."""
    if len(players) < 3:
        raise ValueError("Для матча нужно минимум 3 доступных игрока")
    gk = max(players, key=lambda p: p.attrs.get("goalkeeping", 0))
    field_players = [p for p in players if p.id != gk.id]
    def score(p):
        return (p.attrs.get("shooting", 50) + p.attrs.get("passing", 50) +
                p.attrs.get("dribbling", 50) + p.attrs.get("defense", 50) + p.attrs.get("speed", 50))
    field_players.sort(key=score, reverse=True)
    return [gk] + field_players[:2]
