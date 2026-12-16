"""SQLite storage. One connection, serialized by a lock so transactions never interleave."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    thread_id TEXT,
    rfc_message_id TEXT,
    sender TEXT NOT NULL,
    recipient TEXT,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    received_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    current_step TEXT,
    summary TEXT,
    deadline TEXT,
    next_action TEXT,
    category TEXT,
    confidence REAL,
    category_reason TEXT,
    warnings TEXT NOT NULL DEFAULT '[]',
    ai_draft TEXT,
    final_body TEXT,
    error TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE (source, external_id)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY,
    message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id) ON DELETE CASCADE,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    delivery TEXT NOT NULL,
    external_ref TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path):
        self.path = path
        self._lock = asyncio.Lock()
        self._conn = None

    async def connect(self):
        if self.path != ':memory:':
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute('PRAGMA foreign_keys=ON')
        await self._conn.execute('PRAGMA journal_mode=WAL')
        await self._conn.executescript(SCHEMA)
        await self._conn.commit()

    async def close(self):
        await self._conn.close()

    @asynccontextmanager
    async def tx(self):
        async with self._lock:
            try:
                yield self._conn
            except BaseException:
                await self._conn.rollback()
                raise
            await self._conn.commit()

    async def all(self, sql, params=()):
        async with self._lock:
            async with self._conn.execute(sql, params) as cursor:
                return [dict(row) for row in await cursor.fetchall()]

    async def one(self, sql, params=()):
        rows = await self.all(sql, params)
        return rows[0] if rows else None
