"""Hold a transaction-scoped collector lock across one complete tick.

Keeping the transaction open pins one backend under transaction pooling. A
rollback releases the lock even if the collector failed partway through.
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
                text("SELECT pg_try_advisory_xact_lock(:key)"),
                {"key": self._key},
            ).scalar_one()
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
            connection.rollback()
        finally:
            connection.close()
