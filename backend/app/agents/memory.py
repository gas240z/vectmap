"""Память агента (Урок #30): четыре типа.

  short-term  — состояние треда: MessagesState + то, что сейчас выделено на экране (state["ui"]).
  long-term   — LangGraph Store: профиль пользователя и mastery score по узлам и срезам.
  semantic    — сама база знаний (pgvector): data.search_nodes.
  episodic    — история учебных сессий: пройденные маршруты, экзамены, ошибки.

Store — любой BaseStore: AsyncPostgresStore в бою, InMemoryStore в тестах.
"""
from __future__ import annotations

import time
import uuid
from typing import Any

from langgraph.store.base import BaseStore

from . import data
from .settings import settings

NS = "vectmap"


class MemoryManager:
    def __init__(self, store: BaseStore, user_id: str | None = None):
        self.store = store
        self.user = user_id or settings.default_user

    def _ns(self, kind: str) -> tuple[str, ...]:
        return (NS, self.user, kind)

    # ---------- long-term: профиль ----------
    def get_profile(self) -> dict:
        it = self.store.get(self._ns("profile"), "me")
        return dict(it.value) if it else {}

    def update_profile(self, **fields: Any) -> dict:
        prof = {**self.get_profile(), **fields}
        self.store.put(self._ns("profile"), "me", prof)
        return prof

    # ---------- long-term: освоение (0..10, скользящее среднее) ----------
    def get_mastery(self) -> dict[int, dict]:
        items = self.store.search(self._ns("mastery"), limit=2000)
        return {int(i.key): dict(i.value) for i in items}

    def update_mastery(self, node_ids: list[int], score10: float) -> None:
        """EMA: новая оценка вытесняет старую с весом mastery_alpha. Первая оценка записывается как есть."""
        a = settings.mastery_alpha
        now = time.time()
        for nid in set(node_ids):
            it = self.store.get(self._ns("mastery"), str(nid))
            old = it.value if it else None
            val = score10 if not old else (1 - a) * old["score"] + a * score10
            self.store.put(self._ns("mastery"), str(nid), {
                "score": round(val, 3), "n": (old["n"] + 1) if old else 1, "ts": now})

    def weakest(self, among: list[int] | None = None, k: int = 5) -> list[int]:
        """Узлы с самым низким освоением; не оценённые считаются самыми слабыми (score = -1)."""
        m = self.get_mastery()
        pool = among if among else list(m)
        return sorted(pool, key=lambda i: m.get(i, {"score": -1})["score"])[:k]

    # ---------- episodic ----------
    def log_episode(self, kind: str, payload: dict) -> str:
        key = uuid.uuid4().hex
        self.store.put(self._ns("episodes"), key, {"kind": kind, "ts": time.time(), **payload})
        return key

    def recent_episodes(self, kind: str | None = None, limit: int = 10) -> list[dict]:
        items = [dict(i.value) for i in self.store.search(self._ns("episodes"), limit=500)]
        if kind:
            items = [i for i in items if i.get("kind") == kind]
        return sorted(items, key=lambda i: i.get("ts", 0), reverse=True)[:limit]

    def mistakes(self, limit: int = 10) -> list[int]:
        """id узлов, в которых пользователь чаще всего ошибался в режиме «Экзамен»."""
        counts: dict[int, int] = {}
        for ep in self.recent_episodes("exam_answer", 200):
            if ep.get("score", 10) < 6:
                for n in ep.get("node_ids", []):
                    counts[n] = counts.get(n, 0) + 1
        return [n for n, _ in sorted(counts.items(), key=lambda kv: -kv[1])[:limit]]

    def explored_paths(self, limit: int = 5) -> list[list[int]]:
        return [e["path"] for e in self.recent_episodes("route", limit) if e.get("path")]

    # ---------- semantic ----------
    @staticmethod
    def semantic(query: str, top_k: int = 5, lens: str | None = None) -> list[dict]:
        return data.search_nodes(query, top_k, lens)

    # ---------- для подстановки в промпты ----------
    def prompt_block(self, ui: dict | None) -> str:
        """Короткая сводка памяти для системного промпта: без лишних данных, только то, что меняет ответ."""
        ui = ui or {}
        lines = []
        prof = self.get_profile()
        if prof.get("level"):
            lines.append(f"İstifadəçinin səviyyəsi: {prof['level']}.")
        if prof.get("goal"):
            lines.append(f"Təlim məqsədi: {prof['goal']}.")
        mast = self.get_mastery()
        if mast:
            weak = self.weakest(list(mast), 5)
            nm = data.names(weak)
            lines.append("Zəif yerlər (imtahanlara görə): " + ", ".join(nm.get(i, str(i)) for i in weak) + ".")
        if ui.get("active_ids"):
            lines.append(f"İndi ekranda seçilmiş qovşaqlar id={ui['active_ids'][:12]}.")
        if ui.get("lens"):
            lines.append(f"Seçilmiş kəsik: {ui['lens']}.")
        return "\n".join(lines)
