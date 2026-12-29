# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""SQLite state: stream rows and the MQTT outbox (edge LLD 9).

One connection, used only by one dedicated thread, so writes are serialised and the asyncio
loop never waits on disk.
"""

import asyncio
import sqlite3
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

from vsaas_contracts.streams import StreamFailReason, StreamState

BACKOFF_MIN_MS: Final = 2_000
BACKOFF_MAX_MS: Final = 60_000

_MIGRATIONS: Final = (
    """
    CREATE TABLE streams (
      camera_id        TEXT PRIMARY KEY,
      stream_id        TEXT,
      source_uri       TEXT NOT NULL,
      cred_version     TEXT,
      buffer_length    INTEGER NOT NULL,
      state            TEXT NOT NULL
                       CHECK (state IN ('registering', 'buffering', 'failed', 'disabled')),
      reason           TEXT,
      since            INTEGER NOT NULL,
      buffering_since  INTEGER,
      last_error       TEXT,
      backoff_ms       INTEGER NOT NULL,
      next_attempt_at  INTEGER NOT NULL
    );
    CREATE TABLE publish_queue (
      id          INTEGER PRIMARY KEY AUTOINCREMENT,
      topic       TEXT NOT NULL,
      payload     TEXT NOT NULL,
      retain      INTEGER NOT NULL DEFAULT 0,
      created_at  INTEGER NOT NULL
    );
    """,
)

_SELECT_STREAMS: Final = (
    "SELECT camera_id, stream_id, source_uri, cred_version, buffer_length, state, reason, since, "
    "buffering_since, last_error, backoff_ms, next_attempt_at FROM streams"
)
_UPSERT_STREAM: Final = (
    "INSERT OR REPLACE INTO streams (camera_id, stream_id, source_uri, cred_version, "
    "buffer_length, state, reason, since, buffering_since, last_error, backoff_ms, "
    "next_attempt_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


@dataclass(frozen=True)
class StreamRow:
    """What the Event Clipper registered for one camera, and the state it last published."""

    camera_id: str
    stream_id: str | None
    source_uri: str
    cred_version: str | None
    buffer_length: int
    state: StreamState
    reason: StreamFailReason | None
    since_ms: int
    buffering_since_ms: int | None = None
    last_error: str | None = None
    backoff_ms: int = BACKOFF_MIN_MS
    next_attempt_ms: int = 0


@dataclass(frozen=True)
class OutboxMessage:
    topic: str
    payload: str
    retain: bool


@dataclass(frozen=True)
class QueuedMessage:
    id: int
    topic: str
    payload: str
    retain: bool


class Store:
    def __init__(self, path: Path, clock_ms: Callable[[], int]) -> None:
        self._path = path
        self._clock_ms = clock_ms
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sqlite")
        self._conn: sqlite3.Connection | None = None
        self.messages_added = asyncio.Event()

    async def _run[T](self, function: Callable[[], T]) -> T:
        return await asyncio.get_running_loop().run_in_executor(self._executor, function)

    @property
    def _db(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("store is not open")
        return self._conn

    async def open(self) -> None:
        await self._run(self._open_sync)

    def _open_sync(self) -> None:
        conn = sqlite3.connect(self._path, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for number, script in enumerate(_MIGRATIONS[version:], start=version + 1):
            conn.executescript(f"BEGIN;{script}PRAGMA user_version={number};COMMIT;")
        self._conn = conn

    async def close(self) -> None:
        def close_sync() -> None:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

        await self._run(close_sync)
        self._executor.shutdown(wait=True)

    async def ping(self) -> None:
        """Raises sqlite3.Error when the database cannot take a write lock."""

        def ping_sync() -> None:
            self._db.execute("BEGIN IMMEDIATE")
            self._db.execute("ROLLBACK")

        await self._run(ping_sync)

    async def load_streams(self) -> dict[str, StreamRow]:
        def load_sync() -> dict[str, StreamRow]:
            rows = self._db.execute(_SELECT_STREAMS).fetchall()
            return {row[0]: _row_from_db(row) for row in rows}

        return await self._run(load_sync)

    async def commit(
        self,
        upserts: Sequence[StreamRow],
        deletes: Sequence[str],
        messages: Sequence[OutboxMessage],
    ) -> None:
        """Apply stream changes and queue their messages in one transaction."""
        if not (upserts or deletes or messages):
            return
        now = self._clock_ms()

        def commit_sync() -> None:
            db = self._db
            db.execute("BEGIN IMMEDIATE")
            try:
                db.executemany(_UPSERT_STREAM, [_row_to_db(row) for row in upserts])
                db.executemany("DELETE FROM streams WHERE camera_id = ?", [(c,) for c in deletes])
                db.executemany(
                    "INSERT INTO publish_queue (topic, payload, retain, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    [(m.topic, m.payload, int(m.retain), now) for m in messages],
                )
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")

        await self._run(commit_sync)
        if messages:
            self.messages_added.set()

    async def pending_messages(self, limit: int) -> list[QueuedMessage]:
        def pending_sync() -> list[QueuedMessage]:
            rows = self._db.execute(
                "SELECT id, topic, payload, retain FROM publish_queue ORDER BY id LIMIT ?", (limit,)
            ).fetchall()
            return [QueuedMessage(row[0], row[1], row[2], bool(row[3])) for row in rows]

        return await self._run(pending_sync)

    async def delete_message(self, message_id: int) -> None:
        await self._run(
            lambda: self._db.execute("DELETE FROM publish_queue WHERE id = ?", (message_id,))
        )

    async def queue_depth(self) -> int:
        return await self._run(
            lambda: int(self._db.execute("SELECT COUNT(*) FROM publish_queue").fetchone()[0])
        )


def _row_to_db(row: StreamRow) -> tuple[object, ...]:
    return (
        row.camera_id,
        row.stream_id,
        row.source_uri,
        row.cred_version,
        row.buffer_length,
        row.state,
        row.reason,
        row.since_ms,
        row.buffering_since_ms,
        row.last_error,
        row.backoff_ms,
        row.next_attempt_ms,
    )


def _row_from_db(row: Sequence[object]) -> StreamRow:
    return StreamRow(
        camera_id=cast(str, row[0]),
        stream_id=cast(str | None, row[1]),
        source_uri=cast(str, row[2]),
        cred_version=cast(str | None, row[3]),
        buffer_length=cast(int, row[4]),
        state=cast(StreamState, row[5]),
        reason=cast(StreamFailReason | None, row[6]),
        since_ms=cast(int, row[7]),
        buffering_since_ms=cast(int | None, row[8]),
        last_error=cast(str | None, row[9]),
        backoff_ms=cast(int, row[10]),
        next_attempt_ms=cast(int, row[11]),
    )
