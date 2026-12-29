"""Общие виджеты/утилиты UI."""
from __future__ import annotations
from PySide6.QtWidgets import QFrame, QLabel, QTableWidget, QTableWidgetItem, QWidget
from PySide6.QtCore import Qt

def card(title: str | None = None) -> tuple[QFrame, object]:
    f = QFrame(); f.setObjectName("Card")
    lay = __import__("PySide6.QtWidgets", fromlist=["QVBoxLayout"]).QVBoxLayout(f)
    lay.setContentsMargins(14, 12, 14, 12); lay.setSpacing(8)
    if title:
        t = QLabel(title); t.setObjectName("CardTitle"); lay.addWidget(t)
    return f, lay

def table_widget(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    hdr = t.horizontalHeader()
    hdr.setStretchLastSection(False)
    wide = {"Команда", "Клуб", "Игрок", "Матч", "Дивизион", "Лига", "Лидер", "Рекорд", "Значение", "Название", "Матчей сыграно"}
    widths = {"Формат календаря": 175, "Дивизионов": 105, "Клубов": 105, "Календарь": 95, "Чемпион": 170, "Тип": 130, "Счёт": 90, "Голы": 70, "Пасы": 70, "Сейвы": 80, "Пропущено": 110}
    _stretch_col = None
    for c, h in enumerate(headers):
        hdr.setSectionResizeMode(c, hdr.ResizeMode.Interactive)
        if h in widths:
            t.setColumnWidth(c, widths[h])
        elif h in wide:
            t.setColumnWidth(c, 330)
            if _stretch_col is None: _stretch_col = c
        elif h in ("Форма", "Тип", "Статус", "Позиция", "Страна", "Конференция"): t.setColumnWidth(c, 150)
        elif h in ("Забито", "Пропущено"): t.setColumnWidth(c, 110)
        elif h in ("Счёт",): t.setColumnWidth(c, 90)
        else: t.setColumnWidth(c, 68)
    if _stretch_col is not None:
        hdr.setSectionResizeMode(_stretch_col, hdr.ResizeMode.Stretch)
    t.setAlternatingRowColors(True)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QTableWidget.NoEditTriggers)
    t.setSelectionBehavior(QTableWidget.SelectRows)
    return t

def fill_table(t: QTableWidget, rows: list[list]):
    t.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            item = QTableWidgetItem(str(val))
            item.setTextAlignment(Qt.AlignCenter if c > 0 else Qt.AlignLeft)
            t.setItem(r, c, item)
    pass  # ширина колонок задаётся в table_widget по заголовкам

def muted(text: str) -> QLabel:
    l = QLabel(text); l.setObjectName("Muted"); l.setWordWrap(True); return l

def form_color(hex_color: str) -> str:
    return hex_color or "#2563eb"
