"""Тёмная спортивная тема в стиле современных футбольных игр."""
from __future__ import annotations

QSS = """
QMainWindow, QWidget { background-color: #0a101d; color: #e6edf7; font-family: "Segoe UI", "Inter", sans-serif; font-size: 13px; }
QFrame#SideBar { background-color: #0d1526; border-right: 1px solid #1b2740; }
QPushButton#NavBtn { text-align: left; padding: 9px 14px; border: none; border-radius: 10px; color: #9fb0c9; font-size: 13px; }
QPushButton#NavBtn:hover { background-color: #16213a; color: #ffffff; }
QPushButton#NavBtn:checked { background-color: #123524; color: #34d399; font-weight: 600; }
QFrame#Card { background-color: #101a2e; border: 1px solid #1e2b47; border-radius: 14px; }
QLabel#CardTitle { font-size: 15px; font-weight: 700; color: #ffffff; }
QLabel#Muted { color: #8ea2c0; font-size: 12px; }
QLabel#BigScore { font-size: 30px; font-weight: 800; color: #ffffff; }
QPushButton { background-color: #1a2742; color: #e6edf7; border: 1px solid #2b3d63; border-radius: 9px; padding: 7px 14px; }
QPushButton:hover { background-color: #22355a; }
QPushButton#Primary { background-color: #059669; border-color: #059669; color: white; font-weight: 700; }
QPushButton#Primary:hover { background-color: #10b981; }
QPushButton#Danger { background-color: #7f1d1d; border-color: #991b1b; color: #fecaca; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { background-color: #0d1626; border: 1px solid #26365a; border-radius: 8px; padding: 6px 9px; color: #e6edf7; }
QComboBox QAbstractItemView { background-color: #101a2e; color: #e6edf7; selection-background-color: #123524; }
QTableWidget { background-color: #0d1626; gridline-color: #1b2740; border: 1px solid #1e2b47; border-radius: 10px; }
QTableWidget::item:selected { background-color: #123524; }
QHeaderView::section { background-color: #131f38; color: #9fb0c9; border: none; padding: 7px; font-weight: 600; }
QTabWidget::pane { border: 1px solid #1e2b47; border-radius: 12px; background-color: #0a101d; }
QTabBar::tab { background-color: #101a2e; color: #9fb0c9; padding: 8px 16px; border-radius: 10px 10px 0 0; }
QTabBar::tab:selected { background-color: #123524; color: #34d399; }
QTextEdit, QPlainTextEdit { background-color: #0d1626; border: 1px solid #1e2b47; border-radius: 10px; }
QScrollBar:vertical { background: #0d1626; width: 10px; }
QScrollBar::handle:vertical { background: #26365a; border-radius: 5px; min-height: 30px; }
QLabel#Badge { background-color: #123524; color: #34d399; border-radius: 8px; padding: 3px 9px; font-weight: 700; }
QLabel#BadgeRed { background-color: #3f1d1d; color: #fca5a5; border-radius: 8px; padding: 3px 9px; font-weight: 700; }
"""
