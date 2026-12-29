import sys, random
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import pytest
from rematch_manager.db import connect
from rematch_manager.seed import seed_zplr
from rematch_manager.services import Service
from rematch_manager.ratings import overall, ATTRS

@pytest.fixture()
def env(tmp_path):
    conn = connect(tmp_path / "ai.db"); lid = seed_zplr(conn); s = Service(conn)
    return s, conn, lid

def test_ai_tick_does_not_touch_controlled_club(env):
    s, conn, lid = env
    city = s._club_by_name("Манчестер Сити")
    s.set_controlled_club(city)
    before = [dict(r) for r in conn.execute("SELECT id,club_id,first_name,last_name FROM players WHERE club_id=? ORDER BY id", (city,))]
    budget_before = s.club_budget(city)
    log = s.ai_manager_tick(seed=7)
    assert isinstance(log, list)
    after = [dict(r) for r in conn.execute("SELECT id,club_id,first_name,last_name FROM players WHERE club_id=? ORDER BY id", (city,))]
    assert before == after
    assert s.club_budget(city) == budget_before
    # все клубы по-прежнему могут выставить тройку
    for c in conn.execute("SELECT id FROM clubs WHERE deleted_at IS NULL"):
        assert len(s.auto_lineup(c["id"])) == 3
    # бюджеты не ушли в минус
    assert conn.execute("SELECT COUNT(*) n FROM clubs WHERE budget<0").fetchone()["n"] == 0

def test_ai_tick_buys_and_releases(env):
    s, conn, lid = env
    # у «Вест Хэма» оставляем 3 игрока без вратаря — ИИ обязан достроить состав
    wh = s._club_by_name("Вест Хэм")
    ids = [r["id"] for r in conn.execute("SELECT id,position FROM players WHERE club_id=?", (wh,))]
    rows = conn.execute("SELECT id,position FROM players WHERE club_id=?", (wh,)).fetchall()
    keep = [r["id"] for r in rows if r["position"] != "Вратарь"][:3]
    for r in rows:
        if r["id"] not in keep:
            conn.execute("UPDATE players SET club_id=NULL WHERE id=?", (r["id"],))
    conn.commit()
    s.ai_manager_tick(seed=11)
    sq = conn.execute("SELECT position FROM players WHERE club_id=?", (wh,)).fetchall()
    assert len(sq) >= 5
    assert any(r["position"] == "Вратарь" for r in sq)

def test_prospect_rarity_and_diversity(env):
    s, conn, lid = env
    rng = random.Random(42)
    nats, poss, tops = set(), set(), 0
    for _ in range(300):
        p = s.generate_prospect(rng)
        assert p["position"] in ("Вратарь", "Защитник", "Полузащитник", "Нападающий")
        assert 1 <= min(p["attrs"].values()) and max(p["attrs"].values()) <= 100
        nats.add(p["nationality"]); poss.add(p["position"])
        if overall(p["position"], p["attrs"]) >= 85: tops += 1
    assert len(nats) >= 6 and len(poss) == 4
    assert tops <= 30  # высокий рейтинг — редкость, но не должен быть недостижим в принципе при 300 пробах чаще всего встречается

def test_offseason_ageing_growth_decline(env):
    s, conn, lid = env
    young = conn.execute("SELECT id FROM players WHERE age<=21 LIMIT 1").fetchone()["id"]
    old = conn.execute("SELECT id FROM players ORDER BY age DESC LIMIT 1").fetchone()["id"]
    conn.execute("UPDATE players SET age=36 WHERE id=?", (old,)); conn.commit()
    def total(pid):
        r = conn.execute("SELECT * FROM players WHERE id=?", (pid,)).fetchone()
        return sum(r[a] for a in ATTRS), r["age"]
    y0, ya0 = total(young); o0, oa0 = total(old)
    st = s.offseason(seed=5)
    y1, ya1 = total(young); o1, oa1 = total(old)
    assert ya1 == ya0 + 1 and oa1 == oa0 + 1
    assert y1 >= y0  # молодой не деградирует в межсезонье
    assert o1 <= o0  # ветеран не растёт
    assert st["aged"] >= 240 and st["new_agents"] >= 3

def test_development_after_round(env):
    s, conn, lid = env
    sid = s.create_season(lid, 1); s.build_calendar(sid, "conference")
    before = {r["id"]: sum(r[a] for a in ATTRS) for r in conn.execute("SELECT * FROM players")}
    s.simulate_round(sid, 1, seed=3)
    after = {r["id"]: sum(r[a] for a in ATTRS) for r in conn.execute("SELECT * FROM players")}
    assert set(before) <= set(after)  # игроки не пропали
    assert all(1 <= r[0] <= 100 for r in conn.execute(
        "SELECT shooting FROM players"))  # атрибуты в границах (выборочно)

def test_s13_files_import_synthetic(tmp_path):
    conn = connect(tmp_path / "s13.db"); lid = seed_zplr(conn); s = Service(conn)
    sid = s.create_season(lid, 13, "Сезон 13 (текущий)"); s.build_calendar(sid, "conference")
    stats = ("ДИВИЗИОН A\n"
             "1  Манчестер Сити  28 16 1  3  8  83 55  +28  53\n"
             "2  Ливерпуль  28 9 2  3  14  51 55  -4  34\n"
             "Манчестер Сити:\n"
             "  Иван Ugly (НАП, 93) — 35/79/5/0/0\n")
    results = "ТУР 29\nЗАПАД: Манчестер Сити 3:2 (ОТ) Ливерпуль; Арсенал 1:0 Челси\n"
    r = s.import_s13_files(results, stats)
    assert r["standings"] == 2 and r["players"] == 1 and r["matches"] == 2
    off = conn.execute("SELECT * FROM season_offsets WHERE season_id=? AND club_id=?",
                       (sid, s._club_by_name("Манчестер Сити"))).fetchone()
    assert (off["played"], off["gf"], off["ga"]) == (28, 83, 55)
    ugly = conn.execute("SELECT * FROM players WHERE last_name='Ugly'").fetchone()
    assert ugly is not None and ugly["club_id"] == s._club_by_name("Манчестер Сити")
    po = conn.execute("SELECT * FROM player_stat_offsets WHERE season_id=? AND player_id=?", (sid, ugly["id"])).fetchone()
    assert (po["matches"], po["goals"], po["assists"]) == (35, 79, 5)
    assert conn.execute("SELECT COUNT(*) n FROM matches WHERE season_id=? AND stage='historical'", (sid,)).fetchone()["n"] == 2
    assert s.import_s13_files(results, stats).get("already")  # идемпотентно

def test_canon_divisions_and_s13_files_on_fresh_import(tmp_path):
    """Свежая база: канонические конференции/дивизионы из ZPLR_S13_stats + все матчи и статистика S13."""
    root = Path(__file__).parent.parent
    if not (root / "ЗПЛРвсяИстория.txt").exists() or not (root / "ZPLR_S13_stats.txt").exists():
        pytest.skip("нет файлов истории")
    conn = connect(tmp_path / "canondiv.db"); lid = seed_zplr(conn); s = Service(conn)
    assert s.ensure_bundled_history() is True
    psg = conn.execute("SELECT d.letter, cf.name cn FROM clubs c JOIN divisions d ON d.id=c.division_id "
                       "JOIN conferences cf ON cf.id=c.conference_id WHERE c.name='ПСЖ'").fetchone()
    assert dict(psg)["letter"] == "C" and dict(psg)["cn"] == "Западная"
    nap = conn.execute("SELECT d.letter FROM clubs c JOIN divisions d ON d.id=c.division_id WHERE c.name='Наполи'").fetchone()
    assert nap[0] == "G"
    s13 = [x for x in s.seasons(lid) if x["number"] == 13][0]["id"]
    assert conn.execute("SELECT COUNT(*) n FROM season_offsets WHERE season_id=?", (s13,)).fetchone()["n"] == 40
    assert conn.execute("SELECT COUNT(*) n FROM player_stat_offsets WHERE season_id=?", (s13,)).fetchone()["n"] >= 300
    linked = conn.execute("SELECT COUNT(*) n FROM fixtures WHERE season_id=? AND round<=28 AND match_id IS NOT NULL", (s13,)).fetchone()["n"]
    assert linked == 560
    tabs = s.division_tables(s13)
    diva = [t for n, t in tabs.items() if "«A»" in n or " A " in n or n.endswith("A — «Альбион»") or "Альбион" in n][0]
    assert diva[0]["points"] == 53 and diva[1]["points"] == 52  # Сити, Арсенал — по ZPLR_S13_stats
