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
        for club in self.c.execute("SELECT * FROM clubs WHERE active=1 AND deleted_at IS NULL").fetchall():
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
            for m in members: groups.setdefault(m["division_id"], []).append(m["club_id"])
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
    def _persist_match(self, season_id, fixture_id, result, mtype, stage, rnd, lineup_home, lineup_away, external=False):
        cur = self.c.execute(
            "INSERT INTO matches(season_id,fixture_id,home_id,away_id,home_goals,away_goals,regular_home,regular_away,"
            "overtime,winner_id,match_type,stage,round,seed,external,played_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (season_id, fixture_id, result.home_id, result.away_id, result.home_goals, result.away_goals,
             result.regular_home, result.regular_away, 1 if result.overtime else 0, result.winner_id,
             mtype, stage, rnd, result.seed, 1 if external else 0, datetime.now().isoformat(timespec="seconds")))
        mid = cur.lastrowid
        for lineup, cid in ((lineup_home, result.home_id), (lineup_away, result.away_id)):
            for p in lineup:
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
        if self.c.execute("SELECT COUNT(*) n FROM matches WHERE season_id=? AND stage='playoff'", (season_id,)).fetchone()["n"]:
            raise ValueError("Плей-офф уже начат — сначала сбросьте его матчи")
        tables = list(self.division_tables(season_id).values())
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
        playin_winners = [r["winner_id"] for r in self.c.execute(
            "SELECT winner_id FROM playoff_ties WHERE season_id=? AND stage='playin' AND winner_id IS NOT NULL ORDER BY tie_index", (season_id,))]
        tables = list(self.division_tables(season_id).values())
        if playin_winners and tables and not self.c.execute("SELECT 1 FROM playoff_ties WHERE season_id=? AND stage='round16'", (season_id,)).fetchone():
            direct = [t[0]["club_id"] for t in tables if t]
            pairs = po.make_round16(direct, playin_winners)
            league_id = self.c.execute("SELECT league_id FROM seasons WHERE id=?", (season_id,)).fetchone()["league_id"]
            r16fmt = self.league_rules(league_id)["fmt_round16"]
            for i, (a, b) in enumerate(pairs):
                self.c.execute("INSERT INTO playoff_ties(season_id,stage,tie_index,team_a,team_b,format) VALUES(?,?,?,?,?,?)",
                               (season_id, "round16", i, a, b, r16fmt)); created.append((a, b))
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
        if r: champ = r["winner_id"]
        return {"created": created, "champion": champ}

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
        budget = self.club_budget(buyer_id)
        if budget < price: raise ValueError(f"Не хватает бюджета: нужно ${price:,}, доступно ${budget:,}")
        self.c.execute("UPDATE clubs SET budget=budget-? WHERE id=?", (price, buyer_id))
        if seller_id:
            self.c.execute("UPDATE clubs SET budget=budget+? WHERE id=?", (price, seller_id))
        self.c.execute("UPDATE players SET club_id=? WHERE id=?", (buyer_id, player_id))
        self.c.execute("INSERT INTO transfers(player_id,from_club,to_club,season_id,note,created_at) VALUES(?,?,?,?,?,datetime('now'))",
                       (player_id, seller_id, buyer_id, None, f"{note}. Сумма: ${price:,}"))
        self.c.commit()
        return price

    def sell_player(self, player_id: int, buyer_id: int, price: int | None = None) -> int:
        return self.buy_player(buyer_id, player_id, price, note="Продажа игрока")

    def release_player(self, player_id: int, note: str = "Расторжение контракта"):
        p = self._player_row(player_id)
        self.c.execute("UPDATE players SET club_id=NULL WHERE id=?", (player_id,))
        self.c.execute("INSERT INTO transfers(player_id,from_club,to_club,season_id,note,created_at) VALUES(?,?,?,?,?,datetime('now'))",
                       (player_id, p["club_id"], None, None, note))
        self.c.commit()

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
                     home_saves: int = 0, away_saves: int = 0) -> int:
        """Ручной ввод результата официального матча (режим менеджера).

        assign: {player_id: (goals, assists)}. Суммы голов должны совпасть со счётом.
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
        winner_id = f["home_id"] if home_goals > away_goals else f["away_id"]
        if overtime:
            reg_h, reg_a = (home_goals - 1, away_goals) if winner_id == f["home_id"] else (home_goals, away_goals - 1)
        else:
            reg_h, reg_a = home_goals, away_goals
        def build_lineup(club_id, assign, keeper_id):
            views = {p.id: p for p in self.player_views(club_id)}
            chosen = []
            if keeper_id and keeper_id in views: chosen.append(views[keeper_id])
            for pid in assign:
                if pid in views and views[pid] not in chosen: chosen.append(views[pid])
            for p in self.auto_lineup(club_id):
                if len(chosen) >= 3: break
                if p not in chosen: chosen.append(p)
            if len(chosen) < 3: raise ValueError("В клубе недостаточно доступных игроков для матча (нужно минимум 3)")
            return chosen[:3]
        lh = build_lineup(f["home_id"], home_assign, home_keeper_id)
        la = build_lineup(f["away_id"], away_assign, away_keeper_id)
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
            if keeper_id and keeper_id in stats:
                stats[keeper_id]["conceded"] += conceded; stats[keeper_id]["saves"] += saves
                res.keeper_log.append((0.0, cid, keeper_id))
        res.player_stats = stats
        if overtime:
            res.events.append({"minute": 4.0, "type": "overtime", "team_id": None, "player_id": None,
                                 "player2_id": None, "text": "Основное время — ничья. Овертайм до золотого гола (ручной ввод)."})
        res.events.sort(key=lambda e: e["minute"])
        mid = self._persist_match(f["season_id"], fixture_id, res, "league", "regular", f["round"], lh, la)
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
        return self._persist_match(season_id, None, res, "league" if stage == "regular" else "playoff", stage, rnd, lineups_h, lineups_a, external=True)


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
        warn(7851, "Сезон 13: в файле есть только таблица дивизиона A после 28 туров и матчи «Сити» в турах 27–28. Таблицы B–H после 28 туров и результаты 1–26 туров в файле отсутствуют (в нём прямо указано: остальные результаты симулированы в другом чате) — не выдумано, помечено здесь. Дивизионы B–H в программе продолжат сезон 13 с 29-го тура с нуля по играм программы.")
        warn(None, "Сезоны 2–11: в предоставленном файле нет явных границ сезонов (есть старт сезона 1 и подробные туры без номеров сезонов, затем сразу сезон 12). Границы и итоги сезонов 7–11 из этого файла восстановить невозможно — ничего не выдумано. Если есть отдельные файлы таблиц по сезонам (в тексте упоминаются ZPLR_season12_tables_*.txt и т.п.), положите их в репозиторий — импортируем.")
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
        try:
            self._fix_season_numbers_12_13()
        except Exception:
            pass
        if self.c.execute("SELECT value FROM settings WHERE key='history_12_13_imported'").fetchone():
            return False
        text = self.bundled_history_text()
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
