"""Страницы сезона: Календарь, Матч, Сезон, Таблицы, Плей-офф, Статистика."""
from __future__ import annotations
import random
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QSpinBox, QMessageBox, QTabWidget, QPlainTextEdit, QCheckBox, QScrollArea)
from PySide6.QtCore import Qt
from .helpers import card, table_widget, fill_table, muted
from .pages_main import head_label, _err
from ..simulator import PlayerView, simulate_match

# Диагнозы травм в протоколе: (подпись, срок в матчах; 30 = долговременный список LTIR до конца сезона)
INJURY_CHOICES = [("— нет травмы —", 0), ("Ушиб · 1 матч", 1), ("Растяжение мышцы · 2 матча", 2),
                  ("Повреждение голеностопа · 3 матча", 3), ("Растяжение связок · 4 матча", 4),
                  ("Травма колена · 5 матчей", 5), ("Разрыв связок · 8 матчей", 8),
                  ("Долговременная травма (LTIR) · до конца сезона", 30)]
JOINT_LABELS = {"zplr": "ЗПЛР", "plr": "ПЛР", "champions": "ЛЧ"}
STAGE_RU = {"qualifying": "квалификация ЛЧ", "playin": "плей-ин", "round16": "1/8", "quarter": "1/4", "semi": "1/2", "final": "финал"}

class CalendarPage(QWidget):
    """Календарь + ручной ввод результата («протокол матча»): счёт, трио на поле, авторы
    голов/передач, вратарь и сейвы — с живой проверкой перед сохранением и автосимуляцией
    остальных матчей тура после ввода."""

    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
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
        self.lc_table = table_widget(["Матч ЛЧ", "Счёт", "Статус"])
        self.lc_table.setMinimumHeight(118)
        _lcc, _lcl = card("🏆 Лига чемпионов (ЛЧ) — этот турнир всегда сверху, а не внизу таблицы"); _lcl.addWidget(self.lc_table); left.addWidget(_lcc)
        self.table = table_widget(["Матч", "Счёт", "Статус"])
        c, l = card("Матчи тура (все лиги сезона: ЗПЛР + ПЛР + ЛЧ)"); l.addWidget(self.table); left.addWidget(c, 1)
        root.addLayout(left, 2)  # календарь уже, протокол матча шире — ввод удобнее
        # --- ручной ввод результата (режим менеджера): протокол матча ---
        mc, ml = card("Ввести результат вручную")
        ml.addWidget(muted("Вы вводите счёт и протокол своего матча (или любого другого). На поле — трио: максимум 3 человека в команде с голами/передачами/сейвами/пропущенными/травмой (вратарь — обычный игрок списка: его сейвы и пропущенные вписываются в его строке). Ничья невозможна: при равном основном времени отметьте овертайм и победный гол."))
        mrow = QHBoxLayout()
        self.btn_my = QPushButton("★ Мой матч"); self.btn_my.setToolTip("Перейти к ближайшему несыгранному матчу управляемого клуба")
        self.btn_my.clicked.connect(self.goto_my_match)
        self.fx_combo = QComboBox(); self.fx_combo.currentIndexChanged.connect(lambda *_: self._build_scorers())
        self.fx_combo.setToolTip("Несыгранные матчи сезона (★ — матч управляемого клуба)")
        mrow.addWidget(self.btn_my); mrow.addWidget(self.fx_combo, 1); ml.addLayout(mrow)
        # счёт по центру, как в трансляции матча
        self.lbl_home_team = QLabel("—"); self.lbl_home_team.setObjectName("TeamName")
        self.lbl_home_team.setAlignment(Qt.AlignCenter); self.lbl_home_team.setWordWrap(True)
        self.lbl_away_team = QLabel("—"); self.lbl_away_team.setObjectName("TeamName")
        self.lbl_away_team.setAlignment(Qt.AlignCenter); self.lbl_away_team.setWordWrap(True)
        self.in_hg = QSpinBox(); self.in_hg.setRange(0, 20); self.in_hg.setObjectName("ScoreSpin"); self.in_hg.setFixedWidth(74); self.in_hg.setAlignment(Qt.AlignCenter)
        self.in_ag = QSpinBox(); self.in_ag.setRange(0, 20); self.in_ag.setObjectName("ScoreSpin"); self.in_ag.setFixedWidth(74); self.in_ag.setAlignment(Qt.AlignCenter)
        colon = QLabel(":"); colon.setObjectName("ScoreColon"); colon.setAlignment(Qt.AlignCenter)
        srow = QHBoxLayout()
        srow.addWidget(self.lbl_home_team, 1); srow.addWidget(self.in_hg); srow.addWidget(colon); srow.addWidget(self.in_ag); srow.addWidget(self.lbl_away_team, 1)
        ml.addLayout(srow)
        orow = QHBoxLayout(); orow.addStretch()
        self.chk_ot = QCheckBox("Овертайм — золотой гол (победа с разницей в 1 мяч)")
        orow.addWidget(self.chk_ot); orow.addStretch(); ml.addLayout(orow)
        self.lbl_valid = QLabel(""); self.lbl_valid.setWordWrap(True); ml.addWidget(self.lbl_valid)
        # сначала все игроки хозяев, ниже — все игроки гостей (вертикально, одним столбцом)
        pair = QVBoxLayout()
        ch, self.home_scorers_box = self._scorer_card("Хозяева: голы / пасы / сейвы / пропущ. / травма", 0)
        ca, self.away_scorers_box = self._scorer_card("Гости: голы / пасы / сейвы / пропущ. / травма", 1)
        pair.addWidget(ch); pair.addWidget(ca); ml.addLayout(pair, 1)
        # вратарь не выделяется отдельно: сейвы/пропущенные вписываются прямо в строке игрока списка
        self.chk_sim_rest = QCheckBox("После ввода симулировать остальные матчи этого тура")
        self.chk_sim_rest.setChecked(True)
        self.chk_sim_rest.setToolTip("Ваш матч введён вручную — остальные команды тура программа сыграет сама (как при симуляции тура)")
        ml.addWidget(self.chk_sim_rest)
        brow = QHBoxLayout()
        self.b_save = QPushButton("Сохранить результат"); self.b_save.setObjectName("Primary"); self.b_save.clicked.connect(self.save_manual)
        b_clear = QPushButton("Сбросить ввод"); b_clear.clicked.connect(self.reset_manual)
        brow.addWidget(self.b_save); brow.addWidget(b_clear); brow.addStretch(); ml.addLayout(brow)
        ml.addWidget(muted("Голы авторов должны в сумме давать счёт своей команды. Сейвы и пропущенные вписываются КАЖДОМУ игроку трио (в Rematch вратарь меняется после гола): сумма пропущенных команды = голам соперника. В трио максимум 3 участника с голами/передачами/сейвами/пропущенными/травмой. ТРАВМА: в колонке «Травма» выберите диагноз и срок (долговременная = LTIR до конца сезона); кнопкой «Замена» оформите выход вместо него запасного — замена не входит в трио и может забивать/спасать в этом матче."))
        root.addWidget(mc, 3)
        self._scorer_spins = {}; self._first_gk = {}
        self._last_fid = "__none__"; self._building = False
        self.in_hg.valueChanged.connect(self._on_score_changed)
        self.in_ag.valueChanged.connect(self._on_score_changed)
        self.chk_ot.toggled.connect(lambda *_: self._validate_manual())
        ctx.register_refresh(self.refresh)

    def _scorer_card(self, title, side=0):
        c, l = card(title)
        hdr = QHBoxLayout()
        for txt, fixed in (("Игрок", 0), ("Голы", 54), ("Пасы", 54), ("Сейвы", 54), ("Пропущ.", 58), ("Травма (диагноз · срок)", 176)):
            h = QLabel(txt); h.setObjectName("Muted")
            if txt.startswith("Травма"):
                h.setToolTip("Диагноз травмы в этом матче и срок восстановления (долговременная — LTIR до конца сезона)")
            if fixed:
                h.setFixedWidth(fixed); h.setAlignment(Qt.AlignCenter)
            hdr.addWidget(h, 1 if not fixed else 0)
        l.addLayout(hdr)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff); scroll.setMinimumHeight(150)
        box = QWidget(); box.setLayout(QVBoxLayout())
        box.layout().setContentsMargins(2, 4, 2, 4); box.layout().setSpacing(3)
        scroll.setWidget(box); l.addWidget(scroll, 1)
        # замена из-за травмы: вышедший игрок не входит в трио (иначе в протоколе >3 человек)
        if not hasattr(self, "_subs"):
            self._subs = {0: {}, 1: {}}; self._sub_in = {}; self._sub_out = {}; self._sub_lbl = {}; self._subs_fid = None; self._sub_names = {}
        srow = QHBoxLayout()
        cin = QComboBox(); cout = QComboBox()
        cin.setToolTip("Вышедший на замену игрок"); cout.setToolTip("Вместо кого (отмечен в колонке «Травма»)")
        self._sub_in[side] = cin; self._sub_out[side] = cout
        badd = QPushButton("Замена +"); badd.clicked.connect(lambda *_: self._add_sub(side))
        bclr = QPushButton("Сброс замен"); bclr.clicked.connect(lambda *_: self._clear_subs(side))
        slbl = QLabel("Замен из-за травм нет"); slbl.setObjectName("Muted"); slbl.setWordWrap(True)
        self._sub_lbl[side] = slbl
        srow.addWidget(QLabel("вышел:")); srow.addWidget(cin, 1); srow.addWidget(QLabel("вместо:")); srow.addWidget(cout, 1)
        srow.addWidget(badd); srow.addWidget(bclr); l.addLayout(srow); l.addWidget(slbl)
        return c, box

    def _refresh_subs_label(self, side):
        subs = getattr(self, "_subs", {}).get(side, {})
        names = getattr(self, "_sub_names", {})
        if not subs:
            self._sub_lbl[side].setText("Замен из-за травм нет")
        else:
            self._sub_lbl[side].setText("Замены: " + "; ".join(
                f"{names.get(i, '?')} вместо {names.get(o, '?')}" for i, o in subs.items()))

    def _add_sub(self, side):
        if not hasattr(self, "_subs"):
            return
        cin, cout = self._sub_in[side], self._sub_out[side]
        i_id, o_id = cin.currentData(), cout.currentData()
        if not i_id or not o_id or i_id == o_id:
            return
        entry = self._scorer_spins.get((side, o_id))
        if not entry or not (entry[4].currentData() or 0):
            self._sub_lbl[side].setText("Сначала укажите травму у поменяемого игрока (колонка «Травма» > 0)")
            return
        self._subs[side][i_id] = o_id
        self._refresh_subs_label(side)
        self._validate_manual()

    def _clear_subs(self, side):
        if hasattr(self, "_subs"):
            self._subs[side] = {}
            self._refresh_subs_label(side)
            self._validate_manual()

    def _joint_seasons(self):
        """Сезоны одного номера сразу в трёх лигах (ЗПЛР + ПЛР + ЛЧ): календарь показывает
        матчи всех лиг сезона, чтобы ЛЧ не терялась при выбранной лиге ЗПЛР/ПЛР."""
        conn = self.ctx.conn
        cur = self.ctx.season_id()
        if not cur:
            return {}
        row = conn.execute("SELECT league_id,number FROM seasons WHERE id=?", (cur,)).fetchone()
        if not row:
            return {}
        kind_row = conn.execute("SELECT kind FROM leagues WHERE id=?", (row["league_id"],)).fetchone()
        kind = kind_row["kind"] if kind_row else ""
        if kind not in JOINT_LABELS:
            return {kind: cur}
        out = {}
        for lg in conn.execute("SELECT id,kind FROM leagues WHERE kind IN ('zplr','plr','champions') ORDER BY id"):
            r = conn.execute("SELECT id FROM seasons WHERE league_id=? AND number=?", (lg["id"], row["number"])).fetchone()
            if r:
                out[lg["kind"]] = r["id"]
        out[kind] = cur
        return out

    def refresh(self):
        sid = self.ctx.season_id()
        if not sid: return
        joint = self._joint_seasons()
        self.round_spin.blockSignals(True)
        mx = 1
        for _sj in joint.values():
            _m = self.ctx.conn.execute("SELECT COALESCE(MAX(round),1) m FROM fixtures WHERE season_id=?", (_sj,)).fetchone()["m"]
            mx = max(mx, _m or 1)
        self.round_spin.setMaximum(mx); self.round_spin.blockSignals(False)
        names = {r["id"]: r["name"] for r in self.ctx.conn.execute("SELECT id,name FROM clubs")}
        rnd = self.round_spin.value()
        table_rows = []
        for _kind in ("zplr", "plr", "champions"):
            _sj = joint.get(_kind)
            if not _sj:
                continue
            _lbl = JOINT_LABELS.get(_kind, _kind)
            for r in self.ctx.conn.execute(
                    "SELECT f.*, m.home_goals hg, m.away_goals ag, m.overtime ot FROM fixtures f LEFT JOIN matches m ON m.id=f.match_id "
                    "WHERE f.season_id=? AND f.round=? ORDER BY f.home_id", (_sj, rnd)):
                table_rows.append([f"{_lbl}: {names.get(r['home_id'],'?')} — {names.get(r['away_id'],'?')}",
                                   f"{r['hg']}:{r['ag']}" + (" ОТ" if r["ot"] else "") if r["hg"] is not None else "—",
                                   "Сыгран" if r["match_id"] else "Не сыгран"])
        # пары плей-офф ЛЧ показываются отдельным блоком ЛЧ сверху календаря (lc_table заполняется ниже)
        _lc_sid = joint.get("champions")
        fill_table(self.table, table_rows)
        # отдельный блок ЛЧ: пары плей-офф и групповые матчи ЛЧ видны сразу, а не строками внизу общей таблицы
        _lc_rows = []
        if not _lc_sid:
            _lc_rows.append(["Сезона ЛЧ с этим номером нет — ЛЧ создаётся при общем старте сезона («Симуляция сезона»)", "", ""])
        else:
            _lc_ties = self.ctx.svc.playoff_ties(_lc_sid)
            for _t in _lc_ties:
                _t_scores = self.ctx.svc.tie_scores(_t["id"])
                _t_txt = ", ".join(f"{_a}:{_b}" for _a, _b in _t_scores) or "—"
                if _t_scores:
                    _t_txt += f" (сумма {sum(_a for _a, _ in _t_scores)}:{sum(_b for _, _b in _t_scores)})"
                _t_st = f"Победитель: {names.get(_t['winner_id'], '?')}" if _t["winner_id"] else ("Идёт" if _t_scores else "Не сыгран")
                _lc_rows.append([f"ЛЧ · {STAGE_RU.get(_t['stage'], _t['stage'])}: {names.get(_t['team_a'], '?')} — {names.get(_t['team_b'], '?')}", _t_txt, _t_st])
            if not _lc_ties:
                for _r in self.ctx.conn.execute(
                        "SELECT f.*, m.home_goals hg, m.away_goals ag, m.overtime ot FROM fixtures f LEFT JOIN matches m ON m.id=f.match_id "
                        "WHERE f.season_id=? AND f.round=? ORDER BY f.home_id", (_lc_sid, rnd)):
                    _lc_rows.append([f"ЛЧ · Тур {rnd}: {names.get(_r['home_id'], '?')} — {names.get(_r['away_id'], '?')}",
                                     f"{_r['hg']}:{_r['ag']}" + (" ОТ" if _r["ot"] else "") if _r["hg"] is not None else "—",
                                     "Сыгран" if _r["match_id"] else "Не сыгран"])
                if not _lc_rows:
                    _lc_rows.append(["В этом туре матчей ЛЧ нет; группы ЛЧ появятся после квалификации — страница «Плей-офф и ЛЧ»", "", ""])
        fill_table(self.lc_table, _lc_rows)
        controlled = self.ctx.svc.controlled_club_id()
        prev_fid = self.fx_combo.currentData()
        self.fx_combo.blockSignals(True); self.fx_combo.clear()
        self._fx_names = names
        items = []
        for _kind in ("zplr", "plr", "champions"):
            _sj = joint.get(_kind)
            if not _sj:
                continue
            _lbl = JOINT_LABELS.get(_kind, _kind)
            _start = self.ctx.svc.season_start_round(_sj)
            for f in self.ctx.conn.execute(
                    "SELECT * FROM fixtures WHERE season_id=? AND match_id IS NULL AND round>=? ORDER BY round, home_id LIMIT 400", (_sj, _start)):
                is_mine = controlled is not None and controlled in (f["home_id"], f["away_id"])
                self.fx_combo.addItem(f"{'★ ' if is_mine else ''}{_lbl} · Тур {f['round']}: {names.get(f['home_id'],'?')} — {names.get(f['away_id'],'?')}", f["id"])
                items.append((f["id"], is_mine))
        pick = 0
        for i, (fid, is_mine) in enumerate(items):
            if fid == prev_fid:
                pick = i; break
        else:
            for i, (fid, is_mine) in enumerate(items):
                if is_mine:
                    pick = i; break
        if items: self.fx_combo.setCurrentIndex(pick)
        self.fx_combo.blockSignals(False)
        self._build_scorers()

    def _build_scorers(self, *_a):
        if getattr(self, "_building", False):
            return
        self._building = True
        try:
            for box in (self.home_scorers_box, self.away_scorers_box):
                lay = box.layout()
                while lay.count():
                    w = lay.takeAt(0).widget()
                    if w:
                        # сразу прячем и отсоединяем: отложенное удаление иначе рисует старые
                        # строки поверх новых при перестройке списка
                        w.hide(); w.setParent(None); w.deleteLater()
            self._scorer_spins = {}
            fid = self.fx_combo.currentData()
            if fid != self._last_fid:
                self._reset_score_inputs()
            self._last_fid = fid
            if not fid:
                self.lbl_home_team.setText("—"); self.lbl_away_team.setText("—")
                return
            f = self.ctx.conn.execute("SELECT * FROM fixtures WHERE id=?", (fid,)).fetchone()
            if f is None:
                return
            names = getattr(self, "_fx_names", {}) or {r["id"]: r["name"] for r in self.ctx.conn.execute("SELECT id,name FROM clubs")}
            self.lbl_home_team.setText(names.get(f["home_id"], "?"))
            self.lbl_away_team.setText(names.get(f["away_id"], "?"))
            pos_short = {"Вратарь": "ВР", "Защитник": "ЗАЩ", "Полузащитник": "ПЗ", "Нападающий": "НАП"}
            self._first_gk = {}
            for side, (cid, box) in enumerate((
                    (f["home_id"], self.home_scorers_box),
                    (f["away_id"], self.away_scorers_box))):
                players = self.ctx.svc.club_players(cid)
                # вратарь — просто игрок списка: запоминаем первого доступного голкипера
                # только для автоподстановки пропущенных при вводе счёта
                by_pos = sorted(players, key=lambda p: (p["position"] != "Вратарь", not p["available"], p["number"] or 0))
                _gk = next((p for p in by_pos if p["position"] == "Вратарь" and p["available"]),
                           next((p for p in by_pos if p["available"]), None))
                self._first_gk[side] = _gk["id"] if _gk else None
                if not hasattr(self, "_subs"):
                    self._subs = {0: {}, 1: {}}; self._sub_in = {}; self._sub_out = {}; self._sub_lbl = {}; self._subs_fid = None; self._sub_names = {}
                if self._subs_fid != fid:
                    self._subs = {0: {}, 1: {}}
                self._subs_fid = fid
                for _combo in (self._sub_in.get(side), self._sub_out.get(side)):
                    if _combo is not None:
                        _combo.blockSignals(True); _combo.clear()
                        for _p in players:
                            if _p["available"]:
                                _combo.addItem(f"№{_p['number']} {_p['name']}", _p["id"])
                                self._sub_names[_p["id"]] = _p["name"]
                        _combo.blockSignals(False)
                if side in getattr(self, "_sub_lbl", {}):
                    self._refresh_subs_label(side)
                for p in players:
                    r = QHBoxLayout(); r.setContentsMargins(2, 2, 2, 2); r.setSpacing(6)
                    label = f"№{p['number']}  {p['name']}  ·  {pos_short.get(p['position'], p['position'])}"
                    if not p["available"]:
                        label += "  (недоступен)"
                    lbl = QLabel(label)
                    lbl.setWordWrap(False); lbl.setMinimumWidth(0)
                    from PySide6.QtGui import QFontMetrics as _FM
                    lbl.setText(_FM(lbl.font()).elidedText(label, Qt.ElideRight, 150))
                    if not p["available"]:
                        lbl.setStyleSheet("color:#64748f")
                    gs = QSpinBox(); gs.setRange(0, 15); gs.setFixedWidth(54); gs.setAlignment(Qt.AlignCenter)
                    as_ = QSpinBox(); as_.setRange(0, 15); as_.setFixedWidth(54); as_.setAlignment(Qt.AlignCenter)
                    sv = QSpinBox(); sv.setRange(0, 60); sv.setFixedWidth(54); sv.setAlignment(Qt.AlignCenter)
                    cs = QSpinBox(); cs.setRange(0, 15); cs.setFixedWidth(58); cs.setAlignment(Qt.AlignCenter)
                    inj = QComboBox(); inj.setFixedWidth(176)
                    for _txt, _val in INJURY_CHOICES:
                        inj.addItem(_txt, _val)
                    inj.setToolTip("Диагноз травмы в этом матче и срок восстановления (долговременная — LTIR до конца сезона)")
                    if not p["available"]:
                        gs.setEnabled(False); as_.setEnabled(False); sv.setEnabled(False); cs.setEnabled(False); inj.setEnabled(False)
                    for _sp in (gs, as_, sv, cs):
                        _sp.valueChanged.connect(lambda *_: self._validate_manual())
                    inj.currentIndexChanged.connect(lambda *_: self._validate_manual())
                    r.addWidget(lbl, 1); r.addWidget(gs); r.addWidget(as_); r.addWidget(sv); r.addWidget(cs); r.addWidget(inj)
                    wrap = QWidget(); wrap.setLayout(r); wrap.setMinimumHeight(32); box.layout().addWidget(wrap)
                    self._scorer_spins[(side, p["id"])] = (gs, as_, sv, cs, inj)
                box.layout().addStretch()
        finally:
            self._building = False
        self._validate_manual()

    def _collect(self, side):
        out = {}
        for (sd, pid), (gs, as_, _sv, _cs, _inj) in self._scorer_spins.items():
            if sd == side and (gs.value() or as_.value()):
                out[pid] = (gs.value(), as_.value())
        return out

    def _collect_stats(self, side):
        """Сейвы/пропущенные каждого игрока (правило Rematch: вратарь меняется после гола,
        поэтому сейвы и пропущенные вписываются любому из трио, а не только вратарю)."""
        out = {}
        subs = getattr(self, "_subs", {}).get(side, {})
        for (sd, pid), (_gs, _as, sv, cs, inj) in self._scorer_spins.items():
            _im = inj.currentData() or 0
            if sd == side and (sv.value() or cs.value() or _im or pid in subs):
                out[pid] = {"saves": sv.value(), "conceded": cs.value(),
                            "injured_matches": _im,
                            "injury_text": inj.currentText() if _im else "",
                            "sub_for": subs.get(pid)}
        return out

    def _reset_score_inputs(self):
        self.in_hg.setValue(0); self.in_ag.setValue(0)
        self.chk_ot.setChecked(False)

    def _on_score_changed(self, *_a):
        # если пропущенные ещё не распределены — по умолчанию все на первого вратаря в списке игроков
        for side, opp in ((0, self.in_ag.value()), (1, self.in_hg.value())):
            kid = getattr(self, "_first_gk", {}).get(side)
            entry = self._scorer_spins.get((side, kid)) if kid else None
            if entry and all(v[3].value() == 0 for (sd, _p), v in self._scorer_spins.items() if sd == side):
                entry[3].setValue(opp)
        self._validate_manual()

    def _validate_manual(self):
        if getattr(self, "_building", False):
            return
        hg, ag, ot = self.in_hg.value(), self.in_ag.value(), self.chk_ot.isChecked()
        problems = []
        fid = self.fx_combo.currentData()
        if not fid:
            problems.append("нет несыгранных матчей для ввода")
        ha, aa = self._collect(0), self._collect(1)
        if hg == ag:
            problems.append("ничья невозможна — укажите победный гол и отметьте овертайм")
        elif ot and abs(hg - ag) != 1:
            problems.append("в овертайме разница счёта — ровно 1 мяч (золотой гол)")
        h_assigned = sum(g for g, _a in ha.values()); a_assigned = sum(g for g, _a in aa.values())
        if h_assigned != hg:
            problems.append(f"голы хозяев: распределено {h_assigned} из {hg}")
        if a_assigned != ag:
            problems.append(f"голы гостей: распределено {a_assigned} из {ag}")
        hs, as_ = self._collect_stats(0), self._collect_stats(1)
        conc_h = sum(v["conceded"] for v in hs.values()); conc_a = sum(v["conceded"] for v in as_.values())
        if hs and conc_h != ag:
            problems.append(f"пропущенные хозяев: распределено {conc_h} из {ag} голов гостей — впишите пропущенные каждому игроку трио")
        if as_ and conc_a != hg:
            problems.append(f"пропущенные гостей: распределено {conc_a} из {hg} голов хозяев — впишите пропущенные каждому игроку трио")
        for side_idx, (side_name, assign, _ps) in enumerate((("хозяев", ha, hs), ("гостей", aa, as_))):
            _subids = set(getattr(self, "_subs", {}).get(side_idx, {}))
            trio = {pid for pid, (g, a) in assign.items() if g or a} - _subids
            trio |= {pid for pid, v in _ps.items() if (v["saves"] or v["conceded"] or v.get("injured_matches")) and pid not in _subids}
            if len(trio) > 3:
                problems.append(f"у {side_name} больше 3 участников трио — максимум 3 (замены из-за травм в трио не входят)")
            for _pid, _for in getattr(self, "_subs", {}).get(side_idx, {}).items():
                if _for not in _ps or not _ps[_for].get("injured_matches"):
                    problems.append(f"у {side_name}: замена вместо игрока без отмеченной травмы")
        if problems:
            self.lbl_valid.setText("✗ " + "; ".join(problems) + ".")
            self.lbl_valid.setStyleSheet("color:#f87171;font-weight:600")
            self.b_save.setEnabled(False)
        else:
            extra = " (овертайм, золотой гол)" if ot else ""
            self.lbl_valid.setText(f"✓ Можно сохранять: {hg}:{ag}{extra}, голы распределены полностью.")
            self.lbl_valid.setStyleSheet("color:#34d399;font-weight:600")
            self.b_save.setEnabled(True)

    def reset_manual(self):
        for gs, as_, sv, cs, inj in self._scorer_spins.values():
            gs.setValue(0); as_.setValue(0); sv.setValue(0); cs.setValue(0); inj.setCurrentIndex(0)
        if hasattr(self, "_subs"):
            self._subs = {0: {}, 1: {}}
            for _sd in (0, 1):
                if _sd in self._sub_lbl:
                    self._refresh_subs_label(_sd)
        self._reset_score_inputs()
        self._validate_manual()

    def goto_my_match(self):
        cid = self.ctx.svc.controlled_club_id()
        if not cid:
            QMessageBox.information(self, "Мой матч", "Управляемый клуб не выбран. Выберите его на Главной карточкой «Мой клуб» или в «Симуляции сезона».")
            return
        names = getattr(self, "_fx_names", {})
        for i in range(self.fx_combo.count()):
            fid = self.fx_combo.itemData(i)
            f = self.ctx.conn.execute("SELECT home_id, away_id FROM fixtures WHERE id=?", (fid,)).fetchone()
            if f and cid in (f["home_id"], f["away_id"]):
                self.fx_combo.setCurrentIndex(i)
                return
        QMessageBox.information(self, "Мой матч", "Ближайших несыгранных матчей управляемого клуба в списке нет.")

    def goto_next(self):
        sid = self.ctx.season_id()
        if sid:
            nr = self.ctx.svc.next_round(sid)
            if nr: self.round_spin.setValue(nr)
            self.refresh()

    def sim_round(self):
        sids = list(self._joint_seasons().values()) or ([self.ctx.season_id()] if self.ctx.season_id() else [])
        if not sids: return
        try:
            n = 0
            for _sj in sids:
                n += self.ctx.svc.simulate_round(_sj, self.round_spin.value())
            QMessageBox.information(self, "Тур", f"Симулировано матчей: {n}")
        except Exception as e: _err(self, e)
        self.ctx.changed()

    def save_manual(self):
        fid = self.fx_combo.currentData()
        if not fid: return QMessageBox.warning(self, "Ошибка", "Нет несыгранных матчей для ввода")
        f = self.ctx.conn.execute("SELECT * FROM fixtures WHERE id=?", (fid,)).fetchone()
        try:
            self.ctx.svc.enter_result(
                fid, self.in_hg.value(), self.in_ag.value(), overtime=self.chk_ot.isChecked(),
                home_assign=self._collect(0), away_assign=self._collect(1),
                home_saves=0, away_saves=0,
                home_player_stats=self._collect_stats(0) or None, away_player_stats=self._collect_stats(1) or None)
        except Exception as e:
            _err(self, e)
            return
        simmed = 0
        if self.chk_sim_rest.isChecked() and f is not None:
            try:
                simmed = self.ctx.svc.simulate_round(f["season_id"], f["round"])
            except Exception as e:
                _err(self, e)
        self.ctx.changed()
        msg = "Результат введён вручную и сохранён."
        if self.chk_sim_rest.isChecked():
            if simmed:
                msg += f"\nОстальные матчи тура {f['round']} просимулированы: {simmed}."
            else:
                msg += f"\nДругих несыгранных матчей в туре {f['round']} не осталось."
        QMessageBox.information(self, "Готово", msg)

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
            QMessageBox.information(self, "Плей-офф", f"Прямых участников плей-офф: {len(r.get('direct', []))}\nПар плей-ин/квалификации для построения сетки: {len(r.get('playin', []))}")
        except Exception as e: _err(self, e)
        self.ctx.changed()

    def sim_all_po(self):
        sid = self.ctx.season_id()
        if not sid: return
        rng = random.Random(self.seed_spin.value())
        try:
            for _guard in range(60):
                progressed = False
                for stage in ("qualifying", "playin", "round16", "quarter", "semi", "final"):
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
        lay.addWidget(head_label("Плей-ин, плей-офф и Лига чемпионов"))
        self.view = QPlainTextEdit(); self.view.setReadOnly(True)
        self.lc_view = QPlainTextEdit(); self.lc_view.setReadOnly(True)
        _lcc, _lcl = card("🏆 Лига чемпионов (ЛЧ) — сезон того же номера: пары, группы и кнопки игры здесь же"); _lcl.addWidget(self.lc_view); lay.addWidget(_lcc, 1)
        c, l = card("Пары, результаты, суммарный счёт и победители (выбранная лига)"); l.addWidget(self.view); lay.addWidget(c, 2)
        row = QHBoxLayout()
        b1 = QPushButton("Сыграть следующий матч каждой незавершённой пары (выбранная лига)"); b1.setObjectName("Primary"); b1.clicked.connect(self.step_all)
        b2 = QPushButton("Обновить/продвинуть сетку (выбранная лига)"); b2.clicked.connect(lambda: self._advance_sid(self.ctx.season_id()))
        for w in (b1, b2): row.addWidget(w)
        row.addStretch(); lay.addLayout(row)
        row2 = QHBoxLayout()
        self.b_lc_step = QPushButton("Сыграть следующий матч каждой незавершённой пары ЛЧ"); self.b_lc_step.setObjectName("Primary"); self.b_lc_step.clicked.connect(self.step_lc)
        self.b_lc_adv = QPushButton("Обновить/продвинуть сетку ЛЧ"); self.b_lc_adv.clicked.connect(lambda: self._advance_sid(self._lc_season_id()))
        for w in (self.b_lc_step, self.b_lc_adv): row2.addWidget(w)
        row2.addStretch(); lay.addLayout(row2)
        ctx.register_refresh(self.refresh)

    def refresh(self):
        sid = self.ctx.season_id()
        if not sid: return
        names = {r["id"]: r["name"] for r in self.ctx.conn.execute("SELECT id,name FROM clubs")}
        from ..playoffs import STAGE_RU
        lines = self._ties_lines(sid, names)
        _lc_sid = self._lc_season_id()
        self.b_lc_step.setEnabled(bool(_lc_sid) and _lc_sid != sid)
        self.b_lc_adv.setEnabled(bool(_lc_sid) and _lc_sid != sid)
        if _lc_sid and _lc_sid != sid:
            self.lc_view.setPlainText("\n".join(self._ties_lines(_lc_sid, names)) or self._lc_participants_text(_lc_sid, names))
        elif _lc_sid:
            self.lc_view.setPlainText("Выбран сейчас сам сезон Лиги чемпионов: её пары показаны в блоке ниже. Отдельные кнопки ЛЧ здесь не нужны.")
        else:
            self.lc_view.setPlainText("Сезона Лиги чемпионов с этим номером ещё нет. ЛЧ создаётся при общем старте сезона на странице «Симуляция сезона» (ЗПЛР + ПЛР + ЛЧ одновременно).")
        self.view.setPlainText("\n".join(lines) or "Плей-офф ещё не построен. Завершите регулярный чемпионат и нажмите «Построить плей-ин» на вкладке «Симуляция сезона».")

    def _ties_lines(self, sid, names):
        from ..playoffs import STAGE_RU
        lines = []
        for stage in ("qualifying", "playin", "round16", "quarter", "semi", "final"):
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
        return lines

    def _lc_season_id(self):
        """Сезон Лиги чемпионов с тем же номером, что у выбранного сезона (ЛЧ не теряется
        при выбранной лиге ЗПЛР или ПЛР)."""
        sid = self.ctx.season_id()
        if not sid: return None
        row = self.ctx.conn.execute("SELECT number FROM seasons WHERE id=?", (sid,)).fetchone()
        if not row: return None
        lc = self.ctx.conn.execute("SELECT id FROM leagues WHERE kind='champions'").fetchone()
        if not lc: return None
        r = self.ctx.conn.execute("SELECT id FROM seasons WHERE league_id=? AND number=?", (lc["id"], row["number"])).fetchone()
        return r["id"] if r else None

    def _lc_participants_text(self, lc_sid, names):
        rows = self.ctx.conn.execute(
            "SELECT c.name nm, d.letter lt FROM club_seasons cs JOIN clubs c ON c.id=cs.club_id "
            "LEFT JOIN divisions d ON d.id=cs.division_id WHERE cs.season_id=? ORDER BY d.letter, c.name", (lc_sid,)).fetchall()
        if not rows:
            return "Сезон ЛЧ создан, но участников пока нет."
        if any(r["lt"] for r in rows):
            out = []; cur = None
            for r in rows:
                if r["lt"] != cur:
                    cur = r["lt"]; out.append(f"\nГруппа {cur or '—'}:")
                out.append(f"  {r['nm']}")
            return ("Группы Лиги чемпионов:" + "\n".join(out) +
                    "\n\nКалендарь группового этапа — в разделе «Календарь» (блок ЛЧ сверху).")
        return ("Квалификация ЛЧ ещё не завершена — группы появятся после пар квалификации (кнопки ЛЧ на этой странице).\nУчастники ЛЧ: " +
                ", ".join(r["nm"] for r in rows))

    def _advance_sid(self, sid):
        if not sid: return
        try:
            self.ctx.svc.advance_playoffs(sid)
        except Exception as e: _err(self, e)
        self.ctx.changed()

    def _step_sid(self, sid):
        if not sid: return
        rng = random.Random()
        try:
            for stage in ("qualifying", "playin", "round16", "quarter", "semi", "final"):
                for tie in self.ctx.svc.playoff_ties(sid, stage):
                    if tie["winner_id"]: continue
                    legs = self.ctx.svc.tie_scores(tie["id"])
                    if tie["format"] == "single" and legs: continue
                    self.ctx.svc.play_tie_match(tie["id"], seed=rng.randint(0, 2**31 - 1), swap=(len(legs) % 2 == 1))
                    self.ctx.svc.settle_tie(tie["id"])
            self.ctx.svc.advance_playoffs(sid)
        except Exception as e: _err(self, e)
        self.ctx.changed()

    def step_all(self):
        self._step_sid(self.ctx.season_id())

    def step_lc(self):
        self._step_sid(self._lc_season_id())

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
