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
    assert "Кокос" not in ptu_names  # Пожилой Кокос отсечён лимитом 8 — свободный агент (Молодой Кокос — LTIR в «Сибири-2»)
    _mk = conn.execute("SELECT p.is_ltir, c.name cn FROM players p JOIN clubs c ON c.id=p.club_id WHERE p.first_name='Молодой' AND p.last_name='Кокос'").fetchone()
    assert _mk["is_ltir"] == 1 and _mk["cn"] == "Сибирь-2"
    assert "Бай" not in ptu_names  # сверх лимита 8 без LTIR — Джордж Бай на рынке свободных агентов
    assert conn.execute("SELECT club_id FROM players WHERE last_name='Бай'").fetchone()[0] is None
    assert s.squad_counts(ptu)["nonltir"] == 8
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


def _play_tie_fully(s, tie, seedbase=0):
    for k in range(6):
        w = s.settle_tie(tie["id"])
        if w:
            return w
        legs = s.tie_scores(tie["id"])
        if tie["format"] == "single" and legs:
            break
        s.play_tie_match(tie["id"], seed=seedbase + k * 17 + tie["id"], swap=(len(legs) % 2 == 1))
    return s.settle_tie(tie["id"])

def _settle_lc_qualifying(s, sid):
    for tie in s.playoff_ties(sid, "qualifying"):
        assert _play_tie_fully(s, tie, seedbase=1000), "квалификация ЛЧ не определила победителя пары"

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
    # ЛЧ сначала: квалификация (20 entrants, 4 пары), групп/календаря ещё нет
    assert (lfx, lmem) == (0, 20)
    qual = s.playoff_ties(lsid, "qualifying")
    assert len(qual) == 4 and all(t["format"] == "two_leg" for t in qual)
    # после квалификации: 16 в группах (8+8 по лигам), 48 фикстур, каждая группа смешанная
    _settle_lc_qualifying(s, lsid)
    assert s.advance_playoffs(lsid)["lc_groups_created"] is True
    assert conn.execute("SELECT COUNT(*) n FROM fixtures WHERE season_id=?", (lsid,)).fetchone()["n"] == 48
    grouped = conn.execute("SELECT COUNT(*) n FROM club_seasons WHERE season_id=? AND division_id IS NOT NULL", (lsid,)).fetchone()["n"]
    assert grouped == 16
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
    """ЛЧ-14 целиком по файлам: квалификация → группы → прямые 1–2 места в 1/4 → чемпион."""
    s, conn, lid = env
    s.start_joint_season(14)
    lc = s._league_by_kind("champions")
    sid = [x for x in s.seasons(lc["id"]) if x["number"] == 14][0]["id"]
    _settle_lc_qualifying(s, sid)
    assert s.advance_playoffs(sid)["lc_groups_created"] is True
    for r in range(1, 7):
        assert s.simulate_round(sid, r, seed=r) == 8
    seeded = s.build_playoffs(sid)
    assert len(seeded["direct"]) == 8 and seeded["playin"] == []
    adv = s.advance_playoffs(sid)
    assert len(adv["created"]) == 4
    assert s.playoff_ties(sid, "playin") == []
    assert len(s.playoff_ties(sid, "quarter")) == 4   # плей-ин 2–3 в ЛЧ нет: 1–2 места групп — напрямую
    champ = None
    for step in range(80):
        champ = s.advance_playoffs(sid)["champion"]
        if champ:
            break
        for tie in s.playoff_ties(sid):
            if tie["winner_id"] is None and tie["stage"] != "qualifying":
                _play_tie_fully(s, tie, seedbase=step * 100)
    assert champ is not None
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
    assert {"Уил Мор", "Иван Ковалев"} <= pt
    # сверх лимита 8 (Бай, Пожилой Кокос) — свободные агенты; Молодой Кокос — LTIR вне лимита
    assert svc.squad_counts(ptu)["nonltir"] == 8
    _kokos = conn.execute("SELECT is_ltir FROM players WHERE first_name='Молодой' AND last_name='Кокос'").fetchone()
    assert _kokos["is_ltir"] == 1
    for _ln in ("Бай",):
        assert conn.execute("SELECT club_id FROM players WHERE last_name=?", (_ln,)).fetchone()[0] is None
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

def test_s13_squads_audit_and_contracts(env):
    """Сверка составов с файлами пользователя: поимённо, с контрактами (срок/зарплата/аренда/LTIR)."""
    from rematch_manager.history_import import parse_s13_squads
    s, conn, lid = env
    z = parse_s13_squads(s._bundled_squad_text("zplr").splitlines(), "ovr_age")
    # каждый клуб ЗПЛР — точно файловая заявка (имена, мультисеты с однофамильцами)
    _by_lower = {r["name"].lower(): r["id"] for r in conn.execute("SELECT id,name FROM clubs WHERE deleted_at IS NULL")}
    for raw, plist in z["clubs"].items():
        cid = _by_lower.get(raw.lower())
        assert cid, raw
        dbnames = sorted((p["first_name"] + " " + p["last_name"]).strip()
                         for p in conn.execute("SELECT first_name,last_name FROM players WHERE club_id=?", (cid,)))
        assert dbnames == sorted(r["name"] for r in plist), raw
        # контракты каждого игрока = файл
        byname = {}
        for p in conn.execute("SELECT * FROM players WHERE club_id=?", (cid,)):
            byname.setdefault((p["first_name"] + " " + p["last_name"]).strip(), []).append(dict(p))
        for r in plist:
            row = byname[r["name"]][0]
            assert row["salary"] == r["salary"] and row["contract_years"] == r["contract_years"], (raw, r["name"])
    # зарплатная ведомость «Сити» — ровно потолок из файла $2 550k; бюджет = ведомость + престиж*6000
    city = s._club_by_name("Манчестер Сити")
    assert s.club_payroll(city) == 2_550_000
    assert s.club_budget(city) == 2_550_000 + s.club_prestige(city) * 6000
    ugly = conn.execute("SELECT * FROM players WHERE last_name='Ugly'").fetchone()
    assert (ugly["salary"], ugly["contract_years"], ugly["club_id"]) == (900_000, 1, city)
    # аренда и LTIR из файлов
    grig = conn.execute("SELECT p.on_loan,p.salary,c.name cn FROM players p JOIN clubs c ON c.id=p.club_id "
                        "WHERE p.first_name='Максим' AND p.last_name='Григорьев'").fetchone()
    assert (grig["on_loan"], grig["salary"], grig["cn"]) == (1, 100_000, "Астон Вилла")
    yk = conn.execute("SELECT * FROM players WHERE first_name='Молодой' AND last_name='Кокос'").fetchone()
    assert yk["is_ltir"] == 1 and yk["available"] == 0 and yk["salary"] == 500_000
    # ПЛР: каждый активный клуб содержит файловую заявку; «ПТУ» — +Кокос/+Бай сверх заявки
    pl = parse_s13_squads(s._bundled_squad_text("plr").splitlines(), "age_ovr")
    plr = s._league_by_kind("plr")
    for raw, plist in pl["clubs"].items():
        cid = _by_lower.get(raw.lower()) or _by_lower.get((raw + "-2").lower())
        assert cid, raw
        dbnames = [(p["first_name"] + " " + p["last_name"]).strip()
                   for p in conn.execute("SELECT first_name,last_name FROM players WHERE club_id=?", (cid,))]
        assert set(r["name"] for r in plist) <= set(dbnames), raw
    # однофамильцы — разные игроки в разных клубах
    for nm, clubs in (("Андрес Молина", {"Брайтон", "Реал Мадрид"}),
                      ("Радамель Фалько", {"Монако", "Атлетико Мадрид"}),
                      ("Дмитрий Баринов", {"ПТУ", "Спарта"})):
        got = {r[0] for r in conn.execute(
            "SELECT c.name FROM players p JOIN clubs c ON c.id=p.club_id WHERE (p.first_name||' '||p.last_name)=?", (nm,))}
        assert got == clubs, nm
    # свободные агенты из обоих файлов — ровно шестеро, все без клуба и без контракта
    free = {(p["first_name"] + " " + p["last_name"]).strip()
            for p in conn.execute("SELECT first_name,last_name FROM players WHERE club_id IS NULL")}
    # 6 агентов из файлов + отсечённые лимитом 8 старые игроки ПТУ (Бай, Пожилой Кокос)
    assert free == {"Вэй Тарн", "Ромен Женев", "Альваро Мендес", "Лука Ферретти", "Павел Орлов", "Денис Черышев",
                    "Джордж Бай", "Пожилой Кокос"}


def test_sign_free_agent_and_swap(env):
    """Подписание («сайн») отдельно от трансфера/обмена."""
    s, conn, lid = env
    city = s._club_by_name("Манчестер Сити")
    # Сити по файлу ровно у потолка и лимита 8 — сначала освобождаем место/деньги
    _weak = min((q for q in s.club_players(city) if q["position"] != "Вратарь"), key=lambda q: q["salary"])
    s.release_player(_weak["id"])
    tarn = conn.execute("SELECT id FROM players WHERE last_name='Тарн'").fetchone()["id"]
    before = s.club_budget(city)
    bonus = s.sign_free_agent(city, tarn, years=3, salary=120000)
    row = conn.execute("SELECT * FROM players WHERE id=?", (tarn,)).fetchone()
    assert row["club_id"] == city and row["contract_years"] == 3 and row["salary"] == 120000
    assert bonus == int(s.player_price(tarn) * 0.10) and s.club_budget(city) == before - bonus
    # игрока клуба «сайном» не подпишешь
    real = s._club_by_name("Реал Мадрид")
    real_player = conn.execute("SELECT id FROM players WHERE club_id=? LIMIT 1", (real,)).fetchone()["id"]
    try:
        s.sign_free_agent(city, real_player)
        raise AssertionError("нужна была ошибка")
    except ValueError:
        pass
    # обмен игроками с доплатой: равные зарплаты и полевые — потолок и вратари не нарушаются с обеих сторон
    _city_fg = [q for q in s.club_players(city) if q["position"] != "Вратарь"]
    _real_fg = [q for q in s.club_players(real) if q["position"] != "Вратарь"]
    _pair = next(((x, y) for x in _city_fg for y in _real_fg if x["salary"] == y["salary"]), None)
    assert _pair is not None, "нет пары полевых с равной зарплатой для обмена в тесте"
    a, b = _pair[0]["id"], _pair[1]["id"]
    cash = 50000
    ba, bb = s.club_budget(city), s.club_budget(real)
    s.swap_players(city, a, real, b, cash_a_to_b=cash)
    assert conn.execute("SELECT club_id FROM players WHERE id=?", (a,)).fetchone()[0] == real
    assert conn.execute("SELECT club_id FROM players WHERE id=?", (b,)).fetchone()[0] == city
    assert s.club_budget(city) == ba - cash and s.club_budget(real) == bb + cash


def test_offseason_contract_expiry_and_market(env):
    s, conn, lid = env
    city = s._club_by_name("Манчестер Сити")
    pid = conn.execute("SELECT id FROM players WHERE club_id=? ORDER BY id LIMIT 1", (city,)).fetchone()["id"]
    conn.execute("UPDATE players SET contract_years=1, salary=111000 WHERE id=?", (pid,)); conn.commit()
    st = s.offseason(seed=5)
    assert st["contracts_expired"] >= 1
    row = conn.execute("SELECT club_id,salary,contract_years FROM players WHERE id=?", (pid,)).fetchone()
    # контракт истёк: игрок покинул Сити (предсезонный рынок ИИ мог тут же подписать его в другой клуб)
    assert row["club_id"] != city
    # новичок рынка создаётся и виден в свободных агентах
    row2 = s.spawn_market_prospect()
    assert row2["club_id"] is None and row2["contract_years"] == 0
    assert any(p["id"] == row2["id"] for p in s.free_agents())


def test_enter_result_per_player_saves(env):
    """Сейвы/пропущенные вписываются каждому игроку трио; сумма пропущенных = голам соперника."""
    s, conn, lid = env
    s.start_joint_season(14)
    z = s._zplr_league()
    sid = [x for x in s.seasons(z["id"]) if x["number"] == 14][0]["id"]
    fx = conn.execute("SELECT * FROM fixtures WHERE season_id=? ORDER BY id LIMIT 1", (sid,)).fetchone()
    home = s.club_players(fx["home_id"]); away = s.club_players(fx["away_id"])
    hg, ag = 3, 2
    ha = {home[0]["id"]: (hg, 0)}
    aa = {away[0]["id"]: (ag, 0)}
    # пропущенные распределены: хозяева — 2+0 (сумма 2), гости — 1+1+1 (сумма 3); сейвы у нескольких
    hps = {home[0]["id"]: {"saves": 4, "conceded": 2}, home[1]["id"]: {"saves": 1, "conceded": 0}}
    aps = {away[0]["id"]: {"saves": 0, "conceded": 1}, away[1]["id"]: {"saves": 2, "conceded": 1},
           away[2]["id"]: {"saves": 0, "conceded": 1}}
    mid = s.enter_result(fx["id"], hg, ag, home_assign=ha, away_assign=aa,
                         home_keeper_id=home[0]["id"], away_keeper_id=away[0]["id"],
                         home_player_stats=hps, away_player_stats=aps)
    rows = {r["player_id"]: dict(r) for r in conn.execute("SELECT * FROM player_match_stats WHERE match_id=?", (mid,))}
    assert rows[home[0]["id"]]["saves"] == 4 and rows[home[0]["id"]]["conceded"] == 2
    assert rows[home[1]["id"]]["saves"] == 1
    assert rows[away[1]["id"]]["conceded"] == 1 and rows[away[2]["id"]]["conceded"] == 1
    # сумма пропущенных не бьётся — отказ
    fx2 = conn.execute("SELECT * FROM fixtures WHERE season_id=? AND match_id IS NULL ORDER BY id LIMIT 1", (sid,)).fetchone()
    h2 = s.club_players(fx2["home_id"])
    try:
        s.enter_result(fx2["id"], 1, 0, home_assign={h2[0]["id"]: (1, 0)}, away_assign={},
                       home_player_stats={h2[0]["id"]: {"saves": 1, "conceded": 5}})
        raise AssertionError("нужна была ошибка")
    except ValueError:
        pass
