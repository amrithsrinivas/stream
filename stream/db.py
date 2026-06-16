from __future__ import annotations

from sqlalchemy import Engine, event


@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, connection_record) -> None:
    """Enable SQLite foreign key enforcement for every SQLAlchemy connection."""
    del connection_record
    module_name = dbapi_connection.__class__.__module__
    if not module_name.startswith("sqlite3"):
        return

    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()
