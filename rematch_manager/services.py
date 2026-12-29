"""Сервисный слой приложения: лиги, сезоны, календарь, симуляция, плей-офф,
резервные копии, экспорт/импорт. Используется и UI, и тестами."""
from __future__ import annotations
import csv, json, random, shutil
from datetime import datetime
from pathlib import Path

from . import calendar as cal
from .ratings import ATTRS, overall
from .simulator import PlayerView, pick_lineup, simulate_match
from .standings import compute_table, player_season_stats, club_records
from . import playoffs as po
from .db import check_integrity

_OLD_SEED_STRUCTURE = [('Западная', 'A', 'Альбион', 'Англия', [('Манчестер Сити', '#6cabdd', 88, 'Англия'), ('Ливерпуль', '#c8102e', 87, 'Англия'), ('Арсенал', '#ef0107', 84, 'Англия'), ('Челси', '#034694', 82, 'Англия'), ('Манчестер Юнайтед', '#da291c', 80, 'Англия')]), ('Западная', 'B', 'Туманный берег', 'Англия', [('Тоттенхэм', '#132257', 79, 'Англия'), ('Ньюкасл', '#241f20', 81, 'Англия'), ('Астон Вилла', '#670e36', 78, 'Англия'), ('Брайтон', '#0057b8', 76, 'Англия'), ('Вест Хэм', '#7a263a', 74, 'Англия')]), ('Западная', 'C', 'Иберия', 'Испания', [('Реал Мадрид', '#febe10', 90, 'Испания'), ('Барселона', '#a50044', 89, 'Испания'), ('Атлетико Мадрид', '#cb3524', 85, 'Испания'), ('Севилья', '#f4332e', 77, 'Испания'), ('Реал Сосьедад', '#0067b1', 76, 'Испания')]), ('Западная', 'D', 'Средиземноморье', '', [('Вильярреал', '#ffe667', 77, 'Испания'), ('Бетис', '#00954c', 76, 'Испания'), ('Валенсия', '#f5a300', 75, 'Испания'), ('Наполи', '#12a0d7', 83, 'Италия'), ('Рома', '#8e1f2f', 80, 'Италия')]), ('Восточная', 'E', 'Рейн', 'Германия', [('Бавария', '#dc052d', 89, 'Германия'), ('Боруссия Дортмунд', '#fde100', 84, 'Германия'), ('РБ Лейпциг', '#dd0741', 83, 'Германия'), ('Байер Леверкузен', '#e32221', 82, 'Германия'), ('Айнтрахт Франкфурт', '#e1000f', 76, 'Германия')]), ('Восточная', 'F', 'Альпы', '', [('Штутгарт', '#e32219', 78, 'Германия'), ('Боруссия Мёнхенгладбах', '#000000', 73, 'Германия'), ('Интер', '#0068a8', 86, 'Италия'), ('Милан', '#fb090b', 83, 'Италия'), ('Ювентус', '#000000', 82, 'Италия')]), ('Восточная', 'G', 'Лазурный', '', [('Лацио', '#87d8f7', 79, 'Италия'), ('Аталанта', '#1e71b8', 81, 'Италия'), ('Фиорентина', '#582c83', 77, 'Италия'), ('ПСЖ', '#004170', 88, 'Франция'), ('Марсель', '#2faee0', 79, 'Франция')]), ('Восточная', 'H', 'Галлия', 'Франция', [('Монако', '#e63312', 78, 'Франция'), ('Лион', '#da0012', 76, 'Франция'), ('Лилль', '#e01e13', 74, 'Франция'), ('Ницца', '#000000', 73, 'Франция'), ('Ренн', '#e2001a', 72, 'Франция')])]

class Service:
    def __init__(self, conn):
        self.c = conn

    # ---------- справочники ----------
    def leagues(self):
        return [dict(r) for r in self.c.execute("SELECT * FROM leagues ORDER BY id")]

    def seasons(self, league_id):
        return [dict(r) for r in self.c.execute(
            "SELECT * FROM seasons WHERE league_id=? ORDER BY number", (league_id,))]

    def create_season(self, league_id: int, number: int, name: str = "") -> int:
        cur = self.c.execute("INSERT INTO seasons(league_id,number,name) VALUES(?,?,?)",
                             (league_id, number, name or f"Сезон {number}"))
        sid = cur.lastrowid
        # снапшот членства клубов лиги на сезон (сохраняет историю при перемещениях)
        for club in self.c.execute(
                "SELECT c.* FROM clubs c WHERE c.active=1 AND c.deleted_at IS NULL AND ("
                "EXISTS(SELECT 1 FROM divisions d WHERE d.id=c.division_id AND d.league_id=?) "
                "OR EXISTS(SELECT 1 FROM conferences cf WHERE cf.id=c.conference_id AND cf.league_id=?)) "
                "ORDER BY c.id", (league_id, league_id)).fetchall():
            self.c.execute("INSERT OR IGNORE INTO club_seasons(season_id,club_id,conference_id,division_id) VALUES(?,?,?,?)",
                           (sid, club["id"], club["conference_id"], club["division_id"]))
        self.c.commit()
        return sid

    def finish_season(self, season_id: int):
        self.c.execute("UPDATE seasons SET status='finished' WHERE id=?", (season_id,))
        self.c.commit()

    def build_calendar(self, season_id: int, fmt: str = "conference") -> int:
        """Создаёт календарь сезона. Поверх существующих результатов не строить (защита)."""
        if self.c.execute("SELECT COUNT(*) n FROM fixtures WHERE season_id=?", (season_id,)).fetchone()["n"]:
            raise ValueError("Календарь сезона уже создан. Для нового календаря создайте новый сезон.")
        if self.c.execute("SELECT COUNT(*) n FROM matches WHERE season_id=? AND stage='regular'", (season_id,)).fetchone()["n"]:
            raise ValueError("У сезона уже есть результаты регулярки — календарь не пересоздаётся.")
        members = self.c.execute("SELECT * FROM club_seasons WHERE season_id=?", (season_id,)).fetchall()
        fixtures = []
        if fmt == "division":
            groups = {}
            for m in members:
                if m["division_id"] is None: continue
                groups.setdefault(m["division_id"], []).append(m["club_id"])
            for did, ids in groups.items():
                for rnd, h, a in cal.build_fixtures(sorted(ids)):
                    fixtures.append((season_id, rnd, h, a, None))
        elif fmt == "single":
            ids = sorted(m["club_id"] for m in members)
            for rnd, h, a in cal.build_fixtures(ids):
                fixtures.append((season_id, rnd, h, a, None))
        else:  # conference
            groups = {}
            for m in members: groups.setdefault(m["conference_id"], []).append(m["club_id"])
            for cid, ids in groups.items():
                for rnd, h, a in cal.build_fixtures(sorted(ids)):
                    fixtures.append((season_id, rnd, h, a, cid))
        self.c.executemany("INSERT INTO fixtures(season_id,round,home_id,away_id,conference_id,stage) VALUES(?,?,?,?,?, 'regular')", fixtures)
        self.c.commit()
        return len(fixtures)

    # ---------- игроки / составы ----------
    def club_players(self, club_id: int) -> list[dict]:
        out = []
        for r in self.c.execute("SELECT * FROM players WHERE club_id=? ORDER BY id", (club_id,)):
            d = dict(r); d["name"] = (d["first_name"] + " " + d["last_name"]).strip()
            d["overall"] = overall(d["position"], {a: d[a] for a in ATTRS}); out.append(d)
        return out

    def player_views(self, club_id: int) -> list[PlayerView]:
        return [PlayerView(p["id"], p["name"], p["position"], {a: p[a] for a in ATTRS}, club_id)
                for p in self.club_players(club_id) if p["available"]]

    def club_strength(self, club_id: int) -> int:
        r = self.c.execute("SELECT strength FROM clubs WHERE id=?", (club_id,)).fetchone()
        return r["strength"] if r else 70

    def auto_lineup(self, club_id: int) -> list[PlayerView]:
        return pick_lineup(self.player_views(club_id))

    # ---------- симуляция ----------
    def _persist_match(self, season_id, fixture_id, result, mtype, stage, rnd, lineup_home, lineup_away, external=False, sub_ids=frozenset(), auto_injuries: bool = True):
        cur = self.c.execute(
            "INSERT INTO matches(season_id,fixture_id,home_id,away_id,home_goals,away_goals,regular_home,regular_away,"
            "overtime,winner_id,match_type,stage,round,seed,external,played_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (season_id, fixture_id, result.home_id, result.away_id, result.home_goals, result.away_goals,
             result.regular_home, result.regular_away, 1 if result.overtime else 0, result.winner_id,
             mtype, stage, rnd, result.seed, 1 if external else 0, datetime.now().isoformat(timespec="seconds")))
        mid = cur.lastrowid
        for lineup, cid in ((lineup_home, result.home_id), (lineup_away, result.away_id)):
            for p in lineup:
                if p.id in sub_ids:
                    role = "sub"
                else:
                    role = "keeper_start" if result.keeper_log and (result.keeper_log[0][1] == cid and result.keeper_log[0][2] == p.id) else "field"
                self.c.execute("INSERT INTO lineups(match_id,player_id,club_id,role) VALUES(?,?,?,?)", (mid, p.id, cid, role))
        for minute, cid, pid in result.keeper_log:
            self.c.execute("INSERT INTO lineups(match_id,player_id,club_id,role,keeper_minute) VALUES(?,?,?,?,?)",
                           (mid, pid, cid, "keeper", minute))
        for e in result.events:
            self.c.execute("INSERT INTO match_events(match_id,minute,type,team_id,player_id,player2_id,description) VALUES(?,?,?,?,?,?,?)",
                           (mid, e["minute"], e["type"], e.get("team_id"), e.get("player_id"), e.get("player2_id"), e["text"]))
        for pid, st in result.player_stats.items():
            club_id = next(p.club_id for p in lineup_home + lineup_away if p.id == pid)
            self.c.execute("INSERT INTO player_match_stats(match_id,player_id,club_id,goals,assists,saves,conceded,shots) VALUES(?,?,?,?,?,?,?,?)",
                           (mid, pid, club_id, st["goals"], st["assists"], st["saves"], st["conceded"], st["shots"]))
        if fixture_id is not None:
            self.c.execute("UPDATE fixtures SET match_id=? WHERE id=?", (mid, fixture_id))
        # травмы: сначала «старые» уменьшаются на этот матч, затем авто-ролл для неуправляемых клубов
        # (при историческом импорте auto_injuries=False — прошлое не переигрываем травмами задним числом)
        if auto_injuries:
            self._tick_injuries({result.home_id, result.away_id})
        for _cid, _lin in ((result.home_id, lineup_home), (result.away_id, lineup_away)) if auto_injuries else ():
            for _inj in self._auto_injury_roll(_cid, [q.id for q in _lin if q.id not in sub_ids],
                                               seed=(result.seed or 0) ^ (_cid * 7919)):
                _pn = self.c.execute("SELECT first_name,last_name FROM players WHERE id=?", (_inj["player_id"],)).fetchone()
                _nm = f"{_pn['first_name']} {_pn['last_name']}".strip() if _pn else "?"
                _dur = "долговременная, до конца сезона (LTIR)" if _inj["ltir"] else f"пропустит {_inj['matches']} матч(ей)"
                self.c.execute("INSERT INTO match_events(match_id,minute,type,team_id,player_id,description) VALUES(?,?,?,?,?,?)",
                               (mid, 90.0, "injury", _cid, _inj["player_id"], f"Травма: {_nm} — {_inj.get('text', '')}, {_dur}"))
        self.c.commit()
        return mid

    def simulate_fixture(self, fixture_id: int, seed: int | None = None) -> int:
        f = self.c.execute("SELECT * FROM fixtures WHERE id=?", (fixture_id,)).fetchone()
        if f is None: raise ValueError("Матч календаря не найден")
        if f["match_id"] is not None:
            raise ValueError("Матч уже сыгран: повторная симуляция официального матча требует сброса тура")
        lh, la = self.auto_lineup(f["home_id"]), self.auto_lineup(f["away_id"])
        res = simulate_match(lh, la, self.club_strength(f["home_id"]), self.club_strength(f["away_id"]), seed=seed)
        return self._persist_match(f["season_id"], fixture_id, res, "league", "regular", f["round"], lh, la)

    def simulate_round(self, season_id: int, round_no: int, seed: int | None = None) -> int:
        """Симулирует тур; каждый матч коммитится отдельно — крах посреди тура не теряет сыгранное."""
        rng = random.Random(seed)
        fixtures = self.c.execute("SELECT id FROM fixtures WHERE season_id=? AND round=? AND match_id IS NULL ORDER BY home_id",
                                   (season_id, round_no)).fetchall()
        done = 0
        for f in fixtures:
            self.simulate_fixture(f["id"], seed=rng.randint(0, 2**31 - 1))
            self.c.commit(); done += 1
        if done:
            played_ids = [r[0] for r in self.c.execute(
                "SELECT DISTINCT player_id FROM lineups WHERE match_id IN "
                "(SELECT id FROM matches WHERE season_id=? AND round=?)", (season_id, round_no))]
            self.apply_development(played_ids, rng)
            self.ai_manager_tick(seed=rng.randint(0, 2**31 - 1))
        return done

    def simulate_season(self, season_id: int, seed: int | None = None, max_tours: int | None = None) -> int:
        start = self.season_start_round(season_id)
        rounds = [r[0] for r in self.c.execute(
            "SELECT DISTINCT round FROM fixtures WHERE season_id=? AND round>=? ORDER BY round", (season_id, start))]
        total = 0
        for rnd in rounds[:max_tours] if max_tours else rounds:
            total += self.simulate_round(season_id, rnd, seed=random.Random(seed).randint(0, 2**31 - 1) if seed else None)
        return total

    def simulate_friendly(self, home_id: int, away_id: int, home3: list, away3: list, seed: int | None = None) -> int:
        res = simulate_match(home3, away3, self.club_strength(home_id), self.club_strength(away_id), seed=seed)
        mid = self._persist_match(None, None, res, "friendly", "friendly", None, home3, away3)
        self.c.commit()
        return mid

    def season_start_round(self, season_id: int) -> int:
        r = self.c.execute("SELECT value FROM settings WHERE key=?", (f"season_start_round_{season_id}",)).fetchone()
        return int(r["value"]) if r else 1

    def set_season_start_round(self, season_id: int, rnd: int):
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                       (f"season_start_round_{season_id}", str(rnd))); self.c.commit()

    def next_round(self, season_id: int) -> int | None:
        start = self.season_start_round(season_id)
        r = self.c.execute("SELECT MIN(round) r FROM fixtures WHERE season_id=? AND match_id IS NULL AND round>=?", (season_id, start)).fetchone()
        return r["r"] if r and r["r"] is not None else None

    def reset_fixtures(self, fixture_ids: list[int]):
        """Сброс сыгранных матчей (только ручное подтверждение в UI)."""
        for fid in fixture_ids:
            m = self.c.execute("SELECT match_id FROM fixtures WHERE id=?", (fid,)).fetchone()
            if m and m["match_id"]:
                mid = m["match_id"]
                for t in ("match_events", "player_match_stats", "lineups", "tie_matches"):
                    self.c.execute(f"DELETE FROM {t} WHERE match_id=? OR tie_id IN (SELECT id FROM playoff_ties WHERE id IN (SELECT tie_id FROM tie_matches WHERE match_id=?))" if t == "tie_matches" else f"DELETE FROM {t} WHERE match_id=?", (mid, mid) if t == "tie_matches" else (mid,))
                self.c.execute("UPDATE playoff_ties SET winner_id=NULL WHERE id IN (SELECT tie_id FROM tie_matches WHERE match_id=?)", (mid,))
                self.c.execute("DELETE FROM matches WHERE id=?", (mid,))
                self.c.execute("UPDATE fixtures SET match_id=NULL WHERE id=?", (fid,))
        self.c.commit()

    # ---------- таблицы / статистика ----------
    def division_tables(self, season_id: int, stage: str = "regular") -> dict:
        _srow = self.c.execute("SELECT league_id FROM seasons WHERE id=?", (season_id,)).fetchone()
        if _srow:
            divs = self.c.execute("SELECT * FROM divisions WHERE league_id=? ORDER BY letter", (_srow["league_id"],)).fetchall()
        else:
            divs = self.c.execute("SELECT * FROM divisions ORDER BY letter").fetchall()
        out = {}
        for d in divs:
            ids = [r["club_id"] for r in self.c.execute(
                "SELECT club_id FROM club_seasons WHERE season_id=? AND division_id=?", (season_id, d["id"]))]
            if not ids:
                ids = [r["id"] for r in self.c.execute("SELECT id FROM clubs WHERE division_id=? AND active=1 AND deleted_at IS NULL", (d["id"],))]
            if ids: out[d["name"]] = compute_table(self.c, season_id, ids, stage)
        return out

    def single_table(self, season_id: int, stage: str = "regular") -> list[dict]:
        ids = [r["club_id"] for r in self.c.execute("SELECT club_id FROM club_seasons WHERE season_id=?", (season_id,))]
        return compute_table(self.c, season_id, ids, stage)

    def player_stats(self, season_id=None):
        return player_season_stats(self.c, season_id)

    def records(self, season_id):
        return club_records(self.c, season_id)

    # ---------- плей-офф ----------
    def build_playoffs(self, season_id: int) -> dict:
        if self.c.execute("SELECT COUNT(*) n FROM playoff_ties WHERE season_id=? AND stage!='qualifying'", (season_id,)).fetchone()["n"]:
            raise ValueError("Плей-офф уже построен — сначала сбросьте его матчи")
        _lrow = self.c.execute("SELECT l.kind FROM seasons s JOIN leagues l ON l.id=s.league_id WHERE s.id=?", (season_id,)).fetchone()
        _kind = _lrow["kind"] if _lrow else ""
        tables = list(self.division_tables(season_id).values())
        if _kind == "champions":
            # ЛЧ: сначала квалификация -> группы; в плей-офф напрямую выходят 1–2 места групп (1/4)
            if not self.c.execute("SELECT 1 FROM fixtures WHERE season_id=?", (season_id,)).fetchone():
                raise ValueError("Кубок Чемпионов: сначала завершите квалификацию ЛЧ (пары — на вкладке «Плей-офф»). "
                                 "После квалификации группы и календарь построятся автоматически при продвижении сетки.")
            direct = po.lc_group_direct(tables)
            return {"direct": direct, "playin": [], "pairs": []}
        if not tables:
            ids = [r["club_id"] for r in self.c.execute("SELECT club_id FROM club_seasons WHERE season_id=? ORDER BY club_id LIMIT 16", (season_id,))]
            t = compute_table(self.c, season_id, ids)
            direct, playin = ids[:8], [(t[16]["club_id"], t[17]["club_id"])] if len(t) > 17 else []
            seeded = t[:16]
            pairs = [(seeded[i]["club_id"], seeded[15 - i]["club_id"]) for i in range(8)]
            for i, (a, b) in enumerate(pairs):
                self.c.execute("INSERT INTO playoff_ties(season_id,stage,tie_index,team_a,team_b,format) VALUES(?,?,?,?,?,?)",
                               (season_id, "round16", i, a, b, "two_leg"))
            self.c.commit(); return {"direct": direct, "playin": playin, "pairs": pairs}
        seeded = po.seed_bracket(tables)
        league_id = self.c.execute("SELECT league_id FROM seasons WHERE id=?", (season_id,)).fetchone()["league_id"]
        rules = self.league_rules(league_id)
        for i, (a, b) in enumerate(seeded["playin"]):
            self.c.execute("INSERT INTO playoff_ties(season_id,stage,tie_index,team_a,team_b,format) VALUES(?,?,?,?,?,?)",
                           (season_id, "playin", i, a, b, rules["fmt_playin"]))
        self.c.commit()
        return seeded

    def play_tie_match(self, tie_id: int, seed: int | None = None, swap: bool = False) -> int:
        tie = self.c.execute("SELECT * FROM playoff_ties WHERE id=?", (tie_id,)).fetchone()
        if tie is None: raise ValueError("Пара плей-офф не найдена")
        done = self.c.execute("SELECT COUNT(*) n FROM tie_matches WHERE tie_id=?", (tie_id,)).fetchone()["n"]
        fmt = tie["format"]
        home, away = (tie["team_b"], tie["team_a"]) if swap else (tie["team_a"], tie["team_b"])
        lh, la = self.auto_lineup(home), self.auto_lineup(away)
        res = simulate_match(lh, la, self.club_strength(home), self.club_strength(away), seed=seed)
        mid = self._persist_match(tie["season_id"], None, res, "playoff", "playoff", 90 + done, lh, la)
        self.c.execute("INSERT INTO tie_matches(tie_id,match_id,leg_no) VALUES(?,?,?)", (tie_id, mid, done + 1))
        self.c.commit()
        return mid

    def tie_scores(self, tie_id: int) -> list[tuple[int, int]]:
        rows = self.c.execute(
            "SELECT m.home_id,m.away_id,m.home_goals,m.away_goals FROM tie_matches t JOIN matches m ON m.id=t.match_id "
            "WHERE t.tie_id=? ORDER BY t.leg_no", (tie_id,)).fetchall()
        tie = self.c.execute("SELECT * FROM playoff_ties WHERE id=?", (tie_id,)).fetchone()
        out = []
        for r in rows:
            if r["home_id"] == tie["team_a"]: out.append((r["home_goals"], r["away_goals"]))
            else: out.append((r["away_goals"], r["home_goals"]))
        return out

    def settle_tie(self, tie_id: int) -> int | None:
        """Определяет победителя пары по формату; при равенстве суммы — решающий матч (создаётся вызывающим)."""
        tie = self.c.execute("SELECT * FROM playoff_ties WHERE id=?", (tie_id,)).fetchone()
        scores = self.tie_scores(tie_id)
        fmt = tie["format"]
        winner = None
        if fmt == "single" and scores:
            m = self.c.execute("SELECT winner_id FROM tie_matches t JOIN matches m ON m.id=t.match_id WHERE t.tie_id=?", (tie_id,)).fetchone()
            winner = m["winner_id"] if m else None
        elif fmt == "best_of_3":
            rows = self.c.execute("SELECT winner_id FROM tie_matches t JOIN matches m ON m.id=t.match_id WHERE t.tie_id=? ORDER BY leg_no", (tie_id,)).fetchall()
            wa = sum(1 for r in rows if r["winner_id"] == tie["team_a"]); wb = len(rows) - wa
            w = po.series_winner(wa, wb, 2)
            winner = tie["team_a"] if w == "a" else tie["team_b"] if w == "b" else None
        else:  # two_leg
            if len(scores) >= 2:
                decider = None
                rows = self.c.execute("SELECT winner_id FROM tie_matches t JOIN matches m ON m.id=t.match_id WHERE t.tie_id=? ORDER BY leg_no", (tie_id,)).fetchall()
                if len(rows) >= 3: decider = rows[2]["winner_id"]
                winner = po.tie_winner(scores[:2], tie["team_a"], tie["team_b"], decider)
        if winner is not None:
            self.c.execute("UPDATE playoff_ties SET winner_id=? WHERE id=?", (winner, tie_id)); self.c.commit()
        return winner

    def advance_playoffs(self, season_id: int) -> dict:
        """Строит следующий этап из победителей завершённых пар. Возвращает созданные пары."""
        created = []
        lc_groups = False
        _lrow = self.c.execute("SELECT l.kind FROM seasons s JOIN leagues l ON l.id=s.league_id WHERE s.id=?", (season_id,)).fetchone()
        _kind = _lrow["kind"] if _lrow else ""
        if _kind == "champions":
            lc_groups = self._lc_maybe_build_groups(season_id)
        playin_winners = [r["winner_id"] for r in self.c.execute(
            "SELECT winner_id FROM playoff_ties WHERE season_id=? AND stage='playin' AND winner_id IS NOT NULL ORDER BY tie_index", (season_id,))]
        tables = list(self.division_tables(season_id).values())
        _lc_ready = _kind == "champions" and tables and not self.c.execute(
            "SELECT 1 FROM fixtures WHERE season_id=? AND match_id IS NULL", (season_id,)).fetchone()
        if _kind == "champions":
            playin_winners = []  # в ЛЧ плей-ин 2–3 нет (1–2 места групп — напрямую в 1/4)
        if tables and (playin_winners or _lc_ready):
            if _kind == "champions":
                # прямые участники 1/4 — 1-е и 2-е места групп, сид по выступлению в группе
                _entries = [r for t in tables for r in t[:2]]
                _entries.sort(key=lambda r: (-r["points"], -r["gd"], -r["gf"]))
                direct = [r["club_id"] for r in _entries]
            else:
                direct = [t[0]["club_id"] for t in tables if t]
            _total = len(direct) + len(playin_winners)
            # стартовый раунд по числу команд: 16 -> 1/8, 8 (ЛЧ: группы) -> 1/4, 4 -> 1/2, 2 -> финал
            _stage = {16: "round16", 8: "quarter", 4: "semi", 2: "final"}.get(_total, "round16")
            if _total >= 2 and not self.c.execute("SELECT 1 FROM playoff_ties WHERE season_id=? AND stage=?", (season_id, _stage)).fetchone():
                if _kind == "champions" and not playin_winners:
                    pairs = [(direct[i], direct[len(direct) - 1 - i]) for i in range(len(direct) // 2)]
                else:
                    pairs = po.make_round16(direct, playin_winners)
                league_id = self.c.execute("SELECT league_id FROM seasons WHERE id=?", (season_id,)).fetchone()["league_id"]
                _fmt = self.league_rules(league_id)[f"fmt_{_stage}"]
                for i, (a, b) in enumerate(pairs):
                    self.c.execute("INSERT INTO playoff_ties(season_id,stage,tie_index,team_a,team_b,format) VALUES(?,?,?,?,?,?)",
                                   (season_id, _stage, i, a, b, _fmt)); created.append((a, b))
                self.c.commit()
        order = ["round16", "quarter", "semi", "final"]
        league_id = self.c.execute("SELECT league_id FROM seasons WHERE id=?", (season_id,)).fetchone()["league_id"]
        rules = self.league_rules(league_id)
        fmts = {"round16": rules["fmt_round16"], "quarter": rules["fmt_quarter"], "semi": rules["fmt_semi"], "final": rules["fmt_final"]}
        for cur, nxt in zip(order, order[1:]):
            winners = [r["winner_id"] for r in self.c.execute(
                "SELECT winner_id FROM playoff_ties WHERE season_id=? AND stage=? AND winner_id IS NOT NULL ORDER BY tie_index", (season_id, cur))]
            total = self.c.execute("SELECT COUNT(*) n FROM playoff_ties WHERE season_id=? AND stage=?", (season_id, cur)).fetchone()["n"]
            if winners and len(winners) == total and not self.c.execute("SELECT 1 FROM playoff_ties WHERE season_id=? AND stage=?", (season_id, nxt)).fetchone():
                for i, (a, b) in enumerate(po.next_stage_pairs(winners)):
                    self.c.execute("INSERT INTO playoff_ties(season_id,stage,tie_index,team_a,team_b,format) VALUES(?,?,?,?,?,?)",
                                   (season_id, nxt, i, a, b, fmts[nxt])); created.append((a, b))
                self.c.commit()
        champ = None
        r = self.c.execute("SELECT winner_id FROM playoff_ties WHERE season_id=? AND stage='final' AND winner_id IS NOT NULL", (season_id,)).fetchone()
        if r:
            champ = r["winner_id"]
            self.c.execute("UPDATE seasons SET status='finished' WHERE id=?", (season_id,))
            self.c.commit()
        return {"created": created, "champion": champ, "lc_groups_created": lc_groups}

    def playoff_ties(self, season_id: int, stage: str | None = None):
        q = "SELECT * FROM playoff_ties WHERE season_id=?"
        args = [season_id]
        if stage: q += " AND stage=?"; args.append(stage)
        return [dict(r) for r in self.c.execute(q + " ORDER BY stage, tie_index", args)]

    # ---------- резервные копии / экспорт ----------
    def backup(self, db_path: Path, backup_dir: Path) -> Path:
        backup_dir.mkdir(parents=True, exist_ok=True)
        dst = backup_dir / f"rematch_backup_{datetime.now():%Y%m%d_%H%M%S}.db"
        dest = __import__("sqlite3").connect(str(dst))
        self.c.backup(dest); dest.close()
        return dst

    def reset_all_data(self):
        """Полный сброс данных: все таблицы очищаются, лига ЗПЛР и вшитая история (сезоны 7–13)
        загружаются заново, как при первом запуске. Вызывается из Настроек ПОСЛЕ резервной копии
        и подтверждения пользователя. Возвращает league_id пересозданной лиги."""
        self.c.commit()
        tables = [r["name"] for r in self.c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        # PRAGMA foreign_keys действует только вне транзакции — коммит выше не случаен
        self.c.execute("PRAGMA foreign_keys=OFF")
        try:
            for t in tables:
                self.c.execute(f'DELETE FROM "{t}"')
            if self.c.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone():
                self.c.execute("DELETE FROM sqlite_sequence")
            self.c.commit()
        finally:
            self.c.execute("PRAGMA foreign_keys=ON")
        from .seed import seed_zplr
        lid = seed_zplr(self.c)
        self.c.commit()
        self.ensure_bundled_history()
        # как при первом запуске в главном окне: если сезонов нет (нет текста истории) — пустой Сезон 7
        if lid and not self.seasons(lid):
            sid = self.create_season(lid, 7, "Сезон 7")
            self.build_calendar(sid, "conference")
        return lid

    def export_json(self, path: Path):
        data = {"exported_at": datetime.now().isoformat(), "tables": {}}
        for t in ("leagues", "seasons", "conferences", "divisions", "clubs", "players",
                  "club_seasons", "fixtures", "matches", "match_events", "player_match_stats",
                  "playoff_ties", "tie_matches", "transfers"):
            data["tables"][t] = [dict(r) for r in self.c.execute(f"SELECT * FROM {t}")]
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    def export_csvs(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        for t in ("clubs", "players", "matches", "fixtures"):
            rows = self.c.execute(f"SELECT * FROM {t}").fetchall()
            if not rows: continue
            with open(directory / f"{t}.csv", "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.DictWriter(fh, fieldnames=rows[0].keys()); w.writeheader()
                for r in rows: w.writerow(dict(r))


    # ---------- режим менеджера: управляемый клуб, ручной ввод, трансферы ----------
    def controlled_club_id(self) -> int | None:
        r = self.c.execute("SELECT value FROM settings WHERE key='controlled_club_id'").fetchone()
        return int(r["value"]) if r and r["value"] else None

    def set_controlled_club(self, club_id: int | None):
        if club_id is None:
            self.c.execute("DELETE FROM settings WHERE key='controlled_club_id'")
        else:
            self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('controlled_club_id',?)", (str(club_id),))
        self.c.commit()

    def club_budget(self, club_id: int) -> int:
        r = self.c.execute("SELECT budget FROM clubs WHERE id=?", (club_id,)).fetchone()
        return int(r["budget"]) if r and r["budget"] else 0

    def _player_row(self, player_id: int) -> dict:
        r = self.c.execute("SELECT * FROM players WHERE id=?", (player_id,)).fetchone()
        if r is None: raise ValueError("Игрок не найден")
        return dict(r)

    def player_price(self, player_id: int) -> int:
        from .ratings import player_value
        p = self._player_row(player_id)
        return player_value(p["position"], {a: p[a] for a in ATTRS})

    def buy_player(self, buyer_id: int, player_id: int, price: int | None = None, note: str = "Трансфер (режим менеджера)") -> int:
        """Покупка игрока клубом-покупателем (в т.ч. свободный агент). Бюджет проверяется."""
        p = self._player_row(player_id)
        seller_id = p["club_id"]
        if seller_id == buyer_id: raise ValueError("Игрок уже в этом клубе")
        price = self.player_price(player_id) if price is None else int(price)
        if price < 0: raise ValueError("Цена не может быть отрицательной")
        _eff_ltir = bool(p.get("is_ltir") and p.get("contract_years"))
        _eff_sal = p.get("salary") or self.expected_salary(p["position"], overall(p["position"], {a: p[a] for a in ATTRS}), buyer_id)
        self._enforce_roster(buyer_id, add={"position": p["position"], "salary": _eff_sal, "is_ltir": _eff_ltir})
        if seller_id:
            self._enforce_roster(seller_id, remove=dict(p))
        budget = self.club_budget(buyer_id)
        if budget < price: raise ValueError(f"Не хватает бюджета: нужно ${price:,}, доступно ${budget:,}")
        self.c.execute("UPDATE clubs SET budget=budget-? WHERE id=?", (price, buyer_id))
        if seller_id:
            self.c.execute("UPDATE clubs SET budget=budget+? WHERE id=?", (price, seller_id))
        self.c.execute("UPDATE players SET club_id=? WHERE id=?", (buyer_id, player_id))
        if not p.get("contract_years"):
            _sal = p.get("salary") or self.expected_salary(p["position"], overall(p["position"], {a: p[a] for a in ATTRS}), buyer_id)
            self.c.execute("UPDATE players SET contract_years=2, salary=?, on_loan=0, is_ltir=0 WHERE id=?", (_sal, player_id))
        self.c.execute("INSERT INTO transfers(player_id,from_club,to_club,season_id,note,created_at) VALUES(?,?,?,?,?,datetime('now'))",
                       (player_id, seller_id, buyer_id, None, f"{note}. Сумма: ${price:,}"))
        self.c.commit()
        return price

    def sell_player(self, player_id: int, buyer_id: int, price: int | None = None) -> int:
        return self.buy_player(buyer_id, player_id, price, note="Продажа игрока")

    def release_player(self, player_id: int, note: str = "Расторжение контракта"):
        p = self._player_row(player_id)
        if p["club_id"]:
            self._enforce_roster(p["club_id"], remove=dict(p))
        self.c.execute("UPDATE players SET club_id=NULL, contract_years=0, salary=0, on_loan=0, is_ltir=0, available=1, injury_matches=0, injury_text='' WHERE id=?", (player_id,))
        self.c.execute("INSERT INTO transfers(player_id,from_club,to_club,season_id,note,created_at) VALUES(?,?,?,?,?,datetime('now'))",
                       (player_id, p["club_id"], None, None, note))
        self.c.commit()

    # ---------- контракты, бюджеты, подписание и обмены ----------
    _LEAGUE_PRESTIGE_BONUS = {"zplr": 30, "plr": 10, "champions": 40, "custom": 15}
    _LEAGUE_SALARY_FACTOR = {"zplr": 1.0, "plr": 0.35, "champions": 1.0, "custom": 0.7}

    def _club_league_kind(self, club_id: int) -> str:
        r = self.c.execute("SELECT l.kind FROM clubs c JOIN divisions d ON d.id=c.division_id "
                           "JOIN leagues l ON l.id=d.league_id WHERE c.id=?", (club_id,)).fetchone()
        return r["kind"] if r else "custom"

    def _prestige_of(self, club: dict) -> int:
        """Престиж клуба 5–100: сила клуба + вес лиги (ЗПЛР — главная лига рематча, ЛЧ — витрина, ПЛР — вторая)."""
        bonus = self._LEAGUE_PRESTIGE_BONUS.get(self._club_league_kind(club["id"]), 15)
        return max(5, min(100, int(round(((club.get("strength") or 70) - 55) * 1.5)) + bonus))

    def club_payroll(self, club_id: int) -> int:
        """Годовая зарплатная ведомость по контрактам игроков клуба."""
        r = self.c.execute("SELECT COALESCE(SUM(salary),0) s FROM players WHERE club_id=?", (club_id,)).fetchone()
        return int(r["s"] or 0)

    def cap_payroll(self, club_id: int) -> int:
        """Ведомость для потолка зарплат лиги: зарплата игроков долговременного списка (LTIR)
        в потолок не учитывается (правило пользователя; сам игрок тоже вне лимита 8)."""
        r = self.c.execute("SELECT COALESCE(SUM(salary),0) s FROM players WHERE club_id=? AND is_ltir=0", (club_id,)).fetchone()
        return int(r["s"] or 0)

    def club_prestige(self, club_id: int) -> int:
        r = self.c.execute("SELECT prestige FROM clubs WHERE id=?", (club_id,)).fetchone()
        return int(r["prestige"]) if r and r["prestige"] else 50

    def _recompute_budgets(self) -> int:
        """Бюджет клуба = зарплатная ведомость (все контракты) + престиж-лимит ($6 000 за балл престижа).
        Клубам без контрактов в базе — прежняя формула от силы (запасной вариант)."""
        n = 0
        for club in [dict(r) for r in self.c.execute("SELECT * FROM clubs WHERE deleted_at IS NULL")]:
            payroll = self.club_payroll(club["id"])
            prestige = self._prestige_of(club)
            budget = payroll + prestige * 6000 if payroll > 0 else max(200000, ((club.get("strength") or 70) - 55) * 40000)
            self.c.execute("UPDATE clubs SET prestige=?, budget=? WHERE id=?", (prestige, int(budget), club["id"]))
            n += 1
        return n

    # ---------- правила лиг (из файлов заявок) и травмы ----------
    # Файл «13 сезон составы»: ПРОВЕРКА: все клубы ≤ $2 550k; минимум 2 вратаря; максимум 8 игроков.
    # LTIR — вне лимита 8 (файл ПЛР: «Молодой Кокос — LTIR, вне лимита 8»). Применяются к ЗПЛР и ПЛР.
    SALARY_CAP_DEFAULT = 2_550_000
    MAX_SQUAD_NONLTIR = 8
    MIN_GK_NONLTIR = 2
    _RULES_KINDS = ("zplr", "plr")

    def _salary_cap(self) -> int:
        """Потолок зарплатной ведомости (настраивается в служебной панели; 0 — без потолка)."""
        r = self.c.execute("SELECT value FROM settings WHERE key='salary_cap'").fetchone()
        try:
            return int(r["value"]) if r else self.SALARY_CAP_DEFAULT
        except (TypeError, ValueError):
            return self.SALARY_CAP_DEFAULT

    def _rules_apply(self, club_id: int) -> bool:
        return self._club_league_kind(club_id) in self._RULES_KINDS

    def squad_counts(self, club_id: int) -> dict:
        rows = [dict(r) for r in self.c.execute("SELECT * FROM players WHERE club_id=?", (club_id,))]
        return {"total": len(rows),
                "nonltir": sum(1 for r in rows if not r.get("is_ltir")),
                "gk_nonltir": sum(1 for r in rows if not r.get("is_ltir") and r["position"] == "Вратарь"),
                "gk_total": sum(1 for r in rows if r["position"] == "Вратарь"),
                "ltir": sum(1 for r in rows if r.get("is_ltir")),
                "avail": sum(1 for r in rows if r.get("available"))}

    def check_roster(self, club_id: int, add: dict | None = None, remove: dict | None = None) -> list[str]:
        """Нарушения правил лиги при добавлении/уходе игрока (add/remove — строки игроков)."""
        if not self._rules_apply(club_id):
            return []
        cnt = self.squad_counts(club_id)
        payroll = self.cap_payroll(club_id)
        cnt_payroll0 = payroll
        nonltir, gk = cnt["nonltir"], cnt["gk_total"]
        if add:
            if not add.get("is_ltir"):
                nonltir += 1
                payroll += int(add.get("salary", 0) or 0)
            if add.get("position") == "Вратарь":
                gk += 1
        if remove:
            if not remove.get("is_ltir"):
                nonltir -= 1
                payroll -= int(remove.get("salary", 0) or 0)
            if remove.get("position") == "Вратарь":
                gk -= 1
        out = []
        cap = self._salary_cap()
        if cap and payroll > cap and payroll > cnt_payroll0:
            out.append(f"потолок зарплат: ведомость ${payroll:,} > ${cap:,} (правило лиги из файла заявок)")
        if nonltir > self.MAX_SQUAD_NONLTIR and nonltir > cnt["nonltir"]:
            out.append(f"лимит состава: максимум {self.MAX_SQUAD_NONLTIR} игроков без LTIR (сейчас будет {nonltir})")
        if gk < self.MIN_GK_NONLTIR and gk < cnt["gk_total"]:
            out.append(f"минимум вратарей: нужно минимум {self.MIN_GK_NONLTIR} (будет {gk})")
        return out

    def _enforce_roster(self, club_id: int, add: dict | None = None, remove: dict | None = None):
        bad = self.check_roster(club_id, add=add, remove=remove)
        if bad:
            raise ValueError("Нарушены правила лиги: " + "; ".join(bad) + ".")

    # травмы: injury_matches = матчей пропуска (0 — здоров, -1 — долговременная LTIR вручную)
    def injure_player(self, player_id: int, matches: int = 2, note: str = "", long_term: bool = False):
        """Травмировать игрока: unavailable на N матчей; long_term/–1 — LTIR вне лимита 8 до лечения игроком/панелью."""
        p = self._player_row(player_id)
        ltir = bool(long_term or matches == -1 or p.get("is_ltir"))
        m = -1 if (long_term and matches <= 0) or matches == -1 else max(1, int(matches))
        if matches == -1:
            ltir = True
        txt = note or ("Долговременная травма (LTIR)" if ltir else "Травма")
        self.c.execute("UPDATE players SET available=0, injury_matches=?, injury_text=?, is_ltir=? WHERE id=?",
                       (m, txt, 1 if ltir else 0, player_id))
        self.c.commit()
        return {"player_id": player_id, "matches": m, "ltir": ltir, "text": txt}

    def heal_player(self, player_id: int):
        self.c.execute("UPDATE players SET available=1, injury_matches=0, injury_text='', is_ltir=0 WHERE id=?", (player_id,))
        self.c.commit()

    def injured_players(self, club_id: int | None = None) -> list[dict]:
        q = ("SELECT p.*, c.name club_name FROM players p LEFT JOIN clubs c ON c.id=p.club_id "
             "WHERE p.club_id IS NOT NULL AND (p.injury_matches!=0 OR p.is_ltir=1)")
        args: tuple = ()
        if club_id:
            q += " AND p.club_id=?"; args = (club_id,)
        out = []
        for r in self.c.execute(q + " ORDER BY c.name, p.last_name", args):
            d = dict(r); d["name"] = (d["first_name"] + " " + d["last_name"]).strip(); out.append(d)
        return out

    def _tick_injuries(self, club_ids) -> int:
        """После матча клубов: конечные травмы уменьшаются на матч; выздоровевшие снова доступны."""
        healed = 0
        for cid in set(club_ids):
            if not cid:
                continue
            for r in self.c.execute("SELECT id FROM players WHERE club_id=? AND injury_matches>0", (cid,)).fetchall():
                pid = r["id"]
                left = self.c.execute("SELECT injury_matches FROM players WHERE id=?", (pid,)).fetchone()[0] - 1
                if left <= 0:
                    self.c.execute("UPDATE players SET available=1, injury_matches=0, injury_text='', is_ltir=0 WHERE id=?", (pid,))
                    healed += 1
                else:
                    self.c.execute("UPDATE players SET injury_matches=? WHERE id=?", (left, pid))
        self.c.commit()
        return healed

    def _auto_injury_roll(self, club_id: int, lineup_ids, seed: int | None = None) -> list[dict]:
        """Авто-травмы для НЕуправляемых клубов после симулированного матча (~20% на матч команды).
        Управляемый клуб травм сам не получает — их настраивает пользователь (протокол/список травм)."""
        if not club_id or club_id == self.controlled_club_id() or not lineup_ids:
            return []
        rng = random.Random(seed)
        if rng.random() >= 0.20:
            return []
        avail = self.squad_counts(club_id)["avail"]
        if avail - 1 < 3:  # нельзя оставить клуб без трио
            return []
        pid = rng.choice(list(lineup_ids))
        sev = rng.random()
        if sev < 0.60:
            diag, matches, ltir = rng.choice([("Ушиб", rng.randint(1, 2)), ("Растяжение мышцы", rng.randint(1, 2))]), None, False
            matches = diag[1]
        elif sev < 0.90:
            diag, matches, ltir = rng.choice([("Повреждение голеностопа", 3), ("Травма колена", 5), ("Растяжение связок", 4)]), None, False
            matches = diag[1]
        else:
            diag, matches, ltir = (rng.choice(["Разрыв крестообразных связок", "Тяжёлая травма колена", "Перелом"]), -1, True)
            diag = (diag, -1)
        return [self.injure_player(pid, matches=matches, long_term=ltir, note=diag[0])]

    def expected_salary(self, position: str, ovr: float, club_id: int | None = None) -> int:
        """Ожидаемая зарплата нового контракта по рейтингу (шкала файлов заявок: ЗПЛР ~×1, ПЛР ~×0.35)."""
        kind = self._club_league_kind(club_id) if club_id else "zplr"
        factor = self._LEAGUE_SALARY_FACTOR.get(kind, 0.7)
        base = int((max(float(ovr), 56.0) - 55) ** 2 * 350)
        return max(30000, int(base * factor))

    def give_contract(self, player_id: int, years: int = 2, salary: int | None = None):
        p = self._player_row(player_id)
        if salary is None:
            salary = p.get("salary") or self.expected_salary(
                p["position"], overall(p["position"], {a: p[a] for a in ATTRS}), p["club_id"])
        if p.get("club_id") and self._rules_apply(p["club_id"]):
            _cap = self._salary_cap()
            _inj0 = p.get("injury_matches") or 0
            _old_counted = 0 if (p.get("is_ltir") and _inj0) else (p.get("salary") or 0)
            _new_counted = 0 if _inj0 else int(salary)
            if _cap and self.cap_payroll(p["club_id"]) - _old_counted + _new_counted > _cap:
                raise ValueError(f"Новый контракт нарушает потолок зарплат лиги (${_cap:,})")
        _inj = p.get("injury_matches") or 0
        self.c.execute("UPDATE players SET contract_years=?, salary=?, on_loan=0, is_ltir=?, available=? WHERE id=?",
                       (max(1, int(years)), int(salary), p.get("is_ltir", 0) if _inj else 0, 0 if _inj else 1, player_id))
        self.c.commit()

    def sign_free_agent(self, buyer_id: int, player_id: int, years: int = 2, salary: int | None = None,
                        note: str = "Подписание свободного агента") -> int:
        """Подписание («сайн») свободного агента (club_id IS NULL): трансферной выплаты нет,
        только подписной бонус 10% от стоимости игрока. Для игроков клубов — buy_player/обмен."""
        p = self._player_row(player_id)
        if p["club_id"] is not None:
            raise ValueError("Игрок не является свободным агентом: он в клубе. Используйте трансфер или обмен.")
        if salary is None:
            salary = self.expected_salary(p["position"],
                                          overall(p["position"], {a: p[a] for a in ATTRS}), buyer_id)
        self._enforce_roster(buyer_id, add={"position": p["position"], "salary": int(salary), "is_ltir": 0})
        bonus = int(self.player_price(player_id) * 0.10)
        budget = self.club_budget(buyer_id)
        if budget < bonus:
            raise ValueError(f"Не хватает бюджета на подписной бонус: нужно ${bonus:,}, доступно ${budget:,}")
        self.c.execute("UPDATE clubs SET budget=budget-? WHERE id=?", (bonus, buyer_id))
        _inj = p.get("injury_matches") or 0
        self.c.execute("UPDATE players SET club_id=?, contract_years=?, salary=?, on_loan=0, is_ltir=0, available=? WHERE id=?",
                       (buyer_id, max(1, int(years)), int(salary), 0 if _inj else 1, player_id))
        self.c.execute("INSERT INTO transfers(player_id,from_club,to_club,season_id,note,created_at)"
                       " VALUES(?,NULL,?,NULL,?,datetime('now'))",
                       (player_id, buyer_id,
                        f"{note}. Подписной бонус: ${bonus:,}. Зарплата: ${int(salary):,}/сезон, контракт {max(1, int(years))} г."))
        self.c.commit()
        return bonus

    def swap_players(self, club_a: int, player_a: int, club_b: int, player_b: int, cash_a_to_b: int = 0) -> int:
        """Обмен игроками между клубами (+ необязательная доплата A→B). Контракты следуют за игроками."""
        if club_a == club_b:
            raise ValueError("Обмен внутри одного клуба невозможен")
        pa, pb = self._player_row(player_a), self._player_row(player_b)
        if pa["club_id"] != club_a or pb["club_id"] != club_b:
            raise ValueError("Игроки должны числиться именно в указанных клубах")
        cash = int(cash_a_to_b or 0)
        if cash < 0:
            raise ValueError("Доплата не может быть отрицательной")
        self._enforce_roster(club_a, add=dict(pb), remove=dict(pa))
        self._enforce_roster(club_b, add=dict(pa), remove=dict(pb))
        if self.club_budget(club_a) < cash:
            raise ValueError(f"Не хватает бюджета на доплату: нужно ${cash:,}, доступно ${self.club_budget(club_a):,}")
        if cash:
            self.c.execute("UPDATE clubs SET budget=budget-? WHERE id=?", (cash, club_a))
            self.c.execute("UPDATE clubs SET budget=budget+? WHERE id=?", (cash, club_b))
        self.c.execute("UPDATE players SET club_id=? WHERE id=?", (club_b, player_a))
        self.c.execute("UPDATE players SET club_id=? WHERE id=?", (club_a, player_b))
        suffix = f" Доплата: ${cash:,}." if cash else ""
        self.c.execute("INSERT INTO transfers(player_id,from_club,to_club,season_id,note,created_at)"
                       " VALUES(?,?,?,?,?,datetime('now'))",
                       (player_a, club_a, club_b, None, f"Обмен: уходит в обмен на {pb['first_name']} {pb['last_name']}.{suffix}"))
        self.c.execute("INSERT INTO transfers(player_id,from_club,to_club,season_id,note,created_at)"
                       " VALUES(?,?,?,?,?,datetime('now'))",
                       (player_b, club_b, club_a, None, f"Обмен: уходит в обмен на {pa['first_name']} {pa['last_name']}.{suffix}"))
        self.c.commit()
        return cash

    # ---------- служебная панель «Вселенная»: прямые правки БЕЗ правил лиги (по запросу пользователя) ----------
    def god_set_club(self, club_id: int, name=None, strength=None, prestige=None, budget=None, active=None, country=None):
        sets, args = [], []
        for col, val in (("name", name), ("strength", strength), ("prestige", prestige), ("budget", budget), ("active", active), ("country", country)):
            if val is not None:
                sets.append(f"{col}=?"); args.append(val)
        if sets:
            self.c.execute(f"UPDATE clubs SET {', '.join(sets)} WHERE id=?", (*args, club_id))
            self.c.commit()

    def god_delete_club(self, club_id: int):
        self.c.execute("UPDATE clubs SET deleted_at=datetime('now'), active=0 WHERE id=?", (club_id,))
        if self.controlled_club_id() == club_id:
            self.set_controlled_club(None)
        self.c.commit()

    def god_restore_club(self, club_id: int):
        self.c.execute("UPDATE clubs SET deleted_at=NULL, active=1 WHERE id=?", (club_id,))
        self.c.commit()

    def god_move_player(self, player_id: int, to_club_id: int | None, note: str = "Служебная панель: перевод игрока"):
        p = self._player_row(player_id)
        self.c.execute("UPDATE players SET club_id=? WHERE id=?", (to_club_id, player_id))
        self.c.execute("INSERT INTO transfers(player_id,from_club,to_club,season_id,note,created_at) VALUES(?,?,?,?,?,datetime('now'))",
                       (player_id, p["club_id"], to_club_id, None, note))
        self.c.commit()

    _GOD_PLAYER_FIELDS = ("first_name", "last_name", "number", "position", "age", "salary", "contract_years",
                          "on_loan", "is_ltir", "available", "injury_matches", "injury_text") + tuple(ATTRS)

    def god_set_player(self, player_id: int, **fields):
        sets, args = [], []
        for k, v in fields.items():
            if k in self._GOD_PLAYER_FIELDS and v is not None:
                sets.append(f"{k}=?"); args.append(v)
        if sets:
            self.c.execute(f"UPDATE players SET {', '.join(sets)} WHERE id=?", (*args, player_id))
            self.c.commit()

    def god_heal_all(self, club_id: int | None = None) -> int:
        if club_id:
            n = self.c.execute("SELECT COUNT(*) n FROM players WHERE club_id=? AND (injury_matches!=0 OR is_ltir=1)", (club_id,)).fetchone()["n"]
            self.c.execute("UPDATE players SET available=1, injury_matches=0, injury_text='', is_ltir=0 WHERE club_id=? AND (injury_matches!=0 OR is_ltir=1)", (club_id,))
        else:
            n = self.c.execute("SELECT COUNT(*) n FROM players WHERE injury_matches!=0 OR is_ltir=1").fetchone()["n"]
            self.c.execute("UPDATE players SET available=1, injury_matches=0, injury_text='', is_ltir=0 WHERE injury_matches!=0 OR is_ltir=1")
        self.c.commit()
        return int(n or 0)

    def god_set_salary_cap(self, amount: int):
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('salary_cap',?)", (str(int(amount)),))
        self.c.commit()

    def god_recompute_budgets(self) -> int:
        n = self._recompute_budgets()
        self.c.commit()
        return n

    def god_reset_season_results(self, season_id: int) -> dict:
        """Служебный сброс сыгранных результатов сезона (матчи/плей-офф), календарь сохраняется."""
        mids = [r[0] for r in self.c.execute("SELECT id FROM matches WHERE season_id=?", (season_id,))]
        for t in ("player_match_stats", "lineups", "match_events"):
            for mid in mids:
                self.c.execute(f"DELETE FROM {t} WHERE match_id=?", (mid,))
        self.c.execute("DELETE FROM tie_matches WHERE tie_id IN (SELECT id FROM playoff_ties WHERE season_id=?)", (season_id,))
        self.c.execute("DELETE FROM matches WHERE season_id=?", (season_id,))
        self.c.execute("DELETE FROM playoff_ties WHERE season_id=?", (season_id,))
        self.c.execute("UPDATE fixtures SET match_id=NULL WHERE season_id=?", (season_id,))
        self.c.execute("UPDATE seasons SET status='active' WHERE id=?", (season_id,))
        self.c.commit()
        return {"matches_removed": len(mids)}

    def free_agents(self) -> list[dict]:
        """Свободные агенты (club_id IS NULL) — отдельная витрина подписания."""
        names = {r["id"]: r["name"] for r in self.c.execute("SELECT id,name FROM clubs")}
        out = []
        for r in self.c.execute("SELECT * FROM players WHERE club_id IS NULL ORDER BY id"):
            d = dict(r)
            d["name"] = (d["first_name"] + " " + d["last_name"]).strip()
            d["club_name"] = "Свободный агент"
            d["overall"] = overall(d["position"], {a: d[a] for a in ATTRS})
            d["price"] = self.player_price(d["id"])
            d["expected_salary"] = self.expected_salary(d["position"], d["overall"], None)
            out.append(d)
        return out

    def spawn_market_prospect(self, rng: random.Random | None = None, nationality: str | None = None) -> dict:
        """Новый игрок появляется на трансферном рынке как свободный агент (без контракта)."""
        rng = rng or random.Random()
        existing = {(r["first_name"] + " " + r["last_name"]).strip().lower()
                    for r in self.c.execute("SELECT first_name,last_name FROM players")}
        data = None
        for _ in range(8):
            data = self.generate_prospect(rng, nationality=nationality)
            if f"{data['first_name']} {data['last_name']}".lower() not in existing:
                break
        pid = self._insert_prospect(data, None)
        ov = overall(data["position"], data["attrs"])
        self.c.execute("UPDATE players SET salary=?, contract_years=0 WHERE id=?",
                       (self.expected_salary(data["position"], ov, None), pid))
        self.c.commit()
        row = self._player_row(pid)
        row["name"] = f"{row['first_name']} {row['last_name']}".strip()
        row["overall"] = ov
        row["nationality"] = data.get("nationality", "")
        return row

    def market_players(self, exclude_club_id: int | None = None) -> list[dict]:
        """Рынок: игроки других клубов и свободные агенты (club_id IS NULL)."""
        names = {r["id"]: r["name"] for r in self.c.execute("SELECT id,name FROM clubs")}
        out = []
        rows = self.c.execute("SELECT * FROM players WHERE club_id IS NULL OR club_id!=? ORDER BY club_id IS NOT NULL, id",
                              (exclude_club_id or -1,)).fetchall()
        for r in rows:
            d = dict(r)
            d["name"] = (d["first_name"] + " " + d["last_name"]).strip()
            d["club_name"] = names.get(d["club_id"], "Свободный агент")
            d["overall"] = overall(d["position"], {a: d[a] for a in ATTRS})
            d["price"] = self.player_price(d["id"])
            out.append(d)
        return out

    def next_fixture_for_club(self, season_id: int, club_id: int):
        start = self.season_start_round(season_id)
        return self.c.execute(
            "SELECT * FROM fixtures WHERE season_id=? AND match_id IS NULL AND round>=? AND (home_id=? OR away_id=?) ORDER BY round, id LIMIT 1",
            (season_id, start, club_id, club_id)).fetchone()

    def simulate_club_next(self, season_id: int, club_id: int, seed: int | None = None) -> int:
        f = self.next_fixture_for_club(season_id, club_id)
        if f is None: raise ValueError("Нет несыгранных матчей этого клуба")
        return self.simulate_fixture(f["id"], seed=seed)

    def enter_result(self, fixture_id: int, home_goals: int, away_goals: int, overtime: bool = False,
                     home_assign: dict | None = None, away_assign: dict | None = None,
                     home_keeper_id: int | None = None, away_keeper_id: int | None = None,
                     home_saves: int = 0, away_saves: int = 0,
                     home_player_stats: dict | None = None, away_player_stats: dict | None = None) -> int:
        """Ручной ввод результата официального матча (режим менеджера).

        assign: {player_id: (goals, assists)}. Суммы голов должны совпасть со счётом.
        player_stats: {player_id: {"saves": int, "conceded": int}} — сейвы/пропущенные КАЖДОГО
        игрока трио (правило Rematch: вратарь меняется после гола, сейвы и пропущенные могут быть
        у любого из трёх на поле; сумма пропущенных команды = числу голов соперника).
        Без player_stats работает прежний режим: сейвы и все пропущенные — выбранному вратарю.
        Ничья запрещена правилами Rematch: при равном счёте укажите победителя (ОТ/золотой гол)."""
        from .simulator import MatchResult, GoalEvent
        f = self.c.execute("SELECT * FROM fixtures WHERE id=?", (fixture_id,)).fetchone()
        if f is None: raise ValueError("Матч календаря не найден")
        if f["match_id"] is not None: raise ValueError("Матч уже сыгран — результат нельзя ввести повторно")
        if home_goals < 0 or away_goals < 0: raise ValueError("Счёт не может быть отрицательным")
        if home_goals == away_goals:
            raise ValueError("Матч Rematch не может закончиться вничью: укажите победный (золотой) гол.")
        if overtime and abs(home_goals - away_goals) != 1:
            raise ValueError("При овертайме разница счёта — ровно 1 мяч (золотой гол).")
        home_assign = home_assign or {}; away_assign = away_assign or {}
        if sum(g for g, _ in home_assign.values()) != home_goals:
            raise ValueError("Авторы голов хозяев не соответствуют счёту")
        if sum(g for g, _ in away_assign.values()) != away_goals:
            raise ValueError("Авторы голов гостей не соответствуют счёту")
        home_player_stats = home_player_stats or {}
        away_player_stats = away_player_stats or {}
        # пропущенные по игрокам: сумма команды обязана равняться голам соперника (каждый гол пропущен кем-то из трио)
        for _side, _ps, _opp_goals in (("хозяев", home_player_stats, away_goals), ("гостей", away_player_stats, home_goals)):
            if _ps:
                _conc = sum(int(v.get("conceded", 0)) for v in _ps.values())
                if _conc != _opp_goals:
                    raise ValueError(f"Пропущенные у {_side}: распределено {_conc}, а соперник забил {_opp_goals}. "
                                     "Каждый пропущенный мяч записывается игроку, который был в воротах в этот момент.")
                if any(int(v.get("saves", 0)) < 0 or int(v.get("conceded", 0)) < 0 for v in _ps.values()):
                    raise ValueError("Сейвы и пропущенные не могут быть отрицательными")
        # замены из-за травм: игрок со статусом sub_for выходит вместо травмированного и НЕ входит в трио,
        # он может забивать/спасать в этом же матче — иначе в протоколе было бы больше 3 человек (проверка пройдена ниже)
        _subs_by_side = {}
        for _side, _ps in (("хозяев", home_player_stats), ("гостей", away_player_stats)):
            _subs = {pid: int(v["sub_for"]) for pid, v in _ps.items() if v.get("sub_for")}
            _inj = {pid for pid, v in _ps.items() if int(v.get("injured_matches", 0) or 0) > 0}
            for _pid, _for in _subs.items():
                if _pid == _for:
                    raise ValueError(f"У {_side}: игрок не может выйти на замену вместо самого себя")
                if _for not in _inj:
                    raise ValueError(f"У {_side}: замена вместо игрока {_for} — он не отмечен травмированным в этом матче")
                if _for in _subs:
                    raise ValueError(f"У {_side}: травмированный игрок не может быть одновременно заменяющим")
            if len(set(_subs.values())) != len(_subs.values()):
                raise ValueError(f"У {_side}: одного травмированного может заменить только один игрок")
            _subs_by_side[_side] = _subs
        # на поле — ровно трио: вратарь + авторы голов/передач/сейвов/пропущенных не могут быть больше трёх человек,
        # иначе четвёртый молча терял бы свои голы/пасы в статистике
        for _side, _assign, _keeper, _ps in (("хозяев", home_assign, home_keeper_id, home_player_stats),
                                             ("гостей", away_assign, away_keeper_id, away_player_stats)):
            _subids = set(_subs_by_side.get(_side, {}))
            _trio = {pid for pid, (_g, _a) in _assign.items() if _g or _a} - _subids
            _trio |= {pid for pid, v in _ps.items()
                      if (v.get("saves") or v.get("conceded") or v.get("injured_matches")) and pid not in _subids}
            if _keeper:
                _trio.add(_keeper)
            if len(_trio) > 3:
                raise ValueError(f"У команды {_side} получается больше 3 игроков: в матче Rematch на поле только трио "
                                 "(вратарь и ещё двое). Оставьте максимум трёх участников с голами/передачами/сейвами, включая вратаря.")
        winner_id = f["home_id"] if home_goals > away_goals else f["away_id"]
        if overtime:
            reg_h, reg_a = (home_goals - 1, away_goals) if winner_id == f["home_id"] else (home_goals, away_goals - 1)
        else:
            reg_h, reg_a = home_goals, away_goals
        def build_lineup(club_id, assign, keeper_id, pstats=None):
            views = {p.id: p for p in self.player_views(club_id)}
            _subs = {pid: int(v["sub_for"]) for pid, v in (pstats or {}).items() if v.get("sub_for")}
            chosen = []
            if keeper_id and keeper_id in views and keeper_id not in _subs: chosen.append(views[keeper_id])
            for pid in assign:
                if pid in views and pid not in _subs and views[pid] not in chosen: chosen.append(views[pid])
            for pid in (pstats or {}):
                if pid in views and pid not in _subs and views[pid] not in chosen: chosen.append(views[pid])
            for p in self.auto_lineup(club_id):
                if len(chosen) >= 3: break
                if p not in chosen: chosen.append(p)
            if len(chosen) < 3: raise ValueError("В клубе недостаточно доступных игроков для матча (нужно минимум 3)")
            subs = [views[pid] for pid in _subs if pid in views]
            return chosen[:3] + subs
        lh = build_lineup(f["home_id"], home_assign, home_keeper_id, home_player_stats)
        la = build_lineup(f["away_id"], away_assign, away_keeper_id, away_player_stats)
        res = MatchResult(f["home_id"], f["away_id"], home_goals, away_goals, reg_h, reg_a, bool(overtime), winner_id, seed=None)
        names = {}
        for p in lh + la: names[p.id] = p.name
        stats = {p.id: {"goals": 0, "assists": 0, "saves": 0, "conceded": 0, "shots": 0} for p in lh + la}
        minute = 5.0
        for cid, assign, is_home, keeper_id, saves in ((f["home_id"], home_assign, True, home_keeper_id, home_saves),
                                                       (f["away_id"], away_assign, False, away_keeper_id, away_saves)):
            for pid, (g, a) in assign.items():
                if pid in stats: stats[pid]["goals"] += g; stats[pid]["assists"] += a; stats[pid]["shots"] += g
            others = [p for p in (lh if is_home else la)]
            for pid, (g, _a) in assign.items():
                for _ in range(g):
                    golden = overtime and minute >= 4.0 and _ == g - 1 and cid == winner_id and abs(reg_h - reg_a) == 0
                    res.goals.append(GoalEvent(minute, cid, pid, names.get(pid, "?"), None, bool(golden)))
                    res.events.append({"minute": minute, "type": "goal", "team_id": cid, "player_id": pid,
                                         "player2_id": None, "text": f"{minute:.0f}' ГОЛ (ручной ввод): {names.get(pid,'?')}"})
                    minute += 18.0
            conceded = away_goals if is_home else home_goals
            _ps = home_player_stats if is_home else away_player_stats
            if _ps:
                for _pid, _v in _ps.items():
                    if _pid in stats:
                        stats[_pid]["saves"] += int(_v.get("saves", 0))
                        stats[_pid]["conceded"] += int(_v.get("conceded", 0))
                if keeper_id and keeper_id in stats:
                    res.keeper_log.append((0.0, cid, keeper_id))
            elif keeper_id and keeper_id in stats:
                stats[keeper_id]["conceded"] += conceded; stats[keeper_id]["saves"] += saves
                res.keeper_log.append((0.0, cid, keeper_id))
        res.player_stats = stats
        if overtime:
            res.events.append({"minute": 4.0, "type": "overtime", "team_id": None, "player_id": None,
                                 "player2_id": None, "text": "Основное время — ничья. Овертайм до золотого гола (ручной ввод)."})
        for _cid, _ps in ((f["home_id"], home_player_stats), (f["away_id"], away_player_stats)):
            for _pid, _v in _ps.items():
                _im = int(_v.get("injured_matches", 0) or 0)
                if _im > 0:
                    _diag = _v.get("injury_text") or ("Долговременная травма (LTIR)" if _im >= 30 else "Травма")
                    _dur = "до конца сезона (LTIR)" if _im >= 30 else f"пропустит {_im} матч(ей)"
                    res.events.append({"minute": 45.0, "type": "injury", "team_id": _cid, "player_id": _pid,
                                       "player2_id": None, "text": f"Травма: {names.get(_pid, '?')} — {_diag}; {_dur} (ручной ввод)"})
                if _v.get("sub_for"):
                    res.events.append({"minute": 45.0, "type": "sub", "team_id": _cid, "player_id": _pid,
                                       "player2_id": int(_v["sub_for"]),
                                       "text": f"Замена: {names.get(_pid, '?')} вышел вместо {names.get(int(_v['sub_for']), '?')} (травма)"})
        res.events.sort(key=lambda e: e["minute"])
        _all_subs = frozenset(pid for _sd in _subs_by_side.values() for pid in _sd)
        mid = self._persist_match(f["season_id"], fixture_id, res, "league", "regular", f["round"], lh, la, sub_ids=_all_subs)
        for _ps in (home_player_stats, away_player_stats):
            for _pid, _v in _ps.items():
                _im = int(_v.get("injured_matches", 0) or 0)
                if _im > 0:
                    _diag = _v.get("injury_text") or ""
                    if _im >= 30:
                        self.injure_player(_pid, matches=-1, note=_diag or "Долговременная травма (LTIR, по протоколу)")
                    else:
                        self.injure_player(_pid, matches=_im, note=_diag or "Травма (по протоколу матча)")
        self.c.commit()
        return mid


    # ---------- импорт истории ЗПЛР: сезоны 12 (завершён) и 13 (текущий момент) ----------
    def _warn(self, source, line_no, message):
        self.c.execute("INSERT INTO import_warnings(source_file,line_no,message) VALUES(?,?,?)", (source, line_no, message))

    def _club_by_name(self, name):
        from .history_import import resolve_club_name
        n = resolve_club_name(name)
        r = self.c.execute("SELECT id FROM clubs WHERE name=? AND deleted_at IS NULL", (n,)).fetchone()
        if r: return r["id"]
        r = self.c.execute("SELECT id FROM clubs WHERE name LIKE ? AND deleted_at IS NULL LIMIT 1", (f"%{n}%",)).fetchone()
        return r["id"] if r else None

    def _external_match(self, season_id, home_id, away_id, hg, ag, overtime, stage, rnd, lineups_h, lineups_a, stats_map, note=""):
        from .simulator import MatchResult
        res = MatchResult(home_id, away_id, hg, ag, hg - (1 if overtime and hg > ag else 0),
                          ag - (1 if overtime and ag > hg else 0), bool(overtime),
                          home_id if hg > ag else away_id)
        res.player_stats = stats_map
        res.keeper_log = [(0.0, home_id, lineups_h[0].id), (0.0, away_id, lineups_a[0].id)]
        names = {p.id: p.name for p in lineups_h + lineups_a}
        minute = 6.0
        for pid, st in stats_map.items():
            for _ in range(st.get("goals", 0)):
                cid = next(p.club_id for p in lineups_h + lineups_a if p.id == pid)
                res.events.append({"minute": minute, "type": "goal", "team_id": cid, "player_id": pid,
                                     "player2_id": None, "text": f"{minute:.0f}' ГОЛ (исторический импорт): {names.get(pid,'?')}"})
                minute += 15.0
        return self._persist_match(season_id, None, res, "league" if stage == "regular" else "playoff", stage, rnd, lineups_h, lineups_a, external=True, auto_injuries=False)


    def _fix_season_numbers_12_13(self) -> bool:
        """Номера сезонов — как в файле пользователя: 12 (завершён) и 13 (текущий).
        Ранее ошибочно перенуметовывались в 6/7; базы с такой нумерацией возвращаем обратно.
        Мигрирует только импортированную пару сезонов, чужие сезоны 6/7 не трогает."""
        changed = False
        def migrate(old_row, new_number, new_name):
            nonlocal changed
            ex = self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=?",
                                (old_row["league_id"], new_number)).fetchone()
            if ex: return
            self.c.execute("UPDATE seasons SET number=?, name=? WHERE id=?",
                           (new_number, new_name, old_row["id"]))
            changed = True
        # 1) по старым именам импортированных сезонов («...в файле — сезон 12/13»)
        for old_n, new_n, new_name, marker in ((6, 12, "Сезон 12", "%сезон 12%"),
                                               (7, 13, "Сезон 13 (текущий)", "%сезон 13%")):
            for r in self.c.execute("SELECT * FROM seasons WHERE number=? AND name LIKE ?", (old_n, marker)).fetchall():
                migrate(r, new_n, new_name)
        # 2) запасной вариант: импортированная пара 6/7 (флаг импорта + старт с 29-го тура + офсеты/таблицы)
        if self.c.execute("SELECT value FROM settings WHERE key='history_12_13_imported'").fetchone():
            for old_n, new_n, new_name in ((6, 12, "Сезон 12"), (7, 13, "Сезон 13 (текущий)")):
                r = self.c.execute("SELECT * FROM seasons WHERE number=?", (old_n,)).fetchone()
                if not r: continue
                if old_n == 6:
                    ok = self.c.execute("SELECT COUNT(*) n FROM historical_tables WHERE season_id=?", (r["id"],)).fetchone()["n"] >= 40
                else:
                    ok = (self.season_start_round(r["id"]) == 29
                          or self.c.execute("SELECT COUNT(*) n FROM season_offsets WHERE season_id=?", (r["id"],)).fetchone()["n"] > 0)
                if ok: migrate(r, new_n, new_name)
        if changed:
            for old_t, new_t in (("Сезон 6 (в файле — сезон 12)", "Сезон 12"),
                                 ("Сезон 7 (в файле — сезон 13)", "Сезон 13"),
                                 ("Сезон 7 тур", "Сезон 13 тур"), ("Сезон 7:", "Сезон 13:")):
                self.c.execute("UPDATE import_warnings SET message=REPLACE(message, ?, ?) WHERE message LIKE '%Сезон 6%' OR message LIKE '%Сезон 7%'", (old_t, new_t))
            self.c.commit()
        return changed

    # ---------- миграция v2: история начинается с сезона 7, канонические составы ----------
    def _zplr_league(self):
        return self.c.execute("SELECT * FROM leagues WHERE kind='zplr' ORDER BY id LIMIT 1").fetchone() \
            or self.c.execute("SELECT * FROM leagues WHERE name LIKE '%ЗПЛР%' ORDER BY id LIMIT 1").fetchone()

    def _migrate_v3_divisions(self):
        """Каноническая группировка дивизионов/конференций из файлов пользователя (сезоны 12–13):
        Запад = A(Англия) B(Англия) C(Франция) D(Пиренеи); Восток = E(Рейн) F(Иберия) G(Апеннины) H(Тиррены).
        Базы, созданные старой группировкой по странам, переводятся автоматически; календарь сезона 13
        перестраивается только если регулярка ещё не игралась (иначе — только предупреждение)."""
        if self.c.execute("SELECT value FROM settings WHERE key='divisions_canon_v3'").fetchone():
            return
        league = self._zplr_league()
        if league is None:
            return
        from .seed import STRUCTURE
        lid = league["id"]
        cmap = {}
        for conf, letter, divname, _country, clubs in STRUCTURE:
            for (cname, *_r) in clubs:
                cmap[cname] = (conf, letter, divname)
        conf_ids = {}
        for conf, letter, divname, _c, _clubs in STRUCTURE:
            if conf not in conf_ids:
                row = self.c.execute("SELECT id FROM conferences WHERE league_id=? AND name=?", (lid, conf)).fetchone()
                if not row:
                    cur = self.c.execute("INSERT INTO conferences(league_id,name) VALUES(?,?)", (lid, conf))
                    row = {"id": cur.lastrowid}
                conf_ids[conf] = row["id"]
        div_by_letter = {}
        for conf, letter, divname, _c, _clubs in STRUCTURE:
            canon_name = f"Дивизион {letter} — «{divname}»"
            row = self.c.execute("SELECT * FROM divisions WHERE league_id=? AND letter=? ORDER BY id LIMIT 1", (lid, letter)).fetchone()
            if not row:
                cur = self.c.execute("INSERT INTO divisions(league_id,conference_id,name,letter) VALUES(?,?,?,?)",
                                     (lid, conf_ids[conf], canon_name, letter))
                div_by_letter[letter] = cur.lastrowid
            else:
                div_by_letter[letter] = row["id"]
                if row["name"] != canon_name:
                    self.c.execute("UPDATE divisions SET name=?, conference_id=? WHERE id=?", (canon_name, conf_ids[conf], row["id"]))
        changed = False
        for club in [dict(r) for r in self.c.execute("SELECT * FROM clubs WHERE deleted_at IS NULL")]:
            target = cmap.get(club["name"])
            if not target: continue
            conf, letter, _dn = target
            want_div, want_conf = div_by_letter[letter], conf_ids[conf]
            if club["division_id"] != want_div or club["conference_id"] != want_conf:
                self.c.execute("UPDATE clubs SET division_id=?, conference_id=? WHERE id=?", (want_div, want_conf, club["id"]))
                changed = True
            self.c.execute("UPDATE club_seasons SET division_id=?, conference_id=? WHERE club_id=?", (want_div, want_conf, club["id"]))
        self.c.commit()
        if changed:
            self._warn("миграция истории v3", None, "Группировка клубов по дивизионам/конференциям приведена к файлам пользователя "
                     "(ZPLR_S13_stats, сезон 13): Запад — A/B/C/D, Восток — E/F/G/H.")
        s13 = self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=13", (lid,)).fetchone()
        if s13 and changed:
            sid = s13["id"]
            regular = self.c.execute("SELECT COUNT(*) n FROM matches WHERE season_id=? AND stage='regular'", (sid,)).fetchone()["n"]
            if regular == 0:
                mids = [r["id"] for r in self.c.execute("SELECT id FROM matches WHERE season_id=? AND stage='historical'", (sid,))]
                for mid in mids:
                    for tbl in ("lineups", "player_match_stats", "match_events"):
                        self.c.execute(f"DELETE FROM {tbl} WHERE match_id=?", (mid,))
                    self.c.execute("DELETE FROM tie_matches WHERE match_id=?", (mid,))
                    self.c.execute("DELETE FROM matches WHERE id=?", (mid,))
                self.c.execute("DELETE FROM fixtures WHERE season_id=?", (sid,))
                self.c.commit()
                self.build_calendar(sid, "conference")
                self.c.execute("DELETE FROM settings WHERE key IN ('s13_files_imported','s13_files_imported_v2')")
                self.c.commit()
                self._warn("миграция истории v3", None, "Календарь сезона 13 перестроен по каноническим конференциям; "
                         "файлы ZPLR_S13/ZPLR_S13_stats будут внесены заново при следующем запуске импорта.")
                self._apply_bundled_s13_files()
            else:
                self._warn("миграция истории v3", None, "В сезоне 13 уже сыграны матчи регулярки по старой группировке — "
                         "календарь не перестраивался, чтобы не потерять результаты. Оставшиеся туры доиграются по старому календарю.")
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('divisions_canon_v3','1')")
        self.c.commit()

    def _migrate_v2(self, text: str | None = None):
        """Структура истории ЗПЛР: сезоны 7–11 (оболочки без выдуманных данных), 12 — полный импорт,
        13 — текущий. Убирает пустой автосозданный «Сезон 1», заменяет сид-составы каноническими."""
        try:
            self._fix_season_numbers_12_13()
        except Exception:
            pass
        league = self._zplr_league()
        if league is None:
            return
        lid = league["id"]
        # пустой автоматически созданный «Сезон 1» без сыгранных матчей — вон (история начинается с 7-го)
        s1 = self.c.execute("SELECT * FROM seasons WHERE league_id=? AND number=1", (lid,)).fetchone()
        if s1:
            played = self.c.execute("SELECT COUNT(*) n FROM matches WHERE season_id=?", (s1["id"],)).fetchone()["n"]
            hist = self.c.execute("SELECT COUNT(*) n FROM historical_tables WHERE season_id=?", (s1["id"],)).fetchone()["n"]
            ties = self.c.execute("SELECT COUNT(*) n FROM playoff_ties WHERE season_id=?", (s1["id"],)).fetchone()["n"]
            if not played and not hist and not ties:
                self.c.execute("DELETE FROM fixtures WHERE season_id=?", (s1["id"],))
                self.c.execute("DELETE FROM club_seasons WHERE season_id=?", (s1["id"],))
                self.c.execute("DELETE FROM seasons WHERE id=?", (s1["id"],))
                self._warn("миграция истории", None, "Удалён пустой автоматически созданный «Сезон 1»: история лиги начинается с сезона 7.")
        # оболочки сезонов 7–11 (завершённые); таблица сезона 7 вносится позже из файла (_import_zplr_season7)
        for n in (7, 8, 9, 10, 11):
            if not self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=?", (lid, n)).fetchone():
                sid = self.create_season(lid, n, f"Сезон {n}")
                self.c.execute("UPDATE seasons SET status='finished' WHERE id=?", (sid,))
        if not self.c.execute("SELECT value FROM settings WHERE key='shell_seasons_noted'").fetchone():
            self._warn("ЗПЛРвсяИстория.txt", 6825, "Сезон 7 внесён из файла истории (серия «РБ Лейпцига», туры 1–14; в файле подписана как сезон 1 — программная нумерация ведётся с 7): последний снимок (после тура 14) внесён как итоговая таблица сезона 7. "
                     "Сезоны 8–11 в файле отсутствуют: дамп переходит от сезона 7 сразу к сезону 12 (единственное упоминание 11-го — «Брайтон», 4-е место, 27 очков) — сезоны 8–11 остались оболочками без выдуманных данных. Полностью импортирован сезон 12, "
                     "сезон 13 продолжается с 29-го тура.")
            self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('shell_seasons_noted','1')")
        self.c.commit()
        try:
            self._migrate_v3_divisions()
        except Exception as e:
            self._warn("миграция истории v3", None, f"Не удалось применить каноническую группировку дивизионов: {e}")
            self.c.commit()
        # ПЛР и Кубок Чемпионов — вторая лига и кросс-лиговый турнир (свои файлы вшиты в программу)
        try:
            self._ensure_plr_and_lc()
        except Exception as e:
            self._warn("ПЛР/ЛЧ", None, f"Не удалось загрузить ПЛР и Кубок Чемпионов: {e}")
            self.c.commit()
        # канонические составы из файла пользователя вместо вымышленных сид-игроков
        if text and not self.c.execute("SELECT value FROM settings WHERE key='canon_squads_v2'").fetchone():
            self._apply_canon_squads(text)
            self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('canon_squads_v2','1')")
            self.c.commit()
        # файлы ZPLR_S13 / ZPLR_S13_stats, если пользователь положил их в data/
        try:
            self._apply_bundled_s13_files()
        except Exception as e:
            self._warn("ZPLR_S13", None, f"Импорт файлов S13 не удался: {e}")
            self.c.commit()
        # полная статистика «Сити» в сезоне 13 (файл истории) — приоритетнее цифр из ZPLR_S13_stats;
        # чинит уже созданные базы, где Ugly числился 28/57 вместо 35/79
        try:
            self._apply_city_s13_stats(text)
        except Exception as e:
            self._warn("ЗПЛРвсяИстория.txt", None, f"Не удалось внести полную статистику «Манчестер Сити» (сезон 13): {e}")
            self.c.commit()
        # канонические заявки сезона 13 обеих лиг из файлов пользователя (вшиты в программу)
        try:
            self._apply_zplr_s13_squads()
        except Exception as e:
            self._warn("13 сезон составы.txt", None, f"Заявки ЗПЛР сезона 13 не применены: {e}")
            self.c.commit()
        try:
            self._apply_plr_s13_squads()
        except Exception as e:
            self._warn("13 сезон составы ПЛР.txt", None, f"Заявки ПЛР сезона 13 не применены: {e}")
            self.c.commit()


    def _seed_fictional_keys(self):
        """Точное множество (клуб, имя, фамилия) игроков, созданных сидом (логика seed_zplr):
        объединение СТАРОЙ структуры (базы, созданные прежними версиями) и текущей."""
        from .seed import STRUCTURE, NAMES
        keys = set()
        for structure in (_OLD_SEED_STRUCTURE, STRUCTURE):
            for conf, letter, divname, country, clubs in structure:
                for ci, (cname, _color, _strength, club_country) in enumerate(clubs):
                    f2, l2 = NAMES.get(club_country or country, NAMES["Англия"])
                    for pi in range(6):
                        keys.add((cname, f2[(ci * 2 + pi) % len(f2)], l2[(ci * 3 + pi * 2) % len(l2)]))
        return keys

    def _remove_seed_fictional_players(self) -> int:
        keys = self._seed_fictional_keys()
        names = {r["id"]: r["name"] for r in self.c.execute("SELECT id,name FROM clubs")}
        ids = [p["id"] for p in self.c.execute("SELECT id,first_name,last_name,club_id FROM players")
               if (names.get(p["club_id"]), p["first_name"], p["last_name"]) in keys]
        for pid in ids:
            for tbl, col in (("player_match_stats", "player_id"), ("lineups", "player_id"),
                             ("player_stat_offsets", "player_id"), ("transfers", "player_id")):
                self.c.execute(f"DELETE FROM {tbl} WHERE {col}=?", (pid,))
            self.c.execute("DELETE FROM match_events WHERE player_id=? OR player2_id=?", (pid, pid))
            self.c.execute("DELETE FROM players WHERE id=?", (pid,))
        self.c.commit()
        return len(ids)

    @staticmethod
    def _split_full_name(full: str):
        s = full.replace("№11", "").strip(" «»\"")
        parts = s.split()
        if not parts: return "", ""
        if len(parts) == 1:
            return ("Иван" if parts[0].lower() == "ugly" else ""), parts[0]
        return " ".join(parts[:-1]), parts[-1]

    def _find_player_at(self, club_id, full_name: str):
        first, last = self._split_full_name(full_name)
        if not last: return None
        rows = self.c.execute("SELECT * FROM players WHERE club_id=? AND last_name=?", (club_id, last)).fetchall()
        for r in rows:
            if first and r["first_name"] and (r["first_name"].startswith(first[:3]) or first.startswith(r["first_name"][:3])):
                return r
        return rows[0] if (len(rows) == 1 and not first) else (rows[0] if rows and not first else None)

    def _ensure_canon_player(self, club_id: int, full_name: str, position: str) -> int | None:
        import zlib
        first, last = self._split_full_name(full_name)
        if not last or club_id is None: return None
        ex = self._find_player_at(club_id, full_name)
        if ex:
            if position and ex["position"] != position:
                self.c.execute("UPDATE players SET position=? WHERE id=?", (position, ex["id"]))
            return ex["id"]
        # игрок с такой фамилией у другого клуба (Ugly!) — не дублируем, решает вызывающий код
        from .seed import _attrs
        strength = self.club_strength(club_id)
        rng = random.Random(zlib.crc32(f"{club_id}:{full_name}".encode("utf-8")))
        pos = position or "Полузащитник"
        attrs = _attrs(rng, pos, strength)
        number = 11 if last.lower() == "ugly" else None
        if number is None:
            mx = self.c.execute("SELECT COALESCE(MAX(number),0) m FROM players WHERE club_id=?", (club_id,)).fetchone()["m"]
            number = int(mx or 0) + 1
        cur = self.c.execute(
            "INSERT INTO players(first_name,last_name,number,position,age,club_id,"
            "shooting,accuracy,passing,dribbling,speed,reaction,defense,goalkeeping,stamina) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (first or "Игрок", last, number, pos, rng.randint(20, 30), club_id,
             attrs["shooting"], attrs["accuracy"], attrs["passing"], attrs["dribbling"], attrs["speed"],
             attrs["reaction"], attrs["defense"], attrs["goalkeeping"], attrs["stamina"]))
        return cur.lastrowid

    def _apply_canon_squads(self, text: str):
        """Заменяет вымышленные сид-составы каноническими из файла пользователя:
        базовые составы (40 клубов), состав «Реала» сезона 12, топ-игроки сезона 12, состав «Сити» сезона 13."""
        from .history_import import (parse_canon_squads, parse_real_s12_stats, parse_s12_top_scorers,
                                     parse_s12_top_gks, parse_city_stats_table, resolve_club_name)
        lines = text.splitlines()
        self._remove_seed_fictional_players()
        city_id = self._club_by_name("Манчестер Сити")
        # Ugly по файлу: РБ Лейпциг (ранние сезоны) -> Реал (сезон 12) -> Манчестер Сити (сезон 13).
        # В актуальных составах он только в «Сити» — не плодим копии по трём клубам.
        ugly_row = self.c.execute("SELECT id,club_id FROM players WHERE last_name='Ugly'").fetchone()
        if ugly_row and city_id and ugly_row["club_id"] != city_id:
            self.c.execute("UPDATE players SET club_id=? WHERE id=?", (city_id, ugly_row["id"]))
        def put(club_name, full, pos):
            cid = self._club_by_name(resolve_club_name(club_name))
            if not cid: return
            _f, last = self._split_full_name(full)
            if last.lower() == "ugly" and cid != city_id: return
            self._ensure_canon_player(cid, full, pos)
        for club, plist in parse_canon_squads(lines).items():
            for full, pos in plist:
                put(club, full, pos)
        real_pos = {"Амато": "Вратарь", "Кокос": "Вратарь", "Гривз": "Защитник",
                    "Сорокин": "Полузащитник", "Молина": "Полузащитник", "Соколов": "Нападающий"}
        for r in parse_real_s12_stats(lines):
            _f, last = self._split_full_name(r["name"])
            put("Реал Мадрид", r["name"], real_pos.get(last, "Полузащитник"))
        for r in parse_s12_top_scorers(lines):
            if r["name"].replace(" №11", "").strip().lower() != "ugly":
                put(r["club"], r["name"], "Нападающий")
        for r in parse_s12_top_gks(lines):
            put(r["club"], r["name"], "Вратарь")
        city_role = {"Элдон Пирс": ("Вратарь", 1), "Брам Холлис": ("Защитник", 7), "Иван Ugly": ("Нападающий", 11),
                     "Марко Дзанетти": ("Полузащитник", 10), "Киллиан Ферран": ("Полузащитник", 8),
                     "Корри Вейн": ("Защитник", 5), "Рафаэль Дорн": ("Нападающий", 9), "Ренато Вальдес": ("Полузащитник", 20)}
        for st in parse_city_stats_table(lines):
            pos, num = city_role.get(st["name"], ("Полузащитник", 10))
            pid = self._ensure_canon_player(city_id, st["name"], pos)
            if pid: self.c.execute("UPDATE players SET number=? WHERE id=?", (num, pid))
        self.c.commit()

    def _apply_s12_player_offsets(self, text: str):
        """Офсеты статистики игроков сезона 12 из файла: «Реал» (полный состав) + топ-10 бомбардиров/вратарей."""
        if self.c.execute("SELECT value FROM settings WHERE key='s12_player_offsets'").fetchone():
            return
        from .history_import import parse_real_s12_stats, parse_s12_top_scorers, parse_s12_top_gks
        league = self._zplr_league()
        if league is None: return
        s12 = self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=12", (league["id"],)).fetchone()
        if s12 is None: return
        lines = text.splitlines()
        sid = s12["id"]
        def set_off(full, club_name, matches, goals, assists, saves, conceded):
            cid = self._club_by_name(club_name)
            if not cid: return
            _prow = self._find_player_at(cid, full)
            pid = _prow["id"] if _prow else None
            if pid is None and full.replace(" №11", "").strip().lower() == "ugly":
                r = self.c.execute("SELECT id FROM players WHERE last_name='Ugly'").fetchone()
                pid = r["id"] if r else None
            if pid is None:
                # игрок мог сменить клуб по заявке сезона 13 (напр., Роуэн: Сити в сезоне 12 -> Реал в сезоне 13) —
                # офсет прикрепляем тёзке по полному имени в той же лиге
                _f2, _l2 = self._split_full_name(full)
                if _l2:
                    _lg = {r["id"]: r["league_id"] for r in self.c.execute(
                        "SELECT c.id, d.league_id FROM clubs c LEFT JOIN divisions d ON d.id=c.division_id")}
                    _rows = [dict(r) for r in self.c.execute("SELECT * FROM players WHERE last_name=?", (_l2,))
                             if (r["first_name"] + " " + r["last_name"]).strip().lower() == full.strip().lower()
                             and (r["club_id"] is None or _lg.get(r["club_id"]) == league["id"])]
                    if _rows:
                        pid = _rows[0]["id"]
            if pid is None: return
            self.c.execute("INSERT OR REPLACE INTO player_stat_offsets(season_id,player_id,matches,goals,assists,saves,conceded,shots)"
                           " VALUES(?,?,?,?,?,?,?,0)", (sid, pid, matches, goals, assists, saves, conceded))
        for r in parse_real_s12_stats(lines):
            set_off(r["name"], "Реал Мадрид", r["matches"], r["goals"], r["assists"], r["saves"], r["conceded"])
        for r in parse_s12_top_scorers(lines):
            set_off(r["name"], r["club"], r["matches"], r["goals"], r["assists"], 0, 0)
        for r in parse_s12_top_gks(lines):
            set_off(r["name"], r["club"], r["matches"], 0, 0, r["saves"], r["conceded"])
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('s12_player_offsets','1')")
        self.c.commit()

    def _apply_city_s13_stats(self, text: str | None = None, force: bool = False):
        """Офсеты игроков «Манчестер Сити» в сезоне 13 — по ПОЛНОЙ таблице из файла истории
        («Общая статистика Манчестер Сити в сезоне 13», все турниры; у Ugly 35 матчей / 79 голов / 5 передач),
        а НЕ по ZPLR_S13_stats (там только лига после 28 туров: 28/57/3). Цифры остальных клубов из
        ZPLR_S13_stats не трогаются. Идемпотентно по флагу city_s13_stats_v1 (force — переприменить)."""
        if not force and self.c.execute("SELECT value FROM settings WHERE key='city_s13_stats_v1'").fetchone():
            return 0
        league = self._zplr_league()
        if league is None:
            return 0
        s13 = self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=13", (league["id"],)).fetchone()
        if s13 is None:
            return 0  # сезон 13 ещё не создан (свежая база до импорта истории) — флаг не ставим
        city_id = self._club_by_name("Манчестер Сити")
        if not city_id:
            return 0
        # канонические цифры со скрина пользователя / файла истории: имя -> (матчи, голы, передачи, сейвы, пропущено)
        full = {
            "Элдон Пирс": (18, 5, 16, 30, 23),
            "Брам Холлис": (10, 5, 7, 5, 5),
            "Иван Ugly": (35, 79, 5, 6, 0),
            "Марко Дзанетти": (17, 5, 18, 35, 24),
            "Киллиан Ферран": (10, 7, 9, 14, 4),
            "Корри Вейн": (10, 5, 3, 16, 9),
            "Рафаэль Дорн": (3, 0, 2, 0, 4),
            "Ренато Вальдес": (2, 1, 2, 3, 5),
        }
        if text is None:
            try:
                text = self.bundled_history_text()
            except Exception:
                text = None
        if text:
            try:
                from .history_import import parse_city_stats_table
                for st in parse_city_stats_table(text.splitlines()):
                    full[st["name"]] = (st["matches"], st["goals"], st["assists"], st["saves"], st["conceded"])
            except Exception:
                pass
        n = 0
        for name, (m, g, a, sv, cn) in full.items():
            prow = self._find_player_at(city_id, name)
            pid = prow["id"] if prow else None
            if pid is None and name.split()[-1] == "Ugly":
                r = self.c.execute("SELECT id FROM players WHERE last_name='Ugly'").fetchone()
                pid = r["id"] if r else None
            if pid is None:
                continue
            self.c.execute("INSERT OR REPLACE INTO player_stat_offsets(season_id,player_id,matches,goals,assists,saves,conceded,shots)"
                           " VALUES(?,?,?,?,?,?,?,0)", (s13["id"], pid, m, g, a, sv, cn))
            n += 1
        if n:
            self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('city_s13_stats_v1','1')")
            self._warn("ЗПЛРвсяИстория.txt", 7835, "Статистика игроков «Манчестер Сити» в сезоне 13 внесена по полной таблице "
                     "из файла истории (все турниры; Иван Ugly — 35 матчей / 79 голов / 5 передач) — она имеет приоритет над "
                     "цифрами только-лиги из ZPLR_S13_stats (28 матчей / 57 голов), которые остаются у остальных клубов.")
            self.c.commit()
        return n

    # ---------- файлы ZPLR_S13 (результаты всех матчей + статистика игроков/таблицы) ----------
    def bundled_s13_texts(self):
        import sys as _sys
        from pathlib import Path as _P
        bases = [_P(__file__).resolve().parent / "data", _P(__file__).resolve().parent.parent]
        if getattr(_sys, "frozen", False):
            bases.insert(0, _P(getattr(_sys, "_MEIPASS", ".")) / "rematch_manager" / "data")
        def find(names):
            for b in bases:
                for n in names:
                    p = b / n
                    if p.exists(): return p.read_text(encoding="utf-8", errors="ignore")
            return None
        res = find(["zplr_s13_results.txt", "ZPLR_S13.txt", "ZPLR_S13_results.txt"])
        stats = find(["zplr_s13_stats.txt", "ZPLR_S13_stats.txt"])
        return res, stats

    def _apply_bundled_s13_files(self):
        res, stats = self.bundled_s13_texts()
        if res is None and stats is None:
            return {"already": False, "missing": True}
        return self.import_s13_files(res, stats)

    def import_s13_files(self, results_text: str | None = None, stats_text: str | None = None,
                         source_name: str = "ZPLR_S13") -> dict:
        """Вносит результаты всех матчей сезона 13 (ZPLR_S13) и статистику игроков + актуальную
        таблицу (ZPLR_S13_stats). Идемпотентно (флаг s13_files_imported). Ничего не выдумывает:
        матчи без авторов голов сохраняются с текущими составами и нулевой статистикой игроков,
        статистика игроков и таблица берутся офсетами из файла статистики."""
        if self.c.execute("SELECT value FROM settings WHERE key='s13_files_imported_v2'").fetchone():
            return {"already": True}
        league = self._zplr_league()
        if league is None: raise ValueError("Лига ЗПЛР не найдена в базе")
        s13 = self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=13", (league["id"],)).fetchone()
        if s13 is None:
            # При первичной загрузке сезон 13 может ещё не существовать (порядок миграций внутри
            # ensure_bundled_history): файлы применятся следующим вызовом сразу после создания
            # сезона — в этом случае не шумим. Предупреждение — только для уже загруженной базы,
            # где отсутствие сезона 13 означало бы реальную проблему.
            if self.c.execute("SELECT value FROM settings WHERE key='history_12_13_imported'").fetchone():
                self._warn(source_name, None, "Сезон 13 не найден в базе — файлы S13 не применены.")
                self.c.commit()
            return {"missing_season": True}
        sid = s13["id"]
        summary = {"standings": 0, "players": 0, "matches": 0, "skipped": 0}
        if results_text and stats_text:
            from .history_import import parse_s13_stats as _pss
            _st = {r["team"]: r for r in _pss(stats_text.splitlines())["standings"]}
            _diff = 0
            for _r in _pss(results_text.splitlines())["standings"]:
                _o = _st.get(_r["team"])
                if _o and (_o["gf"] != _r["gf"] or _o["ga"] != _r["ga"]) and _o["points"] == _r["points"]:
                    _diff += 1
            if _diff:
                self._warn(source_name, None, f"Файлы S13 расходятся по забитым/пропущенным мячам у {_diff} клубов "
                         "(очки и В/ВО/ПО/П совпадают). В программу внесена таблица из ZPLR_S13_stats как актуальная; "
                         "таблица в ZPLR_S13.txt сохранена только в исходном файле.")
        if stats_text:
            from .history_import import parse_s13_stats
            parsed = parse_s13_stats(stats_text.splitlines())
            rows = parsed["standings"]
            if rows:
                _div_names = {r["letter"]: r["name"] for r in self.c.execute("SELECT letter,name FROM divisions WHERE league_id=?", (league["id"],))}
                self.c.execute("DELETE FROM historical_tables WHERE season_id=?", (sid,))
                self.c.execute("DELETE FROM season_offsets WHERE season_id=?", (sid,))
                for r in rows:
                    cid = self._club_by_name(r["team"])
                    if not cid:
                        self._warn(source_name, r["line"], f"S13 таблица: клуб не найден ({r['team']})"); continue
                    self.c.execute("INSERT OR REPLACE INTO season_offsets(season_id,club_id,played,w,wo,po,l,gf,ga)"
                                   " VALUES(?,?,?,?,?,?,?,?,?)",
                                   (sid, cid, r["played"], r["w"], r["wo"], r["po"], r["l"], r["gf"], r["ga"]))
                    _dn = r["div_name"] or _div_names.get(r["div_letter"], "")
                    self.c.execute("INSERT INTO historical_tables(season_id,div_letter,div_name,club_id,club_name,played,w,wo,po,l,gf,ga,points,source_note)"
                                   " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                   (sid, r["div_letter"], _dn, cid, r["team"], r["played"], r["w"], r["wo"],
                                    r["po"], r["l"], r["gf"], r["ga"], r["points"], f"Файл ZPLR_S13_stats, строка {r['line']}"))
                    summary["standings"] += 1
            for p in parsed["players"]:
                cid = self._club_by_name(p["club"])
                if not cid: continue
                pid = self._ensure_canon_player(cid, p["name"], p["position"] or "Полузащитник")
                if not pid: continue
                if p.get("rating"):
                    import zlib as _zl
                    from .seed import _attrs as _seed_attrs
                    _pr = self.c.execute("SELECT position FROM players WHERE id=?", (pid,)).fetchone()
                    _at = self._shift_attrs_to_overall(_pr["position"],
                                                       _seed_attrs(random.Random(_zl.crc32(f"rating:{pid}".encode("utf-8"))), _pr["position"], int(p["rating"])),
                                                       int(p["rating"]))
                    self.c.execute("UPDATE players SET " + ", ".join(f"{a}=?" for a in ATTRS) + " WHERE id=?",
                                   [_at[a] for a in ATTRS] + [pid])
                self.c.execute("INSERT OR REPLACE INTO player_stat_offsets(season_id,player_id,matches,goals,assists,saves,conceded,shots)"
                               " VALUES(?,?,?,?,?,?,?,0)",
                               (sid, pid, p["matches"], p["goals"], p["assists"], p["saves"], p["conceded"]))
                summary["players"] += 1
            if not rows and not parsed["players"]:
                self._warn(source_name, None, "В файле статистики S13 не распознано ни таблиц, ни статистики игроков — проверьте формат файла.")
            self._warn(source_name, None, f"Файлы S13 (статистика): таблиц внесено {summary['standings']}, игроков {summary['players']}. "
                                            "Составы в исторических матчах — текущие; статистика игроков — офсеты из файла (без дублей).")
        if results_text:
            from .history_import import parse_s13_results
            _parsed = parse_s13_results(results_text.splitlines())
            _rounds = sorted({m["round"] for m in _parsed if m.get("round")})
            _regular_played = self.c.execute("SELECT COUNT(*) n FROM matches WHERE season_id=? AND stage='regular'", (sid,)).fetchone()["n"]
            if _rounds and not _regular_played:
                # календарь этих туров — по файлу результатов (пары и хозяева как в источнике),
                # иначе программа расставляет пары по своему кругу и матчи цепляются не к своим турам
                _mids = [r["id"] for r in self.c.execute("SELECT id FROM matches WHERE season_id=? AND stage='historical'", (sid,))]
                for _mid in _mids:
                    for _tbl in ("lineups", "player_match_stats", "match_events"):
                        self.c.execute(f"DELETE FROM {_tbl} WHERE match_id=?", (_mid,))
                    self.c.execute("DELETE FROM tie_matches WHERE match_id=?", (_mid,))
                    self.c.execute("DELETE FROM matches WHERE id=?", (_mid,))
                self.c.execute("DELETE FROM fixtures WHERE season_id=? AND round IN (%s)" % ",".join("?" * len(_rounds)), (sid, *_rounds))
                _seen_pairs = set()
                for _m in _parsed:
                    if not _m.get("round"): continue
                    _h, _a = self._club_by_name(_m["home"]), self._club_by_name(_m["away"])
                    _key = (_m["round"], _h, _a)
                    if not _h or not _a or _key in _seen_pairs: continue
                    _seen_pairs.add(_key)
                    self.c.execute("INSERT OR IGNORE INTO fixtures(season_id,round,home_id,away_id,stage) VALUES(?,?,?,?, 'regular')",
                                   (sid, _m["round"], _h, _a))
                self.c.commit()
            for m in _parsed:
                hid, aid = self._club_by_name(m["home"]), self._club_by_name(m["away"])
                if not hid or not aid:
                    self._warn(source_name, m["line"], f"S13 результат: клуб не найден ({m['home']} / {m['away']})")
                    summary["skipped"] += 1; continue
                fx = None
                if m.get("round"):
                    fx = self.c.execute("SELECT * FROM fixtures WHERE season_id=? AND round=? AND ((home_id=? AND away_id=?) OR (home_id=? AND away_id=?))",
                                        (sid, m["round"], hid, aid, aid, hid)).fetchone()
                if fx is None:
                    fx = self.c.execute("SELECT * FROM fixtures WHERE season_id=? AND match_id IS NULL AND ((home_id=? AND away_id=?) OR (home_id=? AND away_id=?)) ORDER BY round LIMIT 1",
                                        (sid, hid, aid, aid, hid)).fetchone()
                if fx is not None and fx["match_id"] is not None:
                    summary["skipped"] += 1; continue
                lh, la = self.auto_lineup(hid), self.auto_lineup(aid)
                if len(lh) < 3 or len(la) < 3:
                    self._warn(source_name, m["line"], f"S13 результат: в составе клуба меньше 3 игроков ({m['home']} / {m['away']}) — матч пропущен.")
                    summary["skipped"] += 1; continue
                hg, ag = m["home_goals"], m["away_goals"]
                if fx is not None and fx["home_id"] != hid:
                    hg, ag = ag, hg
                stats0 = {p.id: {"goals": 0, "assists": 0, "saves": 0, "conceded": 0, "shots": 0} for p in lh + la}
                mid = self._external_match(sid, hid, aid, hg, ag, bool(m["overtime"]), "historical",
                                           fx["round"] if fx else m.get("round"), lh, la, stats0)
                if fx is not None:
                    self.c.execute("UPDATE fixtures SET match_id=? WHERE id=?", (mid, fx["id"]))
                summary["matches"] += 1
            self._warn(source_name, None, f"Файлы S13 (результаты): матчей внесено {summary['matches']}, пропущено {summary['skipped']}.")
        # полная статистика «Сити» из файла истории приоритетнее цифр лиги из ZPLR_S13_stats
        self._apply_city_s13_stats(force=True)
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('s13_files_imported','1')")
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('s13_files_imported_v2','1')")
        self.c.commit()
        return summary

    # ---------- развитие игроков, ИИ-клубы, новые игроки, межсезонье ----------
    def apply_development(self, player_ids, rng: random.Random | None = None):
        """Рост/деградация от игровой практики: молодые растут, ветераны слегка теряют форму."""
        from .ratings import develop
        rng = rng or random.Random()
        seen = set()
        for pid in player_ids:
            if pid in seen: continue
            seen.add(pid)
            p = self.c.execute("SELECT * FROM players WHERE id=?", (pid,)).fetchone()
            if p is None: continue
            age = p["age"] or 24
            growth = 0.35 if age <= 23 else 0.18 if age <= 27 else 0.05 if age <= 31 else -0.12 if age <= 34 else -0.3
            if rng.random() > 0.75: continue
            new = develop({a: p[a] for a in ATTRS}, growth)
            self.c.execute("UPDATE players SET " + ", ".join(f"{a}=?" for a in ATTRS) + " WHERE id=?",
                           [int(round(new[a])) for a in ATTRS] + [pid])
        self.c.commit()

    def generate_prospect(self, rng: random.Random, nationality: str | None = None, position: str | None = None) -> dict:
        """Новый игрок на рынок: национальность и позиция случайны, высокий рейтинг — очень редко."""
        from .seed import NAMES, EXTRA_NAMES, _attrs
        pools = {k: v for k, v in {**NAMES, **EXTRA_NAMES}.items() if "/" not in k}
        nat = nationality if nationality in pools else rng.choice(sorted(pools))
        firsts, lasts = pools[nat]
        pos = position or rng.choices(["Вратарь", "Защитник", "Полузащитник", "Нападающий"], weights=[12, 30, 33, 25])[0]
        roll = rng.random()
        target = rng.randint(55, 74) if roll < 0.72 else rng.randint(75, 84) if roll < 0.97 else rng.randint(85, 92)
        return {"first_name": rng.choice(firsts), "last_name": rng.choice(lasts), "position": pos,
                "age": rng.randint(16, 23) if roll >= 0.97 else rng.randint(17, 26),
                "number": rng.randint(1, 30), "nationality": nat, "target": target,
                "attrs": _attrs(rng, pos, target)}

    def _insert_prospect(self, data: dict, club_id) -> int:
        a = data["attrs"]
        cur = self.c.execute(
            "INSERT INTO players(first_name,last_name,number,position,age,club_id,"
            "shooting,accuracy,passing,dribbling,speed,reaction,defense,goalkeeping,stamina) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (data["first_name"], data["last_name"], data.get("number"), data["position"], data["age"], club_id,
             a["shooting"], a["accuracy"], a["passing"], a["dribbling"], a["speed"], a["reaction"],
             a["defense"], a["goalkeeping"], a["stamina"]))
        return cur.lastrowid

    def _overall_of(self, p: dict) -> int:
        return overall(p["position"], {a: p[a] for a in ATTRS})

    def _shift_attrs_to_overall(self, position: str, attrs: dict, target_ovr) -> dict:
        """Равномерно сдвигает все атрибуты, чтобы общий рейтинг игрока совпал с целевым
        OVR из файла (±0.5): веса позиции в сумме дают 1, поэтому сдвиг всех атрибутов
        на delta сдвигает рейтинг ровно на delta (пока атрибуты не упрутся в границы)."""
        if not target_ovr:
            return dict(attrs)
        from .ratings import clamp_attr as _clamp
        a = dict(attrs)
        for _ in range(5):
            delta = float(target_ovr) - overall(position, a)
            if abs(delta) < 0.45:
                break
            step = int(round(delta))
            if step == 0:
                step = 1 if delta > 0 else -1
            for k in ATTRS:
                if k in a:
                    a[k] = _clamp(a[k] + step)
        return a

    def ai_enabled(self) -> bool:
        r = self.c.execute("SELECT value FROM settings WHERE key='ai_enabled'").fetchone()
        return not (r and r["value"] == "0")

    def set_ai_enabled(self, on: bool):
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('ai_enabled',?)", ("1" if on else "0",))
        self.c.commit()

    def ai_manager_tick(self, seed: int | None = None) -> list[str]:
        """ИИ-клубы сами руководят собой В РАМКАХ правил лиги (потолок зарплат, макс. 8 без LTIR,
        минимум 2 вратаря): добор до 8 и до 2 вратарей свободными агентами/новичками, продажа
        только с заменой продавцу, выход новых игроков на рынок. Управляемый клуб ИИ не трогает."""
        import json as _json
        if not self.ai_enabled():
            return []
        rng = random.Random(seed) if seed is not None else random.Random()
        ctrl = self.controlled_club_id()
        clubs = [dict(r) for r in self.c.execute("SELECT * FROM clubs WHERE deleted_at IS NULL ORDER BY id")]
        names = {c["id"]: c["name"] for c in clubs}
        log: list[str] = []
        def try_sign(cid, want_pos=None):
            agents = [dict(r) for r in self.c.execute(
                "SELECT * FROM players WHERE club_id IS NULL AND available=1 ORDER BY id")]
            agents.sort(key=lambda p: (0 if want_pos and p["position"] == want_pos else 1, -self._overall_of(p)))
            for cand in agents[:5]:
                if want_pos and cand["position"] != want_pos and agents and agents[0]["position"] == want_pos:
                    continue
                try:
                    bonus = self.sign_free_agent(cid, cand["id"], years=rng.randint(2, 3),
                                                 note="ИИ: подписание свободного агента")
                except ValueError:
                    continue
                log.append(f"{names[cid]} подписал свободного агента {cand['first_name']} {cand['last_name']} "
                           f"({cand['position']}, рейтинг {self._overall_of(cand)}; подписной бонус ${bonus:,}).")
                return True
            return False
        def refill(cid):
            """Довести клуб до лимита 8 (без LTIR) и минимум 2 вратарей; полон потолок — дешевле/пропустить."""
            guard = 0
            while guard < 5:
                guard += 1
                cnt = self.squad_counts(cid)
                need_gk = cnt["gk_total"] < self.MIN_GK_NONLTIR
                if cnt["nonltir"] >= self.MAX_SQUAD_NONLTIR and not need_gk:
                    return
                if cnt["nonltir"] >= self.MAX_SQUAD_NONLTIR and need_gk:
                    # состав полон, но вратарей мало: отпускаем слабейшего полевого и берём вратаря
                    sq = [dict(r) for r in self.c.execute(
                        "SELECT * FROM players WHERE club_id=? AND is_ltir=0 AND position!='Вратарь'", (cid,))]
                    if not sq:
                        return
                    weak = min(sq, key=lambda q: (1 if "после долговременного" in (q.get("injury_text") or "") else 0, self._overall_of(q)))
                    try:
                        self.release_player(weak["id"], note="ИИ: освобождено место под вратаря (лимит 8)")
                    except ValueError:
                        return
                    log.append(f"{names[cid]} расторг контракт с {weak['first_name']} {weak['last_name']} (лимит 8, нужен вратарь).")
                    cnt = self.squad_counts(cid)
                want = "Вратарь" if need_gk else None
                if try_sign(cid, want):
                    continue
                _club = self.c.execute("SELECT country FROM clubs WHERE id=?", (cid,)).fetchone()
                data = self.generate_prospect(rng, nationality=_club["country"] if _club else None)
                if want_pos_needed(want, data):
                    data = self.generate_prospect(rng, nationality=_club["country"] if _club else None, position=want)
                _ov = overall(data["position"], data["attrs"])
                _sal = self.expected_salary(data["position"], _ov, cid)
                if self._rules_apply(cid):
                    _cap = self._salary_cap()
                    if _cap and self.club_payroll(cid) + _sal > _cap:
                        _sal = _cap - self.club_payroll(cid)
                        if _sal < 30000:
                            return
                pid = self._insert_prospect(data, cid)
                self.c.execute("UPDATE players SET salary=?, contract_years=2 WHERE id=?", (_sal, pid))
                self.c.execute("INSERT INTO transfers(player_id,from_club,to_club,note,created_at) VALUES(?,?,?,?,datetime('now'))",
                               (pid, None, cid, "ИИ: подписал новичка с рынка",))
                self.c.commit()
                log.append(f"{names[cid]} подписал новичка {data['first_name']} {data['last_name']} "
                           f"({data['nationality']}, {data['position']}, рейтинг {_ov}).")
        def want_pos_needed(want, data):
            return bool(want and data["position"] != want)
        for club in clubs:
            cid = club["id"]
            if cid == ctrl or not club.get("active", 1): continue
            refill(cid)
            # перебор состава: отпустить слабейшего, не уронив вратарей ниже минимума
            while self.squad_counts(cid)["nonltir"] > self.MAX_SQUAD_NONLTIR:
                cnt = self.squad_counts(cid)
                sq = [dict(r) for r in self.c.execute("SELECT * FROM players WHERE club_id=? AND is_ltir=0", (cid,))]
                cand = [q for q in sq if q["position"] != "Вратарь" or cnt["gk_total"] > self.MIN_GK_NONLTIR]
                if not cand:
                    break
                weak = min(cand, key=lambda q: (1 if "после долговременного" in (q.get("injury_text") or "") else 0, self._overall_of(q)))
                try:
                    self.release_player(weak["id"], note="ИИ: расторжение контракта (лишний игрок)")
                except ValueError:
                    break
                log.append(f"{names[cid]} расторг контракт с {weak['first_name']} {weak['last_name']} — игрок вышел на рынок.")
            # трансфер из другого ИИ-клуба: продавец обязан остаться в правилах и сразу добирает замену
            if rng.random() < 0.22:
                others = [c for c in clubs if c["id"] not in (cid, ctrl)]
                if others:
                    seller = rng.choice(others)
                    scnt = self.squad_counts(seller["id"])
                    if scnt["nonltir"] >= self.MAX_SQUAD_NONLTIR:
                        weak_ov = None
                        mine = self.squad_counts(cid)
                        ssq = [dict(r) for r in self.c.execute(
                            "SELECT * FROM players WHERE club_id=? AND is_ltir=0 ORDER BY id", (seller["id"],))]
                        mine_sq = self.c.execute("SELECT * FROM players WHERE club_id=?", (cid,)).fetchall()
                        weak_ov = min((self._overall_of(dict(q)) for q in mine_sq), default=0)
                        cands = sorted(ssq, key=lambda q: -self._overall_of(q))
                        for cand in cands[:3]:
                            if cand["position"] == "Вратарь" and scnt["gk_total"] <= self.MIN_GK_NONLTIR:
                                continue
                            price = self.player_price(cand["id"])
                            if self._overall_of(cand) >= weak_ov + 5 and self.club_budget(cid) >= price:
                                try:
                                    self.buy_player(cid, cand["id"], price=price,
                                                    note=f"ИИ-трансфер: {names[seller['id']]} -> {names[cid]}")
                                except ValueError:
                                    continue
                                log.append(f"Трансфер: {cand['first_name']} {cand['last_name']} перешёл из "
                                           f"«{names[seller['id']]}» в «{names[cid]}» за ${price:,}.")
                                refill(seller["id"])  # продавец добирает замену в рамках лимита
                                break
            # новый игрок на рынке (по ходу сезона пул свободных агентов поддерживается)
            _free_now = self.c.execute("SELECT COUNT(*) n FROM players WHERE club_id IS NULL").fetchone()["n"]
            if _free_now < 15 or rng.random() < 0.05:
                row = self.spawn_market_prospect(rng)
                log.append(f"На трансферном рынке появился свободный агент: {row['name']} "
                           f"({row.get('nationality')}, {row['position']}, рейтинг {row['overall']}).")
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('ai_last_log',?)",
                       (_json.dumps(log[-30:], ensure_ascii=False),))
        self.c.commit()
        return log

    def offseason(self, seed: int | None = None) -> dict:
        """Межсезонье: все игроки стареют на год, молодые растут, ветераны деградируют,
        часть возрастных завершает карьеру, на рынке появляются новички, сила клубов слегка
        выравнивается по средней силе состава."""
        rng = random.Random(seed) if seed is not None else random.Random()
        stats = {"aged": 0, "grown": 0, "declined": 0, "retired": 0, "new_agents": 0,
                 "contracts_expired": 0, "loans_returned": 0, "injuries_healed": 0, "ltir_to_injured": 0,
                 "roster_trimmed": 0}
        for p in [dict(r) for r in self.c.execute("SELECT * FROM players")]:
            age = (p["age"] or 24) + 1
            if age <= 23:
                deltas = {a: rng.randint(0, 2) for a in ATTRS}
            elif age <= 29:
                deltas = {a: rng.choice([-1, 0, 0, 1, 1]) for a in ATTRS}
            elif age <= 33:
                deltas = {a: rng.choice([-2, -1, 0, 0]) for a in ATTRS}
            else:
                deltas = {a: rng.choice([-3, -2, -1, -1, 0]) for a in ATTRS}
            total = sum(deltas.values())
            if total > 0: stats["grown"] += 1
            elif total < 0: stats["declined"] += 1
            retired = age >= 38 and rng.random() < 0.45
            club_id = None if retired else p["club_id"]
            avail = 0 if retired else p["available"]
            if retired: stats["retired"] += 1
            # конечные травмы в межсезонье заживают; долговременная LTIR (-1) переходит в список травмированных (6 матчей)
            _injm = p.get("injury_matches") or 0
            _inj_txt = p.get("injury_text") or ""
            _islt = p.get("is_ltir") or 0
            if _injm > 0 and club_id is not None and not retired:
                _injm, _inj_txt, _islt, avail = 0, "", 0, 1
                stats["injuries_healed"] += 1
            elif _injm == -1 and club_id is not None and not retired:
                # конец сезона: игрок из долговременного списка переходит в обычный список травмированных
                _injm, _inj_txt, _islt, avail = 6, "Травма (после долговременного списка)", 0, 0
                stats["ltir_to_injured"] += 1
            # контракты: срок уменьшается на сезон; истёкший (было 1) и аренда — свободный агент.
            # contract_years=0 без аренды — старая запись без срока (сид) — не трогаем.
            _years = p.get("contract_years") or 0
            _salary = p.get("salary") or 0
            _loan = p.get("on_loan") or 0
            if club_id is not None and _loan:
                club_id, _salary, _loan = None, 0, 0
                stats["loans_returned"] += 1
                self.c.execute("INSERT INTO transfers(player_id,from_club,to_club,note,created_at) VALUES(?,?,?,?,datetime('now'))",
                               (p["id"], p["club_id"], None, "Аренда завершилась — игрок вышел на рынок"))
            elif club_id is not None and _years == 1:
                club_id, _years, _salary = None, 0, 0
                stats["contracts_expired"] += 1
                self.c.execute("INSERT INTO transfers(player_id,from_club,to_club,note,created_at) VALUES(?,?,?,?,datetime('now'))",
                               (p["id"], p["club_id"], None, "Контракт истёк — игрок вышел на рынок"))
            elif _years > 1:
                _years -= 1
            self.c.execute("UPDATE players SET age=?, club_id=?, available=?, contract_years=?, salary=?, on_loan=?, is_ltir=?, injury_matches=?, injury_text=?, " +
                           ", ".join(f"{a}=?" for a in ATTRS) + " WHERE id=?",
                           [age, club_id, avail, _years, _salary, _loan, _islt, _injm, _inj_txt] + [max(1, min(99, p[a] + deltas[a])) for a in ATTRS] + [p["id"]])
            stats["aged"] += 1
        for _ in range(rng.randint(3, 7)):
            self.spawn_market_prospect(rng)
            stats["new_agents"] += 1
        for c in [dict(r) for r in self.c.execute("SELECT * FROM clubs WHERE deleted_at IS NULL")]:
            ovs = sorted((self._overall_of(dict(r)) for r in
                          self.c.execute("SELECT * FROM players WHERE club_id=?", (c["id"],))), reverse=True)[:5]
            if ovs:
                new_strength = int(round(0.7 * c["strength"] + 0.3 * (sum(ovs) / len(ovs))))
                self.c.execute("UPDATE clubs SET strength=? WHERE id=?", (max(50, min(99, new_strength)), c["id"]))
        # после возвратов из LTIR составы ИИ-клубов могут превысить лимит 8/потолок:
        # аккуратно отпускаем лишних (сначала травмированных) — у управляемого клуба не трогаем
        _ctrl = self.controlled_club_id()
        for c in [dict(r) for r in self.c.execute("SELECT * FROM clubs WHERE deleted_at IS NULL")]:
            if c["id"] == _ctrl or not self._rules_apply(c["id"]):
                continue
            _guard = 0
            while _guard < 15:
                _guard += 1
                _cnt = self.squad_counts(c["id"])
                _cap = self._salary_cap()
                _over_cap = bool(_cap and self.cap_payroll(c["id"]) > _cap)
                if _cnt["nonltir"] <= self.MAX_SQUAD_NONLTIR and not _over_cap:
                    break
                _rows = [dict(r) for r in self.c.execute("SELECT * FROM players WHERE club_id=?", (c["id"],))]
                _cand = [r for r in _rows if r["position"] != "Вратарь" or _cnt["gk_total"] > self.MIN_GK_NONLTIR]
                if not _cand:
                    break
                # приоритет подрезки: обычные травмированные -> вернувшиеся из LTIR -> здоровые
                _conv_txt = "после долговременного"
                _t1 = [r for r in _cand if (r.get("injury_matches") or 0) != 0 and _conv_txt not in (r.get("injury_text") or "")]
                _t2 = [r for r in _cand if (r.get("injury_matches") or 0) != 0 and _conv_txt in (r.get("injury_text") or "")]
                _healthy = [r for r in _cand if (r.get("injury_matches") or 0) == 0]
                _pool = _t1 or _healthy or _t2 or _cand
                _victim = max(_pool, key=lambda q: q.get("salary") or 0) if _over_cap else min(_pool, key=lambda q: self._overall_of(q))
                try:
                    self.release_player(_victim["id"], note="Межсезонье: лимит 8/потолок зарплат — игрок вышел на рынок")
                except ValueError:
                    break
                stats["roster_trimmed"] += 1
        # предсезонная активность ИИ: добор до 8 и до 2 вратарей после истечений/пенсий (управляемый клуб не трогает)
        try:
            self.ai_manager_tick(seed=seed)
        except Exception:
            pass
        # бюджеты нового сезона — от обновлённых ведомостей и престижа
        try:
            self._recompute_budgets()
        except Exception:
            pass
        self.c.commit()
        return stats

    def import_history_12_13(self, text: str, source_name: str = "ЗПЛРвсяИстория.txt") -> dict:
        """Импорт сезонов 12–13 из исторического файла. Идемпотентно (флаг в settings).
        Ничего не выдумывает: отсутствующие в файле данные помечаются предупреждениями."""
        from .history_import import (parse_final_tables_12, parse_playoff_results_12, clean_winner,
                                     parse_divA_after28, parse_city_stats_table, resolve_club_name)
        # номера сезонов — как в файле пользователя: 12 и 13 (без перенумеровки)
        self._fix_season_numbers_12_13()
        if self.c.execute("SELECT value FROM settings WHERE key='history_12_13_imported'").fetchone():
            return {"already": True, "seasons": "12/13"}
        league = self.c.execute("SELECT * FROM leagues WHERE kind='zplr' ORDER BY id LIMIT 1").fetchone() \
            or self.c.execute("SELECT * FROM leagues WHERE name LIKE '%ЗПЛР%' ORDER BY id LIMIT 1").fetchone()
        if league is None: raise ValueError("Лига ЗПЛР не найдена в базе")
        lid = league["id"]; lines = text.splitlines(); summary = {"warnings": 0}
        def warn(line_no, msg):
            self._warn(source_name, line_no, msg); summary["warnings"] += 1

        # --- сезон 12: завершён, итоговые таблицы + плей-офф ---
        s12 = self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=12", (lid,)).fetchone()
        if s12 is None:
            s12_id = self.create_season(lid, 12, "Сезон 12")
        else:
            s12_id = s12["id"]
        self.c.execute("UPDATE seasons SET status='finished' WHERE id=?", (s12_id,))
        final12 = parse_final_tables_12(lines)
        for row in final12:
            cid = self._club_by_name(row["team"])
            self.c.execute("INSERT INTO historical_tables(season_id,div_letter,div_name,club_id,club_name,played,w,wo,po,l,gf,ga,points,source_note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (s12_id, row["div_letter"], row["div_name"], cid, row["team"], row["played"], row["w"], row["wo"],
                            row["po"], row["l"], row["gf"], row["ga"], row["points"], f"Строка {row['line']} файла; в файле отмечено: «Реал» — точные данные, остальные — реалистичная симуляция того чата"))
        summary["season12_table_rows"] = len(final12)
        if not final12:
            warn(None, "Сезон 12: итоговые таблицы в файле не найдены")
        entries = parse_playoff_results_12(lines)
        stage_fmt = {"playin": "two_leg", "round16": "two_leg", "quarter": "two_leg", "semi": "best_of_3", "final": "single"}
        by_stage = {}
        for e in entries: by_stage.setdefault(e["stage"], []).append(e)
        # финал одной строкой: «Манчестер Сити 2:1 Бавария» + чемпион
        final_line = next((i for i, l in enumerate(lines) if "Чемпион ЗПЛР, сезон 12" in l), -1)
        imported_po = 0
        for stage, ents in by_stage.items():
            for idx_i, e in enumerate(ents):
                a_id, b_id = self._club_by_name(e["a"]), self._club_by_name(e["b"])
                if not a_id or not b_id:
                    warn(e["line"], f"Плей-офф сезона 12: клуб не найден ({e['a']} / {e['b']})"); continue
                wname = resolve_club_name(clean_winner(e.get("winner_raw"), e["a"], e["b"]) or "")
                winner_id = a_id if wname == resolve_club_name(e["a"]) else b_id if wname == resolve_club_name(e["b"]) else None
                cur = self.c.execute("INSERT INTO playoff_ties(season_id,stage,tie_index,team_a,team_b,winner_id,format) VALUES(?,?,?,?,?,?,?)",
                                     (s12_id, stage, idx_i, a_id, b_id, winner_id, stage_fmt[stage]))
                tie_id = cur.lastrowid
                for leg_i, (ga, gb) in enumerate(e["scores"], 1):
                    home_id, away_id = (a_id, b_id) if leg_i % 2 == 1 else (b_id, a_id)
                    hg, ag = (ga, gb) if leg_i % 2 == 1 else (gb, ga)
                    lh, la = self.auto_lineup(home_id), self.auto_lineup(away_id)
                    stats = {p.id: {"goals": 0, "assists": 0, "saves": 0, "conceded": 0, "shots": 0} for p in lh + la}
                    mid = self._external_match(s12_id, home_id, away_id, hg, ag, False, "playoff", 90 + leg_i, lh, la, stats)
                    self.c.execute("INSERT INTO tie_matches(tie_id,match_id,leg_no) VALUES(?,?,?)", (tie_id, mid, leg_i))
                    imported_po += 1
        if final_line > 0:
            city_id = self._club_by_name("Манчестер Сити"); bay_id = self._club_by_name("Бавария")
            if city_id and bay_id:
                cur = self.c.execute("INSERT INTO playoff_ties(season_id,stage,tie_index,team_a,team_b,winner_id,format) VALUES(?,?,?,?,?,?,?)",
                                     (s12_id, "final", 0, city_id, bay_id, city_id, "single"))
                tie_id = cur.lastrowid
                lh, la = self.auto_lineup(city_id), self.auto_lineup(bay_id)
                stats = {p.id: {"goals": 0, "assists": 0, "saves": 0, "conceded": 0, "shots": 0} for p in lh + la}
                mid = self._external_match(s12_id, city_id, bay_id, 2, 1, False, "playoff", 99, lh, la, stats)
                self.c.execute("INSERT INTO tie_matches(tie_id,match_id,leg_no) VALUES(?,?,1)", (tie_id, mid))
                imported_po += 1
        summary["season12_playoff_matches"] = imported_po
        warn(7043, "Сезон 12: в самом файле указано, что точные данные — только по «Реалу», остальные таблицы/результаты — реалистичная симуляция того чата. Импортировано как есть.")

        # --- сезон 13: текущий момент после 28 туров, старт с 29-го ---
        s13 = self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=13", (lid,)).fetchone()
        if s13 is None:
            s13_id = self.create_season(lid, 13, "Сезон 13 (текущий)")
            self.build_calendar(s13_id, "conference")
        else:
            s13_id = s13["id"]
            if not self.c.execute("SELECT 1 FROM fixtures WHERE season_id=? LIMIT 1", (s13_id,)).fetchone():
                self.build_calendar(s13_id, "conference")
        divA = parse_divA_after28(lines)
        for row in divA:
            cid = self._club_by_name(row["team"])
            if cid:
                self.c.execute("INSERT OR REPLACE INTO season_offsets(season_id,club_id,played,w,wo,po,l,gf,ga) VALUES(?,?,?,?,?,?,?,?,?)",
                               (s13_id, cid, row["played"], row["w"], row["wo"], row["po"], row["l"], row["gf"], row["ga"]))
                self.c.execute("INSERT INTO historical_tables(season_id,div_letter,div_name,club_id,club_name,played,w,wo,po,l,gf,ga,points,source_note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                               (s13_id, "A", "Альбион", cid, row["team"], row["played"], row["w"], row["wo"], row["po"], row["l"], row["gf"], row["ga"], row["points"], f"Строка {row['line']} файла (после 28 туров)"))
        summary["season13_divA_offsets"] = len(divA)
        if not divA:
            warn(None, "Сезон 13: таблица дивизиона A после 28 туров в файле не найдена")
        warn(7851, "Сезон 13: в файле истории есть таблица дивизиона A после 28 туров и матчи «Сити» в турах 27–28. Полные результаты всех матчей и статистика игроков сезона 13 вносятся из файлов ZPLR_S13/ZPLR_S13_stats, если они приложены к программе; без них дивизионы B–H продолжат сезон 13 с 29-го тура с нуля по играм программы.")
        # Сезон 7 вносится отдельным шагом _import_zplr_season7 (серия «Лейпцига» из этого же файла);
        # сезоны 8–11 в дампе отсутствуют (переход 7→12) — предупреждение об этом пишет тот шаг.
        # игроки «Сити» в сезоне 13 (состав из файла, incl. Ivan Ugly)
        city_id = self._club_by_name("Манчестер Сити")
        city_stats = parse_city_stats_table(lines)
        role_by_name = {"Элдон Пирс": ("Вратарь", 1), "Брам Холлис": ("Полузащитник", 7),
                        "Иван Ugly": ("Нападающий", 11), "Марко Дзанетти": ("Полузащитник", 10),
                        "Киллиан Ферран": ("Полузащитник", 8), "Корри Вейн": ("Защитник", 5),
                        "Рафаэль Дорн": ("Нападающий", 9), "Ренато Вальдес": ("Полузащитник", 20)}
        city_players = {}
        for st in city_stats:
            full = st["name"]; parts = full.split()
            last = parts[-1]; first = " ".join(parts[:-1])
            pos, num = role_by_name.get(full, ("Полузащитник", 10))
            ex = self.c.execute("SELECT id FROM players WHERE last_name=? AND first_name LIKE ? LIMIT 1", (last, f"{first[:3]}%")).fetchone()
            if ex:
                pid = ex["id"]
                self.c.execute("UPDATE players SET club_id=?, position=?, number=? WHERE id=?", (city_id, pos, num, pid))
            else:
                base = 82 if last == "Ugly" else 76
                attrs = {a: base for a in ATTRS}
                if last == "Ugly":
                    attrs.update({"shooting": 96, "accuracy": 93, "dribbling": 95, "speed": 92, "reaction": 94, "passing": 82, "defense": 38, "goalkeeping": 30, "stamina": 86})
                if pos == "Вратарь":
                    attrs.update({"goalkeeping": 88, "reaction": 88, "defense": 70, "shooting": 30})
                cur = self.c.execute("INSERT INTO players(first_name,last_name,number,position,age,club_id,shooting,accuracy,passing,dribbling,speed,reaction,defense,goalkeeping,stamina) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                     (first, last, num, pos, 28 if last == "Ugly" else 25, city_id, *[attrs[a] for a in ATTRS]))
                pid = cur.lastrowid
            city_players[full] = pid
            self.c.execute("INSERT OR REPLACE INTO player_stat_offsets(season_id,player_id,matches,goals,assists,saves,conceded,shots) VALUES(?,?,?,?,?,?,?,?)",
                           (s13_id, pid, st["matches"], st["goals"], st["assists"], st["saves"], st["conceded"], 0))
        summary["season13_city_players"] = len(city_players)
        # матчи «Сити» туров 27–28 как исторические (stage='historical', в офсеты уже входят — без дублей)
        def city_player_pid(short):
            for full, pid in city_players.items():
                if short in full or full.split()[-1] == short: return pid
            return None
        detailed = [
            # (тур, дом, гость, счёт, голы_хозяев_по_фамилии, голы_гостей, пасы_хозяев, пасы_гостей)
            (27, "Манчестер Сити", "Брайтон", (5, 2), {"Ugly": 4, "Дзанетти": 1}, {}, {"Дзанетти": 3, "Ферран": 2}, {}),
            (28, "Тоттенхэм", "Манчестер Сити", (2, 5), {}, {"Ugly": 5}, {}, {"Пирс": 2, "Вейн": 1}),
        ]
        for rnd, hname, aname, (hg, ag), hgl, agl, has, aas in detailed:
            hid, aid = self._club_by_name(hname), self._club_by_name(aname)
            fx = self.c.execute("SELECT * FROM fixtures WHERE season_id=? AND round=? AND ((home_id=? AND away_id=?) OR (home_id=? AND away_id=?))",
                                (s13_id, rnd, hid, aid, aid, hid)).fetchone()
            if fx is None:
                warn(None, f"Сезон 13 тур {rnd}: пара {hname}—{aname} из файла не совпала с календарём программы; сохранён исторический внешний матч.")
                lh0 = self.auto_lineup(hid); la0 = self.auto_lineup(aid)
                if hid == city_id or aid == city_id:
                    comp = ["Дзанетти", "Ферран", "Ugly"] if rnd == 27 else ["Пирс", "Вейн", "Ugly"]
                    views = {p.id: p for p in self.player_views(city_id)}
                    by_last = {p.name.split()[-1]: p for p in views.values()}
                    comp_views = [by_last[x] for x in comp if x in by_last]
                    if hid == city_id: lh0 = comp_views
                    else: la0 = comp_views
                stats0 = {p.id: {"goals": 0, "assists": 0, "saves": 0, "conceded": 0, "shots": 0} for p in lh0 + la0}
                for fam, cnt in list(hgl.items()) + list(agl.items()):
                    pid = city_player_pid(fam)
                    if pid in stats0 and pid is not None: stats0[pid]["goals"] += cnt; stats0[pid]["shots"] += cnt
                for fam, cnt in list(has.items()) + list(aas.items()):
                    pid = city_player_pid(fam)
                    if pid in stats0 and pid is not None: stats0[pid]["assists"] += cnt
                self._external_match(s13_id, hid, aid, hg, ag, False, "historical", rnd, lh0, la0, stats0)
                summary[f"season13_round{rnd}_imported"] = True
                continue
            if fx["home_id"] != hid:  # развернуть счёт под fixture
                hg, ag = ag, hg
                hgl, agl, has, aas = agl, hgl, aas, has
            lh = self.auto_lineup(fx["home_id"]); la = self.auto_lineup(fx["away_id"])
            # «Сити» — реальный состав из файла
            if fx["home_id"] == city_id or fx["away_id"] == city_id:
                comp = ["Дзанетти", "Ферран", "Ugly"] if rnd == 27 else ["Пирс", "Вейн", "Ugly"]
                views = {p.id: p for p in self.player_views(city_id)}
                by_last = {p.name.split()[-1]: p for p in views.values()}
                comp_views = [by_last[s] for s in comp if s in by_last]
                if fx["home_id"] == city_id: lh = comp_views
                else: la = comp_views
            stats = {p.id: {"goals": 0, "assists": 0, "saves": 0, "conceded": 0, "shots": 0} for p in lh + la}
            for fam, cnt in list(hgl.items()) + list(agl.items()):
                pid = city_player_pid(fam)
                if pid in stats and pid is not None: stats[pid]["goals"] += cnt; stats[pid]["shots"] += cnt
            for fam, cnt in list(has.items()) + list(aas.items()):
                pid = city_player_pid(fam)
                if pid in stats and pid is not None: stats[pid]["assists"] += cnt
            mid = self._external_match(s13_id, fx["home_id"], fx["away_id"], hg, ag, False, "historical", rnd, lh, la, stats)
            self.c.execute("UPDATE fixtures SET match_id=? WHERE id=?", (mid, fx["id"]))
            summary[f"season13_round{rnd}_imported"] = True
        self.set_season_start_round(s13_id, 29)
        if city_id: self.set_controlled_club(city_id)
        summary["season13_start_round"] = 29
        summary["controlled_club"] = "Манчестер Сити"
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('history_12_13_imported','1')")
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('last_season_id',?)", (str(s13_id),))
        self.c.commit()
        self._migrate_v2(text)
        self._apply_s12_player_offsets(text)
        return summary


    # ---------- подробный редактор лиги ----------
    def update_league(self, league_id: int, name: str | None = None, fmt: str | None = None, kind: str | None = None):
        if name is not None and not name.strip(): raise ValueError("Название лиги не может быть пустым")
        if name is not None: self.c.execute("UPDATE leagues SET name=? WHERE id=?", (name.strip(), league_id))
        if fmt is not None: self.c.execute("UPDATE leagues SET format=? WHERE id=?", (fmt, league_id))
        if kind is not None: self.c.execute("UPDATE leagues SET kind=? WHERE id=?", (kind, league_id))
        self.c.commit()

    def league_setting(self, league_id: int, key: str, default=""):
        r = self.c.execute("SELECT value FROM settings WHERE key=?", (f"league_{league_id}_{key}",)).fetchone()
        return r["value"] if r else default

    def set_league_setting(self, league_id: int, key: str, value: str):
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (f"league_{league_id}_{key}", str(value)))
        self.c.commit()

    def league_rules(self, league_id: int) -> dict:
        return {
            "pts_win": int(self.league_setting(league_id, "pts_win", "3") or 3),
            "pts_owin": int(self.league_setting(league_id, "pts_owin", "2") or 2),
            "pts_oloss": int(self.league_setting(league_id, "pts_oloss", "1") or 1),
            "fmt_playin": self.league_setting(league_id, "fmt_playin", "two_leg"),
            "fmt_round16": self.league_setting(league_id, "fmt_round16", "two_leg"),
            "fmt_quarter": self.league_setting(league_id, "fmt_quarter", "two_leg"),
            "fmt_semi": self.league_setting(league_id, "fmt_semi", "best_of_3"),
            "fmt_final": self.league_setting(league_id, "fmt_final", "single"),
        }

    def add_conference(self, league_id: int, name: str) -> int:
        cur = self.c.execute("INSERT INTO conferences(league_id,name) VALUES(?,?)", (league_id, name.strip()))
        self.c.commit(); return cur.lastrowid

    def rename_conference(self, conf_id: int, name: str):
        self.c.execute("UPDATE conferences SET name=? WHERE id=?", (name.strip(), conf_id)); self.c.commit()

    def delete_conference(self, conf_id: int):
        """Конференцию можно удалить только пустой (без дивизионов и клубов) — иначе сначала
        переместите дивизионы/клубы, чтобы не ломать структуру молча."""
        if self.c.execute("SELECT COUNT(*) n FROM divisions WHERE conference_id=?", (conf_id,)).fetchone()["n"]:
            raise ValueError("В конференции есть дивизионы — сначала переместите или удалите их")
        if self.c.execute("SELECT COUNT(*) n FROM clubs WHERE conference_id=? AND deleted_at IS NULL", (conf_id,)).fetchone()["n"]:
            raise ValueError("В конференции есть клубы — сначала переместите их (раздел «Клубы»)")
        self.c.execute("DELETE FROM conferences WHERE id=?", (conf_id,)); self.c.commit()

    def add_division(self, league_id: int, conference_id, name: str, letter: str = "") -> int:
        cur = self.c.execute("INSERT INTO divisions(league_id,conference_id,name,letter) VALUES(?,?,?,?)",
                             (league_id, conference_id, name.strip(), letter.strip()))
        self.c.commit(); return cur.lastrowid

    def rename_division(self, div_id: int, name: str, letter: str | None = None, conference_id="keep"):
        self.c.execute("UPDATE divisions SET name=? WHERE id=?", (name.strip(), div_id))
        if letter is not None: self.c.execute("UPDATE divisions SET letter=? WHERE id=?", (letter.strip(), div_id))
        if conference_id != "keep": self.c.execute("UPDATE divisions SET conference_id=? WHERE id=?", (conference_id, div_id))
        self.c.commit()

    def delete_division(self, div_id: int):
        if self.c.execute("SELECT COUNT(*) n FROM clubs WHERE division_id=? AND deleted_at IS NULL", (div_id,)).fetchone()["n"]:
            raise ValueError("В дивизионе есть клубы — сначала переместите их (раздел «Клубы»)")
        self.c.execute("DELETE FROM divisions WHERE id=?", (div_id,)); self.c.commit()

    def move_club(self, club_id: int, conference_id, division_id):
        """Перемещение клуба между дивизионами/конференциями. Исторические сезоны (finished)
        не трогаем — снапшот club_seasons у них сохраняется; активный сезон обновляем."""
        self.c.execute("UPDATE clubs SET conference_id=?, division_id=? WHERE id=?", (conference_id, division_id, club_id))
        self.c.execute("UPDATE club_seasons SET conference_id=?, division_id=? WHERE club_id=? AND season_id IN (SELECT id FROM seasons WHERE status='active')",
                       (conference_id, division_id, club_id))
        self.c.commit()

    def league_structure(self, league_id: int) -> list[dict]:
        out = []
        for conf in self.c.execute("SELECT * FROM conferences WHERE league_id=? ORDER BY name", (league_id,)):
            divs = []
            for d in self.c.execute("SELECT * FROM divisions WHERE conference_id=? ORDER BY letter", (conf["id"],)):
                clubs = [dict(r) for r in self.c.execute("SELECT id,name FROM clubs WHERE division_id=? AND deleted_at IS NULL ORDER BY name", (d["id"],))]
                divs.append({**dict(d), "clubs": clubs})
            orphan = [dict(r) for r in self.c.execute("SELECT id,name FROM clubs WHERE conference_id=? AND division_id IS NULL AND deleted_at IS NULL ORDER BY name", (conf["id"],))]
            out.append({**dict(conf), "divisions": divs, "clubs_no_division": orphan})
        return out

    def delete_season(self, season_id: int):
        """Удаление сезона со всеми его матчами/календарём (только с явным подтверждением в UI).
        Другие сезоны и история клубов не затрагиваются."""
        for t in ("match_events", "player_match_stats", "lineups"):
            self.c.execute(f"DELETE FROM {t} WHERE match_id IN (SELECT id FROM matches WHERE season_id=?)", (season_id,))
        for t in ("tie_matches",):
            self.c.execute(f"DELETE FROM {t} WHERE tie_id IN (SELECT id FROM playoff_ties WHERE season_id=?)", (season_id,))
        self.c.execute("DELETE FROM playoff_ties WHERE season_id=?", (season_id,))
        self.c.execute("DELETE FROM matches WHERE season_id=?", (season_id,))
        self.c.execute("DELETE FROM fixtures WHERE season_id=?", (season_id,))
        self.c.execute("DELETE FROM club_seasons WHERE season_id=?", (season_id,))
        self.c.execute("DELETE FROM season_offsets WHERE season_id=?", (season_id,))
        self.c.execute("DELETE FROM player_stat_offsets WHERE season_id=?", (season_id,))
        self.c.execute("DELETE FROM historical_tables WHERE season_id=?", (season_id,))
        self.c.execute("DELETE FROM settings WHERE key=?", (f"season_start_round_{season_id}",))
        self.c.execute("DELETE FROM seasons WHERE id=?", (season_id,))
        self.c.commit()


    def _bundled_squad_text(self, kind: str):
        import sys as _sys
        from pathlib import Path as _P
        names = (["zplr_s13_squads.txt", "13 сезон составы.txt"] if kind == "zplr"
                 else ["plr_s13_squads.txt", "13 сезон составы ПЛР.txt"])
        bases = [_P(__file__).resolve().parent / "data", _P(__file__).resolve().parent.parent]
        if getattr(_sys, "frozen", False):
            bases.insert(0, _P(getattr(_sys, "_MEIPASS", ".")) / "rematch_manager" / "data")
        for b in bases:
            for n in names:
                p = b / n
                if p.exists():
                    return p.read_text(encoding="utf-8", errors="ignore")
        return None

    def _apply_s13_squads(self, text, kind: str, order: str, flag: str, source_name: str):
        """Канонические заявки сезона 13 из файлов пользователя (версия 2 — сверка с файлами):
        составы приводятся к файлу поимённо, контракты (срок/зарплата/аренда/LTIR) вносятся
        как в файле, свободные агенты из файла выпускаются на рынок (club_id=NULL).
        Однофамильцы в разных клубах файла (Молина, Фалько, Дюваль, Баринов) — РАЗНЫЕ игроки:
        по совпадению полного имени между клубами никого не переводим (иначе статистика
        одноимённого игрока уезжала в чужой клуб). Игроки с историей не удаляются никогда."""
        if not text:
            return None
        if self.c.execute("SELECT value FROM settings WHERE key=?", (flag,)).fetchone():
            return None
        from .history_import import parse_s13_squads
        from .seed import _attrs as _seed_attrs
        import zlib as _zl
        from collections import defaultdict as _dd
        league = self._zplr_league() if kind == "zplr" else self._league_by_kind("plr")
        if league is None:
            return None
        lid = league["id"]
        parsed = parse_s13_squads(text.splitlines(), order)
        conf_ids = {}
        if kind == "plr":
            for cn in sorted(set(parsed["conf"].values())):
                row = self.c.execute("SELECT id FROM conferences WHERE league_id=? AND name=?", (lid, cn)).fetchone()
                conf_ids[cn] = row["id"] if row else self.c.execute(
                    "INSERT INTO conferences(league_id,name) VALUES(?,?)", (lid, cn)).lastrowid
        league_clubs = {r["name"].lower(): r["id"] for r in self.c.execute(
            "SELECT c.id, c.name FROM clubs c JOIN divisions d ON d.id=c.division_id WHERE d.league_id=? AND c.deleted_at IS NULL", (lid,))}
        s13row = self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=13", (lid,)).fetchone()
        s13_id = s13row["id"] if s13row else None
        # однофамильцы внутри файла: имя встречается в нескольких клубах
        name_clubs = _dd(set)
        for _cn, _pl in parsed["clubs"].items():
            for _r in _pl:
                name_clubs[_r["name"].lower()].add(_cn)
        multi_names = {n for n, cs in name_clubs.items() if len(cs) > 1}
        for n in sorted(multi_names):
            self._warn(source_name, None,
                       f"Заявка сезона 13: имя «{n.title()}» встречается в нескольких клубах файла "
                       f"({', '.join(sorted(name_clubs[n]))}) — внесены как разные одноимённые игроки (как в файле и в статистике).")
        claimed, ensured, file_club_ids = set(), set(), set()
        created = moved = matched = 0
        def _attrs_for(club_raw, rec):
            return _seed_attrs(random.Random(_zl.crc32(f"ovr:{club_raw}:{rec['name']}:{rec['ovr']}".encode("utf-8"))),
                               rec["position"], rec["ovr"])
        def _insert_player(cid, club_raw, rec):
            attrs = self._shift_attrs_to_overall(rec["position"], _attrs_for(club_raw, rec), rec["ovr"])
            num = (self.c.execute("SELECT COALESCE(MAX(number),0) m FROM players WHERE club_id=?", (cid,)).fetchone()["m"] or 0) + 1
            return self.c.execute(
                "INSERT INTO players(first_name,last_name,number,position,age,club_id,"
                "shooting,accuracy,passing,dribbling,speed,reaction,defense,goalkeeping,stamina,"
                "contract_years,salary,on_loan,is_ltir,available,injury_matches,injury_text)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (rec["_first"], rec["last_name"], num, rec["position"], rec["age"], cid,
                 *[attrs[a] for a in ATTRS], rec.get("contract_years", 0), rec.get("salary", 0),
                 rec.get("on_loan", 0), rec.get("is_ltir", 0),
                 0 if rec.get("is_ltir") else 1,
                 -1 if rec.get("is_ltir") else 0,
                 "Долговременная травма (LTIR)" if rec.get("is_ltir") else "")).lastrowid
        def _exact_rows(name):
            first, last = self._split_full_name(name)
            return [dict(r) for r in self.c.execute("SELECT * FROM players WHERE last_name=?", (last,)).fetchall()
                    if (r["first_name"] + " " + r["last_name"]).strip().lower() == name.lower()]
        def find_club(raw):
            key = raw.lower()
            if key in league_clubs:
                return league_clubs[key]
            if kind == "plr" and key + "-2" in league_clubs:
                return league_clubs[key + "-2"]
            return None
        for raw_name, plist in parsed["clubs"].items():
            cid = find_club(raw_name)
            if cid is None:
                if kind != "plr":
                    self._warn(source_name, None, f"Заявка сезона 13: клуб не найден ({raw_name}) — пропущен.")
                    continue
                disp = raw_name.title().replace("Диномо", "Динамо")
                strength = round(sum(r["ovr"] for r in plist) / len(plist)) if plist else 70
                conf_id = conf_ids.get(parsed["conf"].get(raw_name))
                cid = self.c.execute(
                    "INSERT INTO clubs(name,country,conference_id,division_id,strength,color,extra_color,budget,active)"
                    " VALUES(?,?,?,?,?,?,?,?,1)",
                    (disp, "Россия", conf_id,
                     self.c.execute("SELECT id FROM divisions WHERE league_id=? ORDER BY id LIMIT 1", (lid,)).fetchone()["id"],
                     strength, "#2563eb", "#f8fafc", max(200000, (strength - 55) * 40000))).lastrowid
                league_clubs[raw_name.lower()] = cid
                self._warn(source_name, None, f"Заявка сезона 13: добавлен клуб ПЛР «{disp}» (есть в файле заявок, не было в истории ПЛР).")
            file_club_ids.add(cid)
            if kind == "plr" and parsed["conf"].get(raw_name) in conf_ids:
                self.c.execute("UPDATE clubs SET conference_id=? WHERE id=?", (conf_ids[parsed["conf"][raw_name]], cid))
            for rec in plist:
                first, last = self._split_full_name(rec["name"])
                rec["_first"], rec["last_name"] = first, last
                pid, moved_from = None, None
                rows = _exact_rows(rec["name"])
                at_club = [r for r in rows if r["club_id"] == cid and r["id"] not in claimed]
                if at_club:
                    at_club.sort(key=lambda r: (0 if r["age"] == rec["age"] else 1, r["id"]))
                    pid = at_club[0]["id"]
                elif rec["name"].lower() not in multi_names:
                    _cleague = {r["id"]: r["league_id"] for r in self.c.execute(
                        "SELECT c.id, d.league_id FROM clubs c LEFT JOIN divisions d ON d.id=c.division_id")}
                    cand = [r for r in rows if r["id"] not in claimed
                            and (r["club_id"] is None or _cleague.get(r["club_id"]) in (None, lid))]
                    cand.sort(key=lambda r: (0 if (r["age"] == rec["age"] and r["position"] == rec["position"]) else 1, r["id"]))
                    if cand:
                        pid = cand[0]["id"]
                        if cand[0]["club_id"] != cid:
                            moved_from = cand[0]["club_id"]
                            self.c.execute("UPDATE players SET club_id=? WHERE id=?", (cid, pid))
                # однофамилец из нескольких клубов файла без игрока в этом клубе — создаём отдельного
                if pid:
                    _cur = self.c.execute("SELECT * FROM players WHERE id=?", (pid,)).fetchone()
                    _at = self._shift_attrs_to_overall(rec["position"], {a: _cur[a] for a in ATTRS}, rec["ovr"])
                    self.c.execute("UPDATE players SET position=?, age=?, available=?, contract_years=?, salary=?,"
                                   " on_loan=?, is_ltir=?, injury_matches=?, injury_text=?, "
                                   + ", ".join(f"{a}=?" for a in ATTRS) + " WHERE id=?",
                                   (rec["position"], rec["age"], 0 if rec.get("is_ltir") else 1,
                                    rec.get("contract_years", 0), rec.get("salary", 0),
                                    rec.get("on_loan", 0), rec.get("is_ltir", 0),
                                    -1 if rec.get("is_ltir") else 0,
                                    "Долговременная травма (LTIR)" if rec.get("is_ltir") else "",
                                    *[_at[a] for a in ATTRS], pid))
                    matched += 1
                    if moved_from:
                        moved += 1
                        self.c.execute("INSERT INTO transfers(player_id,from_club,to_club,season_id,note)"
                                       " VALUES(?,?,?,?,?)",
                                       (pid, moved_from, cid, s13_id, f"Заявка сезона 13 ({source_name})"))
                else:
                    pid = _insert_player(cid, raw_name, rec)
                    created += 1
                claimed.add(pid)
                ensured.add(pid)
        # свободные агенты из файла: выпускаем на рынок (если игрок числился в клубе — с записью о переходе)
        free_released = free_created = 0
        seen_free = set()
        for rec in parsed["free_agents"]:
            key = rec["name"].lower()
            if key in seen_free:
                continue
            seen_free.add(key)
            first, last = self._split_full_name(rec["name"])
            rec["_first"], rec["last_name"] = first, last
            rows = [r for r in _exact_rows(rec["name"]) if r["id"] not in claimed]
            if rows:
                rows.sort(key=lambda r: (0 if r["club_id"] is None else 1, r["id"]))
                pid = rows[0]["id"]
                if rows[0]["club_id"] is not None:
                    _at = self._shift_attrs_to_overall(rec["position"], {a: rows[0][a] for a in ATTRS}, rec["ovr"])
                    self.c.execute("UPDATE players SET club_id=NULL, contract_years=0, salary=0, on_loan=0,"
                                   " is_ltir=0, available=1, position=?, age=?, "
                                   + ", ".join(f"{a}=?" for a in ATTRS) + " WHERE id=?",
                                   (rec["position"], rec["age"], *[_at[a] for a in ATTRS], pid))
                    self.c.execute("INSERT INTO transfers(player_id,from_club,to_club,season_id,note)"
                                   " VALUES(?,?,?,?,?)",
                                   (pid, rows[0]["club_id"], None, s13_id,
                                    f"Свободный агент по файлу заявок сезона 13 ({source_name})"))
                    free_released += 1
                else:
                    _at = self._shift_attrs_to_overall(rec["position"], {a: rows[0][a] for a in ATTRS}, rec["ovr"])
                    self.c.execute("UPDATE players SET position=?, age=?, contract_years=0, salary=0, "
                                   + ", ".join(f"{a}=?" for a in ATTRS) + " WHERE id=?",
                                   (rec["position"], rec["age"], *[_at[a] for a in ATTRS], pid))
                claimed.add(pid)
            else:
                _insert_player(None, "Свободные агенты", rec)
                free_created += 1
        # чистка: в клубах из файла не должно быть выдуманных игроков без истории
        removed = 0
        club_names = {r["id"]: r["name"] for r in self.c.execute("SELECT id,name FROM clubs")}
        for cid in file_club_ids:
            for p in self.c.execute("SELECT * FROM players WHERE club_id=?", (cid,)).fetchall():
                if p["id"] in ensured:
                    continue
                if kind == "plr" and club_names.get(cid) == "ПТУ" and p["last_name"] in ("Бай", "Кокос"):
                    continue
                pid = p["id"]
                if self.c.execute("SELECT 1 FROM player_stat_offsets WHERE player_id=? UNION ALL "
                                  "SELECT 1 FROM player_match_stats WHERE player_id=? UNION ALL "
                                  "SELECT 1 FROM transfers WHERE player_id=? LIMIT 1", (pid, pid, pid)).fetchone():
                    continue
                self.c.execute("DELETE FROM players WHERE id=?", (pid,))
                removed += 1
        # лимит лиги: максимум 8 без LTIR — лишние вне файловой заявки уходят на рынок (не удаляются)
        trimmed = 0
        for cid in file_club_ids:
            while True:
                rows_now = [dict(r) for r in self.c.execute(
                    "SELECT * FROM players WHERE club_id=? AND is_ltir=0", (cid,))]
                if len(rows_now) <= self.MAX_SQUAD_NONLTIR:
                    break
                cand_now = [r for r in rows_now if r["id"] not in ensured]
                if not cand_now:
                    break
                cand_now.sort(key=lambda r: self._overall_of(r))
                victim = cand_now[0]
                self.c.execute("UPDATE players SET club_id=NULL, contract_years=0, salary=0, on_loan=0,"
                               " is_ltir=0, available=1, injury_matches=0, injury_text='' WHERE id=?", (victim["id"],))
                self.c.execute("INSERT INTO transfers(player_id,from_club,to_club,season_id,note)"
                               " VALUES(?,?,NULL,?,?)",
                               (victim["id"], cid, s13_id,
                                "Лимит 8 игроков: игрок вне заявки из файла — свободный агент"))
                trimmed += 1
        deactivated = []
        if kind == "plr":
            file_lowers = {k.lower() for k in parsed["clubs"]}
            for r in self.c.execute(
                    "SELECT c.id, c.name FROM clubs c JOIN divisions d ON d.id=c.division_id "
                    "WHERE d.league_id=? AND c.active=1 AND c.deleted_at IS NULL", (lid,)).fetchall():
                if r["name"].lower() not in file_lowers:
                    self.c.execute("UPDATE clubs SET active=0 WHERE id=?", (r["id"],))
                    deactivated.append(r["name"])
        # бюджеты клубов пересчитываются от зарплатных ведомостей (контракты) и престижа
        try:
            self._recompute_budgets()
        except Exception as e:
            self._warn(source_name, None, f"Бюджеты по контрактам не пересчитаны: {e}")
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (flag, "1"))
        self._warn(source_name, None,
                   f"Заявки сезона 13 применены ({'ЗПЛР' if kind == 'zplr' else 'ПЛР'}, сверка v3): клубов {len(file_club_ids)}, "
                   f"игроков по файлу {matched + created} (создано {created}, переехало по файлу {moved}), "
                   f"свободных агентов: выпущено на рынок {free_released}, создано {free_created}, "
                   f"контракты внесены по файлу, удалено выдуманных без истории {removed}, сверх лимита 8 на рынок {trimmed}"
                   + (f", в запас (active=0): {', '.join(deactivated)}" if deactivated else "") + ".")
        self.c.commit()
        return {"clubs": len(file_club_ids), "matched": matched, "created": created,
                "moved": moved, "removed": removed, "trimmed": trimmed, "deactivated": deactivated,
                "free_released": free_released, "free_created": free_created}

    def _apply_zplr_s13_squads(self):
        return self._apply_s13_squads(self._bundled_squad_text("zplr"), "zplr", "ovr_age",
                                       "zplr_s13_squads_v3", "13 сезон составы.txt")

    def _apply_plr_s13_squads(self):
        return self._apply_s13_squads(self._bundled_squad_text("plr"), "plr", "age_ovr",
                                       "plr_s13_squads_v3", "13 сезон составы ПЛР.txt")

    def _fix_s13_file_overalls(self) -> int:
        """Приводит атрибуты игроков к OVR из файлов заявок сезона 13 (ЗПЛР + ПЛР).

        Одноразовая починка баз, созданных до выравнивания атрибутов по OVR: трогает только
        игроков в исходном импортном состоянии (тот же клуб, позиция и зарплата, что в файле),
        поэтому прогресс пользователя (трансферы, новые контракты) не затрагивается.
        Флаг s13_ovr_attrs_v1."""
        if self.c.execute("SELECT value FROM settings WHERE key='s13_ovr_attrs_v1'").fetchone():
            return 0
        from .history_import import parse_s13_squads
        fixed = 0

        def _fix_one(row, rec):
            nonlocal fixed
            attrs = {a: row[a] for a in ATTRS}
            new = self._shift_attrs_to_overall(rec["position"], attrs, rec["ovr"])
            if any(new[a] != attrs[a] for a in ATTRS):
                self.c.execute("UPDATE players SET " + ", ".join(f"{a}=?" for a in ATTRS) + " WHERE id=?",
                               [new[a] for a in ATTRS] + [row["id"]])
                fixed += 1

        for kind, order in (("zplr", "ovr_age"), ("plr", "age_ovr")):
            text = self._bundled_squad_text(kind)
            if not text:
                continue
            league = self._zplr_league() if kind == "zplr" else self._league_by_kind("plr")
            if league is None:
                continue
            lid = league["id"]
            parsed = parse_s13_squads(text.splitlines(), order)
            lclubs = {r["name"].lower(): r["id"] for r in self.c.execute(
                "SELECT c.id, c.name FROM clubs c JOIN divisions d ON d.id=c.division_id "
                "WHERE d.league_id=? AND c.deleted_at IS NULL", (lid,))}

            def _find_club(raw, _kind=kind, _map=lclubs):
                k = raw.lower()
                if k in _map:
                    return _map[k]
                if _kind == "plr" and k + "-2" in _map:
                    return _map[k + "-2"]
                return None

            for raw_name, plist in parsed["clubs"].items():
                cid = _find_club(raw_name)
                if cid is None:
                    continue
                squad = [dict(r) for r in self.c.execute("SELECT * FROM players WHERE club_id=?", (cid,))]
                for rec in plist:
                    for row in squad:
                        full = ((row["first_name"] or "") + " " + (row["last_name"] or "")).strip()
                        if full.lower() != rec["name"].lower():
                            continue
                        if row["position"] != rec["position"] or row["salary"] != rec.get("salary", 0):
                            continue
                        _fix_one(row, rec)
                        break
            free_rows = [dict(r) for r in self.c.execute("SELECT * FROM players WHERE club_id IS NULL")]
            for rec in parsed["free_agents"]:
                for row in free_rows:
                    full = ((row["first_name"] or "") + " " + (row["last_name"] or "")).strip()
                    if full.lower() != rec["name"].lower():
                        continue
                    if row["position"] != rec["position"]:
                        continue
                    _fix_one(row, rec)
                    break
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('s13_ovr_attrs_v1','1')")
        self._warn("13 сезон составы (OVR)", None,
                   f"Атрибуты игроков приведены к OVR из файлов заявок сезона 13 (исправлено игроков: {fixed}).")
        self.c.commit()
        return fixed

    def _import_zplr_season7(self, text) -> int:
        """Сезон 7 ЗПЛР из файла истории: серия «РБ Лейпцига» (в файле подписана как сезон 1;
        пользователь вёл сезоны подряд без заголовков, программная нумерация — с 7).
        Вносится последний снимок серии — ZPLR_tables_round14 (после тура 14): финальной
        таблицы и плей-офф за сезон 7 в файле нет, дамп переходит сразу к сезону 12.
        Сезоны 8–11 в файле отсутствуют. Идемпотентно (флаг zplr_s7_from_file_v1)."""
        if self.c.execute("SELECT value FROM settings WHERE key='zplr_s7_from_file_v1'").fetchone():
            return 0
        league = self._zplr_league()
        if league is None or not text:
            return 0
        s7 = self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=7", (league["id"],)).fetchone()
        if s7 is None:
            return 0
        sid = s7["id"]
        lines = text.splitlines()
        start = next((i for i, l in enumerate(lines) if "ZPLR_tables_round14" in l), None)
        if start is None:
            self._warn("ЗПЛРвсяИстория.txt", None, "Сезон 7: снимок после тура 14 (ZPLR_tables_round14) в файле не найден — сезон 7 остался оболочкой.")
            self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('zplr_s7_from_file_v1','1')")
            self.c.commit()
            return 0
        end = next((i for i in range(start + 1, len(lines)) if "Комментарий тренера" in lines[i]), min(len(lines), start + 200))
        from .history_import import parse_s13_stats
        rows = parse_s13_stats(lines[start:end])["standings"]
        self.c.execute("DELETE FROM season_offsets WHERE season_id=?", (sid,))
        self.c.execute("DELETE FROM historical_tables WHERE season_id=?", (sid,))
        inserted = 0
        for r in rows:
            cid = self._club_by_name(r["team"])
            if not cid:
                continue
            self.c.execute("INSERT OR REPLACE INTO season_offsets(season_id,club_id,played,w,wo,po,l,gf,ga) VALUES(?,?,?,?,?,?,?,?,?)",
                           (sid, cid, r["played"], r["w"], r["wo"], r["po"], r["l"], r["gf"], r["ga"]))
            self.c.execute("INSERT INTO historical_tables(season_id,div_letter,div_name,club_id,club_name,played,w,wo,po,l,gf,ga,points,source_note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (sid, r["div_letter"], r["div_name"], cid, r["team"], r["played"], r["w"], r["wo"], r["po"], r["l"], r["gf"], r["ga"], r["points"],
                            f"Файл истории ЗПЛР, серия «Лейпцига» (программный сезон 7), снимок после тура 14, строка {start + r['line']}"))
            inserted += 1
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('zplr_s7_from_file_v1','1')")
        self._warn("ЗПЛРвсяИстория.txt", start + 1,
                   f"Сезон 7 ЗПЛР внесён из файла истории: серия «РБ Лейпцига» (туры 1–14; в файле подписана как сезон 1) — последний снимок (тур 14) внесён как итоговая таблица сезона 7 ({inserted} клубов). Плей-офф и чемпиона за сезон 7 в файле нет. Сезоны 8–11 в файле отсутствуют (дамп переходит 7→12) — остались оболочками.")
        self.c.commit()
        return inserted

    def _league_by_kind(self, kind: str):
        return self.c.execute("SELECT * FROM leagues WHERE kind=? ORDER BY id LIMIT 1", (kind,)).fetchone()

    def bundled_plr_text(self):
        import sys as _sys
        from pathlib import Path as _P
        candidates = [_P(__file__).resolve().parent / "data" / "plr_history.txt",
                      _P(__file__).resolve().parent.parent / "ПЛРс4сезона.txt"]
        if getattr(_sys, "frozen", False):
            candidates.insert(0, _P(getattr(_sys, "_MEIPASS", ".")) / "rematch_manager" / "data" / "plr_history.txt")
        for c in candidates:
            if c.exists():
                return c.read_text(encoding="utf-8", errors="ignore")
        return None

    def _ensure_plr_and_lc(self, text: str | None = None):
        """ПЛР (вторая лига) и Кубок Чемпионов (ЛЧ) — загружаются сами при первом запуске,
        как история ЗПЛР. Идемпотентно по флагу plr_lc_v1. Ничего не выдумывает:
        в файле ПЛР есть снапшоты после туров 1–5 и нарратив о чемпионах (ПТУ, затем Сибирь-2);
        составы ПЛР в файле не даны (кроме звёзд ПТУ) — клубы получают игровые составы,
        как стартовый сид ЗПЛР в ранних версиях."""
        if self.c.execute("SELECT value FROM settings WHERE key='plr_lc_v1'").fetchone():
            return False
        if text is None:
            text = self.bundled_plr_text()
        from .history_import import PLR_CLUBS_FROM_CALENDAR, parse_plr_snapshot_blocks, parse_lc_group_a12
        from .seed import POSSEQ, _attrs as _seed_attrs
        lines = text.splitlines() if text else []
        blocks = parse_plr_snapshot_blocks(lines) if lines else []
        # ---------- ПЛР: лига, конференция, один дивизион (20 клубов, одна таблица) ----------
        plr = self._league_by_kind("plr")
        if plr is None:
            cur = self.c.execute("INSERT INTO leagues(name,format,kind) VALUES(?,?,?)",
                                 ("ПЛР (Премьер Лига Рематча)", "single", "plr"))
            plr_id = cur.lastrowid
        else:
            plr_id = plr["id"]
        conf = self.c.execute("SELECT id FROM conferences WHERE league_id=? AND name='ПЛР'", (plr_id,)).fetchone()
        if not conf:
            conf_id = self.c.execute("INSERT INTO conferences(league_id,name) VALUES(?,?)", (plr_id, "ПЛР")).lastrowid
        else:
            conf_id = conf["id"]
        div = self.c.execute("SELECT id FROM divisions WHERE league_id=? AND letter='A'", (plr_id,)).fetchone()
        if not div:
            div_id = self.c.execute("INSERT INTO divisions(league_id,conference_id,name,letter) VALUES(?,?,?,?)",
                                    (plr_id, conf_id, "ПЛР — Премьер Лига Рематча", "A")).lastrowid
        else:
            div_id = div["id"]
        strength_by_team = {}
        if blocks:
            for rank, row in enumerate(blocks[-1]["rows"]):
                strength_by_team[row["team"]] = 86 - rank
        palette = ["#dc2626", "#2563eb", "#059669", "#d97706", "#7c3aed", "#db2777", "#0891b2", "#65a30d",
                   "#ea580c", "#4f46e5", "#0d9488", "#b45309", "#9333ea", "#be185d", "#0369a1", "#15803d",
                   "#a16207", "#6d28d9", "#e11d48", "#0284c7"]
        firsts = ["Иван", "Артём", "Сергей", "Дмитрий", "Александр", "Михаил", "Олег", "Никита", "Егор", "Павел", "Антон", "Григорий"]
        lasts = ["Волков", "Соколов", "Лебедев", "Козлов", "Новиков", "Морозов", "Петров", "Фёдоров", "Егоров", "Орлов", "Макаров", "Андреев"]
        rng = random.Random(1313)
        club_ids = {}
        for idx, name in enumerate(PLR_CLUBS_FROM_CALENDAR):
            strength = strength_by_team.get(name, 70)
            row = self.c.execute("SELECT id FROM clubs WHERE name=?", (name,)).fetchone()
            _drow = self.c.execute("SELECT league_id FROM divisions WHERE id=(SELECT division_id FROM clubs WHERE id=?)", (row["id"],)).fetchone() if row else None
            if row and (not _drow or _drow["league_id"] != plr_id):
                # имя уже занято клубом другой лиги (Арсенал есть и в ЗПЛР) — плр-версия под именем «Арсенал-2»
                alt = name + "-2"
                row2 = self.c.execute("SELECT id FROM clubs WHERE name=?", (alt,)).fetchone()
                if row2:
                    cid = row2["id"]; club_ids[name] = cid; continue
                cid = self.c.execute(
                    "INSERT INTO clubs(name,country,conference_id,division_id,strength,color,extra_color,budget,active)"
                    " VALUES(?,?,?,?,?,?,?,?,1)",
                    (alt, "Россия", conf_id, div_id, strength, palette[idx % len(palette)], "#f8fafc",
                     max(200000, (strength - 55) * 40000))).lastrowid
            elif row:
                cid = row["id"]
            else:
                cid = self.c.execute(
                    "INSERT INTO clubs(name,country,conference_id,division_id,strength,color,extra_color,budget,active)"
                    " VALUES(?,?,?,?,?,?,?,?,1)",
                    (name, "Россия", conf_id, div_id, strength, palette[idx % len(palette)], "#f8fafc",
                     max(200000, (strength - 55) * 40000))).lastrowid
            club_ids[name] = cid
            if not self.c.execute("SELECT 1 FROM players WHERE club_id=? LIMIT 1", (cid,)).fetchone():
                for pi, pos in enumerate(POSSEQ):
                    attrs = _seed_attrs(rng, pos, strength)
                    self.c.execute(
                        "INSERT INTO players(first_name,last_name,number,position,age,club_id,"
                        "shooting,accuracy,passing,dribbling,speed,reaction,defense,goalkeeping,stamina)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (firsts[(idx * 2 + pi) % len(firsts)], lasts[(idx * 3 + pi * 2) % len(lasts)],
                         pi + 1, pos, rng.randint(19, 30), cid, *[attrs[a] for a in ATTRS]))
        # звёзды ПТУ из файла (остальные составы в файле не приведены)
        ptu = club_ids.get("ПТУ")
        if ptu:
            for full, pos, num in (("Пожилой Кокос", "Вратарь", 1), ("Джордж Бай", "Нападающий", 9)):
                pid = self._ensure_canon_player(ptu, full, pos)
                if pid:
                    self.c.execute("UPDATE players SET number=? WHERE id=?", (num, pid))
        self.c.commit()
        # сезоны 7–11 — оболочки (в файле ПЛР их данных нет), 12–13 завершённые (см. предупреждения)
        for n in (7, 8, 9, 10, 11):
            if not self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=?", (plr_id, n)).fetchone():
                sid = self.create_season(plr_id, n, f"Сезон {n}")
                self.c.execute("UPDATE seasons SET status='finished' WHERE id=?", (sid,))
        def _plr_season(n):
            r = self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=?", (plr_id, n)).fetchone()
            if not r:
                sid = self.create_season(plr_id, n, f"Сезон {n}")
                self.c.execute("UPDATE seasons SET status='finished' WHERE id=?", (sid,))
                return sid
            return r["id"]
        def _champion_tie(sid, winner_name):
            wid = club_ids.get(winner_name)
            if wid and not self.c.execute("SELECT 1 FROM playoff_ties WHERE season_id=? AND stage='final'", (sid,)).fetchone():
                self.c.execute("INSERT INTO playoff_ties(season_id,stage,tie_index,team_a,team_b,winner_id,format)"
                               " VALUES(?,?,?,?,?,?,?)", (sid, "final", 0, wid, None, wid, "single"))
        s12 = _plr_season(12)
        _champion_tie(s12, "ПТУ")
        s13 = _plr_season(13)
        if blocks:
            last = blocks[-1]
            self.c.execute("DELETE FROM historical_tables WHERE season_id=?", (s13,))
            self.c.execute("DELETE FROM season_offsets WHERE season_id=?", (s13,))
            for r in last["rows"]:
                cid = club_ids.get(r["team"])
                if not cid:
                    continue
                self.c.execute("INSERT OR REPLACE INTO season_offsets(season_id,club_id,played,w,wo,po,l,gf,ga)"
                               " VALUES(?,?,?,?,?,?,?,?,?)",
                               (s13, cid, r["played"], r["w"], r["wo"], r["po"], r["l"], r["gf"], r["ga"]))
                self.c.execute("INSERT INTO historical_tables(season_id,div_letter,div_name,club_id,club_name,played,w,wo,po,l,gf,ga,points,source_note)"
                               " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                               (s13, "A", "ПЛР — Премьер Лига Рематча", cid, r["team"], r["played"], r["w"], r["wo"],
                                r["po"], r["l"], r["gf"], r["ga"], r["points"],
                                f"Снапшот ПЛР после {last['played']} туров из файла (строка {r['line']})"))
        _champion_tie(s13, "Сибирь-2")
        self._warn("ПЛРс4сезона.txt", 4, "ПЛР: в файле — нарратив сезона (в своей нумерации «сезон 4») со снапшотами таблицы после туров 1–5 и обсуждение итогов предыдущего сезона. В программе это сезоны 12–13 общей нумерации: чемпион 12-го — «ПТУ» (финал со «Спартой» по нарративу; по обсуждённой таблице регулярки 1-й «Ураган» (109), «ПТУ» 7-й — противоречие источника, помечено здесь), чемпион 13-го — «Сибирь-2» (финал файла). Итоговой таблицы сезона 13 в файле нет — внесён последний снапшот (после 5 туров). Сезоны 7–11 ПЛР — оболочки без выдуманных данных. Следующий сезон обе лиги начинают вместе — №14 (кнопка «Начать общий сезон» в Лигах).")
        self._warn("ПЛРс4сезона.txt", None, "Ugly в файле ПЛР — игрок «ПТУ», в файле ЗПЛР — «Реала» (сезон 12) и «Манчестер Сити» (сезон 13). В программе игрок один и числится за «Манчестер Сити»; дубликат в ПТУ не создаётся.")
        # ---------- Кубок Чемпионов (ЛЧ): лига, сезон 12, группа A ----------
        lc = self._league_by_kind("champions")
        if lc is None:
            lc_id = self.c.execute("INSERT INTO leagues(name,format,kind) VALUES(?,?,?)",
                                   ("Кубок Чемпионов (ЛЧ)", "division", "champions")).lastrowid
        else:
            lc_id = lc["id"]
        lconf = self.c.execute("SELECT id FROM conferences WHERE league_id=? AND name='Кубок Чемпионов'", (lc_id,)).fetchone()
        lconf_id = lconf["id"] if lconf else self.c.execute(
            "INSERT INTO conferences(league_id,name) VALUES(?,?)", (lc_id, "Кубок Чемпионов")).lastrowid
        group_ids = {}
        for letter in ("A", "B", "C", "D"):
            g = self.c.execute("SELECT id FROM divisions WHERE league_id=? AND letter=?", (lc_id, letter)).fetchone()
            group_ids[letter] = g["id"] if g else self.c.execute(
                "INSERT INTO divisions(league_id,conference_id,name,letter) VALUES(?,?,?,?)",
                (lc_id, lconf_id, f"Группа {letter}", letter)).lastrowid
        s12lc = self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=12", (lc_id,)).fetchone()
        if not s12lc:
            s12lc_id = self.create_season(lc_id, 12, "Кубок Чемпионов 12")
            self.c.execute("UPDATE seasons SET status='finished' WHERE id=?", (s12lc_id,))
            self.c.execute("DELETE FROM club_seasons WHERE season_id=?", (s12lc_id,))
            if not self.c.execute("SELECT 1 FROM clubs WHERE name='Ханойские Фениксы'").fetchone():
                # вне дивизионов лиг (только участник ЛЧ-12) — чтобы не попадал в счётчики/календарь ПЛР
                self.c.execute("INSERT INTO clubs(name,country,conference_id,division_id,strength,color,extra_color,budget,active)"
                               " VALUES(?,?,NULL,NULL,?,?,?,?,0)", ("Ханойские Фениксы", "Вьетнам", 72, "#ea580c", "#f8fafc", 400000))
                self.c.commit()
            by_lower = {r["name"].lower(): r["id"] for r in self.c.execute("SELECT id,name FROM clubs")}
            for nm in ("Манчестер Сити", "Реал Мадрид", "Ханойские Фениксы", "Сибирь-2"):
                cid = by_lower.get(nm.lower())
                if cid:
                    self.c.execute("INSERT OR IGNORE INTO club_seasons(season_id,club_id,conference_id,division_id)"
                                   " VALUES(?,?,?,?)", (s12lc_id, cid, lconf_id, group_ids["A"]))
            ztext = self.bundled_history_text()
            lc_rows = parse_lc_group_a12(ztext.splitlines())["md4"] if ztext else []
            if not lc_rows:  # запасные строки из файла (после MD4), если парсер не нашёл блок
                lc_rows = [
                    {"team": "Манчестер Сити", "played": 4, "w": 3, "wo": 0, "po": 0, "l": 1, "gf": 10, "ga": 5, "points": 9, "line": 6808},
                    {"team": "Реал Мадрид", "played": 4, "w": 2, "wo": 0, "po": 0, "l": 2, "gf": 13, "ga": 12, "points": 6, "line": 6809},
                    {"team": "Ханойские Фениксы", "played": 4, "w": 1, "wo": 0, "po": 0, "l": 3, "gf": 9, "ga": 13, "points": 3, "line": 6810},
                    {"team": "Сибирь-2", "played": 4, "w": 1, "wo": 0, "po": 0, "l": 3, "gf": 7, "ga": 9, "points": 3, "line": 6811},
                ]
            _actual_name = {r["id"]: r["name"] for r in self.c.execute("SELECT id,name FROM clubs")}
            for r in lc_rows:
                cid = by_lower.get(r["team"].lower())
                if not cid:
                    continue
                r = {**r, "team": _actual_name.get(cid, r["team"])}
                self.c.execute("INSERT INTO historical_tables(season_id,div_letter,div_name,club_id,club_name,played,w,wo,po,l,gf,ga,points,source_note)"
                               " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                               (s12lc_id, "A", "Группа A", cid, r["team"], r["played"], r["w"], r["wo"], r["po"],
                                r["l"], r["gf"], r["ga"], r["points"], "Кубок Чемпионов, сезон 12, группа A, после MD4 (файл истории)"))
            self._warn("ЗПЛРвсяИстория.txt", 6805, "Кубок Чемпионов (ЛЧ), сезон 12: в файле документирована только группа A (Манчестер Сити, Реал Мадрид — ЗПЛР; Ханойские Фениксы, Сибирь-2 — ПЛР) снапшотами после MD3–MD4; по финальному тексту «Реал» — 3-й в группе (9 очков, 6 матчей), вылет на групповом этапе. Победитель Кубка и остальные матчи плей-офф в файле не указаны — не выдумано. Квалификация ЛЧ «Реала» (2 матча) — соперник в файле не назван.")
        try:
            self._apply_plr_s13_squads()
        except Exception as e:
            self._warn("13 сезон составы ПЛР.txt", None, f"Заявки ПЛР сезона 13 не применены: {e}")
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('plr_lc_v1','1')")
        self.c.commit()
        return True

    def _ensure_lc13(self):
        """ЛЧ сезона 13 — текущий кубок в мире пользователя. В файле истории задокументирована
        только четвертьфинальная пара «Манчестер Сити» — «Ньюкасл» (ответный матч ещё впереди,
        строка 7810; счёт первого матча в файле отсутствует). Создаём сезон 13 с этой парой (два
        матча) и достраиваем остальные три пары 1/4 по модели ЛЧ от итогов сезона 12 — честно
        помечено предупреждением. Сезон играется до чемпиона через вкладку «Плей-офф»/«Вселенную»."""
        lc = self._league_by_kind("champions")
        if lc is None:
            return False
        if self.c.execute("SELECT 1 FROM seasons WHERE league_id=? AND number=13", (lc["id"],)).fetchone():
            return False
        city = self._club_by_name("Манчестер Сити"); newc = self._club_by_name("Ньюкасл")
        if not city or not newc:
            return False
        sid = self.create_season(lc["id"], 13, "Кубок Чемпионов 13")
        conf = self.c.execute("SELECT id FROM conferences WHERE league_id=? ORDER BY id LIMIT 1", (lc["id"],)).fetchone()
        conf_id = conf["id"] if conf else None
        zorder, porder = self._lc_participants(10)
        fill = []
        for cid in list(zorder) + list(porder):
            if cid not in (city, newc) and cid not in fill:
                fill.append(cid)
            if len(fill) >= 6:
                break
        pairs = [(city, newc)]
        f6 = fill[:6]
        for a, b in ((f6[0], f6[5]), (f6[1], f6[4]), (f6[2], f6[3])):
            if a and b:
                pairs.append((a, b))
        clubs13 = {city, newc}
        for a, b in pairs:
            clubs13.update((a, b))
        for cid in clubs13:
            self.c.execute("INSERT OR IGNORE INTO club_seasons(season_id,club_id,conference_id,division_id) VALUES(?,?,?,NULL)",
                           (sid, cid, conf_id))
        for i, (a, b) in enumerate(pairs):
            self.c.execute("INSERT INTO playoff_ties(season_id,stage,tie_index,team_a,team_b,format) VALUES(?,?,?,?,?,?)",
                           (sid, "quarter", i, a, b, "two_leg"))
        self.c.commit()
        self._warn("ЗПЛРвсяИстория.txt", 7810,
                   "Кубок Чемпионов, сезон 13: в файле задокументирована только четвертьфинальная пара «Манчестер Сити» — "
                   "«Ньюкасл» (ответный матч 1/4 ещё впереди; счёт первого матча в файле не указан — в программе пара "
                   "разыгрывается двумя матчами с нуля). Остальные три пары 1/4 в файле не названы — достроены моделью ЛЧ "
                   "по итогам завершённых сезонов 12 (порядок участников как в _lc_participants). Групповой этап ЛЧ-13 "
                   "в файле не описан — не выдумывался, сетка сразу с 1/4.")
        self.c.commit()
        return True

    def _lc_participants(self, limit: int = 10):
        """Порядок квалификации ЛЧ от лиги: чемпион последнего завершённого сезона первым,
        затем победители дивизионов (по очкам), вторые места, третьи и т.д.; добивка — по силе."""
        def picks_for(league):
            if league is None:
                return []
            lid = league["id"]
            ordered = []
            last = self.c.execute("SELECT id FROM seasons WHERE league_id=? AND status='finished' ORDER BY number DESC LIMIT 1", (lid,)).fetchone()
            if last:
                crow = self.c.execute("SELECT winner_id FROM playoff_ties WHERE season_id=? AND stage='final' AND winner_id IS NOT NULL", (last["id"],)).fetchone()
                if crow:
                    ordered.append(crow["winner_id"])
                try:
                    tabs = [t for t in self.division_tables(last["id"]).values() if t]
                    maxlen = max((len(t) for t in tabs), default=0)
                    for idx in range(maxlen):
                        cands = sorted((t[idx] for t in tabs if len(t) > idx),
                                       key=lambda r: (-r["points"], -r["gd"], -r["gf"]))
                        for r in cands:
                            if r["club_id"] not in ordered:
                                ordered.append(r["club_id"])
                except Exception:
                    pass
            rows = self.c.execute(
                "SELECT c.id FROM clubs c JOIN divisions d ON d.id=c.division_id "
                "WHERE d.league_id=? AND c.active=1 AND c.deleted_at IS NULL ORDER BY c.strength DESC", (lid,)).fetchall()
            for r in rows:
                if r["id"] not in ordered:
                    ordered.append(r["id"])
            return ordered[:limit]
        return picks_for(self._zplr_league()), picks_for(self._league_by_kind("plr"))

    def _lc_maybe_build_groups(self, season_id: int) -> bool:
        """После завершённой квалификации ЛЧ: победители + прямые участники -> 4 группы (корзины змейкой)
        и календарь группового этапа. Возвращает True, если группы только что построены."""
        if self.c.execute("SELECT 1 FROM fixtures WHERE season_id=?", (season_id,)).fetchone():
            return False
        ties = self.playoff_ties(season_id, "qualifying")
        if not ties or any(t["winner_id"] is None for t in ties):
            return False
        drow = self.c.execute("SELECT value FROM settings WHERE key=?", (f"lc_direct_{season_id}",)).fetchone()
        direct = json.loads(drow["value"]) if drow else []
        winners = [t["winner_id"] for t in sorted(ties, key=lambda t: t["tie_index"])]
        ordered = list(dict.fromkeys(direct + winners))[:16]
        if len(ordered) < 16:
            return False
        lc = self._league_by_kind("champions")
        groups = self.c.execute("SELECT id FROM divisions WHERE league_id=? ORDER BY letter", (lc["id"],)).fetchall()
        for gi, members in enumerate(po.distribute_lc_groups(ordered, len(groups))):
            for cid in members:
                self.c.execute("UPDATE club_seasons SET division_id=? WHERE season_id=? AND club_id=?",
                               (groups[gi]["id"], season_id, cid))
        self.c.commit()
        self.build_calendar(season_id, "division")
        return True

    def _create_champions_season(self, number: int) -> int:
        """Сезон Кубка Чемпионов по файлам: квалификация (2 матча — как у «Реала» в сезоне 12)
        → группы → 1/4. Прямо в группы: топ-6 каждой лиги (12 клубов, чемпионы первыми);
        7–10 места лиг — квалификация, 4 пары крест-накрест (ЗПЛР↔ПЛР), победители — в группы.
        Точные пороги прямого выхода в файле не названы (известна только квалификация «Реала») —
        модель зафиксирована предупреждением в импорте."""
        self._ensure_plr_and_lc()
        lc = self._league_by_kind("champions")
        sid = self.create_season(lc["id"], number, f"Кубок Чемпионов {number}")
        self.c.execute("DELETE FROM club_seasons WHERE season_id=?", (sid,))
        conf = self.c.execute("SELECT id FROM conferences WHERE league_id=? ORDER BY id LIMIT 1", (lc["id"],)).fetchone()
        conf_id = conf["id"] if conf else None
        z10, p10 = self._lc_participants(10)
        direct = []
        for i in range(min(6, len(z10), len(p10))):
            direct += [z10[i], p10[i]]
        qual_pairs = []
        for za, pa in ((6, 9), (7, 8)):
            if za < len(z10) and pa < len(p10):
                qual_pairs.append((z10[za], p10[pa]))
                qual_pairs.append((p10[za], z10[pa]))
        entrants = list(dict.fromkeys(direct + [c for pr in qual_pairs for c in pr]))
        for cid in entrants:
            self.c.execute("INSERT OR IGNORE INTO club_seasons(season_id,club_id,conference_id,division_id)"
                           " VALUES(?,?,?,NULL)", (sid, cid, conf_id))
        self.c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                       (f"lc_direct_{sid}", json.dumps(direct)))
        for i, (a, b) in enumerate(qual_pairs):
            self.c.execute("INSERT INTO playoff_ties(season_id,stage,tie_index,team_a,team_b,format)"
                           " VALUES(?,?,?,?,?,?)", (sid, "qualifying", i, a, b, "two_leg"))
        self._warn("Кубок Чемпионов (ЛЧ)", None,
                   f"ЛЧ, сезон {number}: модель по файлам — квалификация 2 матча (как у «Реала» в сезоне 12: "
                   "2 квал ЛЧ + 6 групповых, вылет 3-м местом) → группы по 4 командами (корзины змейкой, "
                   "прямые: топ-6 ЗПЛР и топ-6 ПЛР, чемпионы первыми) → 1-е и 2-е места групп напрямую в 1/4 "
                   "(3-е место вылетает: «Реал» сезон 12 — 3-й, 9 очков). Точные пороги прямого выхода/квалификации "
                   "в файле не указаны — применена прозрачная модель 6+6 прямых и 4 пары квалификации 7–10 мест крест-накрест.")
        self.c.commit()
        return sid

    def start_joint_season(self, number: int) -> dict:
        """Общий старт сезона №N: ЗПЛР + ПЛР + Кубок Чемпионов одновременно, с календарями.
        Существующие сезоны с этим номером не трогаются."""
        self._ensure_plr_and_lc()
        out = {"number": number}
        for key, league, fmt in (("zplr", self._zplr_league(), "conference"),
                                 ("plr", self._league_by_kind("plr"), "single")):
            if league is None:
                out[key] = None; out[key + "_created"] = False; continue
            ex = self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=?", (league["id"], number)).fetchone()
            if ex:
                out[key] = ex["id"]; out[key + "_created"] = False
            else:
                sid = self.create_season(league["id"], number, f"Сезон {number}")
                self.build_calendar(sid, fmt)
                out[key] = sid; out[key + "_created"] = True
        lc = self._league_by_kind("champions")
        exlc = self.c.execute("SELECT id FROM seasons WHERE league_id=? AND number=?", (lc["id"], number)).fetchone() if lc else None
        if exlc:
            out["champions"] = exlc["id"]; out["champions_created"] = False
        else:
            out["champions"] = self._create_champions_season(number)
            out["champions_created"] = True
        self.c.commit()
        return out

    def bundled_history_text(self) -> str | None:
        """Текст исторического файла из ресурсов программы (exe) или репозитория (dev)."""
        import sys as _sys
        from pathlib import Path as _P
        candidates = [_P(__file__).resolve().parent / "data" / "zplr_history.txt",
                      _P(__file__).resolve().parent.parent / "ЗПЛРвсяИстория.txt"]
        if getattr(_sys, "frozen", False):
            candidates.insert(0, _P(getattr(_sys, "_MEIPASS", ".")) / "rematch_manager" / "data" / "zplr_history.txt")
        for c in candidates:
            if c.exists():
                return c.read_text(encoding="utf-8", errors="ignore")
        return None

    def ensure_bundled_history(self) -> bool:
        """Автозагрузка истории при первом запуске: сезоны 12–13 уже «вшиты» в программу,
        пользователю ничего импортировать не нужно. Идемпотентно."""
        text = self.bundled_history_text()
        try:
            self._migrate_v2(text)
        except Exception:
            pass
        try:
            self._fix_s13_file_overalls()
        except Exception as e:
            self._warn("OVR из файлов заявок", None, f"Приведение атрибутов к OVR из файлов заявок не удалось: {e}")
            self.c.commit()
        try:
            self._import_zplr_season7(text)
        except Exception as e:
            self._warn("ЗПЛРвсяИстория.txt", None, f"Сезон 7 ЗПЛР из файла истории не внесён: {e}")
            self.c.commit()
        try:
            self._ensure_lc13()
        except Exception as e:
            self._warn("ЛЧ-13", None, f"Кубок Чемпионов 13 не создан: {e}")
            self.c.commit()
        if self.c.execute("SELECT value FROM settings WHERE key='history_12_13_imported'").fetchone():
            return False
        if not text:
            return False
        try:
            self.import_history_12_13(text, "zplr_history.txt (вшита в программу)")
            return True
        except Exception as e:
            self._warn("встроенная история", None, f"Автозагрузка истории не удалась: {e}")
            self.c.commit()
            return False

    def integrity(self) -> str:
        return check_integrity(self.c)
