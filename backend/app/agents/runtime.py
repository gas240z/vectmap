"""Жизненный цикл агентной системы: персистентный чекпоинтер и Store (Урок #32).

    AGENT_CHECKPOINTER=auto      Postgres, а при любой неудаче — память процесса (диалоги не переживут перезапуск)
    AGENT_CHECKPOINTER=postgres  только Postgres, ошибка — это ошибка
    AGENT_CHECKPOINTER=memory    только память процесса

Windows: async-драйвер psycopg не работает на ProactorEventLoop, поэтому ниже включается SelectorEventLoop.
"""
from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from ..config import settings as app_settings
from . import chatdb
from .settings import settings
from .supervisor import build_graph
from .telemetry import setup_langsmith

if sys.platform == "win32":  # pragma: no cover
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    except Exception:  # noqa: BLE001
        pass

log = logging.getLogger("vectmap.agents")


@dataclass
class AgentRuntime:
    graph: object
    checkpointer: object
    store: object
    kind: str                       # "postgres" | "memory"
    stack: AsyncExitStack

    async def stop(self) -> None:
        await self.stack.aclose()


_runtime: AgentRuntime | None = None


def get_runtime() -> AgentRuntime:
    if _runtime is None:
        raise RuntimeError("агентная система не запущена")
    return _runtime


def set_runtime(rt: AgentRuntime | None) -> None:    # для тестов
    global _runtime
    _runtime = rt


async def _postgres(stack: AsyncExitStack):
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from langgraph.store.postgres.aio import AsyncPostgresStore

    url = app_settings.database_url
    saver = await stack.enter_async_context(AsyncPostgresSaver.from_conn_string(url))
    store = await stack.enter_async_context(AsyncPostgresStore.from_conn_string(url))
    await saver.setup()
    await store.setup()
    return saver, store


async def start() -> AgentRuntime:
    global _runtime
    setup_langsmith()
    try:
        chatdb.ensure_schema()      # chat_sessions / chat_messages: автомиграция при старте
    except Exception:  # noqa: BLE001
        log.exception("Таблицы чата не созданы — история диалогов в БД не сохраняется")
    stack = AsyncExitStack()
    kind, saver, store = "memory", None, None
    if settings.checkpointer in ("auto", "postgres"):
        try:
            saver, store = await _postgres(stack)
            kind = "postgres"
        except Exception as e:  # noqa: BLE001
            await stack.aclose()
            stack = AsyncExitStack()
            if settings.checkpointer == "postgres":
                raise
            log.warning("Postgres-чекпоинтер недоступен (%s: %s) — диалоги агентов хранятся в памяти процесса. "
                        "Нужны: pip install -r requirements-agents.txt", type(e).__name__, str(e).splitlines()[0] if str(e) else "")
    if kind == "memory":
        saver, store = InMemorySaver(), InMemoryStore()
    _runtime = AgentRuntime(build_graph(saver, store), saver, store, kind, stack)
    log.info("Агенты: чекпоинтер=%s", kind)
    return _runtime


async def stop() -> None:
    global _runtime
    if _runtime:
        await _runtime.stop()
        _runtime = None
