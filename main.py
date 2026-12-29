#!/usr/bin/env python3
"""Rematch League Manager — точка входа. Windows: собирается PyInstaller в RematchLeagueManager.exe."""
import sys
from pathlib import Path

def main():
    from PySide6.QtWidgets import QApplication
    from rematch_manager.db import default_data_dir
    from rematch_manager.ui.main_window import MainWindow
    from rematch_manager.ui.theme import QSS
    app = QApplication(sys.argv)
    app.setApplicationName("Rematch League Manager")
    app.setOrganizationName("RematchLeagueManager")
    db_path = None
    if len(sys.argv) > 1:  # необязательный аргумент: путь к БД (для тестов/портативности)
        db_path = Path(sys.argv[1])
    win = MainWindow(db_path=db_path)
    win.setStyleSheet(QSS)
    win.show()
    return app.exec()

if __name__ == "__main__":
    raise SystemExit(main())
