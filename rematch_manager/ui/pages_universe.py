"""Служебная панель «Вселенная»: прямые правки любых клубов/игроков/сезонов
БЕЗ проверки правил лиги (потолок зарплат, лимиты состава) — по запросу пользователя.
Обычные страницы правил не обходят; здесь всё делается напрямую через Service.god_*."""
from __future__ import annotations
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QLineEdit, QSpinBox, QMessageBox, QCheckBox)
from .helpers import card, muted
from .pages_main import head_label, _err
from ..ratings import POSITIONS


class UniversePage(QWidget):
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(head_label("Вселенная (служебная панель)"))
        lay.addWidget(muted("Здесь можно менять что угодно у любых клубов и игроков — лимиты лиги (потолок зарплат, максимум 8, минимум 2 вратаря) на этой панели НЕ проверяются. "
                             "Осторожно: правки применяются сразу и в историю матчей не откатываются (кроме специального сброса сезона)."))

        # --- клуб ---
        cc, cl = card("Клуб")
        row = QHBoxLayout()
        self.club_combo = QComboBox(); self.club_combo.currentIndexChanged.connect(self._fill_club)
        row.addWidget(QLabel("Клуб:")); row.addWidget(self.club_combo, 1); cl.addLayout(row)
        r2 = QHBoxLayout()
        self.in_name = QLineEdit(); self.in_name.setPlaceholderText("Название")
        self.in_country = QLineEdit(); self.in_country.setPlaceholderText("Страна")
        self.sp_strength = QSpinBox(); self.sp_strength.setRange(1, 99); self.sp_strength.setPrefix("Сила ")
        self.sp_prestige = QSpinBox(); self.sp_prestige.setRange(0, 100); self.sp_prestige.setPrefix("Престиж ")
        self.sp_budget = QSpinBox(); self.sp_budget.setRange(0, 10**9); self.sp_budget.setPrefix("Бюджет $"); self.sp_budget.setFixedWidth(170)
        self.chk_active = QCheckBox("Активен")
        r2.addWidget(self.in_name, 2); r2.addWidget(self.in_country, 1); r2.addWidget(self.sp_strength)
        r2.addWidget(self.sp_prestige); r2.addWidget(self.sp_budget); r2.addWidget(self.chk_active)
        cl.addLayout(r2)
        r3 = QHBoxLayout()
        b_save = QPushButton("Сохранить клуб"); b_save.setObjectName("Primary"); b_save.clicked.connect(self._save_club)
        b_ctrl = QPushButton("Сделать управляемым"); b_ctrl.clicked.connect(self._set_controlled)
        b_del = QPushButton("Удалить клуб (мягко)"); b_del.clicked.connect(self._delete_club)
        b_res = QPushButton("Восстановить клуб"); b_res.clicked.connect(self._restore_club)
        for b in (b_save, b_ctrl, b_del, b_res):
            r3.addWidget(b)
        r3.addStretch(); cl.addLayout(r3)
        lay.addWidget(cc)

        # --- игрок ---
        pc, pl = card("Игрок выбранного клуба или свободный агент (пункт «— свободные агенты —» в списке клубов)")
        prow = QHBoxLayout()
        self.player_combo = QComboBox(); self.player_combo.currentIndexChanged.connect(self._fill_player)
        prow.addWidget(QLabel("Игрок:")); prow.addWidget(self.player_combo, 1); pl.addLayout(prow)
        pr2 = QHBoxLayout()
        self.p_first = QLineEdit(); self.p_first.setPlaceholderText("Имя")
        self.p_last = QLineEdit(); self.p_last.setPlaceholderText("Фамилия")
        self.p_pos = QComboBox(); self.p_pos.addItems(POSITIONS)
        self.p_age = QSpinBox(); self.p_age.setRange(14, 60); self.p_age.setPrefix("Возраст ")
        self.p_num = QSpinBox(); self.p_num.setRange(0, 99); self.p_num.setPrefix("№ ")
        pr2.addWidget(self.p_first); pr2.addWidget(self.p_last); pr2.addWidget(self.p_pos); pr2.addWidget(self.p_age); pr2.addWidget(self.p_num)
        pl.addLayout(pr2)
        pr3 = QHBoxLayout()
        self.p_salary = QSpinBox(); self.p_salary.setRange(0, 10**8); self.p_salary.setPrefix("Зарплата $"); self.p_salary.setFixedWidth(170)
        self.p_years = QSpinBox(); self.p_years.setRange(0, 15); self.p_years.setPrefix("Контракт, лет ")
        self.p_inj = QSpinBox(); self.p_inj.setRange(-1, 40); self.p_inj.setPrefix("Травма, матчей (-1=LTIR) ")
        self.p_inj_txt = QLineEdit(); self.p_inj_txt.setPlaceholderText("Причина травмы")
        self.chk_ltir = QCheckBox("LTIR"); self.chk_loan = QCheckBox("Аренда"); self.chk_avail = QCheckBox("Доступен")
        pr3.addWidget(self.p_salary); pr3.addWidget(self.p_years); pr3.addWidget(self.p_inj); pr3.addWidget(self.p_inj_txt, 1)
        pr3.addWidget(self.chk_ltir); pr3.addWidget(self.chk_loan); pr3.addWidget(self.chk_avail)
        pl.addLayout(pr3)
        pr4 = QHBoxLayout()
        b_psave = QPushButton("Сохранить игрока"); b_psave.setObjectName("Primary"); b_psave.clicked.connect(self._save_player)
        self.move_combo = QComboBox()
        b_move = QPushButton("Перевести в клуб →"); b_move.clicked.connect(self._move_player)
        b_free = QPushButton("Сделать свободным агентом"); b_free.clicked.connect(self._move_free)
        b_heal = QPushButton("Вылечить"); b_heal.clicked.connect(self._heal_player)
        for b in (b_psave, b_move, b_free, b_heal):
            pr4.addWidget(b)
        pr4.addWidget(self.move_combo); pr4.addStretch(); pl.addLayout(pr4)
        lay.addWidget(pc)

        # --- сезон и лига ---
        sc, sl = card("Сезон текущей лиги и правила лиги")
        srow = QHBoxLayout()
        self.season_combo = QComboBox()
        b_sim = QPushButton("Симулировать весь сезон"); b_sim.clicked.connect(self._sim_season)
        b_fin = QPushButton("Завершить сезон"); b_fin.clicked.connect(self._finish_season)
        b_reset = QPushButton("Сбросить результаты сезона"); b_reset.setObjectName("Danger"); b_reset.clicked.connect(self._reset_season)
        srow.addWidget(QLabel("Сезон:")); srow.addWidget(self.season_combo, 1); srow.addWidget(b_sim); srow.addWidget(b_fin); srow.addWidget(b_reset)
        sl.addLayout(srow)
        lrow = QHBoxLayout()
        self.sp_cap = QSpinBox(); self.sp_cap.setRange(0, 10**8); self.sp_cap.setPrefix("Потолок зарплат $ (0 — без потолка)"); self.sp_cap.setFixedWidth(300)
        b_cap = QPushButton("Применить потолок"); b_cap.clicked.connect(self._set_cap)
        b_healall = QPushButton("Вылечить всех травмированных"); b_healall.clicked.connect(self._heal_all)
        b_recalc = QPushButton("Пересчитать бюджеты всех клубов"); b_recalc.clicked.connect(self._recalc)
        lrow.addWidget(self.sp_cap); lrow.addWidget(b_cap); lrow.addWidget(b_healall); lrow.addWidget(b_recalc); lrow.addStretch()
        sl.addLayout(lrow)
        lay.addWidget(sc)
        lay.addStretch()
        ctx.register_refresh(self.refresh)

    # ---------- данные ----------
    def _club_id(self):
        return self.club_combo.currentData()

    def _player_id(self):
        return self.player_combo.currentData()

    def refresh(self):
        svc, conn = self.ctx.svc, self.ctx.conn
        cur = self._club_id()
        self.club_combo.blockSignals(True); self.club_combo.clear(); self.move_combo.clear()
        self._clubs = [dict(r) for r in conn.execute(
            "SELECT * FROM clubs ORDER BY (deleted_at IS NOT NULL), name")]
        self.club_combo.addItem("— свободные агенты —", 0)
        for c in self._clubs:
            label = c["name"] + (" (удалён)" if c.get("deleted_at") else "")
            self.club_combo.addItem(label, c["id"])
            if not c.get("deleted_at"):
                self.move_combo.addItem(c["name"], c["id"])
        if cur:
            for i in range(self.club_combo.count()):
                if self.club_combo.itemData(i) == cur:
                    self.club_combo.setCurrentIndex(i); break
        self.club_combo.blockSignals(False)
        self._fill_club()
        # сезоны текущей лиги
        lid = self.ctx.league_id()
        self.season_combo.clear()
        if lid:
            for se in svc.seasons(lid):
                self.season_combo.addItem(f"Сезон {se['number']} ({se['status']})", se["id"])
        self.sp_cap.setValue(svc._salary_cap())

    def _fill_club(self):
        cid = self._club_id()
        if cid == 0:
            # свободные агенты: поля клуба не заполняем, список игроков — рынок
            self.player_combo.blockSignals(True); self.player_combo.clear()
            self._players = self.ctx.svc.free_agents()
            for p in self._players:
                self.player_combo.addItem(f"{p['name']} ({p['position']})", p["id"])
            self.player_combo.blockSignals(False)
            self._fill_player()
            return
        if not cid:
            return
        c = next((x for x in getattr(self, "_clubs", []) if x["id"] == cid), None)
        if c is None:
            return
        self.in_name.setText(c["name"] or ""); self.in_country.setText(c.get("country") or "")
        self.sp_strength.setValue(int(c.get("strength") or 70))
        self.sp_prestige.setValue(int(c.get("prestige") or 50))
        self.sp_budget.setValue(int(c.get("budget") or 0))
        self.chk_active.setChecked(bool(c.get("active", 1)))
        # игроки клуба
        self.player_combo.blockSignals(True); self.player_combo.clear()
        self._players = self.ctx.svc.club_players(cid)
        for p in self._players:
            self.player_combo.addItem(f"№{p['number']} {p['name']} ({p['position']})", p["id"])
        self.player_combo.blockSignals(False)
        self._fill_player()

    def _fill_player(self):
        pid = self._player_id()
        if not pid:
            return
        p = next((x for x in getattr(self, "_players", []) if x["id"] == pid), None)
        if p is None:
            return
        self.p_first.setText(p["first_name"] or ""); self.p_last.setText(p["last_name"] or "")
        i = self.p_pos.findText(p["position"])
        if i >= 0:
            self.p_pos.setCurrentIndex(i)
        self.p_age.setValue(int(p["age"] or 24)); self.p_num.setValue(int(p["number"] or 0))
        self.p_salary.setValue(int(p.get("salary") or 0)); self.p_years.setValue(int(p.get("contract_years") or 0))
        self.p_inj.setValue(int(p.get("injury_matches") or 0)); self.p_inj_txt.setText(p.get("injury_text") or "")
        self.chk_ltir.setChecked(bool(p.get("is_ltir"))); self.chk_loan.setChecked(bool(p.get("on_loan")))
        self.chk_avail.setChecked(bool(p["available"]))

    # ---------- действия ----------
    def _save_club(self):
        cid = self._club_id()
        if not cid: return
        try:
            self.ctx.svc.god_set_club(cid, name=self.in_name.text().strip() or None,
                                      country=self.in_country.text().strip() or None,
                                      strength=self.sp_strength.value(), prestige=self.sp_prestige.value(),
                                      budget=self.sp_budget.value(), active=1 if self.chk_active.isChecked() else 0)
            self.ctx.changed()
        except Exception as e: _err(self, e)

    def _set_controlled(self):
        cid = self._club_id()
        if cid:
            self.ctx.svc.set_controlled_club(cid); self.ctx.changed()

    def _delete_club(self):
        cid = self._club_id()
        if not cid: return
        if QMessageBox.question(self, "Удалить клуб", "Мягко удалить выбранный клуб из лиг? История матчей сохранится, клуб можно восстановить кнопкой ниже.") == QMessageBox.Yes:
            self.ctx.svc.god_delete_club(cid); self.ctx.changed()

    def _restore_club(self):
        cid = self._club_id()
        if cid:
            self.ctx.svc.god_restore_club(cid); self.ctx.changed()

    def _save_player(self):
        pid = self._player_id()
        if not pid: return
        try:
            self.ctx.svc.god_set_player(
                pid, first_name=self.p_first.text().strip(), last_name=self.p_last.text().strip(),
                position=self.p_pos.currentText(), age=self.p_age.value(), number=self.p_num.value(),
                salary=self.p_salary.value(), contract_years=self.p_years.value(),
                is_ltir=1 if self.chk_ltir.isChecked() else 0,
                on_loan=1 if self.chk_loan.isChecked() else 0,
                available=1 if self.chk_avail.isChecked() else 0,
                injury_matches=self.p_inj.value(), injury_text=self.p_inj_txt.text().strip())
            self.ctx.changed()
        except Exception as e: _err(self, e)

    def _move_player(self):
        pid, to = self._player_id(), self.move_combo.currentData()
        if pid and to:
            self.ctx.svc.god_move_player(pid, to); self.ctx.changed()

    def _move_free(self):
        pid = self._player_id()
        if pid:
            self.ctx.svc.god_move_player(pid, None); self.ctx.changed()

    def _heal_player(self):
        pid = self._player_id()
        if pid:
            self.ctx.svc.heal_player(pid); self.ctx.changed()

    def _sim_season(self):
        sid = self.season_combo.currentData()
        if not sid: return
        try:
            n = self.ctx.svc.simulate_season(sid)
            QMessageBox.information(self, "Симуляция сезона", f"Симулировано матчей регулярки: {n}")
        except Exception as e: _err(self, e)
        self.ctx.changed()

    def _finish_season(self):
        sid = self.season_combo.currentData()
        if sid:
            self.ctx.svc.finish_season(sid); self.ctx.changed()

    def _reset_season(self):
        sid = self.season_combo.currentData()
        if not sid: return
        if QMessageBox.question(self, "Сбросить сезон", "Удалить все сыгранные матчи и пары плей-офф выбранного сезона? Календарь сохранится, сезон можно сыграть заново.") == QMessageBox.Yes:
            try:
                r = self.ctx.svc.god_reset_season_results(sid)
                QMessageBox.information(self, "Сброс", f"Удалено матчей: {r['matches_removed']}")
            except Exception as e: _err(self, e)
            self.ctx.changed()

    def _set_cap(self):
        self.ctx.svc.god_set_salary_cap(self.sp_cap.value()); self.ctx.changed()

    def _heal_all(self):
        n = self.ctx.svc.god_heal_all()
        QMessageBox.information(self, "Лечение", f"Вылечено игроков: {n}")
        self.ctx.changed()

    def _recalc(self):
        self.ctx.svc.god_recompute_budgets(); self.ctx.changed()
