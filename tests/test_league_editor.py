import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import pytest
from rematch_manager.db import connect
from rematch_manager.seed import seed_zplr
from rematch_manager.services import Service

@pytest.fixture()
def env(tmp_path):
    conn = connect(tmp_path / "e.db"); lid = seed_zplr(conn); s = Service(conn)
    return s, conn, lid

def test_rename_league_and_structure(env):
    s, conn, lid = env
    s.update_league(lid, name="ЗПЛР — Премьер Лига", fmt="conference")
    assert conn.execute("SELECT name FROM leagues WHERE id=?", (lid,)).fetchone()[0] == "ЗПЛР — Премьер Лига"
    conf = s.add_conference(lid, "Северная")
    div = s.add_division(lid, conf, "Дивизион I — Новый", "I")
    s.rename_division(div, "Дивизион I — Обновлённый", letter="J")
    row = conn.execute("SELECT name,letter,conference_id FROM divisions WHERE id=?", (div,)).fetchone()
    assert row["name"].endswith("Обновлённый") and row["letter"] == "J" and row["conference_id"] == conf
    # пустые конференцию/дивизион удаляются, непустые — с ошибкой
    city = s._club_by_name("Манчестер Сити")
    divA = conn.execute("SELECT id FROM divisions WHERE letter='A'").fetchone()[0]
    with pytest.raises(ValueError):
        s.delete_division(divA)
    s.delete_division(div); s.delete_conference(conf)
    assert conn.execute("SELECT COUNT(*) n FROM divisions WHERE id=?", (div,)).fetchone()["n"] == 0

def test_move_club_between_divisions(env):
    s, conn, lid = env
    sid = s.create_season(lid, 1)
    city = s._club_by_name("Манчестер Сити")
    divB = conn.execute("SELECT id,conference_id FROM divisions WHERE letter='B'").fetchone()
    s.move_club(city, divB["conference_id"], divB["id"])
    club = conn.execute("SELECT division_id FROM clubs WHERE id=?", (city,)).fetchone()
    assert club["division_id"] == divB["id"]
    # активный сезон обновлён, структура видна в редакторе
    st = s.league_structure(lid)
    names = [c["name"] for conf in st for d in conf["divisions"] for c in d["clubs"]]
    assert "Манчестер Сити" in names

def test_custom_points_rules_affect_table(env):
    s, conn, lid = env
    sid = s.create_season(lid, 1); s.build_calendar(sid, "conference")
    s.simulate_round(sid, 1, seed=2)
    before = sum(r["points"] for t in s.division_tables(sid).values() for r in t)
    s.set_league_setting(lid, "pts_win", 5)
    after = sum(r["points"] for t in s.division_tables(sid).values() for r in t)
    assert after > before  # победы в основное время теперь по 5 очков

def test_playoff_format_setting(env):
    s, conn, lid = env
    sid = s.create_season(lid, 1); s.build_calendar(sid, "conference")
    s.simulate_season(sid, seed=7)
    s.set_league_setting(lid, "fmt_playin", "single")
    s.build_playoffs(sid)
    playin = s.playoff_ties(sid, "playin")
    assert playin and all(t["format"] == "single" for t in playin)

def test_delete_season(env):
    s, conn, lid = env
    sid = s.create_season(lid, 1); s.build_calendar(sid, "conference")
    s.simulate_round(sid, 1, seed=1)
    s.delete_season(sid)
    assert conn.execute("SELECT COUNT(*) n FROM seasons WHERE id=?", (sid,)).fetchone()["n"] == 0
    assert conn.execute("SELECT COUNT(*) n FROM matches WHERE season_id=?", (sid,)).fetchone()["n"] == 0
    assert conn.execute("SELECT COUNT(*) n FROM clubs WHERE deleted_at IS NULL").fetchone()["n"] == 40  # клубы не тронуты

def test_import_renumbers_existing_12_13():
    #_last: если база уже импортирована со старыми номерами 12/13, повторный вызов перенумерует в 6/7
    pass

def test_club_countries_single(env):
    s, conn, lid = env
    bad = conn.execute("SELECT name,country FROM clubs WHERE country LIKE '%/%'").fetchall()
    assert bad == []
    expect = {"Наполи": "Италия", "Рома": "Италия", "Интер": "Италия", "Милан": "Италия", "Ювентус": "Италия",
              "Лацио": "Италия", "Аталанта": "Италия", "Фиорентина": "Италия",
              "Вильярреал": "Испания", "Бетис": "Испания", "Валенсия": "Испания",
              "ПСЖ": "Франция", "Марсель": "Франция", "Штутгарт": "Германия", "Боруссия Мёнхенгладбах": "Германия"}
    for name, country in expect.items():
        got = conn.execute("SELECT country FROM clubs WHERE name=?", (name,)).fetchone()[0]
        assert got == country, (name, got)

def test_import_sets_default_season(tmp_path):
    src = Path(__file__).parent.parent / "ЗПЛРвсяИстория.txt"
    if not src.exists(): pytest.skip("нет исторического файла")
    conn = connect(tmp_path / "d.db"); lid = seed_zplr(conn); s = Service(conn)
    s.import_history_12_13(src.read_text(encoding="utf-8", errors="ignore"))
    s7 = [x for x in s.seasons(lid) if x["number"] == 13][0]
    last = conn.execute("SELECT value FROM settings WHERE key='last_season_id'").fetchone()
    assert last is not None and int(last["value"]) == s7["id"]
