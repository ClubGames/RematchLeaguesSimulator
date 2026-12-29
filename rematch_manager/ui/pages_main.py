"""Страницы: Главная, Лиги, Настройки, История."""
from __future__ import annotations
import json
from pathlib import Path
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QLineEdit, QSpinBox, QFrame, QFileDialog, QMessageBox, QTabWidget)
from PySide6.QtCore import Qt
from .helpers import card, table_widget, fill_table, muted
from ..ratings import ATTRS, ATTR_LABELS_RU, develop

def _err(parent, exc):
    QMessageBox.warning(parent, "Ошибка", str(exc))

class DashboardPage(QWidget):
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        head = QHBoxLayout()
        title = QLabel("Главная"); title.setObjectName("CardTitle"); title.setStyleSheet("font-size:22px")
        head.addWidget(title); head.addStretch(); lay.addLayout(head)
        self.lbl_league = QLabel("—"); self.lbl_league.setObjectName("Badge")
        self.lbl_season = QLabel("—"); self.lbl_season.setObjectName("Badge")
        self.lbl_next = QLabel("—"); self.lbl_next.setObjectName("Badge")
        for w in (self.lbl_league, self.lbl_season, self.lbl_next): head.addWidget(w)
        self.last_table = table_widget(["Матч", "Счёт", "Тип"])
        self.leaders_table = table_widget(["#", "Игрок", "Клуб", "Г", "П", "Г+П"])
        row = QHBoxLayout()
        c1, l1 = card("Последние результаты"); l1.addWidget(self.last_table); row.addWidget(c1, 3)
        c2, l2 = card("Лидеры статистики сезона"); l2.addWidget(self.leaders_table); row.addWidget(c2, 2)
        lay.addLayout(row, 1)
        self.div_tables_holder = QVBoxLayout(); lay.addLayout(self.div_tables_holder, 1)
        ctx.register_refresh(self.refresh)

    def refresh(self):
        sid = self.ctx.season_id()
        if not sid:
            self.lbl_league.setText("Нет лиги"); self.lbl_season.setText("Нет сезона"); return
        lg = self.ctx.league_name(); sn = self.ctx.season_name()
        self.lbl_league.setText(lg); self.lbl_season.setText(sn)
        nr = self.ctx.svc.next_round(sid)
        self.lbl_next.setText(f"Ближайший тур: {nr}" if nr else "Регулярка завершена")
        conn = self.ctx.conn
        rows = conn.execute("SELECT m.*, h.name hn, a.name an FROM matches m JOIN clubs h ON h.id=m.home_id JOIN clubs a ON a.id=m.away_id WHERE m.season_id=? ORDER BY m.id DESC LIMIT 15", (sid,)).fetchall()
        clubname = {r["id"]: r["name"] for r in conn.execute("SELECT id,name FROM clubs")}
        fill_table(self.last_table, [[f"{r['hn']} — {r['an']}", f"{r['home_goals']}:{r['away_goals']}" + (" ОТ" if r["overtime"] else ""), {"regular": "Чемпионат", "friendly": "Товарищеский", "playoff": "Плей-офф"}.get(r["stage"], r["stage"])] for r in rows])
        stats = self.ctx.svc.player_stats(sid)[:10]
        fill_table(self.leaders_table, [[i+1, p["name"], clubname.get(p["club_id"], "?"), p["goals"], p["assists"], p["points_g_a"]] for i, p in enumerate(stats)])
        # мини-таблицы дивизионов: по одной строке-лидеру + вся таблица в разделе «Таблицы»
        while self.div_tables_holder.count():
            w = self.div_tables_holder.takeAt(0).widget()
            if w: w.deleteLater()
        tables = self.ctx.svc.division_tables(sid)
        if tables:
            t = table_widget(["Дивизион", "Лидер", "Очки", "И", "РМ"])
            fill_table(t, [[name, clubname.get(tab[0]["club_id"], "?"), tab[0]["points"], tab[0]["played"], tab[0]["gd"]] for name, tab in tables.items() if tab])
            c, l = card("Лидеры дивизионов"); l.addWidget(t); self.div_tables_holder.addWidget(c)

class LeaguesPage(QWidget):
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(self._title("Лиги и сезоны"))
        self.league_table = table_widget(["Лига", "Формат", "Тип"])
        c, l = card("Существующие лиги"); l.addWidget(self.league_table); lay.addWidget(c)
        # создание лиги
        c2, l2 = card("Создать лигу")
        row = QHBoxLayout()
        self.in_name = QLineEdit(); self.in_name.setPlaceholderText("Название лиги")
        self.in_fmt = QComboBox(); self.in_fmt.addItems(["conference — конференции (ЗПЛР)", "single — одна таблица (ПЛР)", "division — только дивизионы"])
        btn = QPushButton("Создать лигу", ); btn.setObjectName("Primary"); btn.clicked.connect(self.create_league)
        row.addWidget(self.in_name); row.addWidget(self.in_fmt); row.addWidget(btn); l2.addLayout(row); lay.addWidget(c2)
        # сезон + календарь
        c3, l3 = card("Сезон и календарь (календарь поверх результатов не создаётся)")
        row2 = QHBoxLayout()
        self.in_num = QSpinBox(); self.in_num.setRange(1, 100); self.in_num.setValue(1)
        self.in_sname = QLineEdit(); self.in_sname.setPlaceholderText("Название сезона (необязательно)")
        btn2 = QPushButton("Создать сезон для выбранной лиги"); btn2.clicked.connect(self.create_season)
        btn3 = QPushButton("Построить календарь сезона"); btn3.setObjectName("Primary"); btn3.clicked.connect(self.build_calendar)
        btn4 = QPushButton("Завершить сезон"); btn4.clicked.connect(self.finish_season)
        row2.addWidget(self.in_num); row2.addWidget(self.in_sname); row2.addWidget(btn2); row2.addWidget(btn3); row2.addWidget(btn4); l3.addLayout(row2); lay.addWidget(c3)
        self.note = muted("ЗПЛР: 40 клубов, 2 конференции × 20, 38 туров, 760 матчей. ПЛР: формат single — 20 клубов, одна таблица, 38 туров.")
        lay.addWidget(self.note); lay.addStretch()
        ctx.register_refresh(self.refresh)

    def _title(self, t):
        l = QLabel(t); l.setObjectName("CardTitle"); l.setStyleSheet("font-size:22px"); return l

    def refresh(self):
        fill_table(self.league_table, [[x["name"], x["format"], x["kind"]] for x in self.ctx.svc.leagues()])

    def create_league(self):
        name = self.in_name.text().strip()
        if not name: return QMessageBox.warning(self, "Ошибка", "Укажите название лиги")
        fmt = self.in_fmt.currentText().split(" ")[0]
        try:
            self.ctx.conn.execute("INSERT INTO leagues(name,format,kind) VALUES(?,?,?)", (name, fmt, "custom")); self.ctx.conn.commit()
        except Exception as e: return _err(self, e)
        self.ctx.reload_leagues(); self.refresh()

    def create_season(self):
        lid = self.ctx.league_id()
        if not lid: return QMessageBox.warning(self, "Ошибка", "Сначала выберите лигу слева вверху")
        try:
            self.ctx.svc.create_season(lid, self.in_num.value(), self.in_sname.text().strip())
        except Exception as e: return _err(self, e)
        self.ctx.reload_seasons(); self.ctx.changed()

    def build_calendar(self):
        sid = self.ctx.season_id()
        if not sid: return
        fmt = {"conference": "conference", "single": "single", "division": "division"}[self.ctx.league_format()]
        try:
            n = self.ctx.svc.build_calendar(sid, fmt)
            QMessageBox.information(self, "Календарь", f"Создано матчей: {n}")
        except Exception as e: _err(self, e)
        self.ctx.changed()

    def finish_season(self):
        sid = self.ctx.season_id()
        if sid: self.ctx.svc.finish_season(sid); self.ctx.changed()

class SettingsPage(QWidget):
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(head_label("Настройки и данные"))
        c, l = card("База данных SQLite (локально, отдельно от EXE)")
        self.lbl_path = muted(f"Путь к данным: {ctx.data_dir}")
        btn_b = QPushButton("Сделать резервную копию сейчас", ); btn_b.setObjectName("Primary"); btn_b.clicked.connect(self.backup)
        btn_c = QPushButton("Проверить целостность БД"); btn_c.clicked.connect(self.integrity)
        btn_r = QPushButton("Восстановить из копии…"); btn_r.clicked.connect(self.restore)
        l.addWidget(self.lbl_path); l.addLayout(self._row([btn_b, btn_c, btn_r])); lay.addWidget(c)
        c2, l2 = card("Развитие игроков между сезонами")
        self.chk_dev = __import__("PySide6.QtWidgets", fromlist=["QCheckBox"]).QCheckBox("Развивать характеристики при создании следующего сезона")
        self.chk_dev.setChecked(ctx.get_setting("develop_between_seasons", "0") == "1")
        self.chk_dev.toggled.connect(lambda v: ctx.set_setting("develop_between_seasons", "1" if v else "0"))
        btn_dev = QPushButton("Применить развитие сейчас (ко всем активным игрокам)"); btn_dev.clicked.connect(self.apply_dev)
        l2.addWidget(self.chk_dev); l2.addWidget(btn_dev); lay.addWidget(c2)
        lay.addWidget(muted("Обновление программы не удаляет данные: база лежит в %LOCALAPPDATA%\\RematchLeagueManager (Windows)."))
        lay.addStretch(); ctx.register_refresh(lambda: None)

    def _row(self, widgets):
        from PySide6.QtWidgets import QHBoxLayout
        r = QHBoxLayout()
        for w in widgets: r.addWidget(w)
        r.addStretch(); return r

    def backup(self):
        try:
            p = self.ctx.svc.backup(self.ctx.db_path, self.ctx.data_dir / "backups")
            QMessageBox.information(self, "Готово", f"Резервная копия:\n{p}")
        except Exception as e: _err(self, e)

    def integrity(self):
        QMessageBox.information(self, "Целостность БД", f"PRAGMA integrity_check: {self.ctx.svc.integrity()}")

    def restore(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Выберите файл резервной копии (.db)", str(self.ctx.data_dir), "SQLite (*.db)")
        if fn:
            QMessageBox.warning(self, "Восстановление", "Закройте программу, замените файл базы на выбранный и запустите снова.\nФайл не перемещён автоматически во избежание потери данных.")

    def apply_dev(self):
        conn = self.ctx.conn
        for p in conn.execute("SELECT * FROM players WHERE club_id IN (SELECT id FROM clubs WHERE active=1)").fetchall():
            new = develop({a: p[a] for a in ATTRS}, growth=1.0)
            conn.execute("UPDATE players SET " + ", ".join(f"{a}=?" for a in ATTRS) + " WHERE id=?", [new[a] for a in ATTRS] + [p["id"]])
        conn.commit(); self.ctx.changed()
        QMessageBox.information(self, "Готово", "Характеристики игроков развиты.")

class HistoryPage(QWidget):
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(head_label("История лиг"))
        self.seasons_table = table_widget(["Лига", "Сезон", "Статус", "Чемпион плей-офф"])
        c, l = card("Сезоны и чемпионы (старые сезоны не перезаписываются)"); l.addWidget(self.seasons_table); lay.addWidget(c)
        c2, l2 = card("Импорт исторических файлов ПЛР / ЗПЛР и экспорт")
        row = QHBoxLayout()
        b1 = QPushButton("Импортировать .txt (ЗПЛРвсяИстория / ПЛРс4сезона)"); b1.clicked.connect(self.do_import)
        b2 = QPushButton("Экспорт JSON"); b2.clicked.connect(self.export_json)
        b3 = QPushButton("Экспорт CSV"); b3.clicked.connect(self.export_csv)
        b4 = QPushButton("Импорт истории ЗПЛР: сезоны 12–13 (текущий момент)"); b4.setObjectName("Primary"); b4.clicked.connect(self.import_12_13)
        for b in (b1, b2, b3, b4): row.addWidget(b)
        row.addStretch(); l2.addLayout(row); lay.addWidget(c2)
        self.warnings_view = __import__("PySide6.QtWidgets", fromlist=["QPlainTextEdit"]).QPlainTextEdit()
        self.warnings_view.setReadOnly(True); self.warnings_view.setPlaceholderText("Предупреждения импорта и противоречия исторических файлов появятся здесь…")
        c3, l3 = card("Предупреждения и противоречия"); l3.addWidget(self.warnings_view); lay.addWidget(c3, 1)
        ctx.register_refresh(self.refresh)

    def refresh(self):
        conn = self.ctx.conn
        champ = {r["season_id"]: r["winner_id"] for r in conn.execute("SELECT season_id, winner_id FROM playoff_ties WHERE stage='final' AND winner_id IS NOT NULL")}
        names = {r["id"]: r["name"] for r in conn.execute("SELECT id,name FROM clubs")}
        rows = []
        for s in conn.execute("SELECT s.*, l.name lname FROM seasons s JOIN leagues l ON l.id=s.league_id ORDER BY l.name, s.number"):
            rows.append([s["lname"], s["name"], s["status"], names.get(champ.get(s["id"]), "—")])
        fill_table(self.seasons_table, rows)
        warns = conn.execute("SELECT source_file,line_no,message FROM import_warnings ORDER BY id DESC LIMIT 200").fetchall()
        text = "\n".join(f"[{w['source_file']}:{w['line_no']}] {w['message']}" for w in warns) or "Предупреждений нет."
        hist = conn.execute("SELECT s.number, h.div_letter, h.div_name, h.club_name, h.played, h.w, h.wo, h.po, h.l, h.gf, h.ga, h.points FROM historical_tables h JOIN seasons s ON s.id=h.season_id ORDER BY s.number, h.div_letter, h.points DESC").fetchall()
        if hist:
            text += "\n\n=== ИСТОРИЧЕСКИЕ ТАБЛИЦЫ (импорт из файла) ===\n"
            cur = None
            for h in hist:
                key = (h["number"], h["div_letter"], h["div_name"])
                if key != cur:
                    text += f"\nСезон {h['number']} · Дивизион {h['div_letter']} «{h['div_name']}»\n"; cur = key
                text += f"{h['club_name']}: И{h['played']} В{h['w']} ВО{h['wo']} ПО{h['po']} П{h['l']} {h['gf']}:{h['ga']} — {h['points']} очков\n"
        self.warnings_view.setPlainText(text)

    def do_import(self):
        from ..history_import import import_into_db
        fn, _ = QFileDialog.getOpenFileName(self, "Исторический файл", "", "Text (*.txt);;All (*.*)")
        if not fn: return
        text = Path(fn).read_text(encoding="utf-8", errors="ignore")
        hint = "ЗПЛР" if "ЗПЛР" in fn else "ПЛР" if "ПЛР" in fn else "Исторический импорт"
        try:
            p = import_into_db(self.ctx.conn, text, Path(fn).name, hint)
            QMessageBox.information(self, "Импорт завершён",
                f"Найдено строк таблиц: {len(p['tables'])}\nСтрок результатов: {len(p['results'])}\nПредупреждений: {len(p['warnings'])}\n\n"
                "Снапшоты сохранены в разделе истории. Неоднозначные места помечены предупреждениями и НЕ исправлены молча (см. docs/HISTORICAL_REPORT.md).")
        except Exception as e: _err(self, e)
        self.ctx.changed()

    def export_json(self):
        fn, _ = QFileDialog.getSaveFileName(self, "Экспорт JSON", "rematch_export.json", "JSON (*.json)")
        if fn: self.ctx.svc.export_json(Path(fn)); QMessageBox.information(self, "Готово", f"Сохранено: {fn}")

    def export_csv(self):
        d = QFileDialog.getExistingDirectory(self, "Папка для CSV")
        if d: self.ctx.svc.export_csvs(Path(d)); QMessageBox.information(self, "Готово", "CSV-файлы клубов, игроков, матчей и календаря сохранены.")

    def import_12_13(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Файл истории ЗПЛР", "", "Text (*.txt);;All (*.*)")
        if not fn: return
        text = Path(fn).read_text(encoding="utf-8", errors="ignore")
        try:
            r = self.ctx.svc.import_history_12_13(text, Path(fn).name)
            if r.get("already"):
                QMessageBox.information(self, "Импорт", "Сезоны 12–13 уже импортированы ранее (импорт идемпотентен).")
            else:
                QMessageBox.information(self, "Импорт завершён",
                    f"Сезон 12: строк итоговых таблиц {r.get('season12_table_rows')}, матчей плей-офф {r.get('season12_playoff_matches')}. Чемпион — Манчестер Сити.\n"
                    f"Сезон 13: старт с 29-го тура, офсеты дивизиона A: {r.get('season13_divA_offsets')} клубов, управляемый клуб — Манчестер Сити.\n"
                    "Чего нет в файле (сезоны 2–11, туры 1–26 сезона 13 кроме таблицы A, таблицы B–H после 28) — см. предупреждения ниже; ничего не выдумано.")
        except Exception as e: _err(self, e)
        self.ctx.reload_seasons(); self.ctx.changed()

def head_label(t):
    l = QLabel(t); l.setObjectName("CardTitle"); l.setStyleSheet("font-size:22px"); return l

