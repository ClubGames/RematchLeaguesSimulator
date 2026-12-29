import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import pytest
from rematch_manager.db import connect
from rematch_manager.seed import seed_zplr
from rematch_manager.services import Service


@pytest.fixture()
def env(tmp_path):
    conn = connect(tmp_path / "plr.db"); lid = seed_zplr(conn); s = Service(conn)
    if s.bundled_history_text() is None or s.bundled_plr_text() is None:
        pytest.skip("нет вшитых файлов истории")
    assert s.ensure_bundled_history() is True
    return s, conn, lid


def _champion(s, conn, sid):
    r = conn.execute("SELECT c.name FROM playoff_ties t JOIN clubs c ON c.id=t.winner_id "
                     "WHERE t.season_id=? AND t.stage='final'", (sid,)).fetchone()
    return r[0] if r else None


def test_plr_and_lc_bundled_on_fresh_import(env):
    s, conn, lid = env
    kinds = {x["kind"]: x for x in s.leagues()}
    assert {"zplr", "plr", "champions"} <= set(kinds)
    plr, lc = kinds["plr"], kinds["champions"]
    # ПЛР: 20 клубов в одном дивизионе, сезоны 7–13 завершены, активного нет
    nclubs = conn.execute("SELECT COUNT(*) n FROM clubs c JOIN divisions d ON d.id=c.division_id "
                          "WHERE d.league_id=? AND c.active=1", (plr["id"],)).fetchone()["n"]
    assert nclubs == 20
    assert "Арсенал-2" in [r[0] for r in conn.execute("SELECT name FROM clubs WHERE name LIKE 'Арсенал%'")]
    pseasons = {x["number"]: x for x in s.seasons(plr["id"])}
    assert [n for n in sorted(pseasons)] == [7, 8, 9, 10, 11, 12, 13]
    assert all(x["status"] == "finished" for x in pseasons.values())
    assert _champion(s, conn, pseasons[12]["id"]) == "ПТУ"
    assert _champion(s, conn, pseasons[13]["id"]) == "Сибирь-2"
    # снапшот ПЛР-13 внесён (20 строк), звёзды ПТУ на месте
    assert conn.execute("SELECT COUNT(*) n FROM historical_tables WHERE season_id=?", (pseasons[13]["id"],)).fetchone()["n"] == 20
    ptu = s._club_by_name("ПТУ")
    ptu_names = [r[0] for r in conn.execute("SELECT last_name FROM players WHERE club_id=?", (ptu,))]
    assert "Кокос" in ptu_names and "Бай" in ptu_names
    # таблицы строго по лигам: у ЗПЛР 8 дивизионов, у ПЛР одна таблица на 20
    z13 = [x for x in s.seasons(lid) if x["number"] == 13][0]["id"]
    assert len(s.division_tables(z13)) == 8
    ptabs = s.division_tables(pseasons[13]["id"])
    assert len(ptabs) == 1 and len(next(iter(ptabs.values()))) == 20
    # ЛЧ-12: группа A из файла (2 клуба ЗПЛР + 2 клуба ПЛР), Исторический снапшот MD4
    lc12 = [x for x in s.seasons(lc["id"]) if x["number"] == 12][0]
    assert lc12["status"] == "finished"
    rows = conn.execute("SELECT club_name, points FROM historical_tables WHERE season_id=? ORDER BY points DESC", (lc12["id"],)).fetchall()
    assert [(r["club_name"], r["points"]) for r in rows] == [
        ("Манчестер Сити", 9), ("Реал Мадрид", 6), ("Ханойские Фениксы", 3), ("Сибирь-2", 3)]


def test_joint_season_14_structure(env):
    s, conn, lid = env
    plr = s._league_by_kind("plr"); lc = s._league_by_kind("champions")
    out = s.start_joint_season(14)
    assert out["zplr_created"] and out["plr_created"] and out["champions_created"]
    def fx_and_members(lgid):
        sid = [x for x in s.seasons(lgid) if x["number"] == 14][0]["id"]
        fx = conn.execute("SELECT COUNT(*) n FROM fixtures WHERE season_id=?", (sid,)).fetchone()["n"]
        mem = conn.execute("SELECT COUNT(*) n FROM club_seasons WHERE season_id=?", (sid,)).fetchone()["n"]
        return sid, fx, mem
    zsid, zfx, zmem = fx_and_members(lid)
    psid, pfx, pmem = fx_and_members(plr["id"])
    lsid, lfx, lmem = fx_and_members(lc["id"])
    assert (zfx, zmem) == (760, 40)      # ЗПЛР: 38 туров
    assert (pfx, pmem) == (380, 20)      # ПЛР: single, 20 клубов × 38 матчей / 2
    assert (lfx, lmem) == (48, 16)       # ЛЧ: 4 группы × 6 туров × 2 матча
    # ЛЧ: 8 от ЗПЛР + 8 от ПЛР, в каждой группе есть обе лиги
    home_league = {}
    for r in conn.execute("SELECT c.id, d.league_id FROM clubs c JOIN divisions d ON d.id=c.division_id"):
        home_league[r["id"]] = r["league_id"]
    for d in conn.execute("SELECT id FROM divisions WHERE league_id=? ORDER BY letter", (lc["id"],)):
        members = [r["club_id"] for r in conn.execute(
            "SELECT club_id FROM club_seasons WHERE season_id=? AND division_id=?", (lsid, d["id"]))]
        assert len(members) == 4
        assert {home_league[c] for c in members} == {lid, plr["id"]}
    # повторно — идемпотентно
    out2 = s.start_joint_season(14)
    assert not out2["zplr_created"] and not out2["plr_created"] and not out2["champions_created"]
    # ПЛР-14 играется: тур = 10 матчей, одна таблица на 20
    assert s.simulate_round(psid, 1, seed=3) == 10
    assert len(s.single_table(psid)) == 20


def test_champions_cup_full_knockout(env):
    """ЛЧ-14 проходится целиком: группы → плей-ин (2–3) → 1/4 → 1/2 → финал → чемпион."""
    s, conn, lid = env
    s.start_joint_season(14)
    lc = s._league_by_kind("champions")
    sid = [x for x in s.seasons(lc["id"]) if x["number"] == 14][0]["id"]
    for r in range(1, 7):
        assert s.simulate_round(sid, r, seed=r) == 8
    seeded = s.build_playoffs(sid)
    assert len(seeded["playin"]) == 4
    champ = None
    for step in range(80):
        champ = s.advance_playoffs(sid)["champion"]
        if champ:
            break
        for t in s.playoff_ties(sid):
            if t["winner_id"] is None:
                s.play_tie_match(t["id"], seed=step * 100 + t["id"])
                s.settle_tie(t["id"])
    assert champ is not None
    assert len(s.playoff_ties(sid, "quarter")) == 4   # 8 команд после плей-ин — с 1/4, не с 1/8
    assert len(s.playoff_ties(sid, "semi")) == 2
    finals = s.playoff_ties(sid, "final")
    assert len(finals) == 1 and finals[0]["winner_id"] == champ

def test_s13_squads_from_user_files(env):
    """Канонические заявки сезона 13 из файлов пользователя внесены в обе лиги."""
    svc, conn, lid = env
    plr = svc._league_by_kind("plr")
    assert svc._apply_plr_s13_squads() is None  # идемпотентно (флаг уже стоит после ensure в фикстуре)
    ptu = svc._club_by_name("ПТУ")
    pt = {(p["first_name"] + " " + p["last_name"]).strip()
          for p in conn.execute("SELECT first_name,last_name FROM players WHERE club_id=?", (ptu,))}
    assert {"Пожилой Кокос", "Джордж Бай", "Уил Мор", "Иван Ковалев"} <= pt
    rowen = conn.execute("SELECT c.name cn FROM players p JOIN clubs c ON c.id=p.club_id "
                         "WHERE p.last_name='Роуэн'").fetchone()
    assert rowen["cn"] == "Реал Мадрид"
    ugly = conn.execute("SELECT c.name cn FROM players p JOIN clubs c ON c.id=p.club_id "
                        "WHERE p.last_name='Ugly'").fetchone()
    assert ugly["cn"] == "Манчестер Сити"
    active_plr = conn.execute("SELECT COUNT(*) n FROM clubs c JOIN divisions d ON d.id=c.division_id "
                              "WHERE d.league_id=? AND c.active=1", (plr["id"],)).fetchone()["n"]
    assert active_plr == 20
    # совместный сезон 14 строится уже по новым двадцати клубам ПЛР
    svc.start_joint_season(14)
    s14 = [x for x in svc.seasons(plr["id"]) if x["number"] == 14][0]
    assert conn.execute("SELECT COUNT(*) n FROM club_seasons WHERE season_id=?", (s14["id"],)).fetchone()["n"] == 20
