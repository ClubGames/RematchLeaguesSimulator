import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import pytest
from rematch_manager.db import connect
from rematch_manager.seed import seed_zplr
from rematch_manager.services import Service

@pytest.fixture()
def env(tmp_path):
    conn = connect(tmp_path / "m.db"); lid = seed_zplr(conn); s = Service(conn)
    sid = s.create_season(lid, 1); s.build_calendar(sid, "conference")
    return s, conn, sid, lid

def test_manual_result_entry(env):
    s, conn, sid, lid = env
    fx = conn.execute("SELECT * FROM fixtures WHERE round=1 ORDER BY home_id LIMIT 1").fetchone()
    home = s.club_players(fx["home_id"]); away = s.club_players(fx["away_id"])
    assign_h = {home[3]["id"]: (2, 1), home[4]["id"]: (1, 0)}  # 3 гола, 1 пас у первого
    assign_a = {away[3]["id"]: (2, 0)}
    mid = s.enter_result(fx["id"], 3, 2, overtime=False, home_assign=assign_h, away_assign=assign_a,
                         home_keeper_id=home[0]["id"], away_keeper_id=away[0]["id"], home_saves=4, away_saves=2)
    m = conn.execute("SELECT * FROM matches WHERE id=?", (mid,)).fetchone()
    assert (m["home_goals"], m["away_goals"], m["overtime"]) == (3, 2, 0) and m["winner_id"] == fx["home_id"]
    st = {r["player_id"]: r for r in conn.execute("SELECT * FROM player_match_stats WHERE match_id=?", (mid,))}
    assert st[home[3]["id"]]["goals"] == 2 and st[home[3]["id"]]["assists"] == 1
    assert st[home[0]["id"]]["saves"] == 4 and st[home[0]["id"]]["conceded"] == 2
    # повторный ввод запрещён
    with pytest.raises(ValueError):
        s.enter_result(fx["id"], 1, 0, home_assign={home[3]["id"]: (1, 0)}, away_assign={})
    # ничья запрещена; сумма голов не сходится — тоже ошибка
    fx2 = conn.execute("SELECT * FROM fixtures WHERE round=1 AND match_id IS NULL ORDER BY home_id LIMIT 1").fetchone()
    with pytest.raises(ValueError):
        s.enter_result(fx2["id"], 2, 2, home_assign={}, away_assign={})
    with pytest.raises(ValueError):
        s.enter_result(fx2["id"], 5, 0, home_assign={home[3]["id"]: (1, 0)}, away_assign={})

def test_manual_overtime_golden_goal(env):
    s, conn, sid, lid = env
    fx = conn.execute("SELECT * FROM fixtures WHERE round=1 ORDER BY home_id LIMIT 1").fetchone()
    home = s.club_players(fx["home_id"]); away = s.club_players(fx["away_id"])
    mid = s.enter_result(fx["id"], 4, 3, overtime=True,
                         home_assign={home[3]["id"]: (4, 0)}, away_assign={away[3]["id"]: (3, 0)})
    m = conn.execute("SELECT * FROM matches WHERE id=?", (mid,)).fetchone()
    assert m["overtime"] == 1 and (m["regular_home"], m["regular_away"]) == (3, 3)
    tables = s.division_tables(sid)
    row = next(r for t in tables.values() for r in t if r["club_id"] == fx["home_id"])
    assert row["points"] == 2 and row["wo"] == 1  # ВО = 2 очка

def test_transfers_and_budget(env):
    s, conn, sid, lid = env
    city = s._club_by_name("Манчестер Сити"); real = s._club_by_name("Реал Мадрид")
    # лимит 8 игроков в команде: освобождаем место слабейшим полевым игроком Сити
    _weak = min((q for q in s.club_players(city) if q["position"] != "Вратарь"), key=lambda q: q["salary"])
    s.release_player(_weak["id"])
    star = max((p for p in s.club_players(real) if p["position"] != "Вратарь"), key=lambda p: p["overall"])
    price_before = s.club_budget(city)
    paid = s.buy_player(city, star["id"])
    assert paid > 0 and s.club_budget(city) == price_before - paid
    assert s.club_budget(real) > 0
    assert any(p["id"] == star["id"] for p in s.club_players(city))
    assert conn.execute("SELECT COUNT(*) n FROM transfers WHERE player_id=?", (star["id"],)).fetchone()["n"] == 1
    # свободный агент
    s.release_player(star["id"])
    assert any(p["id"] == star["id"] and p["club_name"] == "Свободный агент" for p in s.market_players())
    s.buy_player(real, star["id"], price=1000)
    # недостаточно бюджета
    poor = s._club_by_name("Ренн")
    conn.execute("UPDATE clubs SET budget=100 WHERE id=?", (poor,)); conn.commit()
    with pytest.raises(ValueError):
        s.buy_player(poor, star["id"], price=10**9)

def test_controlled_club_switch(env):
    s, conn, sid, lid = env
    city = s._club_by_name("Манчестер Сити"); psg = s._club_by_name("ПСЖ")
    s.set_controlled_club(city); assert s.controlled_club_id() == city
    s.set_controlled_club(psg); assert s.controlled_club_id() == psg
    mid = s.simulate_club_next(sid, psg, seed=3)
    assert conn.execute("SELECT COUNT(*) n FROM matches WHERE id=? AND (home_id=? OR away_id=?)", (mid, psg, psg)).fetchone()["n"] == 1

def test_import_history_12_13(tmp_path):
    src = Path(__file__).parent.parent / "ЗПЛРвсяИстория.txt"
    if not src.exists(): pytest.skip("нет исторического файла")
    conn = connect(tmp_path / "h.db"); lid = seed_zplr(conn); s = Service(conn)
    r = s.import_history_12_13(src.read_text(encoding="utf-8", errors="ignore"))
    assert not r.get("already") and r["season12_table_rows"] == 40 and r["season13_start_round"] == 29
    seasons = {x["number"]: x for x in s.seasons(lid)}
    # структура истории: сезоны 7–11 — оболочки (finished), 12 завершён, 13 текущий; сезона 1 нет
    assert seasons[12]["status"] == "finished" and seasons[13]["status"] == "active"
    assert all(seasons[n]["status"] == "finished" for n in (7, 8, 9, 10, 11))
    assert 1 not in seasons and 6 not in seasons
    champ = conn.execute("SELECT winner_id FROM playoff_ties WHERE season_id=? AND stage='final'", (seasons[12]["id"],)).fetchone()
    assert conn.execute("SELECT name FROM clubs WHERE id=?", (champ[0],)).fetchone()[0] == "Манчестер Сити"
    s13 = seasons[13]["id"]
    assert s.season_start_round(s13) == 29 and s.next_round(s13) == 29
    divA = [t for n, t in s.division_tables(s13).items() if "A" in n][0]
    city = next(r for r in divA if r["club_id"] == s._club_by_name("Манчестер Сити"))
    assert (city["played"], city["points"]) == (28, 53) and city["place"] == 1
    ugly = conn.execute("SELECT * FROM players WHERE last_name='Ugly'").fetchone()
    assert ugly is not None and ugly["club_id"] == s._club_by_name("Манчестер Сити")
    stats = {p["name"]: p for p in s.player_stats(s13)}
    # полная статистика «Сити» сезона 13 из файла истории (все турниры) приоритетнее ZPLR_S13_stats
    assert stats["Иван Ugly"]["goals"] == 79 and stats["Иван Ugly"]["matches"] == 35 and stats["Иван Ugly"]["assists"] == 5
    city_s13_full = {  # имя -> (матчи, голы, передачи, сейвы, пропущено) — таблица пользователя
        "Элдон Пирс": (18, 5, 16, 30, 23), "Брам Холлис": (10, 5, 7, 5, 5), "Иван Ugly": (35, 79, 5, 6, 0),
        "Марко Дзанетти": (17, 5, 18, 35, 24), "Киллиан Ферран": (10, 7, 9, 14, 4), "Корри Вейн": (10, 5, 3, 16, 9),
        "Рафаэль Дорн": (3, 0, 2, 0, 4), "Ренато Вальдес": (2, 1, 2, 3, 5)}
    for nm, (m, g, a, sv, cn) in city_s13_full.items():
        r = stats[nm]
        assert (r["matches"], r["goals"], r["assists"], r["saves"], r["conceded"]) == (m, g, a, sv, cn), nm
    assert conn.execute("SELECT COUNT(*) n FROM matches WHERE stage='historical'").fetchone()["n"] >= 560  # все матчи туров 1–28 из ZPLR_S13
    assert s.controlled_club_id() == s._club_by_name("Манчестер Сити")
    # идемпотентность
    assert s.import_history_12_13(src.read_text(encoding="utf-8", errors="ignore")).get("already")
    # далее пользователь продолжает с 29 тура — симулируется только он
    n = s.simulate_round(s13, 29, seed=1)
    assert n == 20

def test_bundled_history_autoloads(tmp_path):
    conn = connect(tmp_path / "auto.db"); lid = seed_zplr(conn); s = Service(conn)
    assert s.ensure_bundled_history() is True
    nums = [x["number"] for x in s.seasons(lid)]
    assert 12 in nums and 13 in nums
    assert s.ensure_bundled_history() is False  # повторно — no-op

def test_old_6_7_database_migrates_back_to_12_13(tmp_path):
    """Базы, созданные ошибочной версией с сезонами 6/7, сами возвращаются к 12/13."""
    src = Path(__file__).parent.parent / "ЗПЛРвсяИстория.txt"
    if not src.exists(): pytest.skip("нет исторического файла")
    conn = connect(tmp_path / "old.db"); lid = seed_zplr(conn); s = Service(conn)
    s.import_history_12_13(src.read_text(encoding="utf-8", errors="ignore"))
    # имитация старой базы: 12->6, 13->7 со старыми именами (оболочку сезона 7 убираем, как в старой базе её не было)
    _sh7 = conn.execute("SELECT id FROM seasons WHERE league_id=? AND number=7", (lid,)).fetchone()[0]
    conn.execute("DELETE FROM club_seasons WHERE season_id=?", (_sh7,))
    conn.execute("DELETE FROM seasons WHERE id=?", (_sh7,))
    conn.execute("UPDATE seasons SET number=6, name='Сезон 6 (исторический импорт; в файле — сезон 12)' WHERE league_id=? AND number=12", (lid,))
    conn.execute("UPDATE seasons SET number=7, name='Сезон 7 (текущий; в файле — сезон 13)' WHERE league_id=? AND number=13", (lid,))
    conn.commit()
    assert s.ensure_bundled_history() is False  # уже импортировано, но миграция номеров обязана отработать
    seasons = {x["number"]: x for x in s.seasons(lid)}
    assert seasons[12]["status"] == "finished" and seasons[13]["status"] == "active"
    assert 6 not in seasons
    assert seasons[7]["status"] == "finished"  # оболочка сезона 7 пересоздана миграцией
    assert seasons[12]["name"] == "Сезон 12"
    assert s.season_start_round(seasons[13]["id"]) == 29 and s.next_round(seasons[13]["id"]) == 29

def test_canon_squads_replace_seed_fictional(tmp_path):
    """После импорта в составах — канонические игроки из файла пользователя, сид-игроки убраны."""
    src = Path(__file__).parent.parent / "ЗПЛРвсяИстория.txt"
    if not src.exists(): pytest.skip("нет исторического файла")
    conn = connect(tmp_path / "canon.db"); lid = seed_zplr(conn); s = Service(conn)
    s.import_history_12_13(src.read_text(encoding="utf-8", errors="ignore"))
    city = s._club_by_name("Манчестер Сити"); real = s._club_by_name("Реал Мадрид")
    city_names = [r[0] for r in conn.execute("SELECT last_name FROM players WHERE club_id=?", (city,))]
    # Роуэн — в «Реале» по заявке сезона 13 (13 сезон составы.txt); в «Сити» — Пирс и Ugly
    assert "Пирс" in city_names and "Ugly" in city_names
    assert "Harper" not in city_names  # сид-игрок (Jack Harper) удалён
    assert conn.execute("SELECT COUNT(*) n FROM players WHERE last_name='Ugly'").fetchone()["n"] == 1
    assert conn.execute("SELECT club_id FROM players WHERE last_name='Ugly'").fetchone()[0] == city
    real_names = [r[0] for r in conn.execute("SELECT last_name FROM players WHERE club_id=?", (real,))]
    assert "Амато" in real_names and "Ugly" not in real_names
    # заявка сезона 13 (файл пользователя) переводит Роуэна в «Реал» — проверяет тест в test_plr_lc.py
    # у каждого клуба ЗПЛР есть игроки (полные заявки сезона 13 по 8 человек)
    few = conn.execute("SELECT c.name, COUNT(p.id) n FROM clubs c JOIN divisions d ON d.id=c.division_id "
                       "LEFT JOIN players p ON p.club_id=c.id "
                       "WHERE c.deleted_at IS NULL AND d.league_id=? GROUP BY c.id HAVING n<4", (lid,)).fetchall()
    assert few == []
    # статистика сезона 12 офсетами: Ugly 48/106/13, Роуэн 46/49/14
    s12 = [x for x in s.seasons(lid) if x["number"] == 12][0]["id"]
    off = {r["last_name"]: dict(r) for r in conn.execute(
        "SELECT p.last_name, o.matches, o.goals, o.assists FROM player_stat_offsets o JOIN players p ON p.id=o.player_id WHERE o.season_id=?", (s12,))}
    assert (off["Ugly"]["matches"], off["Ugly"]["goals"], off["Ugly"]["assists"]) == (48, 106, 13)
    assert (off["Роуэн"]["matches"], off["Роуэн"]["goals"]) == (46, 49)

def test_season1_placeholder_removed_by_migration(tmp_path):
    conn = connect(tmp_path / "s1.db"); lid = seed_zplr(conn); s = Service(conn)
    sid1 = s.create_season(lid, 1, "Сезон 1")  # пустой автосозданный, без матчей
    s.build_calendar(sid1, "conference")
    s.ensure_bundled_history()
    nums = [x["number"] for x in s.seasons(lid)]
    assert 1 not in nums and 7 in nums and 13 in nums


def test_existing_db_city_stats_get_corrected_by_migration(tmp_path):
    """База, где Ugly уже числится 28/57 (цифры только-лиги из ZPLR_S13_stats), сама
    исправляется до полной статистики 35/79 при следующем запуске (ensure_bundled_history)."""
    if not (Path(__file__).parent.parent / "ЗПЛРвсяИстория.txt").exists():
        pytest.skip("нет исторического файла")
    conn = connect(tmp_path / "cityfix.db"); lid = seed_zplr(conn); s = Service(conn)
    assert s.ensure_bundled_history() is True
    s13 = [x for x in s.seasons(lid) if x["number"] == 13][0]["id"]
    ugly = conn.execute("SELECT id FROM players WHERE last_name='Ugly'").fetchone()["id"]
    # портим офсет обратно в «старые» цифры и снимаем флаг исправления — как в базе от прошлого EXE
    conn.execute("UPDATE player_stat_offsets SET matches=28, goals=57, assists=3, saves=3, conceded=0 WHERE season_id=? AND player_id=?", (s13, ugly))
    conn.execute("DELETE FROM settings WHERE key='city_s13_stats_v1'")
    conn.commit()
    assert s.player_stats(s13)[0]["goals"] >= 57  # ещё не исправлено (или другой игрок впереди — проверяем офсет напрямую)
    off = conn.execute("SELECT matches, goals, assists FROM player_stat_offsets WHERE season_id=? AND player_id=?", (s13, ugly)).fetchone()
    assert (off["matches"], off["goals"], off["assists"]) == (28, 57, 3)
    s.ensure_bundled_history()  # повторный запуск = миграция при старте приложения
    off = conn.execute("SELECT matches, goals, assists, saves, conceded FROM player_stat_offsets WHERE season_id=? AND player_id=?", (s13, ugly)).fetchone()
    assert (off["matches"], off["goals"], off["assists"], off["saves"], off["conceded"]) == (35, 79, 5, 6, 0)

def test_reset_all_data_reloads_bundled_history(tmp_path):
    """Кнопка «Сбросить все данные»: база очищается и вшитая история загружается заново."""
    conn = connect(tmp_path / "reset.db"); lid = seed_zplr(conn); s = Service(conn)
    if s.bundled_history_text() is None:
        pytest.skip("нет вшитой истории")
    assert s.ensure_bundled_history() is True
    sid1 = s.create_season(lid, 99, "Мусорный сезон"); s.build_calendar(sid1, "conference")
    s.simulate_round(sid1, 1, seed=1)
    new_lid = s.reset_all_data()
    assert new_lid and new_lid == conn.execute("SELECT id FROM leagues WHERE kind='zplr'").fetchone()["id"]
    nums = [x["number"] for x in s.seasons(new_lid)]
    assert nums == [7, 8, 9, 10, 11, 12, 13]  # мусорный сезон 99 ушёл, история — как при первом запуске
    s13 = [x for x in s.seasons(new_lid) if x["number"] == 13][0]["id"]
    assert s.next_round(s13) == 29
    assert conn.execute("SELECT COUNT(*) n FROM matches WHERE stage='regular'").fetchone()["n"] == 0
    stats = {p["name"]: p for p in s.player_stats(s13)}
    assert (stats["Иван Ugly"]["matches"], stats["Иван Ugly"]["goals"], stats["Иван Ugly"]["assists"]) == (35, 79, 5)
    assert s.controlled_club_id() == s._club_by_name("Манчестер Сити")


def test_enter_result_rejects_more_than_trio(env):
    """Вратарь + три автора голов = 4 человека, а на поле только трио — ввод отклоняется,
    а не теряет молча голы четвёртого."""
    s, conn, sid, lid = env
    fx = conn.execute("SELECT * FROM fixtures WHERE round=1 ORDER BY home_id LIMIT 1").fetchone()
    home = s.club_players(fx["home_id"]); away = s.club_players(fx["away_id"])
    with pytest.raises(ValueError, match="трио"):
        s.enter_result(fx["id"], 3, 1,
                       home_assign={home[3]["id"]: (1, 0), home[4]["id"]: (1, 0), home[5]["id"]: (1, 0)},
                       away_assign={away[3]["id"]: (1, 0)},
                       home_keeper_id=home[0]["id"], away_keeper_id=away[0]["id"])
