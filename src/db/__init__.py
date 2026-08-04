"""Veritabanı bağlantısı ve sorgu yardımcıları.

Kullanım:
    from src.db.connection import fetch_all, fetch_one, execute_insert, execute_update
"""

from src.db.connection import (
    execute_insert,
    execute_update,
    fetch_all,
    fetch_one,
    get_connection,
)

__all__ = [
    "get_connection",
    "fetch_all",
    "fetch_one",
    "execute_insert",
    "execute_update",
]
