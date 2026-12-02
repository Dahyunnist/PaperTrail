"""Copy public development indexes before applying the current SQLite schema."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
GROUPS = ("pt7", "pt8", "pt10", "pt11")
sys.path.insert(0, str(ROOT))

from papertrail.s1_index import open_database


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare_indexes(source_root: Path, output_root: Path) -> dict[str, Any]:
    source_root = source_root.resolve()
    output_root = output_root.resolve()
    if source_root == output_root or source_root in output_root.parents:
        raise ValueError("output directory must be separate from the source indexes")
    if output_root.exists():
        raise FileExistsError("refusing to reuse an existing output directory")

    output_root.mkdir(parents=True)
    records = []
    for group in GROUPS:
        source = source_root / f"{group}-development.sqlite3"
        target = output_root / source.name
        if not source.is_file() or source.is_symlink():
            raise FileNotFoundError(f"missing regular public development index: {group}")
        source_hash = _sha256(source)
        shutil.copy2(source, target)
        connection = open_database(target)
        connection.close()
        unchanged = _sha256(source) == source_hash
        if not unchanged:
            raise RuntimeError(f"source index changed during copy: {group}")
        records.append({"group": group, "source_sha256": source_hash,
                        "copy_sha256_after_schema_upgrade": _sha256(target),
                        "source_unchanged": unchanged})

    manifest = {
        "schema_version": 1,
        "purpose": "temporary schema-upgraded copies for public development retrieval ablation",
        "source_group_count": len(records),
        "source_unchanged": all(row["source_unchanged"] for row in records),
        "indexes": records,
    }
    (output_root / "copy-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=ROOT / ".local")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    source = args.source_dir if args.source_dir.is_absolute() else ROOT / args.source_dir
    output = args.output_dir if args.output_dir.is_absolute() else ROOT / args.output_dir
    root = ROOT.resolve()
    if root not in source.resolve().parents or root not in output.resolve().parents:
        raise ValueError("source and output directories must stay inside the project root")
    result = prepare_indexes(source, output)
    print(json.dumps({"output_dir": output.resolve().relative_to(root).as_posix(),
                      "source_group_count": result["source_group_count"],
                      "source_unchanged": result["source_unchanged"],
                      "indexes": result["indexes"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
