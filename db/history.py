import sqlite3
from datetime import datetime

from core.config import DB_PATH
from db.schema import ensure_db

MAX_HISTORY_ENTRIES = 200


def add_to_history(file_path: str, db_path: str = DB_PATH) -> None:
    ensure_db(db_path)
    opened_at = datetime.now().isoformat()
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("DELETE FROM history WHERE file_path = ?", (file_path,))
        conn.execute(
            "INSERT INTO history (file_path, opened_at) VALUES (?, ?)",
            (file_path, opened_at),
        )
        conn.execute(
            """
            DELETE FROM history
            WHERE id NOT IN (
                SELECT id FROM history ORDER BY opened_at DESC LIMIT ?
            )
            """,
            (MAX_HISTORY_ENTRIES,),
        )
        conn.commit()
    finally:
        conn.close()


def get_history(limit: int = 50, db_path: str = DB_PATH) -> list[str]:
    ensure_db(db_path)
    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.execute(
            """
            SELECT file_path
            FROM history
            GROUP BY file_path
            ORDER BY MAX(opened_at) DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = cursor.fetchall()
    finally:
        conn.close()

    return [row[0] for row in rows]


def remove_from_history(file_path: str, db_path: str = DB_PATH) -> None:
    ensure_db(db_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("DELETE FROM history WHERE file_path = ?", (file_path,))
        conn.commit()
    finally:
        conn.close()


def clear_history(db_path: str = DB_PATH) -> None:
    ensure_db(db_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("DELETE FROM history")
        conn.commit()
    finally:
        conn.close()
