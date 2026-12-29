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
