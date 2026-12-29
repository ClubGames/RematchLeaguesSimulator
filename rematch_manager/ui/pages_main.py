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
    """Подробный редактор лиги: параметры, структура (конференции/дивизионы/клубы),
    правила начисления очков и форматы плей-офф, управление сезонами."""
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        from PySide6.QtWidgets import QSpinBox as _SB
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(head_label("Лиги — подробный редактор"))
        # --- список лиг + параметры выбранной ---
        self.league_table = table_widget(["Лига", "Формат календаря", "Тип"])
        self.league_table.itemSelectionChanged.connect(self._on_league_row)
        c, l = card("Лиги (выберите строку, чтобы редактировать лигу слева сверху)")
        l.addWidget(self.league_table); lay.addWidget(c)
        c2, l2 = card("Параметры лиги")
        r = QHBoxLayout()
        self.in_name = QLineEdit(); self.in_name.setPlaceholderText("Название лиги")
        self.in_fmt = QComboBox(); self.in_fmt.addItems(["conference — конференции (ЗПЛР)", "single — одна таблица (ПЛР)", "division — только дивизионы"])
        self.in_kind = QLineEdit(); self.in_kind.setPlaceholderText("Тип (zplr/plr/custom)")
        b_save = QPushButton("Сохранить параметры лиги"); b_save.setObjectName("Primary"); b_save.clicked.connect(self.save_league)
        b_new = QPushButton("Создать новую лигу"); b_new.clicked.connect(self.create_league)
        for w in (self.in_name, self.in_fmt, self.in_kind, b_save, b_new): r.addWidget(w)
        l2.addLayout(r); lay.addWidget(c2)
        # --- структура: конференции ---
        c3, l3 = card("Конференции")
        self.conf_table = table_widget(["Конференция", "Дивизионов", "Клубов"])
        self.conf_table.itemSelectionChanged.connect(self._on_conf_row)
        l3.addWidget(self.conf_table)
        r3 = QHBoxLayout()
        self.in_conf = QLineEdit(); self.in_conf.setPlaceholderText("Название конференции")
        b_ac = QPushButton("＋ Добавить конференцию"); b_ac.clicked.connect(self.add_conf)
        b_rc = QPushButton("Переименовать выбранную"); b_rc.clicked.connect(self.rename_conf)
        b_dc = QPushButton("Удалить выбранную (только пустую)"); b_dc.setObjectName("Danger"); b_dc.clicked.connect(self.delete_conf)
        for w in (self.in_conf, b_ac, b_rc, b_dc): r3.addWidget(w)
        l3.addLayout(r3); lay.addWidget(c3)
        # --- структура: дивизионы ---
        c4, l4 = card("Дивизионы")
        self.div_table = table_widget(["Дивизион", "Буква", "Конференция", "Клубов"])
        self.div_table.itemSelectionChanged.connect(self._on_div_row)
        l4.addWidget(self.div_table)
        r4 = QHBoxLayout()
        self.in_div = QLineEdit(); self.in_div.setPlaceholderText("Название дивизиона")
        self.in_letter = QLineEdit(); self.in_letter.setFixedWidth(60); self.in_letter.setPlaceholderText("Буква")
        self.in_divconf = QComboBox()
        b_ad = QPushButton("＋ Добавить дивизион"); b_ad.clicked.connect(self.add_div)
        b_rd = QPushButton("Сохранить выбранный дивизион"); b_rd.clicked.connect(self.rename_div)
        b_dd = QPushButton("Удалить выбранный (только пустой)"); b_dd.setObjectName("Danger"); b_dd.clicked.connect(self.delete_div)
        for w in (self.in_div, self.in_letter, self.in_divconf, b_ad, b_rd, b_dd): r4.addWidget(w)
        l4.addLayout(r4); lay.addWidget(c4)
        # --- перемещение клуба ---
        c5, l5 = card("Переместить клуб между дивизионами")
        r5 = QHBoxLayout()
        self.move_club_combo = QComboBox(); self.move_div_combo = QComboBox()
        b_mv = QPushButton("Переместить клуб"); b_mv.setObjectName("Primary"); b_mv.clicked.connect(self.move_club)
        for w in (QLabel("Клуб:"), self.move_club_combo, QLabel("Новый дивизион:"), self.move_div_combo, b_mv): r5.addWidget(w)
        r5.addStretch(); l5.addLayout(r5); lay.addWidget(c5)
        # --- правила ---
        c6, l6 = card("Правила лиги: очки и форматы плей-офф")
        r6 = QHBoxLayout()
        self.sp_w = _SB(); self.sp_w.setRange(0, 10)
        self.sp_ow = _SB(); self.sp_ow.setRange(0, 10)
        self.sp_ol = _SB(); self.sp_ol.setRange(0, 10)
        for w in (QLabel("Победа (осн. время):"), self.sp_w, QLabel("Победа в ОТ:"), self.sp_ow, QLabel("Поражение в ОТ:"), self.sp_ol): r6.addWidget(w)
        r6.addStretch(); l6.addLayout(r6)
        r7 = QHBoxLayout()
        self.fmt_combos = {}
        for stage, label in (("playin", "Плей-ин"), ("round16", "1/8"), ("quarter", "1/4"), ("semi", "1/2"), ("final", "Финал")):
            cb = QComboBox(); cb.addItems(["two_leg", "best_of_3", "single"])
            r7.addWidget(QLabel(label + ":")); r7.addWidget(cb); self.fmt_combos[stage] = cb
        b_rules = QPushButton("Сохранить правила лиги"); b_rules.setObjectName("Primary"); b_rules.clicked.connect(self.save_rules)
        r7.addWidget(b_rules); l6.addLayout(r7); lay.addWidget(c6)
        # --- сезоны ---
        c7, l7 = card("Сезоны выбранной лиги (календарь поверх результатов не создаётся)")
        self.season_table = table_widget(["№", "Сезон", "Статус", "Матчей сыграно", "Календарь"])
        l7.addWidget(self.season_table)
        r8 = QHBoxLayout()
        self.in_num = _SB(); self.in_num.setRange(1, 100); self.in_num.setValue(1)
        self.in_sname = QLineEdit(); self.in_sname.setPlaceholderText("Название сезона (необязательно)")
        self.cal_fmt = QComboBox(); self.cal_fmt.addItems(["conference", "single", "division"])
        self.start_round_spin = _SB(); self.start_round_spin.setRange(1, 100); self.start_round_spin.setValue(1)
        b_s1 = QPushButton("Создать сезон"); b_s1.clicked.connect(self.create_season)
        b_s2 = QPushButton("Построить календарь"); b_s2.setObjectName("Primary"); b_s2.clicked.connect(self.build_calendar)
        b_s3 = QPushButton("Старт с тура №"); b_s3.clicked.connect(self.set_start_round)
        b_s4 = QPushButton("Завершить сезон"); b_s4.clicked.connect(self.finish_season)
        b_s5 = QPushButton("Удалить сезон…"); b_s5.setObjectName("Danger"); b_s5.clicked.connect(self.delete_season)
        for w in (self.in_num, self.in_sname, b_s1, QLabel("Формат:"), self.cal_fmt, b_s2, self.start_round_spin, b_s3, b_s4, b_s5): r8.addWidget(w)
        l7.addLayout(r8); lay.addWidget(c7)
        self.note = muted("ЗПЛР: 40 клубов, 2 конференции × 20, 38 туров, 760 матчей. ПЛР: формат single — 20 клубов, одна таблица, 38 туров. Удаление конференции/дивизиона доступно только для пустых (без клубов).")
        lay.addWidget(self.note); lay.addStretch()
        ctx.register_refresh(self.refresh)

    # ---------- helpers ----------
    def _err2(self, e): _err(self, e)

    def _selected_league_id(self):
        return self.ctx.league_id()

    def _conf_id(self):
        rows = self.conf_table.selectionModel().selectedRows()
        return self._confs[rows[0].row()]["id"] if rows and self._confs else None

    def _div_id(self):
        rows = self.div_table.selectionModel().selectedRows()
        return self._divs[rows[0].row()]["id"] if rows and self._divs else None

    def _season_id(self):
        rows = self.season_table.selectionModel().selectedRows()
        return self._seasons[rows[0].row()]["id"] if rows and self._seasons else self.ctx.season_id()

    def refresh(self):
        conn = self.ctx.conn; lid = self._selected_league_id()
        fill_table(self.league_table, [[x["name"], x["format"], x["kind"]] for x in self.ctx.svc.leagues()])
        if lid:
            lg = next((x for x in self.ctx.svc.leagues() if x["id"] == lid), None)
            if lg:
                self.in_name.setText(lg["name"]); self.in_kind.setText(lg["kind"])
                for i in range(self.in_fmt.count()):
                    if self.in_fmt.itemText(i).startswith(lg["format"]): self.in_fmt.setCurrentIndex(i)
            rules = self.ctx.svc.league_rules(lid)
            self.sp_w.setValue(rules["pts_win"]); self.sp_ow.setValue(rules["pts_owin"]); self.sp_ol.setValue(rules["pts_oloss"])
            for stage, cb in self.fmt_combos.items():
                cb.setCurrentText(rules[f"fmt_{stage}"])
        # структура
        structure = self.ctx.svc.league_structure(lid) if lid else []
        self._confs = structure; self._divs = []
        conf_rows = []
        for conf in structure:
            nclubs = sum(len(d["clubs"]) for d in conf["divisions"]) + len(conf["clubs_no_division"])
            conf_rows.append([conf["name"], len(conf["divisions"]), nclubs])
            for d in conf["divisions"]:
                d2 = dict(d); d2["_conf_name"] = conf["name"]; self._divs.append(d2)
        fill_table(self.conf_table, conf_rows)
        fill_table(self.div_table, [[d["name"], d["letter"], d["_conf_name"], len(d["clubs"])] for d in self._divs])
        self.in_divconf.clear(); self.in_divconf.addItem("— без конференции —", None)
        for conf in structure: self.in_divconf.addItem(conf["name"], conf["id"])
        self.move_div_combo.clear()
        for d in self._divs: self.move_div_combo.addItem(f"{d['letter']} — {d['name']}", d["id"])
        self.move_club_combo.clear()
        for cl in conn.execute("SELECT id,name FROM clubs WHERE deleted_at IS NULL ORDER BY name"):
            self.move_club_combo.addItem(cl["name"], cl["id"])
        # сезоны
        self._seasons = self.ctx.svc.seasons(lid) if lid else []
        srows = []
        for sn in self._seasons:
            played = conn.execute("SELECT COUNT(*) n FROM matches WHERE season_id=? AND stage='regular'", (sn["id"],)).fetchone()["n"]
            fx = conn.execute("SELECT COUNT(*) n FROM fixtures WHERE season_id=?", (sn["id"],)).fetchone()["n"]
            srows.append([sn["number"], sn["name"], sn["status"], played, fx])
        fill_table(self.season_table, srows)

    # ---------- лига ----------
    def _on_league_row(self):
        rows = self.league_table.selectionModel().selectedRows()
        if not rows: return
        leagues = self.ctx.svc.leagues()
        lid = leagues[rows[0].row()]["id"]
        for i in range(self.ctx.win.league_combo.count()):
            if self.ctx.win.league_combo.itemData(i) == lid:
                self.ctx.win.league_combo.setCurrentIndex(i); break
        self.refresh()

    def save_league(self):
        lid = self._selected_league_id()
        if not lid: return
        try:
            self.ctx.svc.update_league(lid, name=self.in_name.text(), fmt=self.in_fmt.currentText().split(" ")[0], kind=self.in_kind.text().strip())
            self.ctx.reload_leagues()
        except Exception as e: self._err2(e)
        self.ctx.changed()

    def create_league(self):
        name = self.in_name.text().strip()
        if not name: return QMessageBox.warning(self, "Ошибка", "Укажите название лиги")
        fmt = self.in_fmt.currentText().split(" ")[0]
        try:
            self.ctx.conn.execute("INSERT INTO leagues(name,format,kind) VALUES(?,?,?)", (name, fmt, self.in_kind.text().strip() or "custom")); self.ctx.conn.commit()
        except Exception as e: return self._err2(e)
        self.ctx.reload_leagues(); self.refresh()

    # ---------- конференции / дивизионы ----------
    def _on_conf_row(self):
        cid = self._conf_id()
        if cid:
            conf = next((c for c in self._confs if c["id"] == cid), None)
            if conf: self.in_conf.setText(conf["name"])

    def _on_div_row(self):
        did = self._div_id()
        if did:
            d = next((x for x in self._divs if x["id"] == did), None)
            if d:
                self.in_div.setText(d["name"]); self.in_letter.setText(d["letter"])
                for i in range(self.in_divconf.count()):
                    if self.in_divconf.itemData(i) == d["conference_id"]: self.in_divconf.setCurrentIndex(i)

    def add_conf(self):
        lid = self._selected_league_id()
        if not lid or not self.in_conf.text().strip(): return QMessageBox.warning(self, "Ошибка", "Выберите лигу и укажите название конференции")
        try: self.ctx.svc.add_conference(lid, self.in_conf.text())
        except Exception as e: return self._err2(e)
        self.ctx.changed()

    def rename_conf(self):
        cid = self._conf_id()
        if not cid: return QMessageBox.warning(self, "Ошибка", "Выберите конференцию в таблице")
        try: self.ctx.svc.rename_conference(cid, self.in_conf.text())
        except Exception as e: return self._err2(e)
        self.ctx.changed()

    def delete_conf(self):
        cid = self._conf_id()
        if not cid: return QMessageBox.warning(self, "Ошибка", "Выберите конференцию в таблице")
        try: self.ctx.svc.delete_conference(cid)
        except Exception as e: return self._err2(e)
        self.ctx.changed()

    def add_div(self):
        lid = self._selected_league_id()
        if not lid or not self.in_div.text().strip(): return QMessageBox.warning(self, "Ошибка", "Выберите лигу и укажите название дивизиона")
        try: self.ctx.svc.add_division(lid, self.in_divconf.currentData(), self.in_div.text(), self.in_letter.text())
        except Exception as e: return self._err2(e)
        self.ctx.changed()

    def rename_div(self):
        did = self._div_id()
        if not did: return QMessageBox.warning(self, "Ошибка", "Выберите дивизион в таблице")
        try: self.ctx.svc.rename_division(did, self.in_div.text(), letter=self.in_letter.text(), conference_id=self.in_divconf.currentData())
        except Exception as e: return self._err2(e)
        self.ctx.changed()

    def delete_div(self):
        did = self._div_id()
        if not did: return QMessageBox.warning(self, "Ошибка", "Выберите дивизион в таблице")
        try: self.ctx.svc.delete_division(did)
        except Exception as e: return self._err2(e)
        self.ctx.changed()

    def move_club(self):
        cid = self.move_club_combo.currentData(); did = self.move_div_combo.currentData()
        if not cid or not did: return QMessageBox.warning(self, "Ошибка", "Выберите клуб и дивизион")
        d = next((x for x in self._divs if x["id"] == did), None)
        try:
            self.ctx.svc.move_club(cid, d["conference_id"] if d else None, did)
            QMessageBox.information(self, "Готово", "Клуб перемещён (активный сезон обновлён, завершённые сезоны сохранены как были).")
        except Exception as e: return self._err2(e)
        self.ctx.changed()

    # ---------- правила ----------
    def save_rules(self):
        lid = self._selected_league_id()
        if not lid: return
        s = self.ctx.svc
        s.set_league_setting(lid, "pts_win", self.sp_w.value())
        s.set_league_setting(lid, "pts_owin", self.sp_ow.value())
        s.set_league_setting(lid, "pts_oloss", self.sp_ol.value())
        for stage, cb in self.fmt_combos.items():
            s.set_league_setting(lid, f"fmt_{stage}", cb.currentText())
        QMessageBox.information(self, "Правила сохранены", "Очки и форматы плей-офф применяются к новым расчётам таблиц и новым парам плей-офф этой лиги.")
        self.ctx.changed()

    # ---------- сезоны ----------
    def create_season(self):
        lid = self._selected_league_id()
        if not lid: return QMessageBox.warning(self, "Ошибка", "Сначала выберите лигу")
        try: self.ctx.svc.create_season(lid, self.in_num.value(), self.in_sname.text().strip())
        except Exception as e: return self._err2(e)
        self.ctx.reload_seasons(); self.ctx.changed()

    def build_calendar(self):
        sid = self._season_id()
        if not sid: return
        try:
            n = self.ctx.svc.build_calendar(sid, self.cal_fmt.currentText())
            QMessageBox.information(self, "Календарь", f"Создано матчей: {n}")
        except Exception as e: self._err2(e)
        self.ctx.changed()

    def set_start_round(self):
        sid = self._season_id()
        if not sid: return
        self.ctx.svc.set_season_start_round(sid, self.start_round_spin.value())
        QMessageBox.information(self, "Старт сезона", f"Симуляция начнётся с тура {self.start_round_spin.value()} (например, для продолжения импортированного сезона).")
        self.ctx.changed()

    def finish_season(self):
        sid = self._season_id()
        if sid: self.ctx.svc.finish_season(sid); self.ctx.changed()

    def delete_season(self):
        sid = self._season_id()
        if not sid: return
        sn = next((x for x in self._seasons if x["id"] == sid), None)
        if QMessageBox.question(self, "Удалить сезон?", f"Сезон {sn['number'] if sn else ''} и ВСЕ его матчи, календарь и плей-офф будут удалены безвозвратно. Продолжить?") != QMessageBox.Yes:
            return
        try: self.ctx.svc.delete_season(sid)
        except Exception as e: return self._err2(e)
        self.ctx.reload_seasons(); self.ctx.changed()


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

