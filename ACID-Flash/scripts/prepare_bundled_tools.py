#!/usr/bin/env python3
"""Verify bundled tools against the manifest and stage them into dist.

The repository ships verified third-party binaries under ``tools/`` at the
repository root. This script (run by CI after the PyInstaller build):

1. verifies every file listed in ``tools/tools-manifest.json`` by SHA-256,
2. copies the tree to ``ACID-Flash/dist/ACID-Flash/tools/`` so both the
   Inno Setup installer and the portable ZIP include the tools,
3. extracts the bundled Temurin JRE archive into ``tools/jre/``.

Usage: python ACID-Flash/scripts/prepare_bundled_tools.py [--check-only]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / "tools"
MANIFEST = TOOLS_DIR / "tools-manifest.json"
DIST_TOOLS = REPO_ROOT / "ACID-Flash" / "dist" / "ACID-Flash" / "tools"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(manifest: dict) -> list[str]:
    problems: list[str] = []
    for relative, expected in sorted(manifest.get("files", {}).items()):
        path = TOOLS_DIR / relative
        if not path.is_file():
            problems.append(f"missing: tools/{relative}")
        elif sha256(path) != expected:
            # Tolerate CRLF conversion of text files (e.g. checkouts made
            # before .gitattributes landed): compare LF-normalized bytes.
            normalized = path.read_bytes().replace(b"\r\n", b"\n")
            if hashlib.sha256(normalized).hexdigest() != expected:
                problems.append(f"sha256 mismatch: tools/{relative}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true",
                        help="only verify hashes, do not copy into dist")
    args = parser.parse_args()

    if not MANIFEST.is_file():
        print(f"Manifest not found: {MANIFEST}", file=sys.stderr)
        return 1
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    problems = verify(manifest)
    if problems:
        print("Bundled tools verification failed:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    count = len(manifest.get("files", {}))
    print(f"Bundled tools verified: {count} files match tools-manifest.json")
    if args.check_only:
        return 0

    if DIST_TOOLS.exists():
        shutil.rmtree(DIST_TOOLS)
    shutil.copytree(TOOLS_DIR, DIST_TOOLS)

    # Files over GitHub's 25 MB web-upload limit are stored as .partNN
    # chunks; reassemble them and verify the whole-file hash.
    for relative, info in sorted(manifest.get("split_files", {}).items()):
        target = DIST_TOOLS / relative
        with target.open("wb") as out:
            for part in info["parts"]:
                part_path = DIST_TOOLS / part
                with part_path.open("rb") as stream:
                    shutil.copyfileobj(stream, out)
                part_path.unlink()
        if sha256(target) != info["sha256"]:
            print(f"Reassembled file hash mismatch: tools/{relative}",
                  file=sys.stderr)
            return 1
        print(f"Reassembled tools/{relative} from {len(info['parts'])} parts")

    # The JRE ships as one archive in the repository; extract it in place
    # so tools/jre/bin/java.exe exists in the installer and portable ZIP.
    jre_dir = DIST_TOOLS / "jre"
    for archive in sorted(jre_dir.glob("*.zip")):
        with zipfile.ZipFile(archive) as bundle:
            for info in bundle.infolist():
                parts = Path(info.filename).parts
                if len(parts) < 2 or info.is_dir():
                    continue
                target = jre_dir.joinpath(*parts[1:])
                if jre_dir.resolve() not in target.resolve().parents:
                    print(f"Unsafe path in JRE archive: {info.filename}", file=sys.stderr)
                    return 1
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(info) as source, target.open("wb") as out:
                    shutil.copyfileobj(source, out)
        archive.unlink()
    java = jre_dir / "bin" / "java.exe"
    if not java.is_file():
        print(f"Bundled Java not found after extraction: {java}", file=sys.stderr)
        return 1
    print(f"Bundled tools staged into {DIST_TOOLS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
