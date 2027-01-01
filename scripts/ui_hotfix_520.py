#!/usr/bin/env python3
"""Update the 5.2.0 portable v1 package in place, without resetting profiles."""
from __future__ import annotations
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
# The Windows embeddable runtime uses a ._pth file, so it does not
# automatically add the executing script's directory to sys.path.
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import csp5
import repack
from profile_fix_520 import check_closed, ask


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def patch_bytes(data, fixes, spec):
    if sha(data) == spec["after"]:
        return data
    if sha(data) != spec["before"]:
        raise ValueError("Неизвестная версия ресурса.")
    node = csp5.parse(data)
    if csp5.serialize(node) != data:
        raise ValueError("Ошибка обратной сборки.")
    changes = {row["key"]: row for row in fixes}
    if len(changes) != len(fixes):
        raise ValueError("Повтор ключа.")
    for path, leaf in csp5.iter_string_nodes(node.block1):
        for i, value in enumerate(leaf.strings):
            key = repack.leaf_key(path, i)
            if key in changes:
                row = changes.pop(key)
                if value != row["source"]:
                    raise ValueError(f"Не совпадает исходная строка: {key}")
                leaf.strings[i] = row["target"]
    result = csp5.serialize(node)
    if changes or sha(result) != spec["after"]:
        raise ValueError("Контрольная сумма результата не совпадает.")
    if csp5.serialize(csp5.parse(result)) != result:
        raise ValueError("Ошибка проверки результата.")
    return result


def atomic_write(path: Path, data: bytes):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".csp-ru-", delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    try:
        if sha(tmp.read_bytes()) != sha(data):
            raise ValueError("Ошибка проверки временного файла.")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def prepare(package: Path):
    root = package.resolve()
    base = root / "versions" / "5.2.0"
    ready = base / "ready.json"
    if not (root / "START.cmd").is_file() or not ready.is_file():
        raise ValueError("Выберите папку первого пакета, где есть START.cmd и versions/5.2.0/ready.json.")
    original_manifest = ready.read_bytes()
    manifest = json.loads(original_manifest)
    res = Path(manifest["resource"]).resolve()
    if res.name.casefold() != "resource" or not (res.parent / "CLIPStudioPaint.exe").is_file():
        raise ValueError("Установленный CLIP STUDIO PAINT не найден.")
    specs = json.loads((ROOT / "versions/5.2.0/ui-hotfix-hashes.json").read_text(encoding="utf-8"))
    guard = res / "other" / specs["guard_guid"]
    if sha(guard.read_bytes()) != specs["guard_sha256"]:
        raise ValueError("Требуется оригинальный контрольный ресурс CSP 5.2.0.")
    with (ROOT / "translation/versions/5.2.0-keyed-ui.csv").open(encoding="utf-8-sig", newline="") as f:
        all_fixes = list(csv.DictReader(f))
    operations = []
    entries = manifest["translated_sha256"]
    if len(entries) != 73:
        raise ValueError("Неизвестный формат первого пакета.")
    for guid, spec in specs["resources"].items():
        rel = "resource/english/" + guid
        stock = base / "langs/english/ui" / guid
        cache = base / "langs/russian/ui" / guid
        live = res / "english" / guid
        if sha(stock.read_bytes()) != spec["stock"] or entries.get(rel) not in (spec["before"], spec["after"]):
            raise ValueError(f"Первый пакет несовместим или повреждён: {guid}")
        fixes = [r for r in all_fixes if r["guid"] == guid]
        for path in (cache, live):
            previous = path.read_bytes()
            if sha(previous) not in (spec["before"], spec["after"]):
                raise ValueError(f"Неизвестный ресурс: {path}. Установите первый пакет (пункт 1), затем повторите.")
            desired = patch_bytes(previous, fixes, spec)
            operations.append((path, previous, desired))
        entries[rel] = spec["after"]
    data = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    if json.loads(original_manifest) != manifest:
        operations.append((ready, original_manifest, data))
    return operations


def apply(operations):
    # Preflight all reads before altering anything. The manifest is written last.
    changed = []
    try:
        for path, before, after in operations:
            if before == after:
                continue
            if path.read_bytes() != before:
                raise ValueError(f"Файл изменился во время проверки: {path}")
            changed.append((path, before, after))
            atomic_write(path, after)
            if path.read_bytes() != after:
                raise ValueError(f"Ошибка записи: {path}")
    except Exception:
        errors = []
        for path, before, after in reversed(changed):
            try:
                if path.read_bytes() == after:
                    atomic_write(path, before)
                elif path.read_bytes() != before:
                    errors.append(str(path))
            except OSError:
                errors.append(str(path))
        if errors:
            raise RuntimeError("Откат неполный. Не запускайте CSP. Повторите исправление: " + ", ".join(errors))
        raise
    return len(changed)


def main():
    if os.name != "nt":
        raise RuntimeError("Только Windows.")
    import ctypes
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Щёлкните START_PATCH.cmd правой кнопкой мыши, затем «Запуск от имени администратора».")
    check_closed()
    print("CLIP STUDIO PAINT 5.2.0 — исправление 3D-интерфейса")
    print("Закройте обе программы CLIP STUDIO. Профиль, работы и материалы не изменяются.")
    path = input("Вставьте полный путь к папке ПЕРВОГО распакованного пакета (где START.cmd): ").strip().strip('"')
    if not path:
        return
    ops = prepare(Path(path))
    n = sum(before != after for _, before, after in ops)
    if n == 0:
        print("Исправление уже установлено.")
        return
    if not ask("Проверка пройдена. Обновить ресурсы и локальный русский кеш?"):
        return
    check_closed()
    print(f"Готово. Изменено файлов: {apply(ops)}. Можно запускать CSP.")
    print("Для возврата английского используйте пункт 2 в ПЕРВОМ START.cmd.")


if __name__ == "__main__":
    try:
        main()
    except (Exception, SystemExit) as exc:
        print(f"ОШИБКА: {exc}")
        sys.exit(1)
    finally:
        try:
            input("Нажмите Enter, чтобы закрыть окно...")
        except (EOFError, KeyboardInterrupt):
            pass
