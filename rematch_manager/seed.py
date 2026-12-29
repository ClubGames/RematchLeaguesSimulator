"""Стартовая конфигурация ЗПЛР: 2 конференции × 4 дивизиона × 5 клубов = 40 клубов.
Составы — вымышленные (не реальные футболисты), по 6 игроков на клуб."""
from __future__ import annotations
import random

# (конференция, буква, название дивизиона, страна, [(клуб, цвет, сила)])
STRUCTURE = [
 ("Западная", "A", "Альбион", "Англия", [
   ("Манчестер Сити", "#6cabdd", 88), ("Ливерпуль", "#c8102e", 87), ("Арсенал", "#ef0107", 84),
   ("Челси", "#034694", 82), ("Манчестер Юнайтед", "#da291c", 80)]),
 ("Западная", "B", "Туманный берег", "Англия", [
   ("Тоттенхэм", "#132257", 79), ("Ньюкасл", "#241f20", 81), ("Астон Вилла", "#670e36", 78),
   ("Брайтон", "#0057b8", 76), ("Вест Хэм", "#7a263a", 74)]),
 ("Западная", "C", "Иберия", "Испания", [
   ("Реал Мадрид", "#febe10", 90), ("Барселона", "#a50044", 89), ("Атлетико Мадрид", "#cb3524", 85),
   ("Севилья", "#f4332e", 77), ("Реал Сосьедад", "#0067b1", 76)]),
 ("Западная", "D", "Средиземноморье", "Испания/Италия", [
   ("Вильярреал", "#ffe667", 77), ("Бетис", "#00954c", 76), ("Валенсия", "#f5a300", 75),
   ("Наполи", "#12a0d7", 83), ("Рома", "#8e1f2f", 80)]),
 ("Восточная", "E", "Рейн", "Германия", [
   ("Бавария", "#dc052d", 89), ("Боруссия Дортмунд", "#fde100", 84), ("РБ Лейпциг", "#dd0741", 83),
   ("Байер Леверкузен", "#e32221", 82), ("Айнтрахт Франкфурт", "#e1000f", 76)]),
 ("Восточная", "F", "Альпы", "Германия/Италия", [
   ("Штутгарт", "#e32219", 78), ("Боруссия Мёнхенгладбах", "#000000", 73), ("Интер", "#0068a8", 86),
   ("Милан", "#fb090b", 83), ("Ювентус", "#000000", 82)]),
 ("Восточная", "G", "Лазурный", "Италия/Франция", [
   ("Лацио", "#87d8f7", 79), ("Аталанта", "#1e71b8", 81), ("Фиорентина", "#582c83", 77),
   ("ПСЖ", "#004170", 88), ("Марсель", "#2faee0", 79)]),
 ("Восточная", "H", "Галлия", "Франция", [
   ("Монако", "#e63312", 78), ("Лион", "#da0012", 76), ("Лилль", "#e01e13", 74),
   ("Ницца", "#000000", 73), ("Ренн", "#e2001a", 72)]),
]

NAMES = {
 "Англия": (["Jack","Oliver","Harry","George","Charlie","Thomas"], ["Harper","Bennett","Whitmore","Cole","Ashford","Marlow","Fletcher","Kemp"]),
 "Испания": (["Mateo","Alejandro","Hugo","Alvaro","Diego","Rafael"], ["Vidal","Herrera","Campos","Rios","Navarro","Solano","Ferrero","Quintana"]),
 "Испания/Италия": (["Luca","Enzo","Marco","Ivan","Sergio","Paolo"], ["Romano","Bianchi","Conti","Ferrara","Moretti","Santi","Gallo","Serra"]),
 "Германия": (["Jonas","Felix","Leon","Tim","Finn","Moritz"], ["Keller","Brandt","Weber","Hoffmann","Fischer","Wolff","Schneider","Lang"]),
 "Германия/Италия": (["Luca","Nico","Mats","Emre","Alessandro","Davide"], ["Rinaldi","Vogel","Krause","Barone","Seidel","Fontana","Weiss","Greco"]),
 "Италия/Франция": (["Theo","Marcus","Hugo","Lorenzo","Matteo","Clement"], ["Fabre","Rossi","Mercier","Bologna","Girard","Sarti","Lombardi","Roux"]),
 "Франция": (["Lucas","Nathan","Enzo","Adam","Mael","Romain"], ["Dubois","Moreau","Laurent","Bernier","Faure","Garnier","Perrin","Vidal"]),
}
POSSEQ = ["Вратарь", "Защитник", "Полузащитник", "Нападающий", "Полузащитник", "Нападающий"]

def _attrs(rng: random.Random, position: str, strength: int) -> dict:
    base = strength
    jitter = lambda spread: max(1, min(100, int(rng.gauss(base, spread))))
    a = {"shooting": jitter(7), "accuracy": jitter(7), "passing": jitter(7),
         "dribbling": jitter(7), "speed": jitter(7), "reaction": jitter(6),
         "defense": jitter(7), "goalkeeping": max(1, base - 28 + rng.randint(-5, 5)),
         "stamina": jitter(6)}
    if position == "Нападающий":
        a["shooting"] = min(100, a["shooting"] + 6); a["defense"] = max(1, a["defense"] - 14)
    elif position == "Защитник":
        a["defense"] = min(100, a["defense"] + 7); a["shooting"] = max(1, a["shooting"] - 14)
    elif position == "Вратарь":
        a["goalkeeping"] = min(100, base + 2); a["shooting"] = max(1, a["shooting"] - 30)
    elif position == "Полузащитник":
        a["passing"] = min(100, a["passing"] + 6)
    return a

def seed_zplr(conn, league_name="ЗПЛР (Западная Премьер Лига Рематча)"):
    """Создаёт лигу ЗПЛР, если её ещё нет. Возвращает league_id."""
    row = conn.execute("SELECT id FROM leagues WHERE name=?", (league_name,)).fetchone()
    if row: return row["id"]
    cur = conn.execute("INSERT INTO leagues(name, format, kind) VALUES(?,?,?)",
                       (league_name, "conference", "zplr"))
    lid = cur.lastrowid
    conf_ids = {}
    for conf, _, _, _, _ in STRUCTURE:
        if conf not in conf_ids:
            c = conn.execute("INSERT INTO conferences(league_id,name) VALUES(?,?)", (lid, conf))
            conf_ids[conf] = c.lastrowid
    rng = random.Random(20241229)
    for conf, letter, divname, country, clubs in STRUCTURE:
        d = conn.execute("INSERT INTO divisions(league_id,conference_id,name,letter) VALUES(?,?,?,?)",
                         (lid, conf_ids[conf], f"Дивизион {letter} — «{divname}»", letter))
        did = d.lastrowid
        for ci, (cname, color, strength) in enumerate(clubs):
            budget = max(200000, (strength - 55) * 40000)
            c = conn.execute(
                "INSERT INTO clubs(name,country,conference_id,division_id,strength,color,budget) VALUES(?,?,?,?,?,?,?)",
                (cname, country, conf_ids[conf], did, strength, color, budget))
            cid = c.lastrowid
            firsts, lasts = NAMES.get(country, NAMES["Англия"])
            for pi, pos in enumerate(POSSEQ):
                fn = firsts[(ci * 2 + pi) % len(firsts)]
                ln = lasts[(ci * 3 + pi * 2) % len(lasts)]
                attrs = _attrs(rng, pos, strength)
                conn.execute(
                    "INSERT INTO players(first_name,last_name,number,position,age,club_id,"
                    "shooting,accuracy,passing,dribbling,speed,reaction,defense,goalkeeping,stamina) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (fn, ln, pi + 1, pos, rng.randint(19, 33), cid,
                     attrs["shooting"], attrs["accuracy"], attrs["passing"], attrs["dribbling"],
                     attrs["speed"], attrs["reaction"], attrs["defense"], attrs["goalkeeping"], attrs["stamina"]))
    conn.commit()
    return lid
