from __future__ import annotations

import argparse
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path


def checked_database(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    result = connection.execute("PRAGMA quick_check").fetchone()
    if result is None or result[0] != "ok":
        connection.close()
        raise RuntimeError(f"SQLite integrity check failed for {path}: {result}")
    return connection


def backup(source: Path, destination: Path) -> Path:
    if not source.is_file():
        raise FileNotFoundError(f"database does not exist: {source}")
    destination.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = destination / f"community-helper-{stamp}.db"
    source_connection = checked_database(source)
    try:
        with closing(sqlite3.connect(target)) as target_connection:
            source_connection.backup(target_connection)
    finally:
        source_connection.close()
    check = checked_database(target)
    check.close()
    return target


def restore(source: Path, target: Path, confirmed: bool) -> Path | None:
    if not confirmed:
        raise RuntimeError("restore requires --confirm and the bot must be stopped")
    source_connection = checked_database(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    safety_copy = backup(target, target.parent / "before-restore") if target.is_file() else None
    temporary = target.with_suffix(target.suffix + ".restoring")
    try:
        with closing(sqlite3.connect(temporary)) as target_connection:
            source_connection.backup(target_connection)
        os.replace(temporary, target)
    finally:
        source_connection.close()
        temporary.unlink(missing_ok=True)
    return safety_copy


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Community Helper database maintenance")
    commands = result.add_subparsers(dest="command", required=True)
    backup_parser = commands.add_parser("backup")
    backup_parser.add_argument("source", type=Path)
    backup_parser.add_argument("destination", type=Path)
    restore_parser = commands.add_parser("restore")
    restore_parser.add_argument("source", type=Path)
    restore_parser.add_argument("target", type=Path)
    restore_parser.add_argument("--confirm", action="store_true")
    return result


def main() -> None:
    arguments = parser().parse_args()
    if arguments.command == "backup":
        result = backup(arguments.source, arguments.destination)
        print(f"Verified backup created: {result}")
    else:
        safety_copy = restore(arguments.source, arguments.target, arguments.confirm)
        print("Restore completed and verified.")
        if safety_copy:
            print(f"Pre-restore safety backup: {safety_copy}")


if __name__ == "__main__":
    main()
