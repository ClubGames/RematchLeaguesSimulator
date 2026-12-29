"""Турнирные таблицы дивизионов и статистика. Очки: В=3, ВО=2, ПО=1, П=0.
Таблицы считаются из матчей (source of truth) — повторное начисление исключено."""
from __future__ import annotations
from collections import defaultdict

def points_for(won: bool, overtime: bool, pts=(3, 2, 1)) -> int:
    if won: return pts[1] if overtime else pts[0]
    return pts[2] if overtime else 0

def league_points(conn, season_id: int) -> tuple:
    """Настраиваемые очки лиги сезона: settings league_{id}_pts_win/_pts_owin/_pts_oloss (дефолт 3/2/1)."""
    try:
        r = conn.execute("SELECT league_id FROM seasons WHERE id=?", (season_id,)).fetchone()
        if not r: return (3, 2, 1)
        lid = r["league_id"]
        def g(k, d):
            row = conn.execute("SELECT value FROM settings WHERE key=?", (f"league_{lid}_{k}",)).fetchone()
            return int(row["value"]) if row else d
        return (g("pts_win", 3), g("pts_owin", 2), g("pts_oloss", 1))
    except Exception:
        return (3, 2, 1)

def compute_table(conn, season_id: int, club_ids: list[int], stage: str = "regular") -> list[dict]:
    pts = league_points(conn, season_id)
    rows = {cid: {"club_id": cid, "played": 0, "w": 0, "wo": 0, "po": 0, "l": 0,
                  "gf": 0, "ga": 0, "points": 0, "form": []} for cid in club_ids}
    matches = conn.execute(
        "SELECT * FROM matches WHERE season_id=? AND stage=? ORDER BY round, id",
        (season_id, stage)).fetchall()
    for m in matches:
        for cid, gf, ga in ((m["home_id"], m["home_goals"], m["away_goals"]),
                            (m["away_id"], m["away_goals"], m["home_goals"])):
            if cid not in rows: continue
            r = rows[cid]; r["played"] += 1; r["gf"] += gf; r["ga"] += ga
            won = (m["winner_id"] == cid)
            if won and m["overtime"]: r["wo"] += 1; r["form"].append("ВО")
            elif won: r["w"] += 1; r["form"].append("В")
            elif m["overtime"]: r["po"] += 1; r["form"].append("ПО")
            else: r["l"] += 1; r["form"].append("П")
            r["points"] += points_for(won, bool(m["overtime"]), pts)
    # исторические офсеты (например, сезон 13 после 28 туров из файла ЗПЛР)
    try:
        offs = {r["club_id"]: r for r in conn.execute(
            "SELECT * FROM season_offsets WHERE season_id=?", (season_id,))}
    except Exception:
        offs = {}
    for cid, o in offs.items():
        if cid in rows:
            r = rows[cid]
            for k in ("played", "w", "wo", "po", "l", "gf", "ga"):
                r[k] += o[k]
            r["points"] += o["w"] * pts[0] + o["wo"] * pts[1] + o["po"] * pts[2]
    out = list(rows.values())
    for r in out:
        r["gd"] = r["gf"] - r["ga"]
        r["form"] = r["form"][-5:]
    out.sort(key=lambda r: (-r["points"], -r["w"], -r["gd"], -r["gf"], r["club_id"]))
    for i, r in enumerate(out, 1): r["place"] = i
    return out

def player_season_stats(conn, season_id: int | None = None, only_regular: bool = False) -> list[dict]:
    q = ("SELECT p.id, p.first_name, p.last_name, p.position, p.club_id, "
         "COUNT(DISTINCT s.match_id) AS matches, COALESCE(SUM(s.goals),0) AS goals, "
         "COALESCE(SUM(s.assists),0) AS assists, COALESCE(SUM(s.saves),0) AS saves, "
         "COALESCE(SUM(s.conceded),0) AS conceded, COALESCE(SUM(s.shots),0) AS shots, "
         "COALESCE(SUM(CASE WHEN m.overtime=1 THEN s.goals ELSE 0 END),0) AS ot_goals "
         "FROM player_match_stats s JOIN players p ON p.id=s.player_id "
         "JOIN matches m ON m.id=s.match_id WHERE 1=1")
    args = []
    if season_id: q += " AND m.season_id=?"; args.append(season_id)
    if only_regular: q += " AND m.stage='regular'"
    else: q += " AND m.stage!='historical'"  # исторические матчи уже учтены офсетами — без дублей
    q += " GROUP BY p.id ORDER BY goals DESC, assists DESC"
    rows = [dict(r) for r in conn.execute(q, args).fetchall()]
    by_id = {r["id"]: r for r in rows}
    if season_id:
        try:
            offs = conn.execute("SELECT * FROM player_stat_offsets WHERE season_id=?", (season_id,)).fetchall()
        except Exception:
            offs = []
        for o in offs:
            pid = o["player_id"]
            if pid not in by_id:
                pr = conn.execute("SELECT * FROM players WHERE id=?", (pid,)).fetchone()
                if not pr: continue
                by_id[pid] = {"id": pid, "first_name": pr["first_name"], "last_name": pr["last_name"],
                              "position": pr["position"], "club_id": pr["club_id"], "matches": 0,
                              "goals": 0, "assists": 0, "saves": 0, "conceded": 0, "shots": 0, "ot_goals": 0}
                rows.append(by_id[pid])
            r = by_id[pid]
            for k in ("matches", "goals", "assists", "saves", "conceded", "shots"):
                r[k] += o[k]
    for r in rows:
        r["points_g_a"] = r["goals"] + r["assists"]
        r["name"] = (r["first_name"] + " " + r["last_name"]).strip()
    rows.sort(key=lambda r: (-r["goals"], -r["assists"]))
    return rows

def club_records(conn, season_id: int) -> dict:
    """Рекорды сезона: бомбардир, ассистент, результативный матч, серии."""
    players = player_season_stats(conn, season_id)
    top_scorer = players[0] if players else None
    top_assist = max(players, key=lambda p: p["assists"], default=None)
    m = conn.execute(
        "SELECT * FROM matches WHERE season_id=? ORDER BY (home_goals+away_goals) DESC LIMIT 1",
        (season_id,)).fetchone()
    # серии побед/поражений по хронологии каждого клуба
    best = {"win_streak": 0, "loss_streak": 0}
    seqs = defaultdict(list)
    for mm in conn.execute("SELECT * FROM matches WHERE season_id=? ORDER BY round, id", (season_id,)):
        seqs[mm["home_id"]].append(mm["winner_id"] == mm["home_id"])
        seqs[mm["away_id"]].append(mm["winner_id"] == mm["away_id"])
    for cid, seq in seqs.items():
        curw = curl = 0
        for v in seq:
            curw = curw + 1 if v else 0; curl = 0 if v else curl + 1
            best["win_streak"] = max(best["win_streak"], curw)
            best["loss_streak"] = max(best["loss_streak"], curl)
    return {"top_scorer": top_scorer, "top_assist": top_assist,
            "highest_scoring_match": dict(m) if m else None,
            "longest_win_streak": best["win_streak"], "longest_loss_streak": best["loss_streak"]}
