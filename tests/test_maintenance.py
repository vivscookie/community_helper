from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from community_helper.database import Database
from community_helper.maintenance import backup, restore


class MaintenanceTests(unittest.TestCase):
    def test_verified_backup_and_restore_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "library.db"
            Database(source).initialize()
            with closing(sqlite3.connect(source)) as connection:
                connection.execute("CREATE TABLE marker(value TEXT NOT NULL)")
                connection.execute("INSERT INTO marker VALUES ('before')")
                connection.commit()

            saved = backup(source, root / "backups")
            with closing(sqlite3.connect(source)) as connection:
                connection.execute("UPDATE marker SET value = 'after'")
                connection.commit()

            safety_copy = restore(saved, source, confirmed=True)
            self.assertIsNotNone(safety_copy)
            with closing(sqlite3.connect(source)) as connection:
                value = connection.execute("SELECT value FROM marker").fetchone()[0]
            self.assertEqual(value, "before")

    def test_restore_requires_explicit_confirmation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "library.db"
            Database(database).initialize()
            with self.assertRaisesRegex(RuntimeError, "--confirm"):
                restore(database, Path(directory) / "target.db", confirmed=False)


if __name__ == "__main__":
    unittest.main()
