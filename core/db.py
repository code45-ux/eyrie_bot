
import os

import aiosqlite


SCHEMA = """
-- =========================================
-- GENERAL SETTINGS
-- =========================================

CREATE TABLE IF NOT EXISTS settings (
    guild_id INTEGER,
    key TEXT,
    value TEXT,
    PRIMARY KEY (guild_id, key)
);

-- =========================================
-- LEVELING
-- =========================================

CREATE TABLE IF NOT EXISTS levels (
    guild_id INTEGER,
    user_id INTEGER,
    xp INTEGER DEFAULT 0,
    level INTEGER DEFAULT 0,
    messages INTEGER DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS level_roles (
    guild_id INTEGER,
    level INTEGER,
    role_id INTEGER,
    PRIMARY KEY (guild_id, level)
);

-- =========================================
-- MODERATION
-- =========================================

CREATE TABLE IF NOT EXISTS warns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER,
    user_id INTEGER,
    mod_id INTEGER,
    reason TEXT,
    created INTEGER
);

CREATE TABLE IF NOT EXISTS restrictions (
    guild_id INTEGER,
    user_id INTEGER,
    kind TEXT,
    roles TEXT,
    reason TEXT,
    release_at INTEGER,
    PRIMARY KEY (guild_id, user_id, kind)
);

-- =========================================
-- WHITELIST
-- =========================================

CREATE TABLE IF NOT EXISTS whitelist (
    guild_id INTEGER,
    target_id INTEGER,
    is_role INTEGER,
    action TEXT,
    PRIMARY KEY (guild_id, target_id, action)
);

CREATE TABLE IF NOT EXISTS wl_punish (
    guild_id INTEGER,
    target_id INTEGER,
    punish TEXT,
    PRIMARY KEY (guild_id, target_id)
);

-- =========================================
-- VOICE SYSTEM
-- =========================================

CREATE TABLE IF NOT EXISTS temp_vcs (
    channel_id INTEGER PRIMARY KEY,
    guild_id INTEGER,
    owner_id INTEGER
);

CREATE TABLE IF NOT EXISTS guarded_vcs (
    guild_id INTEGER,
    channel_id INTEGER,
    PRIMARY KEY (guild_id, channel_id)
);

-- =========================================
-- NICKNAME HISTORY
-- =========================================

CREATE TABLE IF NOT EXISTS nickname_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    old_nickname TEXT,
    new_nickname TEXT,
    status TEXT DEFAULT 'approved',
    moderator_id INTEGER,
    reason TEXT,
    created INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_nick_history_user
ON nickname_history (guild_id, user_id, created);

-- =========================================
-- NICKNAME COOLDOWN
-- =========================================

CREATE TABLE IF NOT EXISTS nickname_cooldowns (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    last_changed INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

-- =========================================
-- NICKNAME REQUESTS
-- =========================================

CREATE TABLE IF NOT EXISTS nickname_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER,
    requested_name TEXT NOT NULL,
    status TEXT DEFAULT 'pending',
    reviewer_id INTEGER,
    reason TEXT,
    created INTEGER NOT NULL,
    reviewed INTEGER
);

CREATE INDEX IF NOT EXISTS idx_nick_requests_user
ON nickname_requests (guild_id, user_id, created);

CREATE INDEX IF NOT EXISTS idx_nick_requests_status
ON nickname_requests (guild_id, status);
"""


class Database:

    def __init__(self, path: str):
        self.path = path
        self.conn = None

    async def connect(self):
        os.makedirs(
            os.path.dirname(self.path) or ".",
            exist_ok=True
        )

        self.conn = await aiosqlite.connect(self.path)
        self.conn.row_factory = aiosqlite.Row

        await self.conn.execute("PRAGMA journal_mode=WAL")
        await self.conn.execute("PRAGMA foreign_keys=ON")

        await self.conn.executescript(SCHEMA)
        await self.conn.commit()

    async def execute(self, query, *args):
        cur = await self.conn.execute(query, args)
        await self.conn.commit()
        return cur

    async def fetchone(self, query, *args):
        async with self.conn.execute(query, args) as cur:
            return await cur.fetchone()

    async def fetchall(self, query, *args):
        async with self.conn.execute(query, args) as cur:
            return await cur.fetchall()

    async def close(self):
        if self.conn:
            await self.conn.close()
            self.conn = None


class Settings:
    """Per-guild key/value settings with in-memory cache."""

    def __init__(self, db: Database):
        self.db = db
        self.cache = {}

    async def load(self):
        self.cache.clear()

        rows = await self.db.fetchall(
            "SELECT guild_id, key, value FROM settings"
        )

        for row in rows:
            self.cache[(row["guild_id"], row["key"])] = row["value"]

    def get(self, guild_id: int, key: str, default=None):
        return self.cache.get((guild_id, key), default)

    def get_int(self, guild_id: int, key: str):
        value = self.cache.get((guild_id, key))

        return (
            int(value)
            if value is not None and str(value).lstrip("-").isdigit()
            else None
        )

    async def set(self, guild_id: int, key: str, value):
        value = str(value)

        await self.db.execute(
            """
            INSERT INTO settings (guild_id, key, value)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id, key)
            DO UPDATE SET value = excluded.value
            """,
            guild_id,
            key,
            value,
        )

        self.cache[(guild_id, key)] = value

    async def delete(self, guild_id: int, key: str):
        await self.db.execute(
            "DELETE FROM settings WHERE guild_id=? AND key=?",
            guild_id,
            key,
        )

        self.cache.pop((guild_id, key), None)
