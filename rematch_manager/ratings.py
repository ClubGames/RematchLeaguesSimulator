"""Система рейтингов игроков 1..100 и позиций Rematch (3×3)."""
from __future__ import annotations

ATTRS = ["shooting", "accuracy", "passing", "dribbling", "speed",
         "reaction", "defense", "goalkeeping", "stamina"]

ATTR_LABELS_RU = {
    "shooting": "Удар", "accuracy": "Точность", "passing": "Пас",
    "dribbling": "Дриблинг", "speed": "Скорость", "reaction": "Реакция",
    "defense": "Оборона", "goalkeeping": "Вратарские навыки",
    "stamina": "Выносливость",
}

# Позиции формата Rematch: один вратарь (роль на матче) + три полевых на площадке.
POSITIONS = ["Вратарь", "Защитник", "Полузащитник", "Нападающий"]

_WEIGHTS = {
    "Вратарь":      {"goalkeeping": .34, "reaction": .22, "defense": .12, "stamina": .10, "passing": .10, "speed": .06, "accuracy": .03, "shooting": .01, "dribbling": .02},
    "Защитник":     {"defense": .28, "reaction": .18, "stamina": .14, "passing": .12, "speed": .12, "dribbling": .06, "accuracy": .05, "shooting": .03, "goalkeeping": .02},
    "Полузащитник": {"passing": .24, "dribbling": .20, "reaction": .16, "speed": .14, "stamina": .12, "accuracy": .07, "defense": .05, "shooting": .02, "goalkeeping": .00},
    "Нападающий":   {"shooting": .26, "accuracy": .22, "dribbling": .18, "speed": .16, "reaction": .10, "passing": .06, "stamina": .02, "defense": .00, "goalkeeping": .00},
}

def overall(position: str, attrs: dict) -> float:
    """Итоговый рейтинг 1..100 на основе характеристик и роли игрока."""
    w = _WEIGHTS.get(position, _WEIGHTS["Полузащитник"])
    total = sum(w.get(a, 0.0) for a in ATTRS) or 1.0
    val = sum(attrs.get(a, 50) * w.get(a, 0.0) for a in ATTRS) / total
    return round(max(1.0, min(100.0, val)), 1)

def clamp_attr(v: float) -> int:
    return int(max(1, min(100, round(v))))

def develop(attrs: dict, growth: float = 1.0) -> dict:
    """Лёгкое развитие между сезонами (гасится у возрастных/сильных — через рост <1)."""
    out = {}
    for a in ATTRS:
        cur = attrs.get(a, 50)
        delta = growth * (1.5 if cur < 70 else 0.6 if cur < 88 else 0.1)
        out[a] = clamp_attr(cur + delta)
    return out

def player_value(position: str, attrs: dict) -> int:
    """Ориентировочная трансферная стоимость, $ (от итогового рейтинга)."""
    ov = overall(position, attrs)
    return int(max(10000, (ov - 35) * 14000))
