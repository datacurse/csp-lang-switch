#!/usr/bin/env python3
"""Verify static structure and formatting in a locally built 5.2.0 pack."""
import csv
import re
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import csp5
import repack

BASE = ROOT / "versions" / "5.2.0" / "langs"
MARKERS = re.compile(r"%(?:\d+\$)?[-+#0]*(?:\d+|\*)?(?:\.(?:\d+|\*))?(?:hh|ll|[hlLzjtI])?[diuoxXfFeEgGaAcspn%]|\^\d+|\$\$\$|\{\d+\}")
URL = re.compile(r"https?://[^\s<>]+", re.I)


def shape_and_blobs(node):
    if isinstance(node, csp5.DirectoryNode):
        return tuple((k, shape_and_blobs(child)) for k, child in node.children)
    if isinstance(node, csp5.StringStreamNode):
        return len(node.strings)
    return node.data


def main():
    count = changed = 0
    with (ROOT / "translation" / "manifest.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if row["target"] != "yes":
                continue
            guid = row["guid"]
            stock, localized = [(BASE / lang / "ui" / guid).read_bytes() for lang in ("english", "russian")]
            en, ru = csp5.parse(stock), csp5.parse(localized)
            assert csp5.serialize(en) == stock and csp5.serialize(ru) == localized, guid
            assert en.block2 == ru.block2 and en.block3 == ru.block3, guid
            assert shape_and_blobs(en.block1) == shape_and_blobs(ru.block1), guid
            for (key, _, src), (rk, _, tgt) in zip(repack.iter_records(en), repack.iter_records(ru)):
                assert key == rk, (guid, key)
                if row["short"] == "7F9F9530" and key.startswith(("5/1/", "7/1/")):
                    assert src == tgt, (guid, key)
                if src == tgt:
                    continue
                assert MARKERS.findall(src) == MARKERS.findall(tgt), (guid, key, "placeholder")
                assert URL.findall(src) == URL.findall(tgt), (guid, key, "URL")
                if "|" in src and "*." in src:
                    assert src.split("|")[1::2] == tgt.split("|")[1::2], (guid, key, "file filter")
                changed += 1
            count += 1
    print(f"OK: {count} файлов, {changed} изменённых строк, структура и параметры сохранены.")


if __name__ == "__main__":
    main()
