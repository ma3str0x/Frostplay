import os
import sqlite3

from core.config import DB_PATH

_INITIALIZED_DBS: set[str] = set()


def init_db(db_path: str = DB_PATH) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS schema_version (
                version INTEGER NOT NULL
            );
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_path TEXT NOT NULL,
                opened_at TEXT NOT NULL
            );
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_history_file_opened
            ON history (file_path, opened_at DESC);
        """)

        cursor = conn.execute("SELECT COUNT(*) FROM schema_version")
        if cursor.fetchone()[0] == 0:
            conn.execute("INSERT INTO schema_version (version) VALUES (1)")

        conn.commit()
    finally:
        conn.close()

    if db_path != ":memory:":
        _INITIALIZED_DBS.add(os.path.abspath(db_path))


def ensure_db(db_path: str = DB_PATH) -> None:
    if db_path == ":memory:":
        init_db(db_path)
        return
    abs_path = os.path.abspath(db_path)
    if abs_path not in _INITIALIZED_DBS or not os.path.exists(abs_path):
        init_db(db_path)
