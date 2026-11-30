from __future__ import annotations

import asyncio
import logging
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any


class Database:
    def __init__(self, path: Path, logger: logging.Logger) -> None:
        self.path = path
        self.logger = logger
        self._connection: sqlite3.Connection | None = None
        self._lock = asyncio.Lock()

    @property
    def connection(self) -> sqlite3.Connection:
        if self._connection is None:
            raise RuntimeError("Database has not been opened.")
        return self._connection

    async def open(self) -> None:
        if self._connection is not None:
            return

        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(self.path)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA journal_mode = WAL")
        self.logger.info("Opened SQLite database at %s", self.path)

    async def apply_migrations(self) -> None:
        async with self._lock:
            self.connection.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            self.connection.commit()

    async def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        async with self._lock:
            cursor = self.connection.execute(sql, parameters)
            self.connection.commit()
            return cursor

    async def fetch_one(
        self,
        sql: str,
        parameters: tuple[Any, ...] = (),
    ) -> sqlite3.Row | None:
        async with self._lock:
            return self.connection.execute(sql, parameters).fetchone()

    async def fetch_all(
        self,
        sql: str,
        parameters: tuple[Any, ...] = (),
    ) -> list[sqlite3.Row]:
        async with self._lock:
            return list(self.connection.execute(sql, parameters).fetchall())

    async def close(self) -> None:
        if self._connection is None:
            return

        self._connection.close()
        self._connection = None
        self.logger.info("Closed SQLite database")

    @asynccontextmanager
    async def transaction(self):
        """Serialize an atomic unit; use the yielded connection, not async queries.

        No network awaits or nested database methods are permitted in this scope.
        BaseException includes task cancellation, which must also roll back.
        """
        async with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                yield self.connection
                self.connection.commit()
            except BaseException:
                self.connection.rollback()
                raise
