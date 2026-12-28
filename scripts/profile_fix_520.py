#!/usr/bin/env python3
"""CSP 5.2.0: existing profile tool names, with local journal and optional aliases."""
from __future__ import annotations

import argparse
from contextlib import closing
import csv
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from datetime import datetime

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "profile-fix-data"
JOURNAL = DATA / "journal.json"
FOLDERS = ("Tool", "MixPalette", "BrushPreset")
# Display-only glossary for asset titles observed during field testing.
# These are not program resource keys, and catalog databases are never written.
MATERIAL_LABELS = {
    **{f"{kind} - {side}": f"{label} — {ru_side}"
       for kind, label in (
           ("Basic", "Обычная рука"), ("Delicate", "Изящная рука"),
           ("Slender", "Тонкая рука"), ("Boney", "Костлявая рука"),
           ("Rugged", "Мускулистая рука"), ("Plump", "Пухлая рука"),
           ("Cartoon", "Мультяшная рука"))
       for side, ru_side in (("Left", "левая"), ("Right", "правая"))},
    "Cute anime": "Милое аниме",
    "Sporty anime": "Спортивное аниме",
    "Cute cartoon": "Милый мультяшный стиль",
    "Soft webtoon": "Мягкий вебтун",
    "Sharp anime": "Угловатое лицо аниме",
    "Sharp cartoon": "Угловатое мультяшное лицо",
    "Skeletal": "Костлявое лицо",
    "Chibi": "Чиби",
    "Round realistic": "Округлое реалистичное лицо",
    "Round anime": "Округлое лицо аниме",
    "Round cartoon": "Округлое мультяшное лицо",
    "Basic": "Базовый",
    "Polygon": "Многоугольник", "Plane": "Плоскость", "Cube": "Куб",
    "Sphere": "Сфера", "Prism": "Призма", "Pyramid": "Пирамида",
    "Forest": "Лес", "Night": "Ночь", "Park": "Парк", "Cafe": "Кафе",
    "Billboard": "Рекламный щит",
    "Classroom 01-Ver.2": "Класс 01 — версия 2",
    "Livingroom Entrance-Ver.2": "Вход в гостиную — версия 2",
    "Station platform ground level": "Наземная станционная платформа",
    "Windmill Ver.2": "Ветряная мельница — версия 2",
    "Near railroad crossing-Ver.2": "У железнодорожного переезда — версия 2",
    "Alto_Saxophone": "Альт-саксофон",
    **{f"Dotty Shader {i}-Dotty Shaders": f"Точечная растушёвка {i} — точечные кисти"
       for i in range(1, 8)},
    "たまり醤油ペン": "Перо «Соус тамари»",
}


def check_closed():
    p = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
                       timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode or not p.stdout:
        raise RuntimeError("Не удалось проверить, закрыты ли программы CLIP STUDIO.")
    if any(x in p.stdout.lower() for x in (b'"clipstudiopaint.exe"', b'"clipstudio.exe"')):
        raise RuntimeError("Закройте CLIP STUDIO PAINT и CLIP STUDIO, включая область уведомлений.")


def ask(msg):
    return input(msg + " [д/Н]: ").strip().casefold() in {"д", "да", "y", "yes"}


def load_table(extra=False):
    def read(path):
        with path.open(encoding="utf-8-sig", newline="") as f:
            return {r["source"]: r["target"] for r in csv.DictReader(f)
                    if r.get("source") and r.get("target") and r["source"] != r["target"]}
    table = read(ROOT / "translation" / "tools.csv")
    if extra:
        table.update(read(ROOT / "translation" / "versions" / "5.2.0-tools-extra.csv"))
    return table


def candidates():
    bases = []
    if os.environ.get("APPDATA"):
        bases.append(Path(os.environ["APPDATA"]) / "CELSYSUserData" / "CELSYS")
    bases.append(Path.home() / "Documents" / "CELSYS")
    # Windows Known Folder may be redirected to OneDrive or another disk.
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            docs = os.path.expandvars(winreg.QueryValueEx(key, "Personal")[0])
            bases.append(Path(docs) / "CELSYS")
    except (ImportError, OSError):
        pass
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        if os.environ.get(var):
            bases.append(Path(os.environ[var]) / "Documents" / "CELSYS")
    roots = []
    for base in bases:
        if base.is_dir():
            roots.extend(p.resolve() for p in base.glob("CLIPStudioPaintVer*") if p.is_dir())
    return sorted(set(roots), key=lambda p: str(p).casefold())


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


def schema(con):
    cols = {r[1] for r in con.execute("PRAGMA table_info(Node)")}
    return {"_PW_ID", "NodeName", "NodeUuid"}.issubset(cols)


def jobs(root):
    root = root.resolve()
    for folder in FOLDERS:
        sub = root / folder
        if not sub.is_dir():
            continue
        for db in sorted(sub.rglob("*")):
            if (not db.is_file() or db.is_symlink() or db.suffix.casefold() not in {".todb", ".bfps"}
                    or not db.resolve().is_relative_to(root)):
                continue
            try:
                with closing(readonly(db)) as con:
                    if schema(con):
                        yield db
            except (OSError, sqlite3.Error) as exc:
                print(f"Не удалось прочитать {db.name}: {exc}")


def scan(root, table):
    result = []
    for db in jobs(root):
        with closing(readonly(db)) as con:
            rows = list(con.execute("SELECT _PW_ID, hex(NodeUuid), NodeName FROM Node "
                                    "WHERE typeof(NodeName)='text' AND NodeName<>''"))
        changes = [[i, uid, old, table[old]] for i, uid, old in rows
                   if uid and old in table and table[old] != old]
        result.append((db, rows, changes))
    return result


def choose_profile():
    roots = candidates()
    stock = load_table()
    for i, root in enumerate(roots, 1):
        # Show which copy still has English names, without changing anything.
        try:
            scans = scan(root, stock)
            count = sum(len(r[2]) for r in scans)
            print(f"{i}. {root} — баз: {len(scans)}, английских стандартных имён: {count}")
        except (ValueError, OSError, sqlite3.Error) as exc:
            print(f"{i}. {root} — ошибка чтения: {exc}")
    print("М — указать папку профиля вручную; 0 — назад.")
    choice = input("Выберите номер папки профиля (Enter — единственная папка): ").strip().casefold()
    if not choice and len(roots) == 1:
        choice = "1"
    if choice in ("м", "m"):
        root = Path(input("Путь к CLIPStudioPaintVer...: ").strip().strip('"')).resolve()
    elif choice.isdecimal() and 1 <= int(choice) <= len(roots):
        root = roots[int(choice)-1]
    else:
        return None
    if not root.is_dir() or not root.name.casefold().startswith("clipstudiopaintver") or not list(jobs(root)):
        raise ValueError("Выберите папку CLIPStudioPaintVer... с настоящими базами Tool/BrushPreset/MixPalette.")
    return root


def integrity(con):
    if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise RuntimeError("Проверка целостности SQLite не пройдена.")


def write_json(path, val):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        json.dump(val, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def eligible(root, rel):
    db = (root / rel).resolve()
    if not db.is_relative_to(root) or not db.is_file() or db.relative_to(root).parts[0] not in FOLDERS:
        raise ValueError("Путь базы данных вне выбранного профиля или файл отсутствует.")
    return db


def restore_data(data):
    root = Path(data["root"]).resolve()
    if not root.is_dir() or not root.name.casefold().startswith("clipstudiopaintver"):
        raise ValueError("Исходный профиль недоступен.")
    counts = [0, 0]
    for entry in data["files"]:
        db = eligible(root, entry["file"])
        with closing(sqlite3.connect(db, timeout=5)) as con, con:
            if not schema(con):
                raise ValueError("Структура базы изменилась.")
            for i, uid, old, new in entry["rows"]:
                row = con.execute("SELECT NodeName FROM Node WHERE _PW_ID=? AND hex(NodeUuid)=?", (i, uid)).fetchone()
                if row and row[0] == new:
                    counts[0] += con.execute("UPDATE Node SET NodeName=? WHERE _PW_ID=? AND hex(NodeUuid)=? AND NodeName=?",
                                             (old, i, uid, new)).rowcount
                elif not row or row[0] != old:
                    counts[1] += 1
            integrity(con)
    return counts


def apply(root, table):
    if JOURNAL.exists():
        raise RuntimeError("Есть незакрытый журнал. Сначала восстановите предыдущий перевод (пункт 2).")
    scans = scan(root, table)
    data = {"root": str(root.resolve()), "files": []}
    backup = DATA / "backups" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    for db, rows, changes in scans:
        if not changes:
            continue
        rel = str(db.relative_to(root))
        target = backup / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with closing(readonly(db)) as src, closing(sqlite3.connect(target)) as dest:
            integrity(src)
            src.backup(dest)
            integrity(dest)
        data["files"].append({"file": rel, "rows": changes})
    if not data["files"]:
        print("Совпадающих непереведённых имён не найдено. Ничего не изменено.")
        return 0
    write_json(JOURNAL, data)
    total = 0
    try:
        for entry in data["files"]:
            db = eligible(root, entry["file"])
            with closing(sqlite3.connect(db, timeout=5)) as con, con:
                if not schema(con):
                    raise ValueError("Структура базы изменилась.")
                for i, uid, old, new in entry["rows"]:
                    total += con.execute("UPDATE Node SET NodeName=? WHERE _PW_ID=? AND hex(NodeUuid)=? AND NodeName=?",
                                         (new, i, uid, old)).rowcount
                integrity(con)
    except Exception:
        print("Ошибка; выполняется откат по журналу. Журнал сохранён на случай повторного восстановления.")
        restored, skipped = restore_data(data)
        print(f"Откат: {restored}, пропущено: {skipped}")
        raise
    print(f"Готово: переведено {total} имён. Журнал и резервные копии сохранены локально.")
    print("Откройте CSP и проверьте палитру инструментов.")
    return total


def restore():
    if not JOURNAL.exists():
        print("Журнал отсутствует. Этот пакет ещё не изменял имена.")
        return
    data = json.loads(JOURNAL.read_text(encoding="utf-8"))
    if not ask("Восстановить имена из журнала, сохраняя новые и переименованные кисти?"):
        return
    changed, skipped = restore_data(data)
    JOURNAL.rename(DATA / ("restored-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json"))
    print(f"Восстановлено имён: {changed}; изменённых или удалённых после перевода пропущено: {skipped}.")


def material_probe(root):
    """Only inspect schema and the screenshot names. Never edit a material DB."""
    common = root.parent / "CLIPStudioCommon"
    if not common.is_dir():
        return ["Каталог материалов: стандартная папка CLIPStudioCommon не найдена; возможно, используется другой путь."]
    paths = [p for p in common.rglob("CatalogMaterial.cmdb")
             if p.is_file() and p.resolve().is_relative_to(common.resolve())]
    if not paths:
        return ["Каталог материалов: CatalogMaterial.cmdb не найден в стандартной папке."]
    lines = []
    values = tuple(MATERIAL_LABELS)
    marks = ",".join("?" for _ in values)
    quote = lambda x: '"' + x.replace('"', '""') + '"'
    for db in paths:
        lines.append("Каталог материалов: CatalogMaterial.cmdb найден (только чтение).")
        try:
            with closing(readonly(db)) as con:
                tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
                for tab in tables:
                    cols = [r[1] for r in con.execute("PRAGMA table_info(" + quote(tab) + ")")
                            if any(x in r[1].casefold() for x in ("name", "title", "label"))]
                    for col in cols:
                        q = quote(col)
                        matched = con.execute(f"SELECT DISTINCT {q} FROM {quote(tab)} WHERE {q} IN ({marks})", values).fetchall()
                        if matched:
                            lines.append(f"  {tab}.{col}: " + ", ".join(r[0] for r in matched))
        except (sqlite3.Error, OSError):
            lines.append("  Не удалось прочитать структуру каталога.")
    return lines


def launcher_probe():
    # Inventory program resources only. No profile, web cache, cookies or account data.
    locations = []
    for var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        if os.environ.get(var):
            base = Path(os.environ[var]) / "CELSYS"
            if base.is_dir():
                locations.extend(base.glob("*/CLIP STUDIO/CLIPStudio.exe"))
                locations.extend(base.glob("CLIP STUDIO/CLIPStudio.exe"))
    found = sorted(set(p.resolve() for p in locations if p.is_file()))
    lines = ["CLIP STUDIO START: инвентаризация локальных языковых ресурсов (только чтение)."]
    if not found:
        return lines + ["  Стандартная папка программы не найдена."]
    import hashlib
    import re
    for exe in found:
        lines.append("  CLIPStudio.exe SHA-256: " + hashlib.sha256(exe.read_bytes()).hexdigest())
        for lang in ("english", "japanese", "other"):
            directory = exe.parent / "resource" / lang
            if not directory.is_dir():
                lines.append(f"  resource/{lang}: нет")
                continue
            files = [p for p in directory.rglob("*") if p.is_file() and
                     re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", p.name)]
            lines.append(f"  resource/{lang}: {len(files)} GUID-ресурсов")
            for p in sorted(files):
                lines.append(f"    {p.name} {p.stat().st_size} {hashlib.sha256(p.read_bytes()).hexdigest()}")
    return lines


def report(root):
    table = load_table(True)
    scans = scan(root, table)
    lines = ["CSP 5.2.0 — проверка имён инструментов (без путей, UUID и личных данных)."]
    known = set(table.values())
    for db, rows, changes in scans:
        lines.append(f"{db.name}: записей {len(rows)}, известных исходных {len(changes)}, "
                     f"известных русских {sum(n in known for _,_,n in rows)}, "
                     f"остальных {sum(n not in table and n not in known for _,_,n in rows)}.")
        lines.extend(f"  {old} → {new}" for old, new in sorted({(old,new) for _,_,old,new in changes}))
    lines.extend(material_probe(root))
    lines.extend(launcher_probe())
    lines.append("Материалы из скриншотов: отдельные названия, не изменяются этим пакетом.")
    lines.extend(f"  {x} → {y}" for x,y in MATERIAL_LABELS.items())
    DATA.mkdir(exist_ok=True)
    path = DATA / "diagnostic.txt"
    path.write_text("\n".join(lines)+"\n",encoding="utf-8-sig")
    print("\n".join(lines)); print(f"Отчёт сохранён: {path}")
    print("Отчёт не содержит неизвестных пользовательских имён, путей или идентификаторов.")


def main():
    if os.name != "nt":
        raise RuntimeError("Только Windows.")
    print("CLIP STUDIO PAINT 5.2.0 — исправление имён инструментов")
    print("Не требует переустановки русификатора. Не меняет Program Files или базы материалов.")
    while True:
        print("\n1 — Перевести стандартные имена в активном профиле")
        print("2 — Восстановить имена, изменённые этим исправлением")
        print("3 — Диагностика без изменений")
        print("0 — Выход")
        choice = input("Выберите действие: ").strip()
        if choice == "0":
            return
        try:
            if choice not in ("1","2","3"):
                continue
            check_closed()
            if choice == "2":
                restore()
                continue
            root = choose_profile()
            if root is None:
                continue
            if choice == "3":
                report(root)
                continue
            if JOURNAL.exists():
                raise RuntimeError("Сначала восстановите имеющийся журнал (пункт 2).")
            extra = ask("Также переводить дополнительные точные имена (Dotty Shader, японское перо и варианты названий)?")
            table = load_table(extra)
            scans = scan(root, table)
            print(f"Предварительная проверка: {len(scans)} баз, {sum(len(c) for _,_,c in scans)} совпадающих имён.")
            if ask("Вы сохранили резервную копию профиля CSP и хотите применить изменения?"):
                check_closed()
                apply(root, table)
        except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as exc:
            print(f"Ошибка: {exc}")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        pass
    except Exception as exc:
        print(f"Ошибка: {exc}")
    finally:
        try:
            input("\nНажмите Enter для выхода...")
        except (EOFError, KeyboardInterrupt):
            pass
