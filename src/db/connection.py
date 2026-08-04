"""MySQL bağlantı havuzu ve ortak sorgu fonksiyonları.

Config'deki ayarları kullanarak mysql-connector-python ile connection pool
yönetir. Tüm DB modülleri buradaki fonksiyonları kullanır.
"""

import logging
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import mysql.connector
from mysql.connector.pooling import MySQLConnectionPool

from src.db.config import settings

logger = logging.getLogger(__name__)

_pool: MySQLConnectionPool | None = None
_active_connection: ContextVar[Any | None] = ContextVar(
    "active_mysql_connection", default=None,
)


def _get_pool() -> MySQLConnectionPool:
    """Singleton connection pool oluştur/döndür."""
    global _pool
    if _pool is None:
        _pool = MySQLConnectionPool(
            pool_name="q_pricing_pool",
            pool_size=5,
            host=settings.mysql_host,
            port=settings.mysql_port,
            user=settings.mysql_user,
            password=settings.mysql_password,
            database=settings.mysql_database,
        )
        logger.info(
            "MySQL bağlantı havuzu oluşturuldu: %s:%d/%s",
            settings.mysql_host,
            settings.mysql_port,
            settings.mysql_database,
        )
    return _pool


@contextmanager
def get_connection() -> Generator[Any, None, None]:
    """Pool'dan bağlantı al, işlem bitince commit et ve geri ver.

    Hata durumunda rollback yapılır.
    """
    active = _active_connection.get()
    if active is not None:
        yield active
        return

    conn = _get_pool().get_connection()
    token = _active_connection.set(conn)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _active_connection.reset(token)
        conn.close()


def fetch_all(query: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    """SELECT sorgusu çalıştır, tüm satırları sözlük listesi olarak döndür."""
    with get_connection() as conn:
        cursor = conn.cursor(dictionary=True)
        cursor.execute(query, params)
        return cursor.fetchall()


def fetch_one(query: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    """SELECT sorgusu çalıştır, tek satır döndür (yoksa None)."""
    rows = fetch_all(query, params)
    return rows[0] if rows else None


def execute_insert(query: str, params: tuple[Any, ...] = ()) -> int:
    """INSERT çalıştır, eklenen satırın ID'sini döndür."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        inserted_id = cursor.lastrowid
        logger.debug("INSERT yapıldı: lastrowid=%d", inserted_id)
        return inserted_id


def execute_update(query: str, params: tuple[Any, ...] = ()) -> int:
    """UPDATE/DELETE çalıştır, etkilenen satır sayısını döndür."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        affected = cursor.rowcount
        logger.debug("Güncelleme yapıldı: etkilenen satır=%d", affected)
        return affected
