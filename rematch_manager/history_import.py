"""Импорт исторических файлов (ПЛР / ЗПЛР). Принцип: ничего не выдумываем.
Парсятся только однозначно читаемые строки; всё неоднозначное -> предупреждения
в import_warnings + отчёт docs/HISTORICAL_REPORT.md."""
from __future__ import annotations
import re

# Строка результата: «Дом» 4:5 ОТ «Гость» / Дом 4 - 3 (ОТ) Гость / Дом 4:5 Гость
RESULT_RE = re.compile(
    r"(?:«|\"|'|ФК\s+)?([А-ЯA-Z][А-Яа-яA-Z\- ]{1,38}?)(?:»|\"|')?\s*(\d+)\s*(?:-|:)\s*(\d+)\s*(\(ОТ\)|ОТ)?\s*(?:«|\"|ФК\s+)?([А-ЯA-Z][А-Яа-яA-Z\- ]{1,38}?)(?:»|\"|,|\.|$)")
TABLE_ROW_RE = re.compile(
    r"^\s*\d+\s+(\S(?:.*?\S)?)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(-?\d+)\s+(-?\d+)\s+([+-]?\d+)\s+(\d+)\s*$")
DIV_RE = re.compile(r"Дивизион\s+([A-H])\s*[«\"]([^»\"]+)[»\"]")

PLR_CLUBS_FROM_CALENDAR = ["Торпедо", "Сибирь-2", "Рубин", "Авангард", "Заря", "Импульс",
    "Алмаз", "Олимп", "Шторм", "Спарта", "Локомотив-2", "Феникс", "Динамо-Сити",
    "Атлант", "Титан", "Сокол", "Арсенал", "Занит", "Ураган", "ПТУ"]

CONTRADICTIONS = [
 ("Формат регулярки ЗПЛР", "Ранняя версия регламента: только внутри дивизиона, 8 матчей/команду, 10 туров. "
   "Поздние сезоны (12–13): конференции, 38 матчей, 38 туров.", "Основной формат — конференционный 38 туров (по ТЗ); внутридивизионный доступен настройкой календаря."),
 ("Плей-офф: счёт серий", "В разных местах: 1/8 и 1/4 — два матча по сумме; иногда «победитель второго матча» при равной сумме; 1/2 — до 2 побед; финал 1 матч.", "Реализованы настраиваемые форматы серий; дефолт — по ТЗ (сумма двух матчей + решающий при равенстве)."),
 ("Клуб Ugly", "Ugly упоминается в РБ Лейпциг (див. E), Реале и Манчестер Сити — это переходы по сезонам, а не противоречие клуба.", "Игрок — сущность с переходами (transfers); в стартовом сиде не создаётся, добавляется пользователем."),
 ("Сезон 12: «Реал» во 2-м месте дивизиона D", "Итоговая статистика «Реала» включает матчи ЛЧ и квалификации ЛЧ сверх 38 матчей ЗПЛР.", "В матчах различаются stage/match_type; таблицы дивизионов считаются только по regular."),
 ("Таблицы после «27 туров»", "Подписи вида «все по 27 матчей в конференции» при том, что тур конференции ≠ матч команды в раннем формате (был отдых).", "В новом календаре каждая команда играет каждый тур; старые таблицы импортируются как снапшоты без пересчёта."),
 ("ПЛР против ЗПЛР", "Клубы ПЛР (ПТУ, Ураган, Алмаз...) иногда упоминаются в сюжетах ЗПЛР.", "Лиги строго разделены отдельными записями и сезонами; общего импорта в одну лигу нет."),
]

def parse_file(text: str) -> dict:
    """Возвращает {tables, results, divisions, warnings} без записи в БД."""
    warnings, tables, results, divisions = [], [], [], {}
    current_div = None
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        dm = DIV_RE.search(s)
        if dm:
            current_div = dm.group(1); divisions[current_div] = dm.group(2)
        tm = TABLE_ROW_RE.match(s.replace("\t", " "))
        if tm and "Команда" not in s:
            cells = tm.groups()
            tables.append({"line": i, "division": current_div, "team": cells[0].strip(),
                           "played": int(cells[1]), "w": int(cells[2]), "wo": int(cells[3]),
                           "po": int(cells[4]), "l": int(cells[5]), "gf": int(cells[6]),
                           "ga": int(cells[7]), "points": int(cells[9])})
            # проверка арифметики строки таблицы
            calc = int(cells[2]) * 3 + int(cells[3]) * 2 + int(cells[4]) * 1
            if calc != int(cells[9]):
                warnings.append((i, f"Таблица: {cells[0].strip()} — очки {cells[9]} не бьются с В/ВО/ПО (расчёт {calc})"))
            continue
        rm = RESULT_RE.search(s)
        if rm and ("ОТ" in s or re.search(r"\d+\s*[-:]\s*\d+", s)):
            home, hg, ag, ot, away = rm.groups()
            home = home.strip(" «\"ФК "); away = away.strip(" «\"ФК ")
            if home and away and len(home) < 40 and ":" not in home:
                results.append({"line": i, "home": home, "away": away,
                                "home_goals": int(hg), "away_goals": int(ag), "overtime": bool(ot)})
    return {"tables": tables, "results": results, "divisions": divisions, "warnings": warnings}

def import_into_db(conn, path_text: str, source_name: str, league_hint: str) -> dict:
    """Импорт: снапшоты таблиц + предупреждения; матчи — только при однозначном совпадении клубов."""
    parsed = parse_file(path_text)
    for ln, msg in parsed["warnings"]:
        conn.execute("INSERT INTO import_warnings(source_file,line_no,message) VALUES(?,?,?)",
                     (source_name, ln, msg))
    conn.execute("INSERT INTO historical_snapshots(source_file,league_hint,title,parsed_json) VALUES(?,?,?,?)",
                 (source_name, league_hint, "Импорт таблицы/результаты",
                  __import__("json").dumps({"tables": len(parsed["tables"]), "results": len(parsed["results"])}, ensure_ascii=False)))
    conn.commit()
    return parsed

# ---------- сегментация сезонов 12–13 (без выдумок: только то, что есть в файле) ----------
ALIASES = {
    "Сити": "Манчестер Сити", "МЮ": "Манчестер Юнайтед", "Ман Юнайтед": "Манчестер Юнайтед",
    "Лейпциг": "РБ Лейпциг", "Боруссия Д": "Боруссия Дортмунд", "Дортмунд": "Боруссия Дортмунд",
    "Боруссия М": "Боруссия Мёнхенгладбах", "Мёнхенгладбах": "Боруссия Мёнхенгладбах",
    "Тоттенхэм": "Тоттенхэм", "Реал": "Реал Мадрид", "Барса": "Барселона",
    "Интер": "Интер", "Милан": "Милан", "Ювентус": "Ювентус", "ПСЖ": "ПСЖ",
}

def resolve_club_name(name: str) -> str:
    n = name.strip(" «»\"ФК")
    return ALIASES.get(n, n)

def _find(lines, needle, start=0):
    for i in range(start, len(lines)):
        if needle in lines[i]:
            return i
    return -1

def parse_final_tables_12(lines):
    """Итоговые таблицы сезона 12 (блок после «ИТОГОВЫЕ ТАБЛИЦЫ ПОСЛЕ 38 ТУРОВ»)."""
    start = _find(lines, "ИТОГОВЫЕ ТАБЛИЦЫ ПОСЛЕ 38 ТУРОВ")
    if start < 0: return []
    rows, div_letter, div_name = [], "", ""
    div_re = re.compile(r"ДИВИЗИОН\s+([A-H])\s+«([^»]+)»")
    for i in range(start, min(start + 120, len(lines))):
        s = lines[i].strip()
        if s.startswith("ПЛЕЙ-ОФФ"): break
        dm = div_re.search(s)
        if dm: div_letter, div_name = dm.group(1), dm.group(2); continue
        tm = TABLE_ROW_RE.match(s.replace("\t", " "))
        if tm and div_letter:
            c = tm.groups()
            rows.append({"line": i + 1, "div_letter": div_letter, "div_name": div_name,
                         "team": c[0].strip(), "played": int(c[1]), "w": int(c[2]), "wo": int(c[3]),
                         "po": int(c[4]), "l": int(c[5]), "gf": int(c[6]), "ga": int(c[7]),
                         "gd": int(c[8]), "points": int(c[9])})
    return rows

ENTRY_RE = re.compile(r"^(.+?)\s+—\s+(.+?):\s+((?:\d+:\d+)(?:,\s*\d+:\d+)*)\s*(?:\(ОТ\))?\s*(?:→\s*(.+?))?\s*\.?$")

def parse_playoff_results_12(lines):
    """Результаты плей-офф сезона 12: квалификация + 1/8 + 1/4 + 1/2.
    Строки вида «A — B: 2:1, 1:1 → W». Финал парсится отдельно (одной строкой)."""
    seg_start = _find(lines, "Симулирую оставшиеся матчи квалификации")
    if seg_start < 0: seg_start = _find(lines, "Реал Мадрид — Севилья: 1:3")
    if seg_start < 0: return []
    entries, stage = [], "playin"
    for i in range(seg_start, min(seg_start + 90, len(lines))):
        s = lines[i].strip()
        if "Чемпион ЗПЛР, сезон 12" in s: break
        low = s.lower()
        if "1/8 финала" in low and ("сетке" in low or low.startswith("1/8")): stage = "round16"; continue
        if low.startswith("1/4"): stage = "quarter"; continue
        if low.startswith("1/2"): stage = "semi"; continue
        if low.startswith("финал"): stage = "final"; continue
        m = ENTRY_RE.match(s)
        if m:
            a, b, scores, winner = m.groups()
            entries.append({"line": i + 1, "stage": stage, "a": a.strip(), "b": b.strip(),
                            "scores": [tuple(int(x) for x in sc.split(":")) for sc in scores.split(",")],
                            "winner_raw": winner.strip() if winner else None})
    return entries

def clean_winner(raw, a, b):
    """«сумма 3:3, проходит Севилья» / «Севилья» -> имя клуба-победителя как в паре."""
    if not raw: return None
    r = raw.replace(".", "").strip()
    if "проходит" in r:
        r = r.split("проходит")[-1].strip(" ().")
        r = r.split("(")[0].strip()
    return r or None

def parse_divA_after28(lines):
    start = _find(lines, "Дивизион A после 28 туров")
    if start < 0: return []
    rows = []
    for i in range(start, min(start + 12, len(lines))):
        tm = TABLE_ROW_RE.match(lines[i].strip().replace("\t", " "))
        if tm:
            c = tm.groups()
            rows.append({"team": c[0].strip(), "played": int(c[1]), "w": int(c[2]), "wo": int(c[3]),
                         "po": int(c[4]), "l": int(c[5]), "gf": int(c[6]), "ga": int(c[7]),
                         "gd": int(c[8]), "points": int(c[9]), "line": i + 1})
    return rows

def parse_city_stats_table(lines):
    """Таблица «Общая статистика Манчестер Сити в сезоне 13» (последняя в файле)."""
    marker = "Общая статистика «Манчестер Сити» в сезоне 13"
    idx = -1
    for i, l in enumerate(lines):
        if marker in l: idx = i
    if idx < 0: return []
    rows = []
    for i in range(idx, min(idx + 16, len(lines))):
        parts = lines[i].strip().split("\t")
        if len(parts) >= 7 and parts[0] and parts[1].isdigit():
            rows.append({"name": parts[0].strip(), "matches": int(parts[1]), "goals": int(parts[2]),
                         "assists": int(parts[3]), "saves": int(parts[5]), "conceded": int(parts[6]),
                         "line": i + 1})
    return rows

def parse_named_counts(text_line):
    """«Ugly — 4, Дзанетти — 1» -> {'Ugly': 4, 'Дзанетти': 1}."""
    out = {}
    for m in re.finditer(r"([А-ЯA-Z][А-Яа-яA-Z\- ]{1,30}?)\s*[—-]\s*(\d+)", text_line):
        name = m.group(1).strip(" «»,.")
        out[name] = int(m.group(2))
    return out
