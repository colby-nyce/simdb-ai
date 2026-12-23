"""Tests for ReadonlySQL (see ../apis/sql.py): SELECTs work, and nothing can
modify the database.

Run with: python3 -m unittest python/argos/ai/tests/test_sql.py -v
"""
import os
import sqlite3
import stat
import sys
import tempfile
import unittest

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
APIS_DIR = os.path.join(THIS_DIR, "..", "apis")
sys.path.insert(0, APIS_DIR)
from sql import ReadonlySQL  # noqa: E402  (import after sys.path setup)


class TestReadonlySQL(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "test.db")
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)")
        conn.executemany("INSERT INTO t (name) VALUES (?)", [("a",), ("b",), ("c",)])
        conn.commit()
        conn.close()
        self.sql = ReadonlySQL(self.db)

    def tearDown(self):
        self.sql.close()
        self.tmp.cleanup()

    def _count_rows(self):
        return self.sql.execute_readonly_sql("SELECT COUNT(*) AS n FROM t")[0]["n"]

    def test_select(self):
        rows = self.sql.execute_readonly_sql("SELECT id, name FROM t ORDER BY id")
        self.assertEqual(rows, [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}, {"id": 3, "name": "c"}])
        self.assertEqual(self.sql.execute_readonly_sql("SELECT name FROM t WHERE id=?", (2,)), [{"name": "b"}])
        self.assertEqual(self.sql.execute_readonly_sql("SELECT 1 AS x WHERE 0"), [])

    def test_write_statements_rejected(self):
        for stmt in (
            "INSERT INTO t (name) VALUES ('d')",
            "UPDATE t SET name='z'",
            "DELETE FROM t",
            "DROP TABLE t",
            "CREATE TABLE u (x)",
            "ALTER TABLE t ADD COLUMN y",
            "CREATE INDEX i ON t(name)",
            "REPLACE INTO t (id, name) VALUES (1, 'q')",
            "PRAGMA query_only = OFF",
            "ATTACH DATABASE ':memory:' AS other",
            "BEGIN",
            "VACUUM",
        ):
            with self.subTest(stmt=stmt):
                with self.assertRaises(PermissionError):
                    self.sql.execute_readonly_sql(stmt)
        self.assertEqual(self._count_rows(), 3)

    def test_multiple_statements_rejected(self):
        with self.assertRaises(sqlite3.Error):
            self.sql.execute_readonly_sql("SELECT 1; DELETE FROM t")
        self.assertEqual(self._count_rows(), 3)

    def test_database_unchanged_on_disk(self):
        with self.assertRaises(PermissionError):
            self.sql.execute_readonly_sql("DELETE FROM t")
        conn = sqlite3.connect(self.db)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM t").fetchone()[0], 3)
        conn.close()

    def test_missing_file(self):
        missing = os.path.join(self.tmp.name, "nope.db")
        with self.assertRaises(ValueError):
            ReadonlySQL(missing)
        self.assertFalse(os.path.exists(missing))

    def test_chmod_readonly_file(self):
        os.chmod(self.db, stat.S_IRUSR)
        with ReadonlySQL(self.db) as ro:
            self.assertEqual(ro.execute_readonly_sql("SELECT COUNT(*) AS n FROM t")[0]["n"], 3)
            with self.assertRaises(PermissionError):
                ro.execute_readonly_sql("INSERT INTO t (name) VALUES ('d')")


if __name__ == "__main__":
    unittest.main()
