"""Страницы: Клубы (редактор) и Составы (игроки, характеристики, тройка на матч)."""
from __future__ import annotations
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QLineEdit, QSpinBox, QMessageBox, QCheckBox, QApplication, QScrollArea)
from PySide6.QtGui import QColor
from .helpers import card, table_widget, fill_table, muted
from .pages_main import head_label, _err
from ..ratings import ATTRS, ATTR_LABELS_RU, POSITIONS, overall

class ClubsPage(QWidget):
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(head_label("Клубы"))
        self.table = table_widget(["Клуб", "Страна", "Конференция", "Дивизион", "Сила", "Престиж", "Бюджет $", "Цвет"])
        self.table.itemSelectionChanged.connect(self._fill_editor)
        self.table.setMinimumHeight(180)
        c, l = card("Клубы лиги (удаление — мягкое: история матчей сохраняется)"); l.addWidget(self.table); lay.addWidget(c, 1)
        c2, l2 = card("Редактор клуба")
        grid = QHBoxLayout()
        self.in_name = QLineEdit(); self.in_name.setPlaceholderText("Название")
        self.in_country = QLineEdit(); self.in_country.setPlaceholderText("Страна")
        self.in_conf = QComboBox(); self.in_div = QComboBox()
        self.in_strength = QSpinBox(); self.in_strength.setRange(1, 100)
        self.in_color = QLineEdit(); self.in_color.setPlaceholderText("#2563eb")
        for w in (self.in_name, self.in_country, self.in_conf, self.in_div, self.in_strength, self.in_color): grid.addWidget(w)
        l2.addLayout(grid)
        row = QHBoxLayout()
        b_save = QPushButton("Сохранить выбранный / создать новый", ); b_save.setObjectName("Primary"); b_save.clicked.connect(self.save)
        b_del = QPushButton("Удалить клуб (мягко)"); b_del.setObjectName("Danger"); b_del.clicked.connect(self.delete)
        b_new = QPushButton("Новый клуб (очистить форму)"); b_new.clicked.connect(self._clear)
        for b in (b_save, b_del, b_new): row.addWidget(b)
        row.addStretch(); l2.addLayout(row); lay.addWidget(c2)
        self.selected_id = None
        ctx.register_refresh(self.refresh)

    def refresh(self):
        conn = self.ctx.conn
        confs = {r["id"]: r["name"] for r in conn.execute("SELECT * FROM conferences")}
        divs = {r["id"]: r["name"] for r in conn.execute("SELECT * FROM divisions")}
        self._confs, self._divs = confs, divs
        self.in_conf.clear(); self.in_conf.addItem("— без конференции —", None)
        for i, n in confs.items(): self.in_conf.addItem(n, i)
        self.in_div.clear(); self.in_div.addItem("— без дивизиона —", None)
        for i, n in divs.items(): self.in_div.addItem(n, i)
        self._clubs = [dict(r) for r in conn.execute("SELECT * FROM clubs WHERE deleted_at IS NULL ORDER BY name")]
        fill_table(self.table, [[c["name"], c["country"], confs.get(c["conference_id"], "—"), divs.get(c["division_id"], "—"), c["strength"], c.get("prestige", "—"), f"{c.get('budget', 0):,}", c["color"]] for c in self._clubs])

    def _fill_editor(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows: return
        c = self._clubs[rows[0].row()]; self.selected_id = c["id"]
        self.in_name.setText(c["name"]); self.in_country.setText(c["country"])
        self.in_strength.setValue(c["strength"]); self.in_color.setText(c["color"])
        for i in range(self.in_conf.count()):
            if self.in_conf.itemData(i) == c["conference_id"]: self.in_conf.setCurrentIndex(i)
        for i in range(self.in_div.count()):
            if self.in_div.itemData(i) == c["division_id"]: self.in_div.setCurrentIndex(i)

    def _clear(self):
        self.selected_id = None
        for w in (self.in_name, self.in_country, self.in_color): w.clear()
        self.in_strength.setValue(70)

    def save(self):
        name = self.in_name.text().strip()
        if not name: return QMessageBox.warning(self, "Ошибка", "Укажите название клуба")
        vals = (name, self.in_country.text().strip(), self.in_conf.currentData(), self.in_div.currentData(),
                self.in_strength.value(), self.in_color.text().strip() or "#2563eb")
        conn = self.ctx.conn
        try:
            if self.selected_id:
                conn.execute("UPDATE clubs SET name=?,country=?,conference_id=?,division_id=?,strength=?,color=? WHERE id=?", vals + (self.selected_id,))
            else:
                conn.execute("INSERT INTO clubs(name,country,conference_id,division_id,strength,color) VALUES(?,?,?,?,?,?)", vals)
            conn.commit()
        except Exception as e: return _err(self, e)
        self.ctx.changed()

    def delete(self):
        if not self.selected_id: return
        if QMessageBox.question(self, "Удаление клуба", "Мягкое удаление: исторические результаты клуба СОХРАНЯТСЯ. Удалить?") != QMessageBox.Yes: return
        self.ctx.conn.execute("UPDATE clubs SET active=0, deleted_at=datetime('now') WHERE id=?", (self.selected_id,))
        self.ctx.conn.commit(); self._clear(); self.ctx.changed()

class SquadsPage(QWidget):
    def __init__(self, ctx):
        super().__init__(); self.ctx = ctx
        lay = QVBoxLayout(); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(head_label("Составы"))
        row = QHBoxLayout()
        self.club_combo = QComboBox(); self.club_combo.currentIndexChanged.connect(self.refresh)
        row.addWidget(QLabel("Клуб:")); row.addWidget(self.club_combo); row.addStretch(); lay.addLayout(row)
        self.table = table_widget(["Игрок", "№", "Позиция", "Рейтинг", "Контракт", "Зарплата $", "Доступен"])
        self.table.itemSelectionChanged.connect(self._fill)
        self.table.setMinimumHeight(240)
        c, l = card("Игроки клуба"); l.addWidget(self.table); lay.addWidget(c, 1)
        # травмированные выбранного клуба: для управляемого клуба ведёт пользователь, для остальных — авто
        c1b, l1b = card("Травмированные клуба")
        self.inj_table = table_widget(["Игрок", "Позиция", "Статус", "Осталось матчей", "Причина"])
        self.inj_table.setMinimumHeight(128)
        l1b.addWidget(self.inj_table)
        irow = QHBoxLayout()
        b_heal = QPushButton("Вылечить выбранного"); b_heal.clicked.connect(self._heal_injured)
        b_ltir = QPushButton("В долговременный список (LTIR)"); b_ltir.clicked.connect(self._to_ltir)
        b_back = QPushButton("Из LTIR — в травмированные (6 матчей)"); b_back.clicked.connect(self._ltir_to_injured)
        irow.addWidget(b_heal); irow.addWidget(b_ltir); irow.addWidget(b_back); irow.addStretch()
        l1b.addLayout(irow)
        l1b.addWidget(muted("Долговременный список (LTIR): игрок не играет до конца сезона, его зарплата не учитывается в потолке зарплат, сам он вне лимита 8. В межсезонье LTIR автоматически переходит в обычные травмированные."))
        lay.addWidget(c1b)
        # редактор игрока
        c2, l2 = card("Редактор игрока (характеристики 1–100)")
        r1 = QHBoxLayout()
        self.in_first = QLineEdit(); self.in_first.setPlaceholderText("Имя")
        self.in_last = QLineEdit(); self.in_last.setPlaceholderText("Фамилия")
        self.in_num = QSpinBox(); self.in_num.setRange(1, 99); self.in_num.setValue(10)
        self.in_pos = QComboBox(); self.in_pos.addItems(POSITIONS)
        self.in_age = QSpinBox(); self.in_age.setRange(15, 50); self.in_age.setValue(24)
        self.chk_avail = QCheckBox("Доступен для матчей"); self.chk_avail.setChecked(True)
        for w in (self.in_first, self.in_last, self.in_num, self.in_pos, self.in_age, self.chk_avail): r1.addWidget(w)
        l2.addLayout(r1)
        self.attr_spins = {}
        r2 = QHBoxLayout()
        for a in ATTRS:
            sp = QSpinBox(); sp.setRange(1, 100); sp.setValue(60); sp.setToolTip(ATTR_LABELS_RU[a])
            lab = QLabel(ATTR_LABELS_RU[a][:4] + "."); r2.addWidget(lab); r2.addWidget(sp); self.attr_spins[a] = sp
        l2.addLayout(r2)
        r3 = QHBoxLayout()
        self.lbl_overall = QLabel("Рейтинг: —"); self.lbl_overall.setObjectName("Badge")
        b_save = QPushButton("Сохранить игрока"); b_save.setObjectName("Primary"); b_save.clicked.connect(self.save_player)
        b_new = QPushButton("Новый игрок"); b_new.clicked.connect(self._clear)
        b_del = QPushButton("Удалить игрока"); b_del.setObjectName("Danger"); b_del.clicked.connect(self.delete_player)
        self.transfer_combo = QComboBox()
        b_tr = QPushButton("Перевести в клуб…"); b_tr.clicked.connect(self.transfer)
        self.contract_spin = QSpinBox(); self.contract_spin.setRange(0, 15); self.contract_spin.setToolTip("Срок контракта, лет (0 — без срока/нет контракта)")
        self.salary_spin = QSpinBox(); self.salary_spin.setRange(0, 5000000); self.salary_spin.setSingleStep(1000); self.salary_spin.setToolTip("Зарплата $ за сезон по контракту")
        self.chk_loan = QCheckBox("Аренда"); self.chk_ltir = QCheckBox("LTIR")
        for w in (self.lbl_overall, b_save, b_new, b_del, QLabel("Контракт, лет:"), self.contract_spin,
                  QLabel("Зарплата $:"), self.salary_spin, self.chk_loan, self.chk_ltir,
                  self.transfer_combo, b_tr): r3.addWidget(w)
        r3.addStretch(); l2.addLayout(r3); lay.addWidget(c2)
        # --- подписание свободных агентов (отдельно от трансферов/обменов) ---
        c3, l3 = card("Подписание свободных агентов (новые игроки)")
        l3.addWidget(muted("Сюда попадают только игроки без клуба. Подписание ≠ трансфер: выплаты клубу нет, только подписной бонус 10% стоимости; зарплата и срок контракта задаются в этой карточке. Новые игроки появляются на рынке сами по ходу сезона (после каждого тура) и в межсезонье."))
        self.free_table = table_widget(["Игрок", "Позиция", "Рейтинг", "Возраст", "Ожидаемая зарплата $/сезон"])
        self.free_table.setMinimumHeight(170)
        l3.addWidget(self.free_table)
        frow = QHBoxLayout()
        self.sign_buyer_combo = QComboBox()
        self.sign_years_spin = QSpinBox(); self.sign_years_spin.setRange(1, 10); self.sign_years_spin.setValue(2)
        b_sign = QPushButton("Подписать выбранного свободного агента"); b_sign.setObjectName("Primary"); b_sign.clicked.connect(self.sign_selected)
        b_spawn = QPushButton("＋ Новый игрок на рынок"); b_spawn.clicked.connect(self.spawn_new)
        for w in (QLabel("Клуб:"), self.sign_buyer_combo, QLabel("Контракт, лет:"), self.sign_years_spin, b_sign, b_spawn): frow.addWidget(w)
        frow.addStretch(); l3.addLayout(frow); lay.addWidget(c3)
        # --- обмены и трансферы между клубами (отдельно от подписания) ---
        c4, l4 = card("Обмены и трансферы между клубами")
        l4.addWidget(muted("Покупка: выбранный игрок уходит в клуб-покупатель за цену (деньги — клубу-продавцу). Обмен: выбранный здесь игрок меняется с выбранным в таблице состава выше игроком текущего клуба; доплата — по желанию. Цена 0 = авто по рейтингу игрока."))
        self.market_table = table_widget(["Игрок", "Клуб", "Позиция", "Рейтинг", "Цена $"])
        self.market_table.setMinimumHeight(170)
        l4.addWidget(self.market_table)
        trow = QHBoxLayout()
        self.buyer_combo = QComboBox()
        self.price_spin = __import__("PySide6.QtWidgets", fromlist=["QSpinBox"]).QSpinBox(); self.price_spin.setRange(0, 100000000)
        self.cash_spin = __import__("PySide6.QtWidgets", fromlist=["QSpinBox"]).QSpinBox(); self.cash_spin.setRange(0, 100000000)
        b_buy = QPushButton("Купить выбранного"); b_buy.setObjectName("Primary"); b_buy.clicked.connect(self.buy_selected)
        b_swap = QPushButton("Обменять на выбранного в составе"); b_swap.clicked.connect(self.swap_selected)
        b_rel = QPushButton("Расторгнуть контракт выбранного в составе"); b_rel.setObjectName("Danger"); b_rel.clicked.connect(self.release_selected)
        for w in (QLabel("Клуб-покупатель:"), self.buyer_combo, QLabel("Цена $:"), self.price_spin, b_buy, QLabel("Доплата $:"), self.cash_spin, b_swap, b_rel): trow.addWidget(w)
        l4.addLayout(trow)
        self.budget_label = muted("Бюджет управляемого клуба: —"); l4.addWidget(self.budget_label)
        lay.addWidget(c4)
        # страница длинная (5 карточек): без прокрутки Qt сжимала главную таблицу состава в одну строку
        _content = QWidget(); _content.setLayout(lay)
        _scroll = QScrollArea(); _scroll.setWidgetResizable(True); _scroll.setWidget(_content)
        _root = QVBoxLayout(self); _root.setContentsMargins(0, 0, 0, 0); _root.addWidget(_scroll)
        self.selected_id = None
        ctx.register_refresh(self.refresh)

    def _club_id(self): return self.club_combo.currentData()

    def refresh(self):
        cur = self._club_id()
        self.club_combo.blockSignals(True); self.club_combo.clear()
        self._clubs = [dict(r) for r in self.ctx.conn.execute("SELECT id,name FROM clubs WHERE deleted_at IS NULL ORDER BY name")]
        for c in self._clubs: self.club_combo.addItem(c["name"], c["id"])
        self.transfer_combo.clear()
        for c in self._clubs: self.transfer_combo.addItem(c["name"], c["id"])
        if cur:
            for i in range(self.club_combo.count()):
                if self.club_combo.itemData(i) == cur: self.club_combo.setCurrentIndex(i)
        self.club_combo.blockSignals(False)
        cid = self._club_id()
        if not cid: return
        self._players = self.ctx.svc.club_players(cid)
        fill_table(self.table, [[p["name"], p["number"] or "—", p["position"], p["overall"],
                                 (f"{p.get('contract_years') or 0} г." if not p.get("on_loan") else "аренда"),
                                 f"{p.get('salary', 0):,}",
                                 "Да" if p["available"] else ("LTIR" if p.get("is_ltir") else "Травма")] for p in self._players])
        self._injured = self.ctx.svc.injured_players(cid)
        fill_table(self.inj_table, [[p["name"], p["position"],
                                     "LTIR" if p.get("is_ltir") else "Травма",
                                     "до конца сезона" if (p.get("injury_matches") or 0) < 0 else (p.get("injury_matches") or 0),
                                     p.get("injury_text") or ""] for p in self._injured])
        ctrl = self.ctx.svc.controlled_club_id()
        for combo in (self.buyer_combo, self.sign_buyer_combo):
            combo.blockSignals(True); combo.clear()
            for c in self._clubs: combo.addItem(c["name"], c["id"])
            combo.blockSignals(False)
            for i in range(combo.count()):
                if combo.itemData(i) == ctrl: combo.setCurrentIndex(i)
        self._free = self.ctx.svc.free_agents()
        fill_table(self.free_table, [[p["name"], p["position"], p["overall"], p["age"], f"{p['expected_salary']:,}"] for p in self._free])
        self._market = [p for p in self.ctx.svc.market_players(exclude_club_id=cid) if p["club_id"] is not None]
        fill_table(self.market_table, [[p["name"], p["club_name"], p["position"], p["overall"], f"{p['price']:,}"] for p in self._market])
        if ctrl:
            nm = next((c["name"] for c in self._clubs if c["id"] == ctrl), "?")
            self.budget_label.setText(f"Управляемый клуб: {nm} · Бюджет: ${self.ctx.svc.club_budget(ctrl):,} · "
                                      f"Зарплатная ведомость (контракты): ${self.ctx.svc.club_payroll(ctrl):,} · "
                                      f"В потолок зарплат: ${self.ctx.svc.cap_payroll(ctrl):,} · "
                                      f"Престиж: {self.ctx.svc.club_prestige(ctrl)}")

    def _selected_injured(self):
        rows = self.inj_table.selectionModel().selectedRows()
        if not rows or not getattr(self, "_injured", None):
            return None
        return self._injured[rows[0].row()]

    def _heal_injured(self):
        p = self._selected_injured()
        if not p: return
        try:
            self.ctx.svc.heal_player(p["id"]); self.ctx.changed()
        except Exception as e: _err(self, e)

    def _to_ltir(self):
        p = self._selected_injured()
        if not p: return
        try:
            self.ctx.svc.injure_player(p["id"], matches=-1, note="Долговременная травма (LTIR)")
            self.ctx.changed()
        except Exception as e: _err(self, e)

    def _ltir_to_injured(self):
        p = self._selected_injured()
        if not p: return
        try:
            self.ctx.svc.god_set_player(p["id"], is_ltir=0, injury_matches=6, available=0,
                                        injury_text="Травма (после долговременного списка)")
            self.ctx.changed()
        except Exception as e: _err(self, e)

    def _fill(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows: return
        p = self._players[rows[0].row()]; self.selected_id = p["id"]
        self.in_first.setText(p["first_name"]); self.in_last.setText(p["last_name"])
        self.in_num.setValue(p["number"] or 10); self.in_age.setValue(p["age"])
        self.in_pos.setCurrentText(p["position"]); self.chk_avail.setChecked(bool(p["available"]))
        for a in ATTRS: self.attr_spins[a].setValue(p[a])
        self.contract_spin.setValue(p.get("contract_years") or 0)
        self.salary_spin.setValue(p.get("salary") or 0)
        self.chk_loan.setChecked(bool(p.get("on_loan"))); self.chk_ltir.setChecked(bool(p.get("is_ltir")))
        self.lbl_overall.setText(f"Рейтинг: {overall(p['position'], {a: p[a] for a in ATTRS})}")

    def _clear(self):
        self.selected_id = None
        for w in (self.in_first, self.in_last): w.clear()
        self.contract_spin.setValue(0); self.salary_spin.setValue(0)
        self.chk_loan.setChecked(False); self.chk_ltir.setChecked(False)

    def save_player(self):
        cid = self._club_id()
        if not cid: return QMessageBox.warning(self, "Ошибка", "Выберите клуб")
        if not self.in_last.text().strip(): return QMessageBox.warning(self, "Ошибка", "Укажите фамилию игрока")
        vals = (self.in_first.text().strip(), self.in_last.text().strip(), self.in_num.value(),
                self.in_pos.currentText(), self.in_age.value(), cid, 1 if self.chk_avail.isChecked() else 0,
                self.contract_spin.value(), self.salary_spin.value(),
                1 if self.chk_loan.isChecked() else 0, 1 if self.chk_ltir.isChecked() else 0)
        cols = [self.attr_spins[a].value() for a in ATTRS]
        conn = self.ctx.conn
        if self.selected_id:
            conn.execute("UPDATE players SET first_name=?,last_name=?,number=?,position=?,age=?,club_id=?,available=?,"
                         "contract_years=?,salary=?,on_loan=?,is_ltir=?," +
                         ",".join(f"{a}=?" for a in ATTRS) + " WHERE id=?", vals + tuple(cols) + (self.selected_id,))
        else:
            allcols = ["first_name","last_name","number","position","age","club_id","available",
                       "contract_years","salary","on_loan","is_ltir"] + list(ATTRS)
            conn.execute(f"INSERT INTO players({','.join(allcols)}) VALUES({','.join('?'*len(allcols))})",
                         vals + tuple(cols))
        conn.commit(); self.ctx.changed()

    def delete_player(self):
        if not self.selected_id: return
        self.ctx.conn.execute("DELETE FROM players WHERE id=?", (self.selected_id,)); self.ctx.conn.commit(); self._clear(); self.ctx.changed()

    def transfer(self):
        if not self.selected_id: return QMessageBox.warning(self, "Ошибка", "Выберите игрока")
        to_club = self.transfer_combo.currentData(); frm = self._club_id()
        if to_club == frm: return QMessageBox.warning(self, "Ошибка", "Игрок уже в этом клубе")
        conn = self.ctx.conn
        conn.execute("UPDATE players SET club_id=? WHERE id=?", (to_club, self.selected_id))
        conn.execute("INSERT INTO transfers(player_id,from_club,to_club,season_id,note,created_at) VALUES(?,?,?,?,?,datetime('now'))",
                     (self.selected_id, frm, to_club, self.ctx.season_id(), "Перевод через редактор составов"))
        conn.commit(); self._clear(); self.ctx.changed()

    def _market_selected(self):
        rows = self.market_table.selectionModel().selectedRows()
        if not rows: return None
        return self._market[rows[0].row()]

    def _free_selected(self):
        rows = self.free_table.selectionModel().selectedRows()
        if not rows: return None
        return self._free[rows[0].row()]

    def sign_selected(self):
        p = self._free_selected()
        if not p: return QMessageBox.warning(self, "Ошибка", "Выберите свободного агента в верхней таблице рынка")
        buyer = self.sign_buyer_combo.currentData()
        try:
            bonus = self.ctx.svc.sign_free_agent(buyer, p["id"], years=self.sign_years_spin.value())
            QMessageBox.information(self, "Подписание", f"{p['name']} подписан как свободный агент (бонус ${bonus:,}, контракт {self.sign_years_spin.value()} г.).")
        except Exception as e: _err(self, e)
        self.ctx.changed()

    def spawn_new(self):
        try:
            row = self.ctx.svc.spawn_market_prospect()
            QMessageBox.information(self, "Рынок", f"На рынке появился новый свободный агент: {row['name']} ({row['position']}, рейтинг {row['overall']}).")
        except Exception as e: _err(self, e)
        self.ctx.changed()

    def buy_selected(self):
        p = self._market_selected()
        if not p: return QMessageBox.warning(self, "Ошибка", "Выберите игрока клуба на рынке (трансферы — нижняя таблица)")
        buyer = self.buyer_combo.currentData()
        price = self.price_spin.value() or None
        try:
            paid = self.ctx.svc.buy_player(buyer, p["id"], price=price)
            QMessageBox.information(self, "Трансфер", f"{p['name']} перешёл за ${paid:,}.")
        except Exception as e: _err(self, e)
        self.ctx.changed()

    def swap_selected(self):
        p = self._market_selected()
        if not p: return QMessageBox.warning(self, "Ошибка", "Выберите игрока в нижней таблице (чей клуб обмениваем)")
        if not self.selected_id: return QMessageBox.warning(self, "Обмен", "Выберите в таблице состава выше вашего игрока для обмена")
        cur = self._club_id()
        try:
            me = next(x for x in self._players if x["id"] == self.selected_id)
            self.ctx.svc.swap_players(cur, self.selected_id, p["club_id"], p["id"], cash_a_to_b=self.cash_spin.value())
            QMessageBox.information(self, "Обмен", f"Обмен выполнен: {me['name']} ↔ {p['name']}.")
        except Exception as e: _err(self, e)
        self._clear(); self.ctx.changed()

    def release_selected(self):
        if not self.selected_id: return QMessageBox.warning(self, "Ошибка", "Выберите игрока в таблице состава")
        try:
            self.ctx.svc.release_player(self.selected_id)
            QMessageBox.information(self, "Контракт расторгнут", "Игрок стал свободным агентом и появился на рынке подписаний.")
        except Exception as e: _err(self, e)
        self._clear(); self.ctx.changed()
