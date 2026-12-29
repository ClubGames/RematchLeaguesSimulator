"""Импорт истории ЗПЛР (сезоны 12–13) в боевую БД из командной строки.
Использование: python tools/import_history.py [путь к ЗПЛРвсяИстория.txt] [--db PATH]"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from rematch_manager.db import connect, default_data_dir
from rematch_manager.seed import seed_zplr
from rematch_manager.services import Service

def main():
    argv = list(sys.argv[1:])
    db = None
    if "--db" in argv:
        i = argv.index("--db"); db = Path(argv[i + 1]); del argv[i:i + 2]
    args = argv
    src = Path(args[0]) if args else Path(__file__).parent.parent / "ЗПЛРвсяИстория.txt"
    if not src.exists():
        print(f"Не найден файл истории: {src}"); return 1
    path = db or (default_data_dir() / "rematch_league_manager.db")
    conn = connect(path); seed_zplr(conn)
    svc = Service(conn)
    result = svc.import_history_12_13(src.read_text(encoding="utf-8", errors="ignore"), src.name)
    print(result)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
