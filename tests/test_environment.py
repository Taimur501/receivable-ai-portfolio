"""Check Python's SQLite support without creating a database file."""

import sqlite3
from contextlib import closing


def test_sqlite_round_trip():
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("CREATE TABLE sample (value INTEGER)")
        connection.execute("INSERT INTO sample VALUES (?)", (42,))
        assert connection.execute("SELECT value FROM sample").fetchone() == (42,)
