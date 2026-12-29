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
        # карточка лидеров узкая: общая ширина «Клуб»=330 из helpers съедала колонку игрока целиком
        _lh = self.leaders_table.horizontalHeader()
        self.leaders_table.setColumnWidth(0, 44); self.leaders_table.setColumnWidth(2, 152)
        for _c in (3, 4, 5): self.leaders_table.setColumnWidth(_c, 46)
        _lh.setSectionResizeMode(1, _lh.ResizeMode.Stretch)  # «Игрок» — на всё оставшееся место
        self.last_table.setMinimumHeight(140); self.leaders_table.setMinimumHeight(140)
        row = QHBoxLayout()
        c1, l1 = card("Последние результаты"); l1.addWidget(self.last_table); row.addWidget(c1, 3)
        c2, l2 = card("Лидеры статистики сезона"); l2.addWidget(self.leaders_table); row.addWidget(c2, 2)
        lay.addLayout(row, 1)
        self.import_card, il = card("История лиги ещё не загружена")
        self.import_card.setStyleSheet("QFrame#Card { border: 1px solid #059669; }")
        il.addWidget(muted("История лиги уже вшита в программу (сезоны 7–13) и загружается сама при запуске. Кнопка ниже — только для повторного ручного импорта из файла «ЗПЛРвсяИстория.txt». Управляемый клуб по умолчанию — Манчестер Сити (меняется в карточке «Мой клуб» выше)."))
        b_imp = QPushButton("Импортировать историю ЗПЛР из файла (сезоны 7–13)…"); b_imp.setObjectName("Primary"); b_imp.clicked.connect(self.import_history)
        il.addWidget(b_imp)
        lay.addWidget(self.import_card)
        self.myclub_card, ml = card("Мой клуб (управляемый)")
        mrow = QHBoxLayout()
        self.club_combo = QComboBox()
        b_apply = QPushButton("Сменить управляемый клуб"); b_apply.setObjectName("Primary"); b_apply.clicked.connect(self.set_myclub)
        b_next = QPushButton("Симулировать мой следующий матч"); b_next.clicked.connect(self.sim_myclub_next)
        b_cal = QPushButton("Календарь и ручной ввод результатов…"); b_cal.clicked.connect(self.goto_calendar)
        for w in (QLabel("Клуб:"), self.club_combo, b_apply, b_next, b_cal): mrow.addWidget(w)
        mrow.addStretch(); ml.addLayout(mrow)
        self.myclub_info = muted("—"); ml.addWidget(self.myclub_info)
        lay.addWidget(self.myclub_card)
        self.div_tables_holder = QVBoxLayout(); lay.addLayout(self.div_tables_holder, 1)
        ctx.register_refresh(self.refresh)

    def import_history(self):
        fn, _ = __import__("PySide6.QtWidgets", fromlist=["QFileDialog"]).QFileDialog.getOpenFileName(self, "Файл истории ЗПЛР", "", "Text (*.txt);;All (*.*)")
        if not fn: return
        text = Path(fn).read_text(encoding="utf-8", errors="ignore")
        try:
            self.ctx.svc.import_history_12_13(text, Path(fn).name)
        except Exception as e: return _err(self, e)
        self.ctx.reload_seasons(); self.ctx.changed()

    def set_myclub(self):
        cid = self.club_combo.currentData()
        if not cid: return
        self.ctx.svc.set_controlled_club(cid)
        QMessageBox.information(self, "Мой клуб", "Управляемый клуб изменён: остальные клубы теперь ведёт ИИ, этот — вы. "
            "Трансферы вашего клуба — в разделе «Составы», результаты вручную — в «Календаре».")
        self.ctx.changed()

    def sim_myclub_next(self):
        sid = self.ctx.season_id(); cid = self.ctx.svc.controlled_club_id()
        if not sid or not cid: return QMessageBox.warning(self, "Ошибка", "Сначала выберите управляемый клуб выше.")
        try:
            self.ctx.svc.simulate_club_next(sid, cid)
            QMessageBox.information(self, "Матч", "Симулирован следующий матч вашего клуба.")
        except Exception as e: _err(self, e)
        self.ctx.changed()

    def goto_calendar(self):
        try: self.ctx.win.nav_buttons[4].click()
        except Exception: pass

    def refresh(self):
        imported = self.ctx.conn.execute("SELECT value FROM settings WHERE key='history_12_13_imported'").fetchone()
        self.import_card.setVisible(not imported)
        # карточка «Мой клуб»: список клубов + текущий управляемый + ближайший матч
        _cur = self.club_combo.currentData()
        self.club_combo.blockSignals(True); self.club_combo.clear()
        for _r in self.ctx.conn.execute("SELECT id,name FROM clubs WHERE deleted_at IS NULL ORDER BY name"):
            self.club_combo.addItem(_r["name"], _r["id"])
        self.club_combo.blockSignals(False)
        _ctrl = self.ctx.svc.controlled_club_id()
        for _i in range(self.club_combo.count()):
            if self.club_combo.itemData(_i) == (_ctrl or _cur):
                self.club_combo.setCurrentIndex(_i); break
        if _ctrl:
            _nm = {r["id"]: r["name"] for r in self.ctx.conn.execute("SELECT id,name FROM clubs")}
            _txt = f"Сейчас вы руководите: {_nm.get(_ctrl, '?')} · Бюджет: ${self.ctx.svc.club_budget(_ctrl):,}"
            _sid0 = self.ctx.season_id()
            if _sid0:
                _fx = self.ctx.svc.next_fixture_for_club(_sid0, _ctrl)
                if _fx:
                    _txt += f" · Следующий матч: тур {_fx['round']} — {_nm.get(_fx['home_id'], '?')} vs {_nm.get(_fx['away_id'], '?')}"
                else:
                    _txt += " · Ближайших матчей нет (регулярка завершена)"
            self.myclub_info.setText(_txt)
        else:
            self.myclub_info.setText("Управляемый клуб не выбран: выберите клуб выше и нажмите «Сменить управляемый клуб».")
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
        fill_table(self.last_table, [[f"{r['hn']} — {r['an']}", f"{r['home_goals']}:{r['away_goals']}" + (" ОТ" if r["overtime"] else ""), {"regular": "Чемпионат", "friendly": "Товарищеский", "playoff": "Плей-офф", "historical": "Исторический"}.get(r["stage"], r["stage"])] for r in rows])
        stats = self.ctx.svc.player_stats(sid)[:10]
        fill_table(self.leaders_table, [[i+1, p["name"], clubname.get(p["club_id"], "?"), p["goals"], p["assists"], p["points_g_a"]] for i, p in enumerate(stats)])
        # мини-таблицы дивизионов: по одной строке-лидеру + вся таблица в разделе «Таблицы»
        while self.div_tables_holder.count():
            w = self.div_tables_holder.takeAt(0).widget()
            if w: w.hide(); w.setParent(None); w.deleteLater()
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
        l7.addLayout(r8)
        r9 = QHBoxLayout()
        self.in_joint_num = _SB(); self.in_joint_num.setRange(1, 100); self.in_joint_num.setValue(14)
        b_joint = QPushButton("Начать общий сезон в ЗПЛР + ПЛР + ЛЧ"); b_joint.setObjectName("Primary"); b_joint.clicked.connect(self.start_joint)
        r9.addWidget(QLabel("Общий сезон №:")); r9.addWidget(self.in_joint_num); r9.addWidget(b_joint); r9.addStretch()
        l7.addLayout(r9)
        l7.addWidget(muted("Общий старт: один номер сезона сразу в ЗПЛР, ПЛР и Кубке Чемпионов (ЛЧ: топ-6 каждой лиги — напрямую в группы, 7–10 места — квалификация 2 матча крест-накрест; из группы в 1/4 выходят 1-е и 2-е места). Календари лиг строятся сразу; группы ЛЧ — после квалификации. Уже существующий сезон с этим номером не трогается."))
        lay.addWidget(c7)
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
        _zplr = next((x for x in self.ctx.svc.leagues() if x["kind"] == "zplr"), None)
        if _zplr:
            _nums = [x["number"] for x in self.ctx.svc.seasons(_zplr["id"])]
            if _nums: self.in_joint_num.setValue(max(_nums) + 1)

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
    def start_joint(self):
        n = self.in_joint_num.value()
        warn = ""
        zplr = next((x for x in self.ctx.svc.leagues() if x["kind"] == "zplr"), None)
        if zplr:
            prev = next((x for x in self.ctx.svc.seasons(zplr["id"]) if x["number"] == n - 1), None)
            if prev and prev["status"] != "finished":
                warn = "\n\nВнимание: предыдущий сезон ЗПЛР ещё не завершён — новый начнётся параллельно, текущий можно доиграть позже (сезоны не перезаписываются)."
        ans = QMessageBox.question(self, "Начать общий сезон",
            f"Создать сезон №{n} сразу в ЗПЛР, ПЛР и Кубке Чемпионов (ЛЧ) с календарями?{warn}",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        try:
            out = self.ctx.svc.start_joint_season(n)
        except Exception as e:
            return self._err2(e)
        created = [name for key, name in (("zplr", "ЗПЛР"), ("plr", "ПЛР"), ("champions", "ЛЧ")) if out.get(key + "_created")]
        QMessageBox.information(self, "Общий сезон",
            f"Сезон №{n} запущен: создано — {', '.join(created) if created else 'ничего нового (сезоны уже существовали)'}.")
        self.ctx.reload_leagues(); self.ctx.changed()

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
        c3, l3 = card("Сброс данных")
        l3.addWidget(muted("Полный сброс: все лиги, сезоны, результаты, трансферы и настройки будут УДАЛЕНЫ, а программа заново загрузит встроенную историю ЗПЛР (сезоны 7–13, сезон 13 продолжается с 29-го тура). Перед сбросом автоматически делается резервная копия текущей базы в папку backups — вернуть её можно кнопкой «Восстановить из копии…» выше."))
        btn_reset = QPushButton("Сбросить все данные…"); btn_reset.setObjectName("Danger"); btn_reset.clicked.connect(self.reset_data)
        l3.addWidget(btn_reset); lay.addWidget(c3)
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

    def reset_data(self):
        ans = QMessageBox.question(self, "Сбросить все данные?",
            "ВНИМАНИЕ: все лиги, сезоны, результаты матчей, трансферы и настройки будут удалены, "
            "а программа заново загрузит встроенную историю ЗПЛР (сезоны 7–13, старт с 29-го тура).\n\n"
            "Перед сбросом будет автоматически сделана резервная копия текущей базы в папку backups — "
            "её можно вернуть кнопкой «Восстановить из копии…».\n\nПродолжить сброс?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        try:
            backup_path = self.ctx.svc.backup(self.ctx.db_path, self.ctx.data_dir / "backups")
        except Exception as e:
            _err(self, e)
            QMessageBox.warning(self, "Сброс отменён", "Не удалось сделать резервную копию текущей базы — сброс не выполнен, данные не тронуты.")
            return
        try:
            self.ctx.svc.reset_all_data()
        except Exception as e:
            _err(self, e)
            return
        self.ctx.reload_leagues()
        QMessageBox.information(self, "Данные сброшены",
            f"Все данные удалены, встроенная история ЗПЛР загружена заново (сезоны 7–13, текущий — 13-й, старт с 29-го тура).\n\n"
            f"Резервная копия старой базы сохранена:\n{backup_path}")

    def apply_dev(self):
        conn = self.ctx.conn
        for p in conn.execute("SELECT * FROM players WHERE club_id IN (SELECT id FROM clubs WHERE active=1)").fetchall():
            new = develop({a: p[a] for a in ATTRS}, growth=1.0)
            conn.execute("UPDATE players SET " + ", ".join(f"{a}=?" for a in ATTRS) + " WHERE id=?", [new[a] for a in ATTRS] + [p["id"]])
        conn.commit(); self.ctx.changed()
        QMessageBox.information(self, "Готово", "Характеристики игроков развиты.")

class HistoryPage(QWidget):
    """История лиг: браузер сезонов с таблицами дивизионов, матчами и чемпионами.
    Завершённые сезоны не перезаписываются; импортированные таблицы показываются как есть."""
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        from PySide6.QtWidgets import QTabWidget as _QTW
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(head_label("История лиг"))
        top = QHBoxLayout()
        left = QVBoxLayout()
        self.seasons_table = table_widget(["Лига", "Сезон", "Статус", "Чемпион"])
        self.seasons_table.itemSelectionChanged.connect(self._on_season_row)
        c, l = card("Сезоны (выберите, чтобы посмотреть таблицы и матчи)"); l.addWidget(self.seasons_table); left.addWidget(c, 1)
        self.champion_label = QLabel("—"); self.champion_label.setObjectName("CardTitle"); self.champion_label.setStyleSheet("font-size:17px;color:#fbbf24")
        b_open = QPushButton("Открыть этот сезон в программе"); b_open.setObjectName("Primary"); b_open.clicked.connect(self.open_selected)
        b_right = QPushButton("Актуальный сезон"); b_right.clicked.connect(self.goto_current)
        left.addWidget(self.champion_label)
        brow = QHBoxLayout(); brow.addWidget(b_open); brow.addWidget(b_right); brow.addStretch(); left.addLayout(brow)
        top.addLayout(left, 2)
        self.tabs = _QTW(); top.addWidget(self.tabs, 3)
        lay.addLayout(top, 2)
        c2, l2 = card("Импорт и экспорт истории")
        row = QHBoxLayout()
        b1 = QPushButton("Импортировать .txt (общий парсер)"); b1.clicked.connect(self.do_import)
        b4 = QPushButton("Импорт истории ЗПЛР: сезоны 7–13 (текущий момент)"); b4.setObjectName("Primary"); b4.clicked.connect(self.import_12_13)
        b2 = QPushButton("Экспорт JSON"); b2.clicked.connect(self.export_json)
        b3 = QPushButton("Экспорт CSV"); b3.clicked.connect(self.export_csv)
        for b in (b1, b4, b2, b3): row.addWidget(b)
        row.addStretch(); l2.addLayout(row)
        l2.addWidget(muted("История лиги: сезоны 7–11 — исторические оболочки (в файле нет их таблиц и результатов — ничего не выдумано, см. предупреждения), сезон 12 — завершённый полностью (чемпион «Манчестер Сити»), сезон 13 — текущий момент после 28-го тура, продолжение с 29-го тура. Если в папку data программы положить файлы ZPLR_S13.txt и ZPLR_S13_stats.txt, они внесутся автоматически при следующем запуске."))
        lay.addWidget(c2)
        self.warnings_view = __import__("PySide6.QtWidgets", fromlist=["QPlainTextEdit"]).QPlainTextEdit()
        self.warnings_view.setReadOnly(True); self.warnings_view.setPlaceholderText("Предупреждения импорта появятся здесь…")
        c3, l3 = card("Предупреждения и противоречия исторических файлов"); l3.addWidget(self.warnings_view); lay.addWidget(c3, 1)
        self._selected_season = None; self._user_picked = False; self._programmatic = False
        ctx.register_refresh(self.refresh)

    def _season_rows(self):
        conn = self.ctx.conn
        champ = {r["season_id"]: r["winner_id"] for r in conn.execute("SELECT season_id, winner_id FROM playoff_ties WHERE stage='final' AND winner_id IS NOT NULL")}
        names = {r["id"]: r["name"] for r in conn.execute("SELECT id,name FROM clubs")}
        rows = []
        for s in conn.execute("SELECT s.*, l.name lname FROM seasons s JOIN leagues l ON l.id=s.league_id ORDER BY s.number, l.name"):
            rows.append((dict(s), names.get(champ.get(s["id"]), "—")))
        return rows

    def refresh(self):
        conn = self.ctx.conn
        rows = self._season_rows()
        self._rows = rows
        fill_table(self.seasons_table, [[s["lname"], s["name"], s["status"], ch] for s, ch in rows])
        # по умолчанию показываем актуальный сезон (максимальный активный), иначе последний в списке
        if rows:
            ids = [s["id"] for s, _ in rows]
            if self._user_picked and self._selected_season in ids:
                pick = self._selected_season
            else:
                act = [s for s, _ in rows if s["status"] == "active"]
                pick = (max(act, key=lambda x: x["number"])["id"] if act else rows[-1][0]["id"])
            self._programmatic = True
            for i, (s, _) in enumerate(rows):
                if s["id"] == pick:
                    self.seasons_table.selectRow(i); break
            self._programmatic = False
            self._selected_season = pick
            self._load_detail(pick)
        warns = conn.execute("SELECT source_file,line_no,message FROM import_warnings ORDER BY id DESC LIMIT 200").fetchall()
        self.warnings_view.setPlainText("\n".join(f"[{w['source_file']}:{w['line_no']}] {w['message']}" for w in warns) or "Предупреждений нет.")

    def _on_season_row(self):
        rows = self.seasons_table.selectionModel().selectedRows()
        if not rows: return
        if not self._programmatic: self._user_picked = True
        self._selected_season = self._rows[rows[0].row()][0]["id"]
        self._load_detail(self._selected_season)

    def open_selected(self):
        if not self._selected_season: return
        try: self.ctx.set_setting("last_season_id", str(self._selected_season))
        except Exception: pass
        self.ctx.reload_seasons(); self.ctx.changed()
        QMessageBox.information(self, "Сезон открыт", "Выбранный сезон теперь активен в программе (см. селектор сезонов слева).")

    def goto_current(self):
        self._user_picked = False
        act = [s for s, _ in self._rows if s["status"] == "active"]
        if act:
            self._selected_season = max(act, key=lambda x: x["number"])["id"]
            self._load_detail(self._selected_season)
            for i, (s, _) in enumerate(self._rows):
                if s["id"] == self._selected_season: self.seasons_table.selectRow(i)

    def _load_detail(self, season_id):
        conn = self.ctx.conn
        self.tabs.clear()
        sn = conn.execute("SELECT * FROM seasons WHERE id=?", (season_id,)).fetchone()
        if not sn: return
        names = {r["id"]: r["name"] for r in conn.execute("SELECT id,name FROM clubs")}
        champ_row = conn.execute("SELECT winner_id FROM playoff_ties WHERE season_id=? AND stage='final' AND winner_id IS NOT NULL", (season_id,)).fetchone()
        self.champion_label.setText(f"{sn['name']} · Чемпион: {names.get(champ_row['winner_id'], '—')}" if champ_row else f"{sn['name']} · Чемпион ещё не определён")
        headers = ["№", "Команда", "И", "В", "ВО", "ПО", "П", "Забито", "Пропущено", "РМ", "Очки"]
        hist = conn.execute("SELECT * FROM historical_tables WHERE season_id=? ORDER BY div_letter, points DESC", (season_id,)).fetchall()
        if hist:
            groups = {}
            for h in hist: groups.setdefault((h["div_letter"], h["div_name"]), []).append(h)
            note = muted("Таблицы импортированы из исторического файла как есть (см. предупреждения ниже про точность данных источника).")
            for (letter, dname), grows in groups.items():
                t = table_widget(headers)
                fill_table(t, [[i + 1, g["club_name"], g["played"], g["w"], g["wo"], g["po"], g["l"], g["gf"], g["ga"], g["gf"] - g["ga"], g["points"]] for i, g in enumerate(grows)])
                w = QWidget(); wl = QVBoxLayout(w); wl.addWidget(note); wl.addWidget(t)
                self.tabs.addTab(w, f"Дивизион {letter} «{dname}»")
        else:
            _has_matches = conn.execute("SELECT COUNT(*) n FROM matches WHERE season_id=?", (season_id,)).fetchone()["n"]
            _has_offsets = conn.execute("SELECT COUNT(*) n FROM season_offsets WHERE season_id=?", (season_id,)).fetchone()["n"]
            _shell = sn["status"] == "finished" and not _has_matches and not _has_offsets
            if _shell:
                w = QWidget(); wl = QVBoxLayout(w)
                wl.addWidget(muted(f"Сезон {sn['number']}: в предоставленном файле «ЗПЛРвсяИстория.txt» нет таблиц и результатов этого сезона — ничего не выдумано. "
                                   "В файле есть только фрагменты (например, по сезону 11: «Брайтон» — дивизион B, 4-е место, 27 очков). "
                                   "Если пришлёте таблицы/результаты этого сезона — внесутся как есть. Полностью в программе: сезон 12 и текущий сезон 13."))
                self.tabs.addTab(w, "О сезоне")
                tables = {}
            else:
                tables = self.ctx.svc.division_tables(season_id)
            if _shell:
                pass
            elif tables:
                for divname, tab in tables.items():
                    t = table_widget(headers + ["Форма"])
                    fill_table(t, [[r["place"], names.get(r["club_id"], "?"), r["played"], r["w"], r["wo"], r["po"], r["l"], r["gf"], r["ga"], r["gd"], r["points"], "-".join(r["form"])] for r in tab])
                    self.tabs.addTab(t, divname)
            else:
                t = table_widget(headers)
                fill_table(t, [[r["place"], names.get(r["club_id"], "?"), r["played"], r["w"], r["wo"], r["po"], r["l"], r["gf"], r["ga"], r["gd"], r["points"]] for r in self.ctx.svc.single_table(season_id)])
                self.tabs.addTab(t, "Общая таблица")
        # матчи сезона
        mt = table_widget(["Тур/этап", "Матч", "Счёт", "Тип"])
        mrows = conn.execute("SELECT m.*, h.name hn, a.name an FROM matches m JOIN clubs h ON h.id=m.home_id JOIN clubs a ON a.id=m.away_id WHERE m.season_id=? ORDER BY m.round, m.id LIMIT 400", (season_id,)).fetchall()
        fill_table(mt, [[r["round"] if r["round"] is not None else "—", f"{r['hn']} — {r['an']}", f"{r['home_goals']}:{r['away_goals']}" + (" ОТ" if r["overtime"] else ""), {"regular": "Чемпионат", "playoff": "Плей-офф", "friendly": "Товарищеский", "historical": "Исторический"}.get(r["stage"], r["stage"])] for r in mrows])
        self.tabs.addTab(mt, "Матчи сезона")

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
                    f"Сезон 13 (текущий): старт с 29-го тура, офсеты дивизиона A: {r.get('season13_divA_offsets')} клубов, управляемый клуб — Манчестер Сити.\n"
                    "Чего нет в файле (сезоны 2–5, туры 1–26 сезона 7 кроме таблицы A, таблицы B–H после 28) — см. предупреждения ниже; ничего не выдумано.")
        except Exception as e: _err(self, e)
        self.ctx.reload_seasons(); self.ctx.changed()

    def export_json(self):
        fn, _ = QFileDialog.getSaveFileName(self, "Экспорт JSON", "rematch_export.json", "JSON (*.json)")
        if fn: self.ctx.svc.export_json(Path(fn)); QMessageBox.information(self, "Готово", f"Сохранено: {fn}")

    def export_csv(self):
        d = QFileDialog.getExistingDirectory(self, "Папка для CSV")
        if d: self.ctx.svc.export_csvs(Path(d)); QMessageBox.information(self, "Готово", "CSV-файлы клубов, игроков, матчей и календаря сохранены.")


def head_label(t):
    l = QLabel(t); l.setObjectName("CardTitle"); l.setStyleSheet("font-size:22px"); return l

