"""SQLite-слой: схема, подключения, путь БД в %LOCALAPPDATA% (Windows) /
~/.local/share (Linux). Данные хранятся отдельно от EXE и не затираются обновлениями."""
from __future__ import annotations
import os, sqlite3, sys
from pathlib import Path

def default_data_dir() -> Path:
    override = os.environ.get("REMATCH_MANAGER_DATA_DIR")
    if override:
        return Path(override)
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path.home() / ".local" / "share"
    d = base / "RematchLeagueManager"
    d.mkdir(parents=True, exist_ok=True)
    return d

SCHEMA = """
CREATE TABLE IF NOT EXISTS leagues(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
 format TEXT NOT NULL DEFAULT 'conference', kind TEXT NOT NULL DEFAULT 'custom');
CREATE TABLE IF NOT EXISTS seasons(
 id INTEGER PRIMARY KEY AUTOINCREMENT, league_id INTEGER NOT NULL REFERENCES leagues(id),
 number INTEGER NOT NULL, name TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'active',
 UNIQUE(league_id, number));
CREATE TABLE IF NOT EXISTS conferences(
 id INTEGER PRIMARY KEY AUTOINCREMENT, league_id INTEGER NOT NULL REFERENCES leagues(id),
 name TEXT NOT NULL, UNIQUE(league_id, name));
CREATE TABLE IF NOT EXISTS divisions(
 id INTEGER PRIMARY KEY AUTOINCREMENT, league_id INTEGER NOT NULL REFERENCES leagues(id),
 conference_id INTEGER REFERENCES conferences(id), name TEXT NOT NULL, letter TEXT NOT NULL DEFAULT '',
 UNIQUE(league_id, name));
CREATE TABLE IF NOT EXISTS clubs(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
 country TEXT NOT NULL DEFAULT '', conference_id INTEGER REFERENCES conferences(id),
 division_id INTEGER REFERENCES divisions(id), strength INTEGER NOT NULL DEFAULT 70,
 color TEXT NOT NULL DEFAULT '#2563eb', extra_color TEXT NOT NULL DEFAULT '#f8fafc',
 logo_path TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1, deleted_at TEXT,
 budget INTEGER NOT NULL DEFAULT 0, prestige INTEGER NOT NULL DEFAULT 50);
CREATE TABLE IF NOT EXISTS players(
 id INTEGER PRIMARY KEY AUTOINCREMENT, first_name TEXT NOT NULL DEFAULT '',
 last_name TEXT NOT NULL DEFAULT '', number INTEGER,
 position TEXT NOT NULL DEFAULT 'Полузащитник', age INTEGER NOT NULL DEFAULT 24,
 club_id INTEGER REFERENCES clubs(id), available INTEGER NOT NULL DEFAULT 1,
 shooting INTEGER NOT NULL DEFAULT 60, accuracy INTEGER NOT NULL DEFAULT 60,
 passing INTEGER NOT NULL DEFAULT 60, dribbling INTEGER NOT NULL DEFAULT 60,
 speed INTEGER NOT NULL DEFAULT 60, reaction INTEGER NOT NULL DEFAULT 60,
 defense INTEGER NOT NULL DEFAULT 60, goalkeeping INTEGER NOT NULL DEFAULT 40,
 stamina INTEGER NOT NULL DEFAULT 60,
 contract_years INTEGER NOT NULL DEFAULT 0, salary INTEGER NOT NULL DEFAULT 0,
 on_loan INTEGER NOT NULL DEFAULT 0, is_ltir INTEGER NOT NULL DEFAULT 0,
 injury_matches INTEGER NOT NULL DEFAULT 0, injury_text TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS club_seasons(
 id INTEGER PRIMARY KEY AUTOINCREMENT, season_id INTEGER NOT NULL REFERENCES seasons(id),
 club_id INTEGER NOT NULL REFERENCES clubs(id), conference_id INTEGER, division_id INTEGER,
 UNIQUE(season_id, club_id));
CREATE TABLE IF NOT EXISTS fixtures(
 id INTEGER PRIMARY KEY AUTOINCREMENT, season_id INTEGER NOT NULL REFERENCES seasons(id),
 round INTEGER NOT NULL, home_id INTEGER NOT NULL REFERENCES clubs(id),
 away_id INTEGER NOT NULL REFERENCES clubs(id), conference_id INTEGER,
 stage TEXT NOT NULL DEFAULT 'regular', match_id INTEGER,
 UNIQUE(season_id, round, home_id, away_id));
CREATE TABLE IF NOT EXISTS matches(
 id INTEGER PRIMARY KEY AUTOINCREMENT, season_id INTEGER REFERENCES seasons(id),
 fixture_id INTEGER REFERENCES fixtures(id), home_id INTEGER NOT NULL, away_id INTEGER NOT NULL,
 home_goals INTEGER NOT NULL, away_goals INTEGER NOT NULL,
 regular_home INTEGER, regular_away INTEGER, overtime INTEGER NOT NULL DEFAULT 0,
 winner_id INTEGER, match_type TEXT NOT NULL DEFAULT 'league', stage TEXT NOT NULL DEFAULT 'regular',
 round INTEGER, seed INTEGER, external INTEGER NOT NULL DEFAULT 0, played_at TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS lineups(
 id INTEGER PRIMARY KEY AUTOINCREMENT, match_id INTEGER NOT NULL REFERENCES matches(id),
 player_id INTEGER NOT NULL, club_id INTEGER NOT NULL, role TEXT NOT NULL DEFAULT 'field',
 keeper_minute INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS match_events(
 id INTEGER PRIMARY KEY AUTOINCREMENT, match_id INTEGER NOT NULL REFERENCES matches(id),
 minute REAL NOT NULL DEFAULT 0, type TEXT NOT NULL, team_id INTEGER,
 player_id INTEGER, player2_id INTEGER, description TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS player_match_stats(
 id INTEGER PRIMARY KEY AUTOINCREMENT, match_id INTEGER NOT NULL REFERENCES matches(id),
 player_id INTEGER NOT NULL, club_id INTEGER NOT NULL,
 goals INTEGER NOT NULL DEFAULT 0, assists INTEGER NOT NULL DEFAULT 0,
 saves INTEGER NOT NULL DEFAULT 0, conceded INTEGER NOT NULL DEFAULT 0,
 shots INTEGER NOT NULL DEFAULT 0,
 UNIQUE(match_id, player_id));
CREATE TABLE IF NOT EXISTS playoff_ties(
 id INTEGER PRIMARY KEY AUTOINCREMENT, season_id INTEGER NOT NULL REFERENCES seasons(id),
 stage TEXT NOT NULL, tie_index INTEGER NOT NULL, team_a INTEGER, team_b INTEGER,
 winner_id INTEGER, format TEXT NOT NULL DEFAULT 'two_leg');
CREATE TABLE IF NOT EXISTS tie_matches(
 id INTEGER PRIMARY KEY AUTOINCREMENT, tie_id INTEGER NOT NULL REFERENCES playoff_ties(id),
 match_id INTEGER NOT NULL REFERENCES matches(id), leg_no INTEGER NOT NULL,
 UNIQUE(tie_id, leg_no));
CREATE TABLE IF NOT EXISTS transfers(
 id INTEGER PRIMARY KEY AUTOINCREMENT, player_id INTEGER NOT NULL, from_club INTEGER,
 to_club INTEGER, season_id INTEGER, note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS historical_snapshots(
 id INTEGER PRIMARY KEY AUTOINCREMENT, source_file TEXT NOT NULL, league_hint TEXT NOT NULL DEFAULT '',
 season_hint TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', content TEXT NOT NULL DEFAULT '',
 parsed_json TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS season_offsets(
 season_id INTEGER NOT NULL, club_id INTEGER NOT NULL,
 played INTEGER NOT NULL DEFAULT 0, w INTEGER NOT NULL DEFAULT 0, wo INTEGER NOT NULL DEFAULT 0,
 po INTEGER NOT NULL DEFAULT 0, l INTEGER NOT NULL DEFAULT 0, gf INTEGER NOT NULL DEFAULT 0,
 ga INTEGER NOT NULL DEFAULT 0, UNIQUE(season_id, club_id));
CREATE TABLE IF NOT EXISTS player_stat_offsets(
 season_id INTEGER NOT NULL, player_id INTEGER NOT NULL,
 matches INTEGER NOT NULL DEFAULT 0, goals INTEGER NOT NULL DEFAULT 0,
 assists INTEGER NOT NULL DEFAULT 0, saves INTEGER NOT NULL DEFAULT 0,
 conceded INTEGER NOT NULL DEFAULT 0, shots INTEGER NOT NULL DEFAULT 0,
 UNIQUE(season_id, player_id));
CREATE TABLE IF NOT EXISTS historical_tables(
 id INTEGER PRIMARY KEY AUTOINCREMENT, season_id INTEGER NOT NULL REFERENCES seasons(id),
 div_letter TEXT NOT NULL DEFAULT '', div_name TEXT NOT NULL DEFAULT '', club_id INTEGER,
 club_name TEXT NOT NULL DEFAULT '', played INTEGER NOT NULL DEFAULT 0, w INTEGER NOT NULL DEFAULT 0,
 wo INTEGER NOT NULL DEFAULT 0, po INTEGER NOT NULL DEFAULT 0, l INTEGER NOT NULL DEFAULT 0,
 gf INTEGER NOT NULL DEFAULT 0, ga INTEGER NOT NULL DEFAULT 0, points INTEGER NOT NULL DEFAULT 0,
 source_note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS import_warnings(
 id INTEGER PRIMARY KEY AUTOINCREMENT, source_file TEXT NOT NULL, line_no INTEGER,
 message TEXT NOT NULL, choice TEXT NOT NULL DEFAULT '');
"""

def _migrate(conn) -> None:
    cols = [r[1] for r in conn.execute("PRAGMA table_info(clubs)")]
    if "budget" not in cols:
        conn.execute("ALTER TABLE clubs ADD COLUMN budget INTEGER NOT NULL DEFAULT 0")
    conn.execute("UPDATE clubs SET budget = MAX(200000, (strength-55)*40000) WHERE budget=0 AND deleted_at IS NULL")
    # контракты игроков (срок/зарплата/аренда/LTIR) и престиж клубов — поля из файлов заявок сезона 13
    _pcols = [r[1] for r in conn.execute("PRAGMA table_info(players)")]
    for _col, _ty in (("contract_years", "INTEGER NOT NULL DEFAULT 0"), ("salary", "INTEGER NOT NULL DEFAULT 0"),
                      ("on_loan", "INTEGER NOT NULL DEFAULT 0"), ("is_ltir", "INTEGER NOT NULL DEFAULT 0"),
                      ("injury_matches", "INTEGER NOT NULL DEFAULT 0"), ("injury_text", "TEXT NOT NULL DEFAULT ''")):
        if _col not in _pcols:
            conn.execute(f"ALTER TABLE players ADD COLUMN {_col} {_ty}")
    if "prestige" not in cols:
        conn.execute("ALTER TABLE clubs ADD COLUMN prestige INTEGER NOT NULL DEFAULT 50")
    # исправление стран клубов смешанных дивизионов (D/F/G): у каждого клуба — своя реальная страна
    _COUNTRY_FIX = {
        "Вильярреал": "Испания", "Бетис": "Испания", "Валенсия": "Испания",
        "Наполи": "Италия", "Рома": "Италия", "Лацио": "Италия", "Аталанта": "Италия", "Фиорентина": "Италия",
        "Интер": "Италия", "Милан": "Италия", "Ювентус": "Италия",
        "ПСЖ": "Франция", "Марсель": "Франция",
        "Штутгарт": "Германия", "Боруссия Мёнхенгладбах": "Германия",
    }
    for _name, _country in _COUNTRY_FIX.items():
        conn.execute("UPDATE clubs SET country=? WHERE name=? AND country LIKE '%/%'", (_country, _name))
    conn.commit()

def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn

def check_integrity(conn) -> str:
    r = conn.execute("PRAGMA integrity_check").fetchone()
    return r[0] if r else "empty"
