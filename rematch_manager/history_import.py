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

# ---------- канонические составы и статистика из файла истории пользователя ----------
POS_MAP = {"ВР": "Вратарь", "ЗАЩ": "Защитник", "ПЗ": "Полузащитник", "НАП": "Нападающий", "ВИН": "Полузащитник",
           "Вратарь": "Вратарь", "Защитник": "Защитник", "Полузащитник": "Полузащитник", "Нападающий": "Нападающий"}

CLUB_HEADS = {
    "МАНЧЕСТЕР СИТИ": "Манчестер Сити", "ЛИВЕРПУЛЬ": "Ливерпуль", "АРСЕНАЛ": "Арсенал", "ЧЕЛСИ": "Челси",
    "МАНЧЕСТЕР ЮНАЙТЕД": "Манчестер Юнайтед", "НЬЮКАСЛ": "Ньюкасл", "ТОТТЕНХЭМ": "Тоттенхэм",
    "БРАЙТОН": "Брайтон", "АСТОН ВИЛЛА": "Астон Вилла", "ВЕСТ ХЭМ": "Вест Хэм",
    "РЕАЛ МАДРИД": "Реал Мадрид", "БАРСЕЛОНА": "Барселона", "АТЛЕТИКО МАДРИД": "Атлетико Мадрид",
    "СЕВИЛЬЯ": "Севилья", "РЕАЛ СОСЬЕДАД": "Реал Сосьедад", "НАПОЛИ": "Наполи", "РОМА": "Рома",
    "ВИЛЬЯРРЕАЛ": "Вильярреал", "БЕТИС": "Бетис", "ВАЛЕНСИЯ": "Валенсия", "БАВАРИЯ": "Бавария",
    "БАЙЕР ЛЕВЕРкуЗЕН": "Байер Леверкузен", "БАЙЕР ЛЕВЕРКУЗЕН": "Байер Леверкузен",
    "БОРУССИЯ ДОРТМУНД": "Боруссия Дортмунд", "РБ ЛЕЙПЦИГ": "РБ Лейпциг", "RB LEIPZIG": "РБ Лейпциг",
    "АЙНТРАХТ ФРАНКФУРТ": "Айнтрахт Франкфурт", "ИНТЕР": "Интер", "ЮВЕНТУС": "Ювентус", "МИЛАН": "Милан",
    "ШТУТГАРТ": "Штутгарт", "БОРУССИЯ МЁНХЕНГЛАДБАХ": "Боруссия Мёнхенгладбах",
    "ПСЖ": "ПСЖ", "АТАЛАНТА": "Аталанта", "ЛАЦИО": "Лацио", "ФИОРЕНТИНА": "Фиорентина",
    "МАРСЕЛЬ": "Марсель", "МОНАКО": "Монако", "ЛИЛЛЬ": "Лилль", "ЛИОН": "Лион", "НИЦЦА": "Ницца", "РЕНН": "Ренн",
}

def club_from_header(s: str):
    key = s.strip().upper().strip("«»\" ")
    if key in CLUB_HEADS: return CLUB_HEADS[key]
    key = key.replace("Ё", "Е")
    for k, v in CLUB_HEADS.items():
        if k.replace("Ё", "Е") == key: return v
    return None

def parse_canon_squads(lines):
    """Составы из блока «Файл: ZPLR_squads_fictional.txt» в истории пользователя:
    заголовок клуба капсом + строки «- Имя Фамилия (ПОЗ)». Возвращает {клуб: [(имя, позиция)]}."""
    start = _find(lines, "ZPLR_squads_fictional")
    if start < 0: return {}
    out, cur = {}, None
    for i in range(start + 1, min(start + 500, len(lines))):
        s = lines[i].strip()
        m = re.match(r"- (.+?) \((ВР|ЗАЩ|ПЗ|НАП)\)\s*$", s)
        if m and cur:
            out.setdefault(cur, []).append((m.group(1).strip(), POS_MAP[m.group(2)]))
            continue
        c = club_from_header(s) if s and len(s) < 45 else None
        if c: cur = c
    return out

def parse_real_s12_stats(lines):
    """Итоговая TSV-статистика «Реала» сезона 12: игрок, И, голы, ассисты, Г+А, сейвы, пропущенные."""
    idx = _find(lines, "Итоговая статистика «Реала» (сезон 12")
    if idx < 0: return []
    rows = []
    for i in range(idx, min(idx + 14, len(lines))):
        parts = [p.strip() for p in lines[i].strip().split("\t")]
        if len(parts) >= 7 and parts[1].isdigit():
            rows.append({"name": parts[0].replace(" №11", "").strip(), "matches": int(parts[1]),
                         "goals": int(parts[2]), "assists": int(parts[3]),
                         "saves": int(parts[5]), "conceded": int(parts[6]), "line": i + 1})
    return rows

def parse_s12_top_scorers(lines):
    """Топ-10 бомбардиров ЗПЛР сезона 12 (TSV: #, игрок, клуб, И, голы, ассисты, Г+А)."""
    idx = max((i for i, l in enumerate(lines) if "Топ-10 бомбардиров" in l and l.strip().startswith("ЗПЛР")), default=-1)
    if idx < 0: idx = _find(lines, "Топ-10 бомбардиров (с учётом квалификации и плей-офф)")
    if idx < 0: return []
    rows = []
    for i in range(idx, min(idx + 16, len(lines))):
        parts = [p.strip() for p in lines[i].strip().split("\t")]
        if len(parts) >= 7 and parts[0].isdigit() and parts[4].isdigit():
            rows.append({"name": parts[1], "club": parts[2], "matches": int(parts[3]),
                         "goals": int(parts[4]), "assists": int(parts[5]), "line": i + 1})
    return rows

def parse_s12_top_gks(lines):
    """Топ-10 вратарей ЗПЛР сезона 12 (TSV: #, вратарь, клуб, И, сейвы, пропущено, сухие)."""
    idx = max((i for i, l in enumerate(lines) if "Топ-10 вратарей ЗПЛР по сейвам (сезон 12)" in l and l.strip().startswith("Топ-10")), default=-1)
    if idx < 0: return []
    rows = []
    for i in range(idx, min(idx + 16, len(lines))):
        parts = [p.strip() for p in lines[i].strip().split("\t")]
        if len(parts) >= 7 and parts[0].isdigit() and parts[4].isdigit():
            rows.append({"name": parts[1], "club": parts[2], "matches": int(parts[3]),
                         "saves": int(parts[4]), "conceded": int(parts[5]), "line": i + 1})
    return rows

ROUND_HEAD_RE = re.compile(r"(?:ТУР|тур|Тур)\s*(\d{1,2})\b")
RESULT_SCORE_FIRST_RE = re.compile(
    r"^\s*(?:«|\"|')?([А-ЯA-Z][А-Яа-яA-Z\- ]{1,38}?)(?:»|\"|')?\s+(\d+)\s*(?:-|:)\s*(\d+)\s*(?:«|\"|')?([А-ЯA-Z][А-Яа-яA-Z\- ]{1,38}?)(?:»|\"|')?\s*(?:\((?:ОТ|V|OT)\)|ОТ)?\s*$")

def parse_s13_results(lines):
    """Результаты матчей из файла ZPLR_S13: заголовки «ТУР N», далее строки конференций
    «ЗАПАД: Дом hg:ag (ОТ) Гость; ...» / «ВОСТОК: ...» (матчи через точку с запятой),
    а также одиночные строки «Дом — Гость: 2:1» и «Дом 2:1 Гость»."""
    seg_re = re.compile(r"^(.+?)\s+(\d+)\s*(?:-|:)\s*(\d+)\s*(?:\(ОТ\)|ОТ)?\s*(.+?)\s*$")
    out, rnd = [], None
    for i, line in enumerate(lines):
        s = line.strip()
        if not s: continue
        hm = ROUND_HEAD_RE.search(s)
        if hm and len(s) < 40 and re.search(r"ТУР\s+\d", s):
            try: rnd = int(hm.group(1))
            except ValueError: pass
            continue
        body = re.sub(r"^(ЗАПАД|ВОСТОК)\s*:\s*", "", s)
        if ";" in body:
            for seg in body.split(";"):
                seg = seg.strip()
                m = seg_re.match(seg)
                if m and _looks_like_club_pair(m.group(1), m.group(4)):
                    home, hg, ag, away = m.groups()
                    out.append({"line": i + 1, "round": rnd, "home": home.strip(" «\""), "away": away.strip(" «\""),
                                "home_goals": int(hg), "away_goals": int(ag), "overtime": "(ОТ)" in seg or bool(re.search(r"\sОТ\s", seg))})
            continue
        m = ENTRY_RE.match(s)
        if m:
            a, b, scores, _w = m.groups()
            sc = [tuple(int(x) for x in p.split(":")) for p in scores.split(",")]
            if sc:
                out.append({"line": i + 1, "round": rnd, "home": a.strip(), "away": b.strip(),
                            "home_goals": sc[0][0], "away_goals": sc[0][1], "overtime": "(ОТ)" in s})
            continue
        m = seg_re.match(body)
        if m and _looks_like_club_pair(m.group(1), m.group(4)):
            home, hg, ag, away = m.groups()
            out.append({"line": i + 1, "round": rnd, "home": home.strip(" «\""), "away": away.strip(" «\""),
                        "home_goals": int(hg), "away_goals": int(ag), "overtime": "(ОТ)" in body})
            continue
        rm = RESULT_RE.search(s)
        if rm and re.search(r"\d+\s*[-:]\s*\d+", s) and len(s) < 120:
            home, hg, ag, ot, away = rm.groups()
            home, away = home.strip(" «\"ФК "), away.strip(" «\"ФК ")
            if home and away and ":" not in home and "—" not in home:
                out.append({"line": i + 1, "round": rnd, "home": home, "away": away,
                            "home_goals": int(hg), "away_goals": int(ag), "overtime": bool(ot)})
    return out

_PLAYER_NUMS_RE = re.compile(r"\(?(ВР|ЗАЩ|ПЗ|НАП)\)?\s*(?:[И|]\s*)?(\d+)\D+?(\d+)\D+?(\d+)\D+?(\d+)")
_PLAYER_TS_RE = re.compile(r"^(.{2,40}?)\s*(?:\|\s*(ВР|ЗАЩ|ПЗ|НАП)\s*\|\s*)?(\d+)\s*[|\t]\s*(\d+)\s*[|\t]\s*(\d+)(?:\s*[|\t]\s*(\d+))?")

def parse_s13_stats(lines):
    """Файл ZPLR_S13_stats: актуальные таблицы дивизионов + статистика игроков по клубам.
    Возвращает {'standings': [...], 'players': [...]}. Форматы строк игроков:
    «Имя (ПОЗ) И.. Г.. А.. С..», «Имя | ПОЗ | И | Г | А | С», TSV «Имя И Г А С»."""
    standings, players = [], []
    div_letter, div_name = "", ""
    cur_club = None
    div_re = re.compile(r"ДИВИЗИОН\s+([A-H])\b(?:\s+«([^»]+)»)?|Дивизион\s+([A-H])\b(?:\s*[«\"]([^»\"]+)[»\"])?")
    for i, line in enumerate(lines):
        s = line.strip()
        if not s: continue
        dm = div_re.search(s)
        if dm:
            div_letter = dm.group(1) or dm.group(3) or ""
            div_name = dm.group(2) or dm.group(4) or ""
            continue
        tm = TABLE_ROW_RE.match(s.replace("\t", " "))
        if tm and "Команда" not in s:
            c = tm.groups()
            standings.append({"line": i + 1, "div_letter": div_letter, "div_name": div_name,
                              "team": c[0].strip(), "played": int(c[1]), "w": int(c[2]), "wo": int(c[3]),
                              "po": int(c[4]), "l": int(c[5]), "gf": int(c[6]), "ga": int(c[7]),
                              "points": int(c[9])})
            cur_club = c[0].strip()
            continue
        club = club_from_header(s.rstrip(":"))
        if club:
            cur_club = club
            continue
        pm_new = re.match(r"(.+?)\s*\((ВР|ЗАЩ|ПЗ|НАП|ВИН)(?:,\s*(\d+))?\)\s*[—-]\s*(\d+)/(\d+)/(\d+)/(\d+)/(\d+)", s)
        if cur_club and pm_new:
            players.append({"line": i + 1, "club": cur_club, "name": pm_new.group(1).strip(),
                            "position": POS_MAP.get(pm_new.group(2), ""), "rating": int(pm_new.group(3)) if pm_new.group(3) else 0,
                            "matches": int(pm_new.group(4)), "goals": int(pm_new.group(5)), "assists": int(pm_new.group(6)),
                            "saves": int(pm_new.group(7)), "conceded": int(pm_new.group(8))})
            continue
        if cur_club and s.startswith("-"):
            body = s[1:].strip()
            pm = re.match(r"(.+?) \((ВР|ЗАЩ|ПЗ|НАП)\)\s*(.*)$", body)
            pos = ""
            rest = body
            if pm:
                _nm, pos, rest = pm.group(1).strip(), POS_MAP[pm.group(2)], pm.group(3)
            nums = [int(x) for x in re.findall(r"\d+", rest)]
            if len(nums) >= 3 and _looks_like_stat_line(body, nums):
                players.append({"line": i + 1, "club": cur_club, "name": (pm.group(1).strip() if pm else body.split("(")[0].strip()),
                                "position": pos, "matches": nums[0], "goals": nums[1], "assists": nums[2],
                                "saves": nums[3] if len(nums) > 3 else 0,
                                "conceded": nums[4] if len(nums) > 4 else 0})
                continue
        if cur_club:
            tm2 = _PLAYER_TS_RE.match(s.replace("|", "\t"))
            if tm2 and re.search(r"\t", s + "|"):
                nm = tm2.group(1).strip(" -")
                if nm and not re.match(r"^(Игрок|№|Команда|Дивизион)", nm):
                    players.append({"line": i + 1, "club": cur_club, "name": nm,
                                    "position": POS_MAP.get(tm2.group(2) or "", ""),
                                    "matches": int(tm2.group(3)), "goals": int(tm2.group(4)),
                                    "assists": int(tm2.group(5)), "saves": int(tm2.group(6) or 0), "conceded": 0})
    return {"standings": standings, "players": players}

def _looks_like_stat_line(body: str, nums: list) -> bool:
    return bool(re.search(r"[ИГС]\s*\d|\(\w+\)|—|№", body)) and not re.search(r"\d+\s*[-:]\s*\d+", body)


def _looks_like_club_pair(a: str, b: str) -> bool:
    """Имена клубов без цифр и не длиннее 4 слов (отсекает табличные строки)."""
    for x in (a, b):
        x = x.strip()
        if not x or any(ch.isdigit() for ch in x) or len(x.split()) > 4:
            return False
    return True

# ---------- ПЛР и Кубок Чемпионов (ЛЧ): таблицы из файла пользователя ----------
def _clean_plr_team(name: str) -> str:
    """«ФК ПТУ» -> «ПТУ» (осторожно: resolve_club_name срезал бы первую «Ф» у «Феникса»)."""
    n = name.strip().strip("«»\"")
    n = re.sub(r"^ФК\s+", "", n).strip()
    return ALIASES.get(n, n)

def parse_plr_snapshot_blocks(lines):
    """Блоки таблиц ПЛР из файла: подряд идущие табличные строки, разделённые пустыми
    строками/текстом. Возвращает список блоков [{played, rows:[{team,...}]}] в порядке файла.
    В файле пользователя — снапшоты после туров 1–5 сезона (своя нумерация «сезон 4»)
    и обсуждённая в рассуждениях итоговая таблица предыдущего сезона (парсятся не все строки)."""
    text = "\n".join(lines)
    parsed = parse_file(text)
    blocks, cur = [], []
    for r in parsed["tables"]:
        if cur and r["line"] - cur[-1]["line"] > 4:
            blocks.append(cur); cur = []
        cur.append(r)
    if cur:
        blocks.append(cur)
    out = []
    for b in blocks:
        if len(b) < 5:
            continue  # огрызки обсуждения финальной таблицы прошлого сезона — не снапшот
        rows = []
        for r in b:
            rows.append({"team": _clean_plr_team(r["team"]), "played": r["played"], "w": r["w"],
                         "wo": r["wo"], "po": r["po"], "l": r["l"], "gf": r["gf"], "ga": r["ga"],
                         "points": r["points"], "line": r["line"]})
        out.append({"played": b[0]["played"], "rows": rows})
    return out

def parse_lc_group_a12(lines):
    """Кубок Чемпионов (ЛЧ), сезон 12, группа A: снапшоты после MD3 и MD4 из файла.
    Возвращает {'md3': [...], 'md4': [...]} (пустые списки, если не нашлось)."""
    result = {"md3": [], "md4": []}
    for tag, key in (("ПОСЛЕ MD3", "md3"), ("ПОСЛЕ MD4", "md4")):
        start = _find(lines, f"КУБОК ЧЕМПИОНОВ. СЕЗОН 12. ГРУППА A. {tag}")
        if start < 0:
            continue
        rows = []
        for i in range(start, min(start + 14, len(lines))):
            tm = TABLE_ROW_RE.match(lines[i].replace("\t", " ").strip())
            if tm and "Команда" not in lines[i]:
                c = tm.groups()
                rows.append({"team": _clean_plr_team(c[0].strip()), "played": int(c[1]), "w": int(c[2]),
                             "wo": int(c[3]), "po": int(c[4]), "l": int(c[5]), "gf": int(c[6]),
                             "ga": int(c[7]), "points": int(c[9]), "line": i + 1})
        result[key] = rows
    return result

# ---------- заявки сезона 13 (файлы пользователя: ЗПЛР и ПЛР) ----------
SQUAD_PLAYER_RE = re.compile(r"^-\s+(.+?)\s*\(([А-ЯA-Z/]+),\s*(\d+),\s*(\d+)\)(.*)$")

def parse_s13_squads(lines, order="ovr_age"):
    """Заявки сезона 13: «- Имя (ПОЗ, n1, n2)» под заголовками клубов.
    order='ovr_age' — формат ЗПЛР (позиция, OVR, возраст); 'age_ovr' — формат ПЛР.
    Возвращает {'clubs': {имя клуба: [игроки]}, 'conf': {клуб: конференция}, 'free_agents': [...]}."""
    clubs, conf_of, free = {}, {}, []
    current, conf, in_free = None, None, False
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("="):
            continue
        up = s.upper()
        if up.startswith("КОНФЕРЕНЦИЯ"):
            m = re.search(r"«([^»]+)»", s)
            conf = m.group(1).title() if m else conf
            continue
        if up.startswith("ДИВИЗИОН"):
            continue
        if "СВОБОДНЫЕ АГЕНТЫ" in up or up.startswith("ЗПЛР:") or up.startswith("ПЛР ("):
            current, in_free = None, True
            continue
        pm = SQUAD_PLAYER_RE.match(s)
        if pm:
            name, poscode, n1, n2 = pm.group(1).strip(), pm.group(2).strip(), int(pm.group(3)), int(pm.group(4))
            ovr, age = (n1, n2) if order == "ovr_age" else (n2, n1)
            if age > 50 and ovr < 50:  # опечатка источника (Егор Никитин (ВР, 76, 30) в ПЛР-формате)
                ovr, age = age, ovr
            pos = POS_MAP.get(poscode.split("/")[0].strip(), poscode.split("/")[0].strip())
            tail = pm.group(5) or ""
            # контракт из хвоста строки: «— 2 г., $300k», «— аренда, $100k», «(LTIR, вне лимита 8)»
            sm = re.search(r"\$\s*([\d ]+)\s*k", tail)
            salary = int(sm.group(1).replace(" ", "")) * 1000 if sm else 0
            ym = re.search(r"(\d+)\s*г\.", tail)
            years = int(ym.group(1)) if ym else 0
            rec = {"name": name, "position": pos, "ovr": ovr, "age": age,
                   "contract_years": years, "salary": salary,
                   "on_loan": 1 if "аренда" in tail.lower() else 0,
                   "is_ltir": 1 if "LTIR" in tail.upper() else 0}
            if in_free or current is None:
                free.append(rec)
            else:
                clubs.setdefault(current, []).append(rec)
            continue
        if s.startswith(("ИТОГО", "Формат", "ПОТОЛОК", "МИНИМУМ", "Лимит")) or "." in s:
            continue
        head = s.split(" — ")[0].strip()
        if head and head.upper() == head and any(ch.isalpha() for ch in head) and "СЕЗОН" not in head:
            current = _clean_plr_team(head)
            in_free = False
            clubs.setdefault(current, [])
            if conf:
                conf_of[current] = conf
    return {"clubs": clubs, "conf": conf_of, "free_agents": free}
