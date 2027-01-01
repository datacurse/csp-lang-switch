#!/usr/bin/env python3
"""Build the CSP 5.2.0 translation from a clean, installed copy; never install it."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import common
import version
import tool_db

VER = "5.2.0"
BASE = version.langs_root(VER)
HASHES = ROOT / "versions" / VER / "stock_hashes.json"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def checked_copy(source: Path, target: Path) -> None:
    if target.exists():
        if digest(source) != digest(target):
            raise ValueError(f"Несовпадение с ранее сохранённым оригиналом: {target}")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def find_sources(resource: Path, hashes: dict[str, str], ui_only: bool) -> dict[str, Path]:
    found = {}
    for rel, expected in hashes.items():
        if ui_only and not rel.startswith("resource/"):
            continue
        source = resource.parent / rel
        if rel.startswith("resource/") and not source.is_file():
            source = source.parent / "ui" / source.name
        if not source.is_file() or digest(source) != expected:
            raise ValueError(f"Файл отсутствует или изменён: {source}\nНужна чистая версия 5.2.0 (Windows x64).")
        found[rel] = source
    return found


def build(resource: Path, *, ui_only: bool) -> None:
    hashes = json.loads(HASHES.read_text(encoding="utf-8"))
    guard = resource / "other" / version.GUARD_GUID
    if not guard.is_file():
        guard = guard.parent / "ui" / guard.name
    if not version.install_matches_version(guard, VER):
        raise ValueError("Установленная версия не соответствует официальной сборке 5.2.0.")
    sources = find_sources(resource, hashes, ui_only)
    # Validate every original before creating any snapshots.
    for rel, source in sources.items():
        parts = Path(rel).parts
        if parts[0] == "resource":
            checked_copy(source, BASE / parts[1] / "ui" / source.name)
        elif parts[0] == "PlugIn":
            checked_copy(source, BASE / "english" / "plugins" / source.name)
        else:
            checked_copy(source, BASE / "english" / "tools" / "install" / Path(*parts[2:]))
    subprocess.run([sys.executable, str(ROOT / "src" / "batch.py"), "--version", VER, "pack-all"], cwd=ROOT, check=True)
    if ui_only:
        print("Готовы только ресурсы UI. DLL и базы инструментов ещё не собраны.")
        return
    subprocess.run([sys.executable, str(ROOT / "src" / "plugins.py"), "--version", VER, "apply"], cwd=ROOT, check=True)
    table = tool_db.load_translation_dict()
    seed = BASE / "english" / "tools" / "install"
    for original in sorted(p for p in seed.rglob("*") if p.is_file()):
        target = BASE / "russian" / "tools" / "install" / original.relative_to(seed)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, target)
        n = tool_db.patch_node_names(target, table, dry_run=False)
        with sqlite3.connect(target) as con:
            assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        print(f"{target.name}: {n} названий")
    print("\nСборка создана в versions/5.2.0/langs. Установленные файлы не изменены.")
    print("Для предварительной проверки: python src/lang.py russian --csp-version 5.2.0 --dry-run")
    print("Для переключения языка после проверки: python src/lang.py gui --csp-version 5.2.0")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csp", help="Папка resource установленного CSP")
    parser.add_argument("--ui-only", action="store_true", help="Только сборка ресурсов UI (без DLL и БД)")
    args = parser.parse_args()
    if os.name != "nt" and not args.ui_only:
        parser.error("Для изменения ресурсов DLL требуется Windows; на Linux используйте --ui-only.")
    if os.name == "nt":
        common.check_csp_closed(False)
    try:
        build(common.find_csp_resource(args.csp), ui_only=args.ui_only)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Ошибка: {exc}\n")


if __name__ == "__main__":
    main()
