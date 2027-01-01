"""Reversible CLIP STUDIO START localization for hash-matched 5.2.0 resources."""
from pathlib import Path
import sys
import os
import json
import hashlib
import tempfile
import subprocess

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import csp5
import repack

MANIFEST = json.loads((ROOT / "versions" / "5.2.0" / "launcher-resources.json").read_text(encoding="utf-8"))
DATA = ROOT / "launcher-backups"
JOURNAL = DATA / "journal.json"

def sha(b):
    return hashlib.sha256(b).hexdigest()

def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".launcher-ru-", delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    try:
        if sha(tmp.read_bytes()) != sha(data):
            raise RuntimeError("Ошибка проверки временного файла.")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)

def ask(s):
    return input(s + " [д/Н]: ").strip().casefold() in {"д","да","y","yes"}

def closed():
    p = subprocess.run(["tasklist","/FO","CSV","/NH"], capture_output=True, timeout=20,
                       creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if p.returncode or not p.stdout:
        raise RuntimeError("Не удалось проверить запущенные процессы.")
    if any(x in p.stdout.lower() for x in (b'"clipstudio.exe"', b'"clipstudiopaint.exe"')):
        raise RuntimeError("Закройте CLIP STUDIO START и CLIP STUDIO PAINT, включая область уведомлений.")

def root_for(s, manifest):
    p = Path(s.strip().strip('"')).resolve()
    if p.is_file() and p.name.casefold()=="clipstudio.exe":
        p=p.parent
    if not (p/"CLIPStudio.exe").is_file():
        raise ValueError("Укажите полный путь к CLIPStudio.exe или его папке.")
    if sha((p/"CLIPStudio.exe").read_bytes())!=manifest["exe_sha256"]:
        raise ValueError("Неизвестная сборка CLIPStudio.exe. Ничего не изменено.")
    return p

def safe_target(root, rel):
    # Only the two language slots and exact GUIDs from the manifest.
    parts = Path(rel).parts
    allowed = set(MANIFEST["resources"]) | {MANIFEST["conditional"]["guid"]}
    if len(parts)!=3 or parts[0]!="resource" or parts[1] not in ("english","other") or parts[2] not in allowed:
        raise ValueError("Недопустимый путь ресурса.")
    p=root.joinpath(*parts)
    if p.resolve()!=p or not p.is_file():
        raise ValueError("Ресурс отсутствует, перенаправлен или находится вне папки программы: "+rel)
    return p

def keyed_patch(data, spec):
    if sha(data)!=spec["before"]:
        raise ValueError("Контрольная сумма оригинала не совпадает.")
    c=csp5.parse(data)
    if csp5.serialize(c)!=data:
        raise ValueError("Формат ресурса не прошёл обратную сборку.")
    expected=dict(spec["changes"])
    for path,leaf in csp5.iter_string_nodes(c.block1):
        for i,value in enumerate(leaf.strings):
            key=repack.leaf_key(path,i)
            if key in expected:
                src,dst=expected.pop(key)
                if src!=value:
                    raise ValueError("Исходная строка не совпадает.")
                leaf.strings[i]=dst
    result=csp5.serialize(c)
    if expected or sha(result)!=spec["after"] or csp5.serialize(csp5.parse(result))!=result:
        raise ValueError("Результат не совпадает с проверенной сборкой.")
    return result

def exact_patch(data,spec):
    if sha(data)!=spec["before"]:
        raise ValueError("Неизвестная версия дополнительного ресурса.")
    c=csp5.parse(data)
    if csp5.serialize(c)!=data:
        raise ValueError("Дополнительный ресурс не прошёл обратную сборку.")
    count=0
    for _,leaf in csp5.iter_string_nodes(c.block1):
        for i,value in enumerate(leaf.strings):
            if value in spec["exact"]:
                leaf.strings[i]=spec["exact"][value]
                count+=1
    result=csp5.serialize(c)
    d=csp5.parse(result)
    if csp5.serialize(d)!=result or d.block2!=c.block2 or d.block3!=c.block3:
        raise ValueError("Не удалось проверить дополнительный ресурс.")
    return result,count

def prepare(root,manifest,conditional=True):
    ops=[]
    # Identical stock bytes in English and Other; patch each independently.
    for guid,spec in manifest["resources"].items():
        for lang in ("english","other"):
            rel=f"resource/{lang}/{guid}"
            p=safe_target(root,rel)
            old=p.read_bytes()
            new=keyed_patch(old,spec)
            ops.append((rel,p,old,new))
    if conditional:
        spec=manifest["conditional"]
        trial=[]
        try:
            for lang in ("english","other"):
                rel=f"resource/{lang}/{spec['guid']}"
                p=safe_target(root,rel)
                old=p.read_bytes()
                new,n=exact_patch(old,spec)
                if n==0:
                    raise ValueError("Совпадающие подписи не найдены.")
                trial.append((rel,p,old,new))
            ops.extend(trial)
            print("Дополнительный файл: проверено точное совпадение подписей и обратная сборка.")
        except (OSError,ValueError,csp5.CSPFormatError,RecursionError) as exc:
            print("Дополнительный файл оставлен без изменений:",exc)
    return ops

def save_journal(root,ops):
    if JOURNAL.exists():
        raise RuntimeError("Найден журнал. Сначала используйте пункт 2 для восстановления.")
    entries=[]
    for rel,p,old,new in ops:
        if old==new:
            continue
        backup=DATA/"original"/rel
        if backup.exists() and backup.read_bytes()!=old:
            raise RuntimeError("Предыдущая резервная копия отличается от оригинала.")
        if not backup.exists():
            atomic(backup,old)
        if sha(backup.read_bytes())!=sha(old):
            raise RuntimeError("Не удалось проверить резервную копию.")
        entries.append({"path":rel,"before":sha(old),"after":sha(new)})
    j={"root":str(root),"entries":entries}
    atomic(JOURNAL,json.dumps(j,ensure_ascii=False,indent=2).encode("utf-8"))
    return j

def execute(ops):
    changed=[]
    try:
        for rel,p,old,new in ops:
            if old==new: continue
            if p.read_bytes()!=old:
                raise RuntimeError("Файл изменился во время проверки: "+rel)
            changed.append((rel,p,old,new))
            atomic(p,new)
            if p.read_bytes()!=new:
                raise RuntimeError("Ошибка проверки записи: "+rel)
    except BaseException:
        for rel,p,old,new in reversed(changed):
            try:
                if p.read_bytes()==new:
                    atomic(p,old)
                elif p.read_bytes()!=old:
                    print("Неполный откат: "+rel)
            except OSError:
                print("Неполный откат: "+rel)
        raise
    return len(changed)

def restore_ops(j):
    root=root_for(j["root"],MANIFEST)
    ops=[]
    for e in j["entries"]:
        rel=e["path"]
        p=safe_target(root,rel)
        old=p.read_bytes()
        new=(DATA/"original"/rel).read_bytes()
        if sha(new)!=e["before"] or sha(old) not in (e["before"],e["after"]):
            raise RuntimeError("Неизвестное состояние или повреждённая резервная копия: "+rel)
        ops.append((rel,p,old,new))
    return ops

def main():
    if os.name!="nt":
        raise RuntimeError("Только Windows.")
    print("CLIP STUDIO START 5.2.0 — тестовый русский интерфейс")
    print("Изменяются только проверенные ресурсы лаунчера. Не меняет рисунки, базы материалов, профиль или EXE.")
    while True:
        print("\n1 — установить русский интерфейс\n2 — восстановить оригинальный английский\n0 — выход")
        choice=input("Действие: ").strip()
        if choice=="0": return
        if choice not in ("1","2"): continue
        try:
            closed()
            if choice=="2":
                if not JOURNAL.exists():
                    print("Журнал отсутствует.")
                    continue
                ops=restore_ops(json.loads(JOURNAL.read_text(encoding="utf-8")))
                if ask("Восстановить оригинальные файлы лаунчера?"):
                    closed()
                    n=execute(ops)
                    JOURNAL.unlink()
                    print(f"Готово. Восстановлено файлов: {n}.")
                continue
            if JOURNAL.exists():
                print("Журнал уже существует. Если нужен повторный запуск, сначала восстановите пунктом 2.")
                continue
            s=input("Полный путь к CLIPStudio.exe (или его папке): ").strip()
            if not s: continue
            root=root_for(s,MANIFEST)
            ops=prepare(root,MANIFEST)
            print(f"Проверка выполнена. Файлов к изменению: {sum(a!=b for _,_,a,b in ops)}.")
            if not ask("Создать резервные копии и применить перевод?"): continue
            closed()
            save_journal(root,ops)
            print(f"Готово. Изменено файлов: {execute(ops)}. Запустите CLIP STUDIO START.")
        except (Exception,KeyboardInterrupt) as exc:
            print("ОШИБКА:",exc)
            if JOURNAL.exists():
                print("Журнал сохранён. При необходимости используйте пункт 2 перед запуском программы.")

if __name__=="__main__":
    try: main()
    except (Exception,KeyboardInterrupt,EOFError) as exc:
        print("ОШИБКА:",exc)
        sys.exit(1)
