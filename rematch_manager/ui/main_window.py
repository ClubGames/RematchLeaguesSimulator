"""Главное окно: навигация из 12 разделов, выбор лиги/сезона, контекст страниц."""
from __future__ import annotations
from pathlib import Path
from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QComboBox, QLabel, QStackedWidget, QFrame, QMessageBox)
from PySide6.QtCore import Qt
from ..db import default_data_dir, connect
from ..services import Service
from ..seed import seed_zplr
from .theme import QSS
from .pages_main import DashboardPage, LeaguesPage, SettingsPage, HistoryPage
from .pages_clubs import ClubsPage, SquadsPage
from .pages_season import CalendarPage, MatchSimPage, SeasonSimPage, TablesPage, PlayoffsPage, StatsPage
from .pages_universe import UniversePage

NAV = [("Главная", DashboardPage), ("Лиги", LeaguesPage), ("Клубы", ClubsPage),
       ("Составы", SquadsPage), ("Календарь", CalendarPage), ("Симуляция матча", MatchSimPage),
       ("Симуляция сезона", SeasonSimPage), ("Турнирные таблицы", TablesPage),
       ("Плей-офф и ЛЧ", PlayoffsPage), ("Статистика", StatsPage), ("История", HistoryPage),
       ("Вселенная", UniversePage),
       ("Настройки", SettingsPage)]

class Context:
    def __init__(self, win):
        self.win = win; self.conn = win.conn; self.svc = win.svc
        self.data_dir = win.data_dir; self.db_path = win.db_path
        self._refreshers = []
    def register_refresh(self, fn): self._refreshers.append(fn)
    def changed(self):
        for fn in self._refreshers:
            try: fn()
            except Exception: pass
    def league_id(self): return self.win.league_combo.currentData()
    def season_id(self): return self.win.season_combo.currentData()
    def league_name(self):
        i = self.win.league_combo.currentIndex()
        return self.win.league_combo.itemText(i) if i >= 0 else "—"
    def season_name(self):
        i = self.win.season_combo.currentIndex()
        return self.win.season_combo.itemText(i) if i >= 0 else "—"
    def league_format(self):
        lid = self.league_id()
        if not lid: return "conference"
        r = self.conn.execute("SELECT format FROM leagues WHERE id=?", (lid,)).fetchone()
        return r["format"] if r else "conference"
    def reload_leagues(self): self.win.reload_leagues()
    def reload_seasons(self): self.win.reload_seasons()
    def get_setting(self, k, d=""):
        r = self.conn.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
        return r["value"] if r else d
    def set_setting(self, k, v):
        self.conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, v)); self.conn.commit()

class MainWindow(QMainWindow):
    def __init__(self, db_path: Path | None = None):
        super().__init__()
        self.setWindowTitle("Rematch League Manager — менеджер лиг Rematch 3×3")
        self.resize(1400, 850)
        self.data_dir = default_data_dir()
        self.db_path = db_path or (self.data_dir / "rematch_league_manager.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = connect(self.db_path)
        self.svc = Service(self.conn)
        seed_zplr(self.conn)  # стартовая конфигурация ЗПЛР; идемпотентно
        # история лиги вшита в программу (сезоны 7–13) и загружается сама при первом запуске;
        # «Сезон 1» автоматически НЕ создаём — история начинается с сезона 7
        try:
            self.svc.ensure_bundled_history()
        except Exception:
            pass
        lid = self.conn.execute("SELECT id FROM leagues WHERE kind='zplr' ORDER BY id LIMIT 1").fetchone()
        lid = lid["id"] if lid else self.conn.execute("SELECT id FROM leagues ORDER BY id LIMIT 1").fetchone()["id"]
        if not self.svc.seasons(lid):
            sid = self.svc.create_season(lid, 7, "Сезон 7")
            self.svc.build_calendar(sid, "conference")
        self.setStyleSheet(QSS)
        root = QWidget(); self.setCentralWidget(root)
        lay = QHBoxLayout(root); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)
        # --- боковая панель ---
        side = QFrame(); side.setObjectName("SideBar"); side.setFixedWidth(232)
        sl = QVBoxLayout(side); sl.setContentsMargins(12, 14, 12, 14); sl.setSpacing(6)
        logo = QLabel("REMATCH"); logo.setStyleSheet("font-size:21px;font-weight:900;letter-spacing:2px;color:#34d399;background:transparent")
        sub = QLabel("LEAGUE MANAGER 3×3"); sub.setStyleSheet("color:#7186a8;font-size:10px;font-weight:700;letter-spacing:1px;background:transparent")
        sl.addWidget(logo); sl.addWidget(sub)
        self.league_combo = QComboBox(); self.league_combo.currentIndexChanged.connect(self._on_league_changed)
        self.season_combo = QComboBox(); self.season_combo.currentIndexChanged.connect(self._on_season_changed)
        _ll = QLabel("Лига"); _ll.setObjectName("Muted"); sl.addWidget(_ll); sl.addWidget(self.league_combo)
        _sl2 = QLabel("Сезон"); _sl2.setObjectName("Muted"); sl.addWidget(_sl2); sl.addWidget(self.season_combo)
        sl.addSpacing(8)
        self.stack = QStackedWidget()
        self.ctx = Context(self)
        self.nav_buttons = []
        from PySide6.QtWidgets import QButtonGroup
        self.nav_group = QButtonGroup(self); self.nav_group.setExclusive(True)
        for title, cls in NAV:
            idx = self.stack.addWidget(cls(self.ctx))
            b = QPushButton(title); b.setObjectName("NavBtn"); b.setCheckable(True)
            self.nav_buttons.append(b); sl.addWidget(b)
            self.nav_group.addButton(b, idx)
            b.clicked.connect(lambda _checked, i=idx: self.stack.setCurrentIndex(i))
        sl.addStretch()
        _db = QLabel(f"БД: {self.db_path.name}"); _db.setObjectName("Muted"); sl.addWidget(_db)
        lay.addWidget(side); lay.addWidget(self.stack, 1)
        if self.nav_buttons: self.nav_buttons[0].setChecked(True)
        self.reload_leagues()

    def reload_leagues(self):
        cur = self.league_combo.currentData()
        self.league_combo.blockSignals(True); self.league_combo.clear()
        for lg in self.svc.leagues(): self.league_combo.addItem(lg["name"], lg["id"])
        self.league_combo.blockSignals(False)
        for i in range(self.league_combo.count()):
            if self.league_combo.itemData(i) == cur: self.league_combo.setCurrentIndex(i); break
        self.reload_seasons()

    def _on_season_changed(self, _i=0):
        sid = self.season_combo.currentData()
        if sid:
            try: self.ctx.set_setting("last_season_id", str(sid))
            except Exception: pass
        self.ctx.changed()

    def reload_seasons(self):
        lid = self.league_combo.currentData()
        self.season_combo.blockSignals(True); self.season_combo.clear()
        seasons = self.svc.seasons(lid) if lid else []
        for s in seasons: self.season_combo.addItem(s["name"], s["id"])
        self.season_combo.blockSignals(False)
        # сезон по умолчанию: последний выбранный пользователем; иначе — актуальный активный
        # с максимальным номером (текущий момент лиги), а не первый пустой сезон.
        picked = None
        last = None
        try:
            r = self.conn.execute("SELECT value FROM settings WHERE key='last_season_id'").fetchone()
            last = int(r["value"]) if r and r["value"] else None
        except Exception:
            pass
        ids = [s["id"] for s in seasons]
        if last in ids:
            picked = last
        else:
            active = [s for s in seasons if s["status"] == "active"]
            if active: picked = max(active, key=lambda s: s["number"])["id"]
            elif seasons: picked = seasons[0]["id"]
        for i in range(self.season_combo.count()):
            if self.season_combo.itemData(i) == picked:
                self.season_combo.setCurrentIndex(i); break
        self.ctx.changed()

    def _on_league_changed(self, _i=0):
        self.reload_seasons()
