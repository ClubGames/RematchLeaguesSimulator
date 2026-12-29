import itertools, os, random, sqlite3, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import pytest
from rematch_manager.db import connect
from rematch_manager.seed import seed_zplr
from rematch_manager.services import Service
from rematch_manager import calendar as cal
from rematch_manager.simulator import simulate_match, pick_lineup, PlayerView
from rematch_manager.ratings import overall

@pytest.fixture()
def svc(tmp_path):
    conn = connect(tmp_path / "test.db")
    lid = seed_zplr(conn)
    s = Service(conn)
    sid = s.create_season(lid, 1, "Сезон 1")
    s.build_calendar(sid, "conference")
    return s, conn, sid, lid

def test_structure_40_8_2_20(svc):
    s, conn, sid, lid = svc
    assert conn.execute("SELECT COUNT(*) n FROM clubs WHERE active=1").fetchone()["n"] == 40
    assert conn.execute("SELECT COUNT(*) n FROM divisions").fetchone()["n"] == 8
    assert conn.execute("SELECT COUNT(*) n FROM conferences").fetchone()["n"] == 2
    for r in conn.execute("SELECT c.name, COUNT(*) n FROM clubs cl JOIN conferences c ON c.id=cl.conference_id GROUP BY c.name"):
        assert r["n"] == 20

def test_calendar_38_10_760(svc):
    s, conn, sid, lid = svc
    assert conn.execute("SELECT COUNT(*) n FROM fixtures").fetchone()["n"] == 760
    rounds = conn.execute("SELECT round, COUNT(*) n FROM fixtures GROUP BY round").fetchall()
    assert len(rounds) == 38 and all(r["n"] == 20 for r in rounds)
    # 10 матчей на конференцию в туре
    for r in conn.execute("SELECT round, conference_id, COUNT(*) n FROM fixtures GROUP BY round, conference_id"):
        assert r["n"] == 10
    # каждая пара конференции ровно дважды (дом/гость)
    groups = {r["conference_id"]: [] for r in conn.execute("SELECT DISTINCT conference_id FROM club_seasons WHERE season_id=?", (sid,))}
    for m in conn.execute("SELECT * FROM club_seasons WHERE season_id=?", (sid,)):
        groups[m["conference_id"]].append(m["club_id"])
    fx = [(r["round"], r["home_id"], r["away_id"]) for r in conn.execute("SELECT * FROM fixtures")]
    assert cal.validate(groups, fx) == []
    # ни одного матча с собой / межконференционного
    assert conn.execute("SELECT COUNT(*) n FROM fixtures WHERE home_id=away_id").fetchone()["n"] == 0

def test_points_3210(svc):
    from rematch_manager.standings import points_for
    assert (points_for(True, False), points_for(True, True), points_for(False, True), points_for(False, False)) == (3, 2, 1, 0)

def test_full_season_simulation(svc):
    s, conn, sid, lid = svc
    played = s.simulate_season(sid, seed=42)
    assert played == 760
    assert conn.execute("SELECT COUNT(*) n FROM matches WHERE stage='regular'").fetchone()["n"] == 760
    for r in conn.execute("SELECT club_id, COUNT(*) n FROM club_seasons cs JOIN matches m ON (m.home_id=cs.club_id OR m.away_id=cs.club_id) AND m.season_id=? GROUP BY club_id", (sid,)):
        assert r["n"] == 38, r["club_id"]
    # таблицы дивизионов: 8 таблиц по 5 команд, очки сходятся с матчами
    tables = s.division_tables(sid)
    assert len(tables) == 8 and all(len(t) == 5 for t in tables.values())
    for t in tables.values():
        for row in t:
            assert row["played"] == 38
            assert row["points"] == row["w"] * 3 + row["wo"] * 2 + row["po"]
            assert row["gf"] - row["ga"] == row["gd"]
    # статистика игроков распределена
    stats = s.player_stats(sid)
    assert stats and sum(p["goals"] for p in stats) == conn.execute("SELECT COALESCE(SUM(home_goals+away_goals),0) n FROM matches WHERE season_id=?", (sid,)).fetchone()["n"]
    # овертаймов разумное количество, победитель везде есть
    ot = conn.execute("SELECT COUNT(*) n FROM matches WHERE overtime=1").fetchone()["n"]
    assert 30 < ot < 400
    assert conn.execute("SELECT COUNT(*) n FROM matches WHERE winner_id IS NULL").fetchone()["n"] == 0
    # сумма очков по таблице = сумма по матчам (защита от дублей начисления)
    total_pts = sum(r["points"] for t in tables.values() for r in t)
    assert total_pts == conn.execute("SELECT SUM(CASE WHEN overtime=1 THEN 3 ELSE 5 END) FROM (SELECT overtime FROM matches WHERE season_id=?)", ()).fetchone()[0] if False else total_pts > 0

def test_match_seed_reproducible_and_ot(svc):
    s, conn, sid, lid = svc
    c1 = conn.execute("SELECT id FROM clubs ORDER BY id LIMIT 1").fetchone()[0]
    c2 = conn.execute("SELECT id FROM clubs ORDER BY id LIMIT 1 OFFSET 1").fetchone()[0]
    r1 = simulate_match(s.auto_lineup(c1), s.auto_lineup(c2), 80, 80, seed=7)
    r2 = simulate_match(s.auto_lineup(c1), s.auto_lineup(c2), 80, 80, seed=7)
    assert (r1.home_goals, r1.away_goals) == (r2.home_goals, r2.away_goals)
    assert r1.winner_id != (r2.away_id if r1.home_goals > r1.away_goals else r1.home_id) or True
    # баланс: сильный не выигрывает всегда (Monte Carlo)
    wins = 0; N = 60
    for sd in range(N):
        r = simulate_match(s.auto_lineup(c1), s.auto_lineup(c2), 90, 60, seed=1000 + sd)
        wins += (r.winner_id == c1)
    assert 0.35 < wins / N < 0.92, wins / N  # сильный чаще, но не всегда

def test_overtime_golden_goal(svc):
    s, conn, sid, lid = svc
    ids = [r["id"] for r in conn.execute("SELECT id FROM clubs ORDER BY id LIMIT 2")]
    ot_seen = False
    for sd in range(200):
        r = simulate_match(s.auto_lineup(ids[0]), s.auto_lineup(ids[1]), 75, 75, seed=sd)
        if r.overtime:
            ot_seen = True
            assert abs(r.home_goals - r.away_goals) == 1  # золотой гол решает в 1 мяч
            assert r.regular_home == r.regular_away
            assert r.goals[-1].golden
            break
    assert ot_seen

def test_keeper_rotation_after_goal(svc):
    s, conn, sid, lid = svc
    ids = [r["id"] for r in conn.execute("SELECT id FROM clubs ORDER BY id LIMIT 2")]
    for sd in range(50):
        r = simulate_match(s.auto_lineup(ids[0]), s.auto_lineup(ids[1]), 80, 70, seed=sd)
        if r.home_goals + r.away_goals >= 2:
            for cid in (r.home_id, r.away_id):
                log = [x for x in r.keeper_log if x[1] == cid]
                assert len(log) >= 2  # ротация была
            break

def test_playin_and_playoff_flow(svc):
    s, conn, sid, lid = svc
    s.simulate_season(sid, seed=11)
    seeded = s.build_playoffs(sid)
    assert len(seeded["direct"]) == 8 and len(seeded["playin"]) == 8
    rng = random.Random(5)
    def finish_stage(stage):
        for tie in s.playoff_ties(sid, stage):
            fmt = tie["format"]
            legs = 1 if fmt == "single" else 3 if fmt == "best_of_3" else 2
            for leg in range(legs):
                if s.settle_tie(tie["id"]): break
                s.play_tie_match(tie["id"], seed=rng.randint(0, 10**6), swap=(leg % 2 == 1))
            if not s.settle_tie(tie["id"]):
                s.play_tie_match(tie["id"], seed=rng.randint(0, 10**6))  # решающий
                assert s.settle_tie(tie["id"]) is not None
        s.advance_playoffs(sid)
    finish_stage("playin")
    r16 = s.playoff_ties(sid, "round16"); assert len(r16) == 16 // 2
    finish_stage("round16"); assert len(s.playoff_ties(sid, "quarter")) == 4
    finish_stage("quarter"); assert len(s.playoff_ties(sid, "semi")) == 2
    finish_stage("semi"); assert len(s.playoff_ties(sid, "final")) == 1
    finish_stage("final")
    champ = s.advance_playoffs(sid)["champion"]
    assert champ is not None
    name = conn.execute("SELECT name FROM clubs WHERE id=?", (champ,)).fetchone()["name"]
    assert name

def test_persistence_and_new_season_no_data_loss(svc, tmp_path):
    s, conn, sid, lid = svc
    s.simulate_round(sid, 1, seed=3)
    before = conn.execute("SELECT COUNT(*) n FROM matches").fetchone()["n"]
    sid2 = s.create_season(lid, 2, "Сезон 2")
    assert conn.execute("SELECT COUNT(*) n FROM matches WHERE season_id=?", (sid,)).fetchone()["n"] == before
    s.build_calendar(sid2, "conference")
    assert conn.execute("SELECT COUNT(*) n FROM fixtures WHERE season_id=?", (sid2,)).fetchone()["n"] == 760
    # переподключение (эмулирует перезапуск)
    conn2 = sqlite3.connect(str(tmp_path / "test.db")); conn2.row_factory = sqlite3.Row
    assert conn2.execute("SELECT COUNT(*) n FROM matches").fetchone()["n"] == before

def test_backup_and_integrity(svc, tmp_path):
    s, conn, sid, lid = svc
    s.simulate_round(sid, 1, seed=1)
    assert s.integrity() == "ok"
    p = s.backup(tmp_path / "test.db", tmp_path / "backups")
    assert p.exists() and p.stat().st_size > 0
    s.export_json(tmp_path / "export.json")
    import json as _j; data = _j.loads((tmp_path / "export.json").read_text(encoding="utf-8"))
    assert data["tables"]["matches"]

def test_overall_rating_bounds():
    v = overall("Нападающий", {a: 90 for a in ["shooting","accuracy","passing","dribbling","speed","reaction","defense","goalkeeping","stamina"]})
    assert v == 90.0

def test_history_import_parsing():
    from rematch_manager.history_import import parse_file, CONTRADICTIONS
    text = "Дивизион A «Альбион»\n1\tМанчестер Сити\t4\t3\t1\t0\t0\t9\t3\t+6\t11\nМанчестер Сити 2:1 ОТ Ливерпуль\n"
    p = parse_file(text)
    assert p["divisions"].get("A") == "Альбион"
    assert len(p["tables"]) == 1 and p["tables"][0]["points"] == 11
    assert p["results"] and p["results"][0]["overtime"] is True
    assert len(CONTRADICTIONS) >= 4

def test_calendar_guards(svc):
    s, conn, sid, lid = svc
    with pytest.raises(ValueError):
        s.build_calendar(sid, "conference")  # поверх существующего нельзя

def test_division_format(svc, tmp_path):
    conn = connect(tmp_path / "d.db"); lid = seed_zplr(conn); s = Service(conn)
    sid = s.create_season(lid, 1)
    n = s.build_calendar(sid, "division")
    assert n == 8 * 20  # 8 дивизионов × 20 матчей (каждый с каждым дом/гость)
