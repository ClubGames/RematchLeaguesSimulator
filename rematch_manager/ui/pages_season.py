"""Страницы сезона: Календарь, Матч, Сезон, Таблицы, Плей-офф, Статистика."""
from __future__ import annotations
import random
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QSpinBox, QMessageBox, QTabWidget, QPlainTextEdit, QCheckBox)
from PySide6.QtCore import Qt
from .helpers import card, table_widget, fill_table, muted
from .pages_main import head_label, _err
from ..simulator import PlayerView, simulate_match

class CalendarPage(QWidget):
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(head_label("Календарь"))
        row = QHBoxLayout()
        self.round_spin = QSpinBox(); self.round_spin.setRange(1, 100); self.round_spin.valueChanged.connect(self.refresh)
        b_prev = QPushButton("◀ Тур"); b_prev.clicked.connect(lambda: self.round_spin.setValue(max(1, self.round_spin.value()-1)))
        b_next = QPushButton("Тур ▶"); b_next.clicked.connect(lambda: self.round_spin.setValue(self.round_spin.value()+1))
        b_sim = QPushButton("Симулировать тур"); b_sim.setObjectName("Primary"); b_sim.clicked.connect(self.sim_round)
        b_goto = QPushButton("К ближайшему туру"); b_goto.clicked.connect(self.goto_next)
        for w in (b_prev, self.round_spin, b_next, b_sim, b_goto): row.addWidget(w)
        row.addStretch(); lay.addLayout(row)
        self.table = table_widget(["Матч", "Счёт", "Статус"])
        c, l = card("Матчи тура (ЗПЛР: 20 матчей — 10 на конференцию)"); l.addWidget(self.table); lay.addWidget(c, 1)
        ctx.register_refresh(self.refresh)

    def refresh(self):
        sid = self.ctx.season_id()
        if not sid: return
        self.round_spin.blockSignals(True)
        mx = self.ctx.conn.execute("SELECT COALESCE(MAX(round),1) m FROM fixtures WHERE season_id=?", (sid,)).fetchone()["m"]
        self.round_spin.setMaximum(mx); self.round_spin.blockSignals(False)
        names = {r["id"]: r["name"] for r in self.ctx.conn.execute("SELECT id,name FROM clubs")}
        rows = self.ctx.conn.execute(
            "SELECT f.*, m.home_goals hg, m.away_goals ag, m.overtime ot FROM fixtures f LEFT JOIN matches m ON m.id=f.match_id "
            "WHERE f.season_id=? AND f.round=? ORDER BY f.home_id", (sid, self.round_spin.value())).fetchall()
        fill_table(self.table, [[f"{names.get(r['home_id'],'?')} — {names.get(r['away_id'],'?')}",
                                 f"{r['hg']}:{r['ag']}" + (" ОТ" if r["ot"] else "") if r["hg"] is not None else "—",
                                 "Сыгран" if r["match_id"] else "Не сыгран"] for r in rows])

    def goto_next(self):
        sid = self.ctx.season_id()
        if sid:
            nr = self.ctx.svc.next_round(sid)
            if nr: self.round_spin.setValue(nr)
            self.refresh()

    def sim_round(self):
        sid = self.ctx.season_id()
        if not sid: return
        try:
            n = self.ctx.svc.simulate_round(sid, self.round_spin.value())
            QMessageBox.information(self, "Тур", f"Симулировано матчей: {n}")
        except Exception as e: _err(self, e)
        self.ctx.changed()

class MatchSimPage(QWidget):
    """Отдельный матч: ручной выбор троек, seed, хронология. Товарищеский можно пересимулировать;
    официальный — только через календарь, повторная симуляция требует сброса (не происходит молча)."""
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(head_label("Симуляция матча Rematch 3×3"))
        row = QHBoxLayout()
        self.home_combo = QComboBox(); self.away_combo = QComboBox()
        self.home_combo.currentIndexChanged.connect(self._fill_players)
        self.away_combo.currentIndexChanged.connect(self._fill_players)
        self.seed_spin = QSpinBox(); self.seed_spin.setRange(0, 2**31 - 1); self.seed_spin.setValue(42)
        b_auto = QPushButton("Авто-тройки"); b_auto.clicked.connect(self._fill_players)
        b_sim = QPushButton("▶ Симулировать товарищеский матч"); b_sim.setObjectName("Primary"); b_sim.clicked.connect(self.simulate)
        for w in (QLabel("Домашняя:"), self.home_combo, QLabel("Гостевая:"), self.away_combo, QLabel("Seed:"), self.seed_spin, b_auto, b_sim): row.addWidget(w)
        lay.addLayout(row)
        self.box_home = QWidget(); self.box_home.setLayout(QVBoxLayout())
        self.box_away = QWidget(); self.box_away.setLayout(QVBoxLayout())
        pair = QHBoxLayout()
        for title, box in (("Тройка хозяев (ровно 3)", self.box_home), ("Тройка гостей (ровно 3)", self.box_away)):
            c, l = card(title); l.addWidget(box); pair.addWidget(c)
        lay.addLayout(pair)
        self.score = QLabel("— : —"); self.score.setObjectName("BigScore"); self.score.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.score)
        self.events = QPlainTextEdit(); self.events.setReadOnly(True)
        c, l = card("Хронология и статистика игроков матча"); l.addWidget(self.events); lay.addWidget(c, 1)
        ctx.register_refresh(self.refresh)

    def _clubs(self):
        return [dict(r) for r in self.ctx.conn.execute("SELECT id,name FROM clubs WHERE deleted_at IS NULL AND active=1 ORDER BY name")]

    def refresh(self):
        clubs = self._clubs()
        cur_h, cur_a = self.home_combo.currentData(), self.away_combo.currentData()
        for combo, cur in ((self.home_combo, cur_h), (self.away_combo, cur_a)):
            combo.blockSignals(True); combo.clear()
            for c in clubs: combo.addItem(c["name"], c["id"])
            combo.blockSignals(False)
            for i in range(combo.count()):
                if combo.itemData(i) == cur: combo.setCurrentIndex(i)
        if self.home_combo.currentData() == self.away_combo.currentData() and self.away_combo.count() > 1:
            self.away_combo.setCurrentIndex(1 if self.home_combo.currentIndex() == 0 else 0)
        self._fill_players()

    def _fill_players(self):
        for combo, box in ((self.home_combo, self.box_home), (self.away_combo, self.box_away)):
            lay = box.layout()
            while lay.count():
                w = lay.takeAt(0).widget()
                if w: w.deleteLater()
            cid = combo.currentData()
            if not cid: continue
            auto_ids = {p.id for p in self.ctx.svc.auto_lineup(cid)}
            for p in self.ctx.svc.club_players(cid):
                if not p["available"]: continue
                cb = QCheckBox(f"{p['name']} ({p['position']}, {p['overall']})")
                cb.setChecked(p["id"] in auto_ids); cb._pid = p["id"]
                lay.addWidget(cb)

    def _selected(self, box):
        return [w for w in box.findChildren(QCheckBox) if w.isChecked()]

    def simulate(self):
        hc, ac = self.home_combo.currentData(), self.away_combo.currentData()
        if not hc or not ac or hc == ac: return QMessageBox.warning(self, "Ошибка", "Выберите две разные команды")
        def to_views(cid, box):
            chosen = self._selected(box)
            if len(chosen) != 3:
                raise ValueError("На поле ровно 3 игрока каждой команды — отметьте ровно 3")
            allp = {p["id"]: p for p in self.ctx.svc.club_players(cid)}
            out = []
            from ..ratings import ATTRS
            for cb in chosen:
                p = allp[cb._pid]
                out.append(PlayerView(p["id"], p["name"], p["position"], {a: p[a] for a in ATTRS}, cid))
            # первый отмеченный — стартовый вратарь; если есть явный вратарь, ставим его первым
            out.sort(key=lambda v: 0 if v.position == "Вратарь" else 1)
            return out
        try:
            hv, av = to_views(hc, self.box_home), to_views(ac, self.box_away)
            mid = self.ctx.svc.simulate_friendly(hc, ac, hv, av, seed=self.seed_spin.value())
        except Exception as e: return _err(self, e)
        m = self.ctx.conn.execute("SELECT * FROM matches WHERE id=?", (mid,)).fetchone()
        self.score.setText(f"{m['home_goals']} : {m['away_goals']}" + ("  (ОТ, золотой гол)" if m["overtime"] else ""))
        evs = self.ctx.conn.execute("SELECT * FROM match_events WHERE match_id=? ORDER BY minute,id", (mid,)).fetchall()
        stats = {r["player_id"]: r for r in self.ctx.conn.execute("SELECT * FROM player_match_stats WHERE match_id=?", (mid,))}
        names = {}
        for cid in (hc, ac):
            for p in self.ctx.svc.club_players(cid): names[p["id"]] = p["name"]
        lines = [e["description"] for e in evs]
        lines.append("\nСтатистика игроков:")
        for pid, st in stats.items():
            lines.append(f"{names.get(pid,'?')}: голы {st['goals']}, пасы {st['assists']}, сейвы {st['saves']}, пропущено {st['conceded']}, удары {st['shots']}")
        self.events.setPlainText("\n".join(lines))
        self.ctx.changed()
        QMessageBox.information(self, "Товарищеский матч сохранён", "Повторная симуляция товарищеского матча разрешена кнопкой выше. Официальные матчи сезона пересимулируются только через календарь/сезон.")

class SeasonSimPage(QWidget):
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(head_label("Симуляция сезона"))
        lay.addWidget(muted("Каждый тур сохраняется отдельно: закрытие программы во время симуляции не теряет прогресс — продолжите с ближайшего тура."))
        c, l = card("Регулярный чемпионат")
        row = QHBoxLayout()
        self.seed_spin = QSpinBox(); self.seed_spin.setRange(0, 2**31 - 1); self.seed_spin.setValue(2026)
        self.tours_spin = QSpinBox(); self.tours_spin.setRange(1, 100); self.tours_spin.setValue(5)
        b1 = QPushButton("Симулировать 1 тур"); b1.setObjectName("Primary"); b1.clicked.connect(lambda: self.sim_tours(1))
        b2 = QPushButton("Симулировать N туров"); b2.clicked.connect(lambda: self.sim_tours(self.tours_spin.value()))
        b3 = QPushButton("Симулировать всю регулярку"); b3.clicked.connect(lambda: self.sim_tours(None))
        for w in (QLabel("Seed:"), self.seed_spin, b1, QLabel("Туров:"), self.tours_spin, b2, b3): row.addWidget(w)
        l.addLayout(row); lay.addWidget(c)
        c2, l2 = card("Плей-ин и плей-офф")
        row2 = QHBoxLayout()
        b4 = QPushButton("Построить плей-ин по итогам дивизионов"); b4.clicked.connect(self.build_po)
        b5 = QPushButton("Симулировать весь плей-офф"); b5.setObjectName("Primary"); b5.clicked.connect(self.sim_all_po)
        for w in (b4, b5): row2.addWidget(w)
        row2.addStretch(); l2.addLayout(row2); lay.addWidget(c2)
        self.status = QLabel("—"); lay.addWidget(self.status); lay.addStretch()
        ctx.register_refresh(self.refresh)

    def refresh(self):
        sid = self.ctx.season_id()
        if not sid: self.status.setText("Выберите сезон"); return
        played = self.ctx.conn.execute("SELECT COUNT(*) n FROM matches WHERE season_id=? AND stage='regular'", (sid,)).fetchone()["n"]
        total = self.ctx.conn.execute("SELECT COUNT(*) n FROM fixtures WHERE season_id=?", (sid,)).fetchone()["n"]
        nr = self.ctx.svc.next_round(sid)
        self.status.setText(f"Сыграно матчей регулярки: {played} / {total}. Ближайший тур: {nr if nr else '— (регулярка завершена)'}")

    def sim_tours(self, n):
        sid = self.ctx.season_id()
        if not sid: return
        try:
            if n is None:
                done = self.ctx.svc.simulate_season(sid, seed=self.seed_spin.value())
            else:
                done = 0
                for _ in range(n):
                    nr = self.ctx.svc.next_round(sid)
                    if not nr: break
                    done += self.ctx.svc.simulate_round(sid, nr, seed=self.seed_spin.value() + _)
            QMessageBox.information(self, "Симуляция", f"Симулировано матчей: {done}")
        except Exception as e: _err(self, e)
        self.ctx.changed()

    def build_po(self):
        sid = self.ctx.season_id()
        if not sid: return
        try:
            r = self.ctx.svc.build_playoffs(sid)
            QMessageBox.information(self, "Плей-ин", f"Прямых участников (1-е места): {len(r.get('direct', []))}\nПар плей-ин (2 vs 3): {len(r.get('playin', []))}")
        except Exception as e: _err(self, e)
        self.ctx.changed()

    def sim_all_po(self):
        sid = self.ctx.season_id()
        if not sid: return
        rng = random.Random(self.seed_spin.value())
        try:
            for _guard in range(60):
                progressed = False
                for stage in ("playin", "round16", "quarter", "semi", "final"):
                    for tie in self.ctx.svc.playoff_ties(sid, stage):
                        while not self.ctx.svc.settle_tie(tie["id"]):
                            legs = self.ctx.svc.tie_scores(tie["id"])
                            if tie["format"] == "single" and legs: break
                            if tie["format"] == "best_of_3" and len(legs) >= 3: break
                            if tie["format"] == "two_leg" and len(legs) >= 3: break
                            self.ctx.svc.play_tie_match(tie["id"], seed=rng.randint(0, 2**31 - 1), swap=(len(legs) % 2 == 1))
                            progressed = True
                adv = self.ctx.svc.advance_playoffs(sid)
                if adv["champion"]: break
                if not progressed and not adv["created"]: break
            names = {r["id"]: r["name"] for r in self.ctx.conn.execute("SELECT id,name FROM clubs")}
            champ = self.ctx.svc.advance_playoffs(sid)["champion"]
            QMessageBox.information(self, "Плей-офф", f"Чемпион сезона: {names.get(champ, '—')}" if champ else "Плей-офф завершён частично — подробности на вкладке «Плей-офф».")
        except Exception as e: _err(self, e)
        self.ctx.changed()

class TablesPage(QWidget):
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(head_label("Турнирные таблицы дивизионов"))
        self.tabs = QTabWidget(); lay.addWidget(self.tabs, 1)
        ctx.register_refresh(self.refresh)

    def refresh(self):
        sid = self.ctx.season_id()
        self.tabs.clear()
        if not sid: return
        names = {r["id"]: r["name"] for r in self.ctx.conn.execute("SELECT id,name FROM clubs")}
        tables = self.ctx.svc.division_tables(sid)
        if not tables:
            t = table_widget(["№", "Команда", "И", "В", "ВО", "ПО", "П", "Забито", "Пропущено", "РМ", "Очки", "Форма"])
            rows = []
            for i, r in enumerate(self.ctx.svc.single_table(sid), 1):
                rows.append([i, names.get(r["club_id"], "?"), r["played"], r["w"], r["wo"], r["po"], r["l"], r["gf"], r["ga"], r["gd"], r["points"], "-".join(r["form"])])
            fill_table(t, rows); self.tabs.addTab(t, "Общая таблица (формат single)")
            return
        for divname, tab in tables.items():
            t = table_widget(["№", "Команда", "И", "В", "ВО", "ПО", "П", "Забито", "Пропущено", "РМ", "Очки", "Форма"])
            fill_table(t, [[r["place"], names.get(r["club_id"], "?"), r["played"], r["w"], r["wo"], r["po"], r["l"], r["gf"], r["ga"], r["gd"], r["points"], "-".join(r["form"])] for r in tab])
            self.tabs.addTab(t, divname)

class PlayoffsPage(QWidget):
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(head_label("Плей-ин и плей-офф — сетка"))
        self.view = QPlainTextEdit(); self.view.setReadOnly(True)
        c, l = card("Пары, результаты, суммарный счёт и победители"); l.addWidget(self.view); lay.addWidget(c, 1)
        row = QHBoxLayout()
        b1 = QPushButton("Сыграть следующий матч каждой незавершённой пары"); b1.setObjectName("Primary"); b1.clicked.connect(self.step_all)
        b2 = QPushButton("Обновить/продвинуть сетку"); b2.clicked.connect(lambda: (self.ctx.svc.advance_playoffs(self.ctx.season_id()), self.ctx.changed()))
        for w in (b1, b2): row.addWidget(w)
        row.addStretch(); lay.addLayout(row)
        ctx.register_refresh(self.refresh)

    def refresh(self):
        sid = self.ctx.season_id()
        if not sid: return
        names = {r["id"]: r["name"] for r in self.ctx.conn.execute("SELECT id,name FROM clubs")}
        from ..playoffs import STAGE_RU
        lines = []
        for stage in ("playin", "round16", "quarter", "semi", "final"):
            ties = self.ctx.svc.playoff_ties(sid, stage)
            if not ties: continue
            lines.append(f"\n=== {STAGE_RU.get(stage, stage)} ===")
            for tie in ties:
                scores = self.ctx.svc.tie_scores(tie["id"])
                txt_scores = ", ".join(f"{a}:{b}" for a, b in scores) or "не сыграно"
                total_a = sum(a for a, _ in scores); total_b = sum(b for _, b in scores)
                winner = f" → {names.get(tie['winner_id'], '?')}" if tie["winner_id"] else ""
                lines.append(f"{names.get(tie['team_a'],'?')} — {names.get(tie['team_b'],'?')}  [{txt_scores}]  сумма {total_a}:{total_b}{winner}")
        champ_row = self.ctx.conn.execute("SELECT winner_id FROM playoff_ties WHERE season_id=? AND stage='final' AND winner_id IS NOT NULL", (sid,)).fetchone()
        if champ_row: lines.append(f"\n🏆 Чемпион сезона: {names.get(champ_row['winner_id'], '?')}")
        self.view.setPlainText("\n".join(lines) or "Плей-офф ещё не построен. Завершите регулярный чемпионат и нажмите «Построить плей-ин» на вкладке «Симуляция сезона».")

    def step_all(self):
        sid = self.ctx.season_id()
        if not sid: return
        rng = random.Random()
        try:
            for stage in ("playin", "round16", "quarter", "semi", "final"):
                for tie in self.ctx.svc.playoff_ties(sid, stage):
                    if tie["winner_id"]: continue
                    legs = self.ctx.svc.tie_scores(tie["id"])
                    if tie["format"] == "single" and legs: continue
                    self.ctx.svc.play_tie_match(tie["id"], seed=rng.randint(0, 2**31 - 1), swap=(len(legs) % 2 == 1))
                    self.ctx.svc.settle_tie(tie["id"])
            self.ctx.svc.advance_playoffs(sid)
        except Exception as e: _err(self, e)
        self.ctx.changed()

class StatsPage(QWidget):
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(head_label("Статистика"))
        self.tabs = QTabWidget(); lay.addWidget(self.tabs, 1)
        ctx.register_refresh(self.refresh)

    def refresh(self):
        sid = self.ctx.season_id()
        self.tabs.clear()
        if not sid: return
        names = {r["id"]: r["name"] for r in self.ctx.conn.execute("SELECT id,name FROM clubs")}
        st = self.ctx.svc.player_stats(sid)
        t = table_widget(["Игрок", "Клуб", "Матчи", "Голы", "Пасы", "Г+П", "Голы в ОТ", "Сейвы", "Пропущено"])
        fill_table(t, [[p["name"], names.get(p["club_id"], "?"), p["matches"], p["goals"], p["assists"], p["points_g_a"], p["ot_goals"], p["saves"], p["conceded"]] for p in st])
        self.tabs.addTab(t, "Игроки сезона")
        # клубы
        rows = []
        for div_tables in [self.ctx.svc.division_tables(sid)]:
            for tab in div_tables.values():
                for r in tab: rows.append([names.get(r["club_id"], "?"), r["played"], r["w"] + r["wo"], r["l"] + r["po"], r["gf"], r["ga"], r["gd"], r["points"]])
        if not rows:
            for r in self.ctx.svc.single_table(sid):
                rows.append([names.get(r["club_id"], "?"), r["played"], r["w"] + r["wo"], r["l"] + r["po"], r["gf"], r["ga"], r["gd"], r["points"]])
        t2 = table_widget(["Клуб", "И", "Победы", "Поражения", "Забито", "Пропущено", "РМ", "Очки"])
        fill_table(t2, rows); self.tabs.addTab(t2, "Клубы")
        # рекорды
        rec = self.ctx.svc.records(sid)
        t3 = table_widget(["Рекорд", "Значение"])
        m = rec["highest_scoring_match"]
        fill_table(t3, [
            ["Лучший бомбардир", f"{rec['top_scorer']['name']} — {rec['top_scorer']['goals']}" if rec["top_scorer"] else "—"],
            ["Лучший ассистент", f"{rec['top_assist']['name']} — {rec['top_assist']['assists']}" if rec["top_assist"] else "—"],
            ["Самый результативный матч", f"{names.get(m['home_id'],'?')} {m['home_goals']}:{m['away_goals']} {names.get(m['away_id'],'?')}" if m else "—"],
            ["Самая длинная серия побед", rec["longest_win_streak"]],
            ["Самая длинная серия поражений", rec["longest_loss_streak"]],
        ])
        self.tabs.addTab(t3, "Рекорды")
