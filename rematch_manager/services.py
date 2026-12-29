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
        rounds = [r[0] for r in self.c.execute(
            "SELECT DISTINCT round FROM fixtures WHERE season_id=? ORDER BY round", (season_id,))]
        total = 0
        for rnd in rounds[:max_tours] if max_tours else rounds:
            total += self.simulate_round(season_id, rnd, seed=random.Random(seed).randint(0, 2**31 - 1) if seed else None)
        return total

    def simulate_friendly(self, home_id: int, away_id: int, home3: list, away3: list, seed: int | None = None) -> int:
        res = simulate_match(home3, away3, self.club_strength(home_id), self.club_strength(away_id), seed=seed)
        mid = self._persist_match(None, None, res, "friendly", "friendly", None, home3, away3)
        self.c.commit()
        return mid

    def next_round(self, season_id: int) -> int | None:
        r = self.c.execute("SELECT MIN(round) r FROM fixtures WHERE season_id=? AND match_id IS NULL", (season_id,)).fetchone()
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
        for i, (a, b) in enumerate(seeded["playin"]):
            self.c.execute("INSERT INTO playoff_ties(season_id,stage,tie_index,team_a,team_b,format) VALUES(?,?,?,?,?,?)",
                           (season_id, "playin", i, a, b, "two_leg"))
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
            for i, (a, b) in enumerate(pairs):
                self.c.execute("INSERT INTO playoff_ties(season_id,stage,tie_index,team_a,team_b,format) VALUES(?,?,?,?,?,?)",
                               (season_id, "round16", i, a, b, "two_leg")); created.append((a, b))
            self.c.commit()
        order = ["round16", "quarter", "semi", "final"]
        fmts = {"round16": "two_leg", "quarter": "two_leg", "semi": "best_of_3", "final": "single"}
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

    def integrity(self) -> str:
        return check_integrity(self.c)
