"""Тёмная спортивная тема в стиле современных футбольных игр (EA FC / менеджера).

Важно: фон НЕ задаётся глобально на QWidget — иначе каждая QLabel внутри карточки
рисует свой тёмный прямоугольник поверх фона карточки («чёрный фон за текстом»).
Фоны задаются только контейнерам; подписи и прочий мелкий текст прозрачны.
"""
from __future__ import annotations

QSS = """
QMainWindow { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0c1628, stop:0.55 #081020, stop:1 #060b16);
    color: #e8effa; font-family: "Segoe UI", "Inter", sans-serif; font-size: 13px; }
QWidget { color: #e8effa; font-family: "Segoe UI", "Inter", sans-serif; font-size: 13px; background: transparent; }
QDialog, QMessageBox { background-color: #0d1729; }
QFrame#SideBar { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0d1930, stop:1 #0a1322);
    border-right: 1px solid #1d2b48; }
QPushButton#NavBtn { text-align: left; padding: 10px 14px 10px 12px; border: none; border-left: 3px solid transparent;
    border-radius: 10px; color: #9fb0c9; font-size: 13px; }
QPushButton#NavBtn:hover { background-color: #16263f; color: #ffffff; }
QPushButton#NavBtn:checked { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #14532d, stop:1 #0d2b1e);
    border-left: 3px solid #34d399; color: #6ee7b7; font-weight: 700; }
QFrame#Card { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #111e36, stop:1 #0d1729);
    border: 1px solid #223258; border-radius: 16px; }
QLabel#CardTitle { font-size: 15px; font-weight: 700; color: #ffffff; }
QLabel#Muted { color: #8ea2c0; font-size: 12px; }
QLabel#BigScore { font-size: 30px; font-weight: 800; color: #ffffff; }
QLabel#TeamName { font-size: 15px; font-weight: 700; color: #ffffff; }
QLabel#ScoreColon { font-size: 20px; font-weight: 800; color: #34d399; }
QLabel#Badge { background-color: #123524; color: #34d399; border-radius: 8px; padding: 3px 9px; font-weight: 700; }
QLabel#BadgeRed { background-color: #3f1d1d; color: #fca5a5; border-radius: 8px; padding: 3px 9px; font-weight: 700; }
QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1e2f52, stop:1 #16263f);
    color: #e6edf7; border: 1px solid #2e4670; border-radius: 10px; padding: 8px 16px; font-weight: 600; }
QPushButton:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #273d68, stop:1 #1c3153);
    border-color: #3d5d99; color: #ffffff; }
QPushButton:pressed { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #16263f, stop:1 #101d33); }
QPushButton:disabled { background-color: #131e33; border-color: #1d2a44; color: #5f7089; }
QPushButton#Primary { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #10b981, stop:1 #047857);
    border-color: #34d399; color: #ffffff; font-weight: 700; }
QPushButton#Primary:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #34d399, stop:1 #059669); }
QPushButton#Primary:pressed { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #047857, stop:1 #065f46); }
QPushButton#Primary:disabled { background-color: #14532d; border-color: #14532d; color: #7ba894; }
QPushButton#Danger { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #991b1b, stop:1 #7f1d1d);
    border-color: #b91c1c; color: #fecaca; font-weight: 700; }
QPushButton#Danger:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #b91c1c, stop:1 #991b1b); color: #ffffff; }
QPushButton#Danger:disabled { background-color: #3f1d1d; border-color: #3f1d1d; color: #8a6a6a; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { background-color: #0c1526; border: 1px solid #2a3d66;
    border-radius: 10px; padding: 7px 10px; color: #e6edf7; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border: 1px solid #34d399; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView { background-color: #0f1c33; color: #e6edf7; border: 1px solid #2a3d66;
    selection-background-color: #14532d; selection-color: #ffffff; outline: none; padding: 4px; }
QSpinBox#ScoreSpin, QDoubleSpinBox#ScoreSpin { font-size: 20px; font-weight: 800; padding: 8px 4px; text-align: center; }
QSpinBox#ScoreSpin QLineEdit, QDoubleSpinBox#ScoreSpin QLineEdit { text-align: center; }
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-origin: border; subcontrol-position: top right;
    width: 18px; background-color: #18294a; border-left: 1px solid #2a3d66; border-top-right-radius: 9px; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-origin: border; subcontrol-position: bottom right;
    width: 18px; background-color: #18294a; border-left: 1px solid #2a3d66; border-bottom-right-radius: 9px; }
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover { background-color: #223863; }
QCheckBox::indicator, QRadioButton::indicator { width: 16px; height: 16px; border-radius: 5px;
    border: 1px solid #3d5890; background-color: #0c1526; }
QRadioButton::indicator { border-radius: 8px; }
QCheckBox::indicator:hover, QRadioButton::indicator:hover { border-color: #34d399; }
QCheckBox::indicator:checked, QRadioButton::indicator:checked { background-color: #059669; border-color: #34d399; }
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled { background-color: #131e33; border-color: #1d2a44; }
QTableWidget { background-color: #0b1322; alternate-background-color: #0f1b31; gridline-color: #17263f;
    border: 1px solid #223258; border-radius: 12px; }
QTableWidget::item { padding: 5px 8px; border: none; }
QTableWidget::item:selected { background-color: #14532d; color: #ffffff; }
QHeaderView::section { background-color: #0f1c33; color: #8498b8; border: none; border-bottom: 1px solid #223258;
    padding: 9px 8px; font-size: 11px; font-weight: 700; }
QTabWidget::pane { border: 1px solid #223258; border-radius: 14px; background: transparent; top: 2px; }
QTabBar::tab { background-color: #0e1930; color: #9fb0c9; padding: 9px 18px; margin-right: 6px;
    border: 1px solid #223258; border-radius: 10px; }
QTabBar::tab:hover { color: #ffffff; border-color: #3d5d99; }
QTabBar::tab:selected { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #14532d, stop:1 #0d2b1e);
    color: #6ee7b7; border-color: #059669; font-weight: 700; }
QTextEdit, QPlainTextEdit { background-color: #0b1322; border: 1px solid #223258; border-radius: 12px; padding: 8px; }
QScrollArea { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 0 2px; }
QScrollBar::handle:vertical { background-color: #26365a; border-radius: 5px; min-height: 36px; }
QScrollBar::handle:horizontal { background-color: #26365a; border-radius: 5px; min-width: 36px; }
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover { background-color: #3a5890; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { height: 0; width: 0; background: transparent; border: none; }
QProgressBar { background-color: #0c1526; border: 1px solid #2a3d66; border-radius: 9px; text-align: center; color: #e6edf7; }
QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #10b981, stop:1 #34d399); border-radius: 8px; }
QMenu { background-color: #0d1729; border: 1px solid #2a3d66; border-radius: 12px; padding: 6px; }
QMenu::item { padding: 7px 24px; border-radius: 8px; color: #e6edf7; }
QMenu::item:selected { background-color: #14532d; }
QGroupBox { background: transparent; border: 1px solid #223258; border-radius: 12px; margin-top: 12px; padding-top: 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; color: #9fb0c9; font-weight: 700; }
QToolTip { background-color: #0f1c33; color: #ffffff; border: 1px solid #2e4670; border-radius: 8px; padding: 6px 10px; }
"""
