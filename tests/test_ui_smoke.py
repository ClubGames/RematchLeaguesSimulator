import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
pytest.importorskip("PySide6")

def test_main_window_all_pages(tmp_path):
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as e:
        pytest.skip(f"Qt GUI недоступен в этой среде (например, нет системных библиотек): {e}")
    app = QApplication.instance() or QApplication([])
    from rematch_manager.ui.main_window import MainWindow
    w = MainWindow(db_path=tmp_path / "ui.db")
    assert w.stack.count() == 13
    for i in range(w.stack.count()):
        w.stack.setCurrentIndex(i); app.processEvents()
    sid = w.ctx.season_id()
    _nr = w.svc.next_round(sid) or 1
    assert w.svc.simulate_round(sid, _nr, seed=5) == 20
    w.ctx.changed(); app.processEvents()
    tables = w.svc.division_tables(sid)
    assert len(tables) == 8
    w.close()


def test_manual_entry_then_autosim_rest_of_round(tmp_path, monkeypatch):
    """Календарь: ввёл свой матч вручную — остальные матчи тура просимулировались сами."""
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except ImportError as e:
        pytest.skip(f"Qt GUI недоступен в этой среде: {e}")
    app = QApplication.instance() or QApplication([])
    messages = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: messages.append(a[2] if len(a) > 2 else ""))
    from rematch_manager.ui.main_window import MainWindow
    w = MainWindow(db_path=tmp_path / "manual.db")
    cal = w.stack.widget(4)  # Календарь
    w.stack.setCurrentIndex(4); app.processEvents()
    sid = w.ctx.season_id()
    fid = cal.fx_combo.currentData()
    assert fid, "список несыгранных матчей пуст"
    f = w.conn.execute("SELECT * FROM fixtures WHERE id=?", (fid,)).fetchone()
    # предвыбран — ближайший матч управляемого клуба
    assert w.svc.controlled_club_id() in (f["home_id"], f["away_id"])
    assert cal.chk_sim_rest.isChecked()
    cal.in_hg.setValue(3); cal.in_ag.setValue(1)
    home_spins = [v for (side, _pid), v in cal._scorer_spins.items() if side == 0 and v[0].isEnabled()]
    away_spins = [v for (side, _pid), v in cal._scorer_spins.items() if side == 1 and v[0].isEnabled()]
    home_spins[0][0].setValue(3); away_spins[0][0].setValue(1)
    app.processEvents()
    assert cal.b_save.isEnabled()  # живая проверка: голы распределены, можно сохранять
    cal.save_manual(); app.processEvents()
    played = w.conn.execute("SELECT COUNT(*) n FROM fixtures WHERE season_id=? AND round=? AND match_id IS NOT NULL", (sid, f["round"])).fetchone()["n"]
    total = w.conn.execute("SELECT COUNT(*) n FROM fixtures WHERE season_id=? AND round=?", (sid, f["round"])).fetchone()["n"]
    assert played == total == 20  # мой матч введён + остальные 19 просимулированы
    assert any("просимулированы" in m for m in messages)
    w.close()


def test_squads_scroll_and_champions_visible(tmp_path):
    """«Составы» не сжимаются в одну строку (прокрутка + минимальные высоты таблиц),
    а Лига чемпионов видна в календаре и на плей-офф при выбранной лиге ЗПЛР."""
    try:
        from PySide6.QtWidgets import QApplication, QScrollArea
    except ImportError as e:
        pytest.skip(f"Qt GUI недоступен в этой среде (например, нет системных библиотек): {e}")
    app = QApplication.instance() or QApplication([])
    from rematch_manager.ui.main_window import MainWindow
    w = MainWindow(db_path=tmp_path / "lc.db")
    zplr = w.conn.execute("SELECT id FROM leagues WHERE kind='zplr'").fetchone()["id"]
    s13 = w.conn.execute("SELECT id FROM seasons WHERE league_id=? AND number=13", (zplr,)).fetchone()["id"]
    for i in range(w.season_combo.count()):
        if w.season_combo.itemData(i) == s13:
            w.season_combo.setCurrentIndex(i); break
    app.processEvents()
    assert w.ctx.season_id() == s13

    w.stack.setCurrentIndex(3); app.processEvents()  # Составы
    sq = w.stack.widget(3)
    assert sq.findChildren(QScrollArea), "у «Составов» нет прокрутки — таблицы жмёт в одну строку"
    assert sq.table.minimumHeight() >= 200

    w.stack.setCurrentIndex(4); app.processEvents()  # Календарь
    cal = w.stack.widget(4)
    assert cal.lc_table.rowCount() >= 1
    assert any("ЛЧ" in (cal.lc_table.item(r, 0).text() if cal.lc_table.item(r, 0) else "")
               for r in range(cal.lc_table.rowCount()))

    w.stack.setCurrentIndex(8); app.processEvents()  # Плей-офф и ЛЧ
    po = w.stack.widget(8)
    assert po.lc_view.toPlainText().strip()
    assert po.b_lc_step.isEnabled()  # сезон ЛЧ13 существует, хотя выбрана ЗПЛР
    w.close()
