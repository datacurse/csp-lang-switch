#!/usr/bin/env python3
"""Exercise the native START patch against local stock 5.2.0 files in a temporary copy."""
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import launcher_patch_520 as patch


def verify(source):
    source = patch.root_for(str(source), patch.MANIFEST)
    with TemporaryDirectory(prefix="csp-start-verify-") as directory:
        base = Path(directory).resolve()
        target = base / "install with spaces кириллица"
        target.mkdir()
        shutil.copyfile(source / "CLIPStudio.exe", target / "CLIPStudio.exe")
        specs = patch.MANIFEST["resources"]
        for guid, spec in specs.items():
            for locale in ("english", "other"):
                relative = f"resource/{locale}/{guid}"
                data = (source / relative).read_bytes()
                assert patch.sha(data) == spec["before"], relative
                path = target / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        # Unknown optional resource must be skipped, not rewritten.
        optional = patch.MANIFEST["conditional"]["guid"]
        for locale in ("english", "other"):
            (target / "resource" / locale / optional).write_bytes(b"unsupported optional file")
        sentinels = ["WKBridge.dll", "Settings/CLIP STUDIO3/HTML/resource/page.js",
                     "Settings/CLIP STUDIO3/MENUv3/assets/menu.js", "userdata/materials.db"]
        for relative in sentinels:
            path = target / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"preserve existing data")
        patch.DATA = base / "launcher-backups"
        patch.JOURNAL = patch.DATA / "journal.json"
        initial = {path.relative_to(target): path.read_bytes()
                   for path in target.rglob("*") if path.is_file()}
        operations = patch.prepare(target, patch.MANIFEST)
        assert len(operations) == len(specs) * 2 == 38
        journal = patch.save_journal(target, operations)
        assert patch.execute(operations) == 38
        for entry in journal["entries"]:
            assert patch.sha((target / entry["path"]).read_bytes()) == entry["after"]
            assert patch.sha((patch.DATA / "original" / entry["path"]).read_bytes()) == entry["before"]
        try:
            patch.save_journal(target, operations)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Repeated installation accepted")
        # Do not overwrite resources modified after our install.
        changed = operations[0][1]
        translated = changed.read_bytes()
        changed.write_bytes(translated + b"third-party change")
        try:
            patch.restore_ops(journal)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Unknown installed change accepted")
        assert changed.read_bytes() == translated + b"third-party change"
        changed.write_bytes(translated)
        assert patch.execute(patch.restore_ops(journal)) == 38
        assert patch.execute(patch.restore_ops(journal)) == 0
        assert all((target / name).read_bytes() == data for name, data in initial.items())
        patch.JOURNAL.unlink()
        print("PASS: 38 native resources, golden hashes, backups, restore and unrelated-file preservation")
        # Simulate an installed-file write failure after some successful writes.
        operations = patch.prepare(target, patch.MANIFEST)
        journal = patch.save_journal(target, operations)
        atomic = patch.atomic
        failed = False

        def fail_once(path, data):
            nonlocal failed
            if path == operations[2][1] and data == operations[2][3] and not failed:
                failed = True
                raise OSError("simulated write failure")
            atomic(path, data)

        patch.atomic = fail_once
        try:
            try:
                patch.execute(operations)
            except OSError:
                pass
            else:
                raise AssertionError("Write failure ignored")
        finally:
            patch.atomic = atomic
        assert all((target / name).read_bytes() == data for name, data in initial.items())
        assert patch.execute(patch.restore_ops(journal)) == 0
        print("PASS: failed write rollback and retained journal recovery")
        changed = operations[0][1]
        original = changed.read_bytes()
        changed.write_bytes(original + b"unknown")
        try:
            patch.prepare(target, patch.MANIFEST)
        except ValueError:
            pass
        else:
            raise AssertionError("Unknown resource accepted")
        assert changed.read_bytes() == original + b"unknown"
        changed.write_bytes(original)
        exe = target / "CLIPStudio.exe"
        exe.write_bytes(exe.read_bytes() + b"unknown")
        try:
            patch.root_for(str(target), patch.MANIFEST)
        except ValueError:
            pass
        else:
            raise AssertionError("Unknown executable accepted")
        for relative in ["../escape", "resource/english/unknown", "Settings/CLIP STUDIO3/HTML/resource/page.js"]:
            try:
                patch.safe_target(target, relative)
            except ValueError:
                pass
            else:
                raise AssertionError("Non-native patch path accepted")
        print("PASS: unknown builds/resources and non-native target paths rejected")
        # Optional display labels are exact matches; unrelated values survive.
        container = patch.csp5.Container(b"", patch.csp5.DirectoryNode([
            (1, patch.csp5.StringStreamNode(["Manage Materials", "unchanged", "Settings"]))
        ]), b"index", b"footer")
        data = patch.csp5.serialize(container)
        optional_spec = dict(patch.MANIFEST["conditional"], before=patch.sha(data))
        result, count = patch.exact_patch(data, optional_spec)
        values = [value for _, _, value in patch.repack.iter_records(patch.csp5.parse(result))]
        assert count == 1 and values == ["Управление материалами", "unchanged", "Settings"]
        print("PASS: optional exact-label translation preserves unrelated values")



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", required=True, type=Path,
                        help="Unmodified CLIPStudio.exe or its directory; read-only input")
    verify(parser.parse_args().launcher)
