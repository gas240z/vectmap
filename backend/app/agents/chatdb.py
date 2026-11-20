"""История чатов в PostgreSQL: chat_sessions / chat_messages. Схема создаётся автоматически при старте (идемпотентно).

session id совпадает с thread_id графа LangGraph: переключение чата = переключение треда.
Все функции синхронные (пул psycopg); из async-кода вызываются через asyncio.to_thread.
"""
from __future__ import annotations

import json
import logging

from psycopg.types.json import Jsonb

from .. import db

log = logging.getLogger("vectmap.chat")

DDL = """
CREATE TABLE IF NOT EXISTS chat_sessions (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL DEFAULT 'me',
    title       TEXT NOT NULL DEFAULT 'Yeni çat',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS chat_messages (
    id          BIGSERIAL PRIMARY KEY,
    session_id  TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    role        TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    text        TEXT NOT NULL,
    meta        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS chat_messages_session_idx ON chat_messages(session_id, id);
CREATE INDEX IF NOT EXISTS chat_sessions_user_idx ON chat_sessions(user_id, updated_at DESC);
"""


def ensure_schema() -> None:
    with db.pool.connection() as c:
        c.execute(DDL)
    log.info("Çat cədvəlləri hazırdır (chat_sessions, chat_messages)")


def _title(text: str) -> str:
    t = " ".join((text or "").split())
    return (t[:57] + "…") if len(t) > 58 else (t or "Yeni çat")


def add_message(session_id: str, user_id: str, role: str, text: str, meta: dict | None = None) -> None:
    text = (text or "").strip()
    if not text:
        return
    with db.pool.connection() as c:
        c.execute("INSERT INTO chat_sessions(id, user_id, title) VALUES (%s, %s, %s) ON CONFLICT (id) DO NOTHING",
                  (session_id, user_id, _title(text) if role == "user" else "Yeni çat"))
        c.execute("INSERT INTO chat_messages(session_id, role, text, meta) VALUES (%s, %s, %s, %s)",
                  (session_id, role, text, Jsonb(meta or {})))
        # заголовок чата — по первому сообщению пользователя
        if role == "user":
            c.execute("UPDATE chat_sessions SET title = %s WHERE id = %s AND title IN ('Yeni çat', 'Новый чат')", (_title(text), session_id))
        c.execute("UPDATE chat_sessions SET updated_at = now() WHERE id = %s", (session_id,))


def sessions(user_id: str, limit: int = 60) -> list[dict]:
    with db.pool.connection() as c:
        rows = c.execute(
            "SELECT s.id, s.title, s.updated_at, (SELECT count(*) FROM chat_messages m WHERE m.session_id = s.id) AS n "
            "FROM chat_sessions s WHERE s.user_id = %s ORDER BY s.updated_at DESC LIMIT %s", (user_id, limit)).fetchall()
    return [{"id": r["id"], "title": r["title"], "updated_at": r["updated_at"].isoformat(), "n": r["n"]} for r in rows]


def messages(session_id: str, user_id: str, limit: int = 500) -> list[dict] | None:
    with db.pool.connection() as c:
        if not c.execute("SELECT 1 FROM chat_sessions WHERE id = %s AND user_id = %s", (session_id, user_id)).fetchone():
            return None
        rows = c.execute("SELECT role, text, meta, created_at FROM chat_messages WHERE session_id = %s ORDER BY id LIMIT %s",
                         (session_id, limit)).fetchall()
    return [{"role": r["role"], "text": r["text"], "meta": r["meta"] or {}, "ts": r["created_at"].isoformat()} for r in rows]


def delete_session(session_id: str, user_id: str) -> bool:
    with db.pool.connection() as c:
        return c.execute("DELETE FROM chat_sessions WHERE id = %s AND user_id = %s", (session_id, user_id)).rowcount > 0


def delete_all(user_id: str) -> int:
    with db.pool.connection() as c:
        return c.execute("DELETE FROM chat_sessions WHERE user_id = %s", (user_id,)).rowcount
