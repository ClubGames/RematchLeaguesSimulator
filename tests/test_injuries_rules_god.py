import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import pytest
from rematch_manager.db import connect
from rematch_manager.seed import seed_zplr
from rematch_manager.services import Service


@pytest.fixture()
def env(tmp_path):
    conn = connect(tmp_path / "irg.db"); lid = seed_zplr(conn); s = Service(conn)
    if s.bundled_history_text() is None or s.bundled_plr_text() is None:
        pytest.skip("нет вшитых файлов истории")
    assert s.ensure_bundled_history() is True
    return s, conn, lid


def _plr_id(s):
    return s._league_by_kind("plr")["id"]


def test_league_limits_enforced(env):
    """Файл заявок: максимум 8 без LTIR, минимум 2 вратаря, потолок ведомости $2 550k."""
    s, conn, lid = env
    city = s._club_by_name("Манчестер Сити")
    assert s.squad_counts(city)["nonltir"] == 8
    tarn = conn.execute("SELECT id FROM players WHERE last_name='Тарн'").fetchone()["id"]
    with pytest.raises(ValueError, match="лимит состава"):
        s.sign_free_agent(city, tarn)
    # нельзя отпустить второго вратаря
    gks = [p for p in s.club_players(city) if p["position"] == "Вратарь"]
    assert len(gks) == 2
    with pytest.raises(ValueError, match="вратар"):
        s.release_player(gks[0]["id"])
    # потолок: опускаем лимит — подписание с зарплатой сверх него запрещено
    s.god_set_salary_cap(100000)
    other = s._club_by_name("Ренн")
    _weak = min((q for q in s.club_players(other) if q["position"] != "Вратарь"), key=lambda q: q["salary"])
    s.release_player(_weak["id"])  # теперь есть место под подписание, но не под зарплату
    with pytest.raises(ValueError, match="потолок"):
        s.sign_free_agent(other, tarn, salary=500000)
    s.god_set_salary_cap(2_550_000)


def test_ltir_salary_not_in_cap_and_kokos_default(env):
    """Молодой Кокос по файлу — LTIR в «Сибири-2»: не играет, зарплата вне потолка, вне лимита 8."""
    s, conn, lid = env
    sib = s._club_by_name("Сибирь-2")
    yk = conn.execute("SELECT * FROM players WHERE first_name='Молодой' AND last_name='Кокос'").fetchone()
    assert yk["is_ltir"] == 1 and yk["available"] == 0 and yk["injury_matches"] == -1
    assert s.club_payroll(sib) - s.cap_payroll(sib) == 500_000
    assert s.squad_counts(sib)["nonltir"] == 8 and s.squad_counts(sib)["ltir"] == 1


def test_injury_lifecycle_and_offseason_conversion(env):
    s, conn, lid = env
    city = s._club_by_name("Манчестер Сити")
    pid = [p for p in s.club_players(city) if p["position"] != "Вратарь"][0]["id"]
    conn.execute("UPDATE players SET contract_years=3 WHERE id=?", (pid,)); conn.commit()
    s.injure_player(pid, matches=2, note="Тестовая травма")
    row = conn.execute("SELECT available,injury_matches,is_ltir FROM players WHERE id=?", (pid,)).fetchone()
    assert (row["available"], row["injury_matches"], row["is_ltir"]) == (0, 2, 0)
    s._tick_injuries({city})
    assert conn.execute("SELECT injury_matches FROM players WHERE id=?", (pid,)).fetchone()[0] == 1
    s._tick_injuries({city})
    row = conn.execute("SELECT available,injury_matches FROM players WHERE id=?", (pid,)).fetchone()
    assert (row["available"], row["injury_matches"]) == (1, 0)
    # LTIR в межсезонье переходит в обычные травмированные (6 матчей), Молодой Кокос — тоже
    s.injure_player(pid, matches=-1, note="Долговременная травма (LTIR)")
    st = s.offseason(seed=4)
    assert st["ltir_to_injured"] >= 1
    row = conn.execute("SELECT available,injury_matches,is_ltir FROM players WHERE id=?", (pid,)).fetchone()
    assert (row["available"], row["injury_matches"], row["is_ltir"]) == (0, 6, 0)
    yk = conn.execute("SELECT is_ltir,injury_matches FROM players WHERE first_name='Молодой' AND last_name='Кокос'").fetchone()
    assert (yk["is_ltir"], yk["injury_matches"]) == (0, 6)


def test_auto_injuries_skip_controlled_club(env):
    s, conn, lid = env
    ctrl = s.controlled_club_id()
    assert ctrl
    ids = [p["id"] for p in s.club_players(ctrl)]
    for seed in range(60):
        assert s._auto_injury_roll(ctrl, ids, seed=seed) == []
    other = s._club_by_name("Реал Мадрид")
    oids = [p["id"] for p in s.club_players(other) if p["available"]]
    hits = [s._auto_injury_roll(other, oids, seed=sd) for sd in range(200)]
    assert any(hits)
    injured = [x for h in hits for x in h]
    assert injured and all(x["player_id"] in oids for x in injured)


def test_manual_protocol_injury_and_substitute(env):
    """Травма в протоколе + замена: вышедший игрок не входит в трио и может забивать."""
    s, conn, lid = env
    s.start_joint_season(14)
    z = s._zplr_league()
    sid = [x for x in s.seasons(z["id"]) if x["number"] == 14][0]["id"]
    fx = conn.execute("SELECT * FROM fixtures WHERE season_id=? ORDER BY id LIMIT 1", (sid,)).fetchone()
    home = [p for p in s.club_players(fx["home_id"]) if p["available"]]
    away = [p for p in s.club_players(fx["away_id"]) if p["available"]]
    keeper_h = next(p for p in home if p["position"] == "Вратарь")
    starter = next(p for p in home if p["id"] != keeper_h["id"])
    sub = next(p for p in home if p["id"] not in (keeper_h["id"], starter["id"]))
    keeper_a = next(p for p in away if p["position"] == "Вратарь")
    mid = s.enter_result(
        fx["id"], 3, 1,
        home_assign={starter["id"]: (1, 0), sub["id"]: (2, 0)},
        away_assign={away[1]["id"]: (1, 0)},
        home_keeper_id=keeper_h["id"], away_keeper_id=keeper_a["id"],
        home_player_stats={
            starter["id"]: {"saves": 0, "conceded": 1, "injured_matches": 3},
            sub["id"]: {"saves": 0, "conceded": 0, "sub_for": starter["id"]},
            keeper_h["id"]: {"saves": 2, "conceded": 0},
        },
        away_player_stats={keeper_a["id"]: {"saves": 1, "conceded": 3}})
    row = conn.execute("SELECT available,injury_matches FROM players WHERE id=?", (starter["id"],)).fetchone()
    assert (row["available"], row["injury_matches"]) == (0, 3)
    role = conn.execute("SELECT role FROM lineups WHERE match_id=? AND player_id=?", (mid, sub["id"])).fetchone()
    assert role["role"] == "sub"
    st = conn.execute("SELECT goals FROM player_match_stats WHERE match_id=? AND player_id=?", (mid, sub["id"])).fetchone()
    assert st["goals"] == 2
    # замена без отмеченной травмы у заменяемого — отказ
    fx2 = conn.execute("SELECT * FROM fixtures WHERE season_id=? AND match_id IS NULL ORDER BY id LIMIT 1", (sid,)).fetchone()
    h2 = [p for p in s.club_players(fx2["home_id"]) if p["available"]]
    try:
        s.enter_result(fx2["id"], 1, 0, home_assign={h2[1]["id"]: (1, 0)}, away_assign={},
                       home_player_stats={h2[2]["id"]: {"saves": 0, "conceded": 0, "sub_for": h2[3]["id"]}})
        raise AssertionError("нужна была ошибка")
    except ValueError:
        pass


def test_god_panel_methods(env):
    """Служебная панель: прямые правки без правил лиги."""
    s, conn, lid = env
    city = s._club_by_name("Манчестер Сити")
    tarn = conn.execute("SELECT id FROM players WHERE last_name='Тарн'").fetchone()["id"]
    s.god_move_player(tarn, city)  # 9-й игрок в обход лимита 8
    assert s.squad_counts(city)["nonltir"] == 9
    s.god_set_club(city, budget=777000, prestige=42)
    club = conn.execute("SELECT budget,prestige FROM clubs WHERE id=?", (city,)).fetchone()
    assert (club["budget"], club["prestige"]) == (777000, 42)
    s.injure_player(tarn, matches=-1)
    assert s.god_heal_all(city) >= 1
    assert conn.execute("SELECT is_ltir FROM players WHERE id=?", (tarn,)).fetchone()[0] == 0
    # сброс результатов сезона
    zsid = [x for x in s.seasons(lid) if x["number"] == 13][0]["id"]
    before = conn.execute("SELECT COUNT(*) n FROM matches WHERE season_id=?", (zsid,)).fetchone()["n"]
    assert before > 0
    s.god_reset_season_results(zsid)
    assert conn.execute("SELECT COUNT(*) n FROM matches WHERE season_id=?", (zsid,)).fetchone()[0] == 0


def test_ai_tick_keeps_league_rules(env):
    """После туров ИИ не ломает правила: ≤8 без LTIR, ≥2 вратаря, потолок не превышен."""
    s, conn, lid = env
    s.start_joint_season(14)
    z = s._zplr_league(); plr = s._league_by_kind("plr")
    zsid = [x for x in s.seasons(z["id"]) if x["number"] == 14][0]["id"]
    psid = [x for x in s.seasons(plr["id"]) if x["number"] == 14][0]["id"]
    for r in range(1, 9):
        s.simulate_round(zsid, r, seed=r)
        s.simulate_round(psid, r, seed=r + 50)
    cap = s._salary_cap()
    for league_id in (z["id"], plr["id"]):
        for c in conn.execute(
                "SELECT c.id FROM clubs c JOIN divisions d ON d.id=c.division_id "
                "WHERE d.league_id=? AND c.deleted_at IS NULL AND c.active=1", (league_id,)):
            cnt = s.squad_counts(c["id"])
            assert cnt["nonltir"] <= 8, c["id"]
            assert cnt["gk_total"] >= 2, c["id"]
            assert s.cap_payroll(c["id"]) <= cap, c["id"]


def test_lc13_created_with_documented_quarter(env):
    """ЛЧ-13 при импорте: документированная пара 1/4 Сити–Ньюкасл + достройка по модели; сезон играется до чемпиона."""
    s, conn, lid = env
    lc = s._league_by_kind("champions")
    s13 = [x for x in s.seasons(lc["id"]) if x["number"] == 13]
    assert s13 and s13[0]["status"] == "active"
    sid = s13[0]["id"]
    ties = s.playoff_ties(sid, "quarter")
    assert len(ties) == 4
    city = s._club_by_name("Манчестер Сити"); newc = s._club_by_name("Ньюкасл")
    assert any({t["team_a"], t["team_b"]} == {city, newc} for t in ties)
    # играется до чемпиона (плей-офф ЛЧ — со вкладки «Плей-офф», календарь показывает пары информативно)
    champ = None
    for step in range(60):
        champ = s.advance_playoffs(sid)["champion"]
        if champ:
            break
        for tie in s.playoff_ties(sid):
            if tie["winner_id"] is None:
                for _k in range(6):
                    if s.settle_tie(tie["id"]):
                        break
                    s.play_tie_match(tie["id"], seed=step * 100 + _k)
    assert champ is not None
    sea = [x for x in s.seasons(lc["id"]) if x["number"] == 13][0]
    assert sea["status"] == "finished"


def test_auto_injury_diagnoses(env):
    """Авто-травмы — с диагнозами и сроками, а не голыми числами."""
    s, conn, lid = env
    other = s._club_by_name("Реал Мадрид")
    oids = [p["id"] for p in s.club_players(other) if p["available"]]
    notes = set()
    for sd in range(400):
        for hit in s._auto_injury_roll(other, oids, seed=sd):
            notes.add(hit["text"])
            s.heal_player(hit["player_id"])
    assert notes
    assert all(any(w in n for w in ("Ушиб", "Растяжение", "голеностопа", "колена", "связок", "Перелом")) for n in notes)


def test_squad_file_overalls_match(env):
    """Атрибуты игроков соответствуют OVR из файлов заявок сезона 13 (±1) — включая свободных агентов."""
    s, conn, lid = env

    def ovr_of(last, first=None):
        for r in conn.execute("SELECT * FROM players WHERE last_name=?", (last,)):
            if first is None or r["first_name"] == first:
                return s._overall_of(dict(r))
        return None

    assert abs(ovr_of("Ugly") - 93) <= 1
    assert abs(ovr_of("Пирс", "Элдон") - 84) <= 1
    assert abs(ovr_of("Морроу", "Келлан") - 82) <= 1
    assert abs(ovr_of("Тарн", "Вэй") - 75) <= 1  # свободный агент из файла
    assert abs(ovr_of("Кокос", "Молодой") - 84) <= 1  # ПЛР, LTIR


def test_ovr_fixup_repairs_existing_db(env):
    """Починка уже созданной базы: сбиваем атрибуты Ugly — fixup возвращает OVR из файла; идемпотентно."""
    s, conn, lid = env
    ugly = conn.execute("SELECT * FROM players WHERE last_name='Ugly'").fetchone()
    conn.execute("UPDATE players SET shooting=50, accuracy=50, passing=50, dribbling=50, speed=50, "
                 "reaction=50, defense=50, goalkeeping=50, stamina=50 WHERE id=?", (ugly["id"],))
    conn.commit()
    conn.execute("DELETE FROM settings WHERE key='s13_ovr_attrs_v1'")
    conn.commit()
    n = s._fix_s13_file_overalls()
    assert n >= 1
    row = conn.execute("SELECT * FROM players WHERE id=?", (ugly["id"],)).fetchone()
    assert abs(s._overall_of(dict(row)) - 93) <= 1
    assert s._fix_s13_file_overalls() == 0  # второй запуск — по флагу, ничего не трогает


def test_zplr_season7_from_file(env):
    """Сезон 7 программы = серия «Лейпцига» из файла истории (снимок после тура 14, строка 6379)."""
    s, conn, lid = env
    z = s._zplr_league()
    s7 = [x for x in s.seasons(z["id"]) if x["number"] == 7][0]["id"]
    rows = conn.execute("SELECT * FROM historical_tables WHERE season_id=?", (s7,)).fetchall()
    assert len(rows) == 40
    assert conn.execute("SELECT COUNT(*) n FROM season_offsets WHERE season_id=?", (s7,)).fetchone()["n"] == 40
    city = [r for r in rows if r["club_name"] == "Манчестер Сити"][0]
    assert (city["played"], city["w"], city["wo"], city["points"]) == (9, 8, 1, 25)
    real = [r for r in rows if r["club_name"] == "Реал Мадрид"][0]
    assert (real["played"], real["points"], real["div_letter"]) == (9, 27, "C")
    assert s._import_zplr_season7(s.bundled_history_text()) == 0  # идемпотентно по флагу
