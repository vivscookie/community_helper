from __future__ import annotations

import sqlite3
import sys

from .config import Settings


def main() -> None:
    settings = Settings.from_env(require_token=False)
    if not settings.database_path.is_file():
        raise SystemExit("database does not exist")
    try:
        connection = sqlite3.connect(f"file:{settings.database_path}?mode=ro", uri=True, timeout=5)
        result = connection.execute("PRAGMA quick_check").fetchone()
    except sqlite3.Error as error:
        raise SystemExit(f"database health check failed: {error}") from error
    finally:
        if "connection" in locals():
            connection.close()
    if result is None or result[0] != "ok":
        raise SystemExit(f"database health check failed: {result}")
    sys.stdout.write("ok\n")


if __name__ == "__main__":
    main()
