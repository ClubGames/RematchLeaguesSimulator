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
    assert w.stack.count() == 12
    for i in range(12):
        w.stack.setCurrentIndex(i); app.processEvents()
    sid = w.ctx.season_id()
    _nr = w.svc.next_round(sid) or 1
    assert w.svc.simulate_round(sid, _nr, seed=5) == 20
    w.ctx.changed(); app.processEvents()
    tables = w.svc.division_tables(sid)
    assert len(tables) == 8
    w.close()
