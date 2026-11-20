"""Наблюдаемость (Урок #31): LangSmith + живая телеметрия для Mini Trace Viewer.

* setup_langsmith() включает трассировку, если задан LANGSMITH_API_KEY (@traceable в коде работает и без него).
* TelemetryHandler — колбэк LangChain: время каждого узла графа, токены, стоимость, цепочка вызовов инструментов.
  Он кладёт события в sink(event) — API превращает их в SSE.
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler

from .settings import settings


def setup_langsmith(project: str = "vect-map-agents") -> bool:
    key = os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY")
    if key and os.getenv("LANGSMITH_TRACING", "").lower() not in ("0", "false", "no"):
        os.environ.setdefault("LANGSMITH_TRACING", "true")
        os.environ.setdefault("LANGSMITH_PROJECT", project)
        return True
    return False


def cost_usd(model: str | None, tokens_in: int, tokens_out: int) -> float:
    """Dəqiq qiymət (USD): vahid qiymət cədvəli llm.py-dadır. Naməlum (sərbəst) model üçün 0 — istifadə `usage`-də ayrıca qeyd olunur."""
    from ..llm import cost_of
    return cost_of(model, tokens_in, tokens_out) or 0.0


class TelemetryHandler(BaseCallbackHandler):
    """Один экземпляр на запрос. Потокобезопасность обеспечивает sink (call_soon_threadsafe)."""

    raise_error = False
    run_inline = True

    def __init__(self, sink: Callable[[dict], None]):
        self.sink = sink
        self.t0 = time.perf_counter()
        self._nodes: dict[UUID, tuple[str, float]] = {}
        self._tools: dict[UUID, tuple[str, float]] = {}
        self._llm: dict[UUID, str] = {}
        self.tokens_in = self.tokens_out = 0
        self.cost = 0.0
        self.by_model: dict[str, dict] = {}          # model → {input_tokens, output_tokens, calls}

    # --- узлы графа: в LangGraph имя узла приходит в metadata["langgraph_node"] и совпадает с name ---
    def on_chain_start(self, serialized, inputs, *, run_id: UUID, parent_run_id=None, tags=None, metadata=None,
                       name=None, **kw: Any) -> None:
        node = (metadata or {}).get("langgraph_node")
        if node and name == node:
            self._nodes[run_id] = (node, time.perf_counter())
            self.sink({"type": "node_start", "node": node})

    def on_chain_end(self, outputs, *, run_id: UUID, **kw: Any) -> None:
        item = self._nodes.pop(run_id, None)
        if item:
            self.sink({"type": "node_end", "node": item[0], "ms": round((time.perf_counter() - item[1]) * 1000)})

    def on_chain_error(self, error, *, run_id: UUID, **kw: Any) -> None:
        item = self._nodes.pop(run_id, None)
        if item:
            self.sink({"type": "node_end", "node": item[0], "ms": round((time.perf_counter() - item[1]) * 1000),
                       "error": type(error).__name__})

    # --- LLM: токены и стоимость ---
    def on_chat_model_start(self, serialized, messages, *, run_id: UUID, invocation_params=None, **kw: Any) -> None:
        p = invocation_params or {}
        self._llm[run_id] = p.get("model") or p.get("model_name") or (serialized or {}).get("name", "")

    def on_llm_end(self, response, *, run_id: UUID, **kw: Any) -> None:
        model = self._llm.pop(run_id, None)
        tin = tout = 0
        try:
            for gens in response.generations:
                for g in gens:
                    um = getattr(getattr(g, "message", None), "usage_metadata", None) or {}
                    tin += um.get("input_tokens", 0)
                    tout += um.get("output_tokens", 0)
        except Exception:  # noqa: BLE001 — телеметрия не должна ронять запрос
            return
        if tin or tout:
            c = cost_usd(model, tin, tout)
            self.tokens_in += tin; self.tokens_out += tout; self.cost += c
            bm = self.by_model.setdefault(model or "?", {"input_tokens": 0, "output_tokens": 0, "calls": 0})
            bm["input_tokens"] += tin; bm["output_tokens"] += tout; bm["calls"] += 1
            self.sink({"type": "llm", "model": model, "tokens_in": tin, "tokens_out": tout, "cost": round(c, 6)})

    # --- инструменты ---
    def on_tool_start(self, serialized, input_str, *, run_id: UUID, **kw: Any) -> None:
        name = (serialized or {}).get("name") or kw.get("name") or "tool"
        self._tools[run_id] = (name, time.perf_counter())
        self.sink({"type": "tool_start", "tool": name, "input": str(input_str)[:160]})

    def on_tool_end(self, output, *, run_id: UUID, **kw: Any) -> None:
        item = self._tools.pop(run_id, None)
        if item:
            self.sink({"type": "tool_end", "tool": item[0], "ms": round((time.perf_counter() - item[1]) * 1000)})

    def usage(self, main_spec: str | None) -> dict:
        """Sorğunun real istifadəsi: provider, model, input/output token, dəqiq xərc (USD), gecikmə. Bütün LLM çağırışlarının cəmi."""
        from ..llm import cost_of, make_usage, split_spec
        p, m = split_spec(main_spec)
        ms = round((time.perf_counter() - self.t0) * 1000)
        if not self.by_model:
            return {"provider": p or "offline", "model": m, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "latency_ms": ms,
                    "calls": 0, "local": True, "by_model": []}
        main_model = next((k for k in self.by_model if m and (k == m or m in k or k in m)), None) or max(self.by_model, key=lambda k: self.by_model[k]["calls"])
        cost, unpriced = 0.0, False
        rows = []
        for k, v in self.by_model.items():
            c = cost_of(k, v["input_tokens"], v["output_tokens"])
            unpriced = unpriced or c is None
            cost += c or 0.0
            rows.append({"model": k, **v, "cost_usd": None if c is None else round(c, 6)})
        u = make_usage(p, main_model, self.tokens_in, self.tokens_out, ms, sum(v["calls"] for v in self.by_model.values()))
        u["model"] = m or main_model                      # interfeysdə seçilmiş model adı
        u["cost_usd"] = None if (unpriced and cost == 0.0) else round(cost, 6)
        u["unpriced"] = unpriced
        u["by_model"] = rows
        return u

    def totals(self) -> dict:
        return {"type": "telemetry_total", "ms": round((time.perf_counter() - self.t0) * 1000),
                "tokens_in": self.tokens_in, "tokens_out": self.tokens_out, "cost": round(self.cost, 6)}
