"""One PostgreSQL session lock for the collector.

The connection stays checked out until release. Closing it without an unlock
would return the session to the pool still holding the lock.
"""

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

# Shared by every worker process. Advisory locks do not cross databases.
COLLECTOR_ADVISORY_LOCK_KEY = 814_552_391_204


class CollectorLock:
    def __init__(self, engine: Engine, key: int = COLLECTOR_ADVISORY_LOCK_KEY) -> None:
        self._engine = engine
        self._key = key
        self._connection: Connection | None = None

    def try_acquire(self) -> bool:
        connection = self._engine.connect()
        try:
            acquired = connection.execute(
                text("SELECT pg_try_advisory_lock(:key)"),
                {"key": self._key},
            ).scalar_one()
            connection.commit()
        except Exception:
            connection.close()
            raise
        if not acquired:
            connection.close()
            return False
        self._connection = connection
        return True

    def release(self) -> None:
        connection = self._connection
        self._connection = None
        if connection is None:
            return
        try:
            connection.execute(
                text("SELECT pg_advisory_unlock(:key)"),
                {"key": self._key},
            )
            connection.commit()
        finally:
            connection.close()
