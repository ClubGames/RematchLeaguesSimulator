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
        from PySide6.QtWidgets import QSpinBox as _SB
        root = QHBoxLayout(self); root.setContentsMargins(18, 16, 18, 16); root.setSpacing(12)
        left = QVBoxLayout()
        left.addWidget(head_label("Календарь"))
        row = QHBoxLayout()
        self.round_spin = QSpinBox(); self.round_spin.setRange(1, 100); self.round_spin.valueChanged.connect(self.refresh)
        b_prev = QPushButton("◀ Тур"); b_prev.clicked.connect(lambda: self.round_spin.setValue(max(1, self.round_spin.value()-1)))
        b_next = QPushButton("Тур ▶"); b_next.clicked.connect(lambda: self.round_spin.setValue(self.round_spin.value()+1))
        b_sim = QPushButton("Симулировать тур"); b_sim.setObjectName("Primary"); b_sim.clicked.connect(self.sim_round)
        b_goto = QPushButton("К ближайшему туру"); b_goto.clicked.connect(self.goto_next)
        for w in (b_prev, self.round_spin, b_next, b_sim, b_goto): left_row_add(row, w)
        row.addStretch(); left.addLayout(row)
        self.table = table_widget(["Матч", "Счёт", "Статус"])
        c, l = card("Матчи тура (ЗПЛР: 20 матчей — 10 на конференцию)"); l.addWidget(self.table); left.addWidget(c, 1)
        root.addLayout(left, 3)
        # --- ручной ввод результата (режим менеджера) ---
        mc, ml = card("Ввести результат вручную")
        ml.addWidget(muted("Вы сами вводите счёт и авторов голов матча своей команды (или любого матча). Ничья по правилам Rematch невозможна: при равном основном времени отметьте овертайм и счёт с разницей в 1 мяч."))
        self.fx_combo = QComboBox(); self.fx_combo.currentIndexChanged.connect(self._build_scorers)
        ml.addWidget(self.fx_combo)
        srow = QHBoxLayout()
        self.in_hg = QSpinBox(); self.in_hg.setRange(0, 20)
        self.in_ag = QSpinBox(); self.in_ag.setRange(0, 20)
        self.chk_ot = QCheckBox("Овертайм (золотой гол)")
        for w in (QLabel("Голы дом:"), self.in_hg, QLabel("Голы гость:"), self.in_ag, self.chk_ot): srow.addWidget(w)
        ml.addLayout(srow)
        self.home_scorers_box = QWidget(); self.home_scorers_box.setLayout(QVBoxLayout())
        self.away_scorers_box = QWidget(); self.away_scorers_box.setLayout(QVBoxLayout())
        pair = QHBoxLayout()
        ch, lh2 = card("Авторы голов хозяев (Г / П)"); lh2.addWidget(self.home_scorers_box); pair.addWidget(ch)
        ca, la2 = card("Авторы голов гостей (Г / П)"); la2.addWidget(self.away_scorers_box); pair.addWidget(ca)
        ml.addLayout(pair, 1)
        krow = QHBoxLayout()
        self.home_keeper = QComboBox(); self.away_keeper = QComboBox()
        self.home_saves = QSpinBox(); self.home_saves.setRange(0, 60)
        self.away_saves = QSpinBox(); self.away_saves.setRange(0, 60)
        for w in (QLabel("Вратарь хозяев:"), self.home_keeper, QLabel("Сейвы:"), self.home_saves,
                  QLabel("Вратарь гостей:"), self.away_keeper, QLabel("Сейвы:"), self.away_saves): krow.addWidget(w)
        ml.addLayout(krow)
        b_save = QPushButton("Сохранить введённый результат", ); b_save.setObjectName("Primary"); b_save.clicked.connect(self.save_manual)
        ml.addWidget(b_save)
        root.addWidget(mc, 2)
        self._scorer_spins = {}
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
        start = self.ctx.svc.season_start_round(sid)
        self.fx_combo.blockSignals(True); self.fx_combo.clear()
        self._fx_names = names
        for f in self.ctx.conn.execute(
                "SELECT * FROM fixtures WHERE season_id=? AND match_id IS NULL AND round>=? ORDER BY round, home_id LIMIT 200", (sid, start)):
            self.fx_combo.addItem(f"Тур {f['round']}: {names.get(f['home_id'],'?')} — {names.get(f['away_id'],'?')}", f["id"])
        self.fx_combo.blockSignals(False)
        self._build_scorers()

    def _build_scorers(self, *_a):
        for box in (self.home_scorers_box, self.away_scorers_box):
            lay = box.layout()
            while lay.count():
                w = lay.takeAt(0).widget()
                if w: w.deleteLater()
        self._scorer_spins = {}
        fid = self.fx_combo.currentData()
        if not fid: return
        f = self.ctx.conn.execute("SELECT * FROM fixtures WHERE id=?", (fid,)).fetchone()
        for side, (cid, box, keeper_combo) in enumerate((
                (f["home_id"], self.home_scorers_box, self.home_keeper),
                (f["away_id"], self.away_scorers_box, self.away_keeper))):
            keeper_combo.clear()
            for p in self.ctx.svc.club_players(cid):
                keeper_combo.addItem(p["name"], p["id"])
                if not p["available"]: continue
                from PySide6.QtWidgets import QSpinBox as _SB
                r = QHBoxLayout()
                gs = _SB(); gs.setRange(0, 15); as_ = _SB(); as_.setRange(0, 15)
                r.addWidget(QLabel(p["name"])); r.addWidget(gs); r.addWidget(as_); r.addStretch()
                wrap = QWidget(); wrap.setLayout(r); box.layout().addWidget(wrap)
                self._scorer_spins[(side, p["id"])] = (gs, as_)

    def _collect(self, side):
        out = {}
        for (sd, pid), (gs, as_) in self._scorer_spins.items():
            if sd == side and (gs.value() or as_.value()):
                out[pid] = (gs.value(), as_.value())
        return out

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

    def save_manual(self):
        fid = self.fx_combo.currentData()
        if not fid: return QMessageBox.warning(self, "Ошибка", "Нет несыгранных матчей для ввода")
        try:
            self.ctx.svc.enter_result(
                fid, self.in_hg.value(), self.in_ag.value(), overtime=self.chk_ot.isChecked(),
                home_assign=self._collect(0), away_assign=self._collect(1),
                home_keeper_id=self.home_keeper.currentData(), away_keeper_id=self.away_keeper.currentData(),
                home_saves=self.home_saves.value(), away_saves=self.away_saves.value())
            QMessageBox.information(self, "Готово", "Результат введён вручную и сохранён.")
        except Exception as e: _err(self, e)
        self.ctx.changed()

def left_row_add(row, w):
    row.addWidget(w)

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
        self.status = QLabel("—"); lay.addWidget(self.status)
        # --- режим менеджера ---
        c3, l3 = card("Режим менеджера: управляемый клуб")
        mrow = QHBoxLayout()
        self.mgr_combo = QComboBox()
        b_set = QPushButton("Сменить управляемый клуб"); b_set.setObjectName("Primary"); b_set.clicked.connect(self.set_manager_club)
        b_mysim = QPushButton("Симулировать мой следующий матч"); b_mysim.clicked.connect(self.sim_my_next)
        b_manual = QPushButton("Ввести результат вручную…"); b_manual.clicked.connect(self.goto_manual)
        for w in (QLabel("Клуб:"), self.mgr_combo, b_set, b_mysim, b_manual): mrow.addWidget(w)
        l3.addLayout(mrow)
        self.mgr_info = muted("—"); l3.addWidget(self.mgr_info)
        l3.addWidget(muted("Смена управляемого клуба доступна в любой момент (например, после сезона вы можете возглавить другой клуб). Трансферы и ручной ввод — в разделах «Составы» и «Календарь»."))
        lay.addWidget(c3)
        # --- ИИ-клубы, новые игроки, межсезонье ---
        c4, l4 = card("ИИ-клубы: остальные команды ведут себя сами")
        arow = QHBoxLayout()
        self.ai_auto = QCheckBox("ИИ работает автоматически после каждого тура")
        self.ai_auto.stateChanged.connect(lambda st: self.ctx.svc.set_ai_enabled(bool(st)))
        b_ai = QPushButton("Ход ИИ сейчас"); b_ai.setObjectName("Primary"); b_ai.clicked.connect(self.ai_tick_ui)
        b_off = QPushButton("Межсезонье: старение, рост/деградация, новички на рынке"); b_off.clicked.connect(self.offseason_ui)
        for w in (self.ai_auto, b_ai, b_off): arow.addWidget(w)
        arow.addStretch(); l4.addLayout(arow)
        l4.addWidget(muted("ИИ-клубы сами подписывают свободных агентов и новичков, отпускают лишних ветеранов и торгуются между собой. Ваш управляемый клуб ИИ не трогает. Новые игроки разных национальностей и позиций появляются на трансферном рынке (раздел «Составы») сами — по ходу сезона и в межсезонье; очень редко — с высоким рейтингом."))
        self.ai_log = QPlainTextEdit(); self.ai_log.setReadOnly(True); self.ai_log.setMaximumHeight(130)
        self.ai_log.setPlaceholderText("Журнал действий ИИ-клубов появится здесь…")
        l4.addWidget(self.ai_log)
        lay.addWidget(c4); lay.addStretch()
        ctx.register_refresh(self.refresh)

    def ai_tick_ui(self):
        try:
            log = self.ctx.svc.ai_manager_tick()
            self.ai_log.setPlainText("\n".join(log) if log else "ИИ-клубы в этом ходе ничего не изменили (или автоматический ИИ выключен флажком выше).")
        except Exception as e:
            return _err(self, e)
        self.ctx.changed()

    def offseason_ui(self):
        try:
            st = self.ctx.svc.offseason()
            self.ai_log.setPlainText(
                f"Межсезонье выполнено: постарело игроков: {st['aged']}, выросло в рейтинге: {st['grown']}, "
                f"деградировало: {st['declined']}, завершило карьеру: {st['retired']}, новых игроков на рынке: {st['new_agents']}.")
        except Exception as e:
            return _err(self, e)
        self.ctx.changed()

    def set_manager_club(self):
        cid = self.mgr_combo.currentData()
        if cid:
            self.ctx.svc.set_controlled_club(cid)
            QMessageBox.information(self, "Режим менеджера", "Управляемый клуб изменён. Дальнейшие симуляции «моего матча», трансферный рынок и ручной ввод будут от его имени.")
            self.ctx.changed()

    def sim_my_next(self):
        sid = self.ctx.season_id(); cid = self.ctx.svc.controlled_club_id()
        if not sid or not cid: return QMessageBox.warning(self, "Ошибка", "Выберите управляемый клуб")
        try:
            self.ctx.svc.simulate_club_next(sid, cid)
            QMessageBox.information(self, "Матч", "Симулирован следующий матч вашего клуба.")
        except Exception as e: _err(self, e)
        self.ctx.changed()

    def goto_manual(self):
        try: self.ctx.win.nav_buttons[4].click()
        except Exception: pass

    def refresh(self):
        self.ai_auto.blockSignals(True)
        self.ai_auto.setChecked(self.ctx.svc.ai_enabled())
        self.ai_auto.blockSignals(False)
        if not self.ai_log.toPlainText():
            import json as _json
            _raw = self.ctx.get_setting("ai_last_log", "")
            if _raw:
                try: self.ai_log.setPlainText("\n".join(_json.loads(_raw)))
                except Exception: pass
        sid = self.ctx.season_id()
        cur = self.mgr_combo.currentData()
        self.mgr_combo.blockSignals(True); self.mgr_combo.clear()
        for c in self.ctx.conn.execute("SELECT id,name FROM clubs WHERE deleted_at IS NULL ORDER BY name"):
            self.mgr_combo.addItem(c["name"], c["id"])
        self.mgr_combo.blockSignals(False)
        ctrl = self.ctx.svc.controlled_club_id()
        for i in range(self.mgr_combo.count()):
            if self.mgr_combo.itemData(i) == (ctrl or cur): self.mgr_combo.setCurrentIndex(i)
        if ctrl:
            names = {r["id"]: r["name"] for r in self.ctx.conn.execute("SELECT id,name FROM clubs")}
            self.mgr_info.setText(f"Сейчас вы руководите клубом: {names.get(ctrl,'?')} · Бюджет: ${self.ctx.svc.club_budget(ctrl):,}")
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
