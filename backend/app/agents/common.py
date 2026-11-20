"""Qovşaqların ümumi hissələri: LLM provayderi, mesaj mətni, yaddaş."""
from __future__ import annotations

import os

from langchain_core.messages import BaseMessage, HumanMessage
from langgraph.store.base import BaseStore

from ..llm import available_providers, resolve_provider
from .memory import MemoryManager
from .settings import settings


def provider_of(config: dict | None) -> str:
    p = ((config or {}).get("configurable") or {}).get("provider")
    return "offline" if p == "offline" else resolve_provider(p)     # offline — встроенный Semantic Graph RAG (см. offline.py)


def exam_of(config: dict | None) -> str:
    """İmtahan/hakim modeli: istifadəçi imtahan kartında ayrıca seçibsə (exam_provider+exam_model), əks halda çatın modeli.
    Hakim heç vaxt .env-dən və ya gizli ikinci provayderdən götürülmür."""
    spec = ((config or {}).get("configurable") or {}).get("exam_spec")
    if spec == "offline":
        return "offline"
    return resolve_provider(spec) if spec else provider_of(config)


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


def last_user_text(state: dict) -> str:
    for m in reversed(state.get("messages", [])):
        if isinstance(m, HumanMessage) or getattr(m, "type", "") == "human":
            return text_of(m.content).strip()
    return ""


def user_id_of(state: dict, config: dict | None) -> str:
    cfg = (config or {}).get("configurable") or {}
    return state.get("user_id") or cfg.get("user_id") or settings.default_user


def memory(state: dict, config: dict | None, store: BaseStore) -> MemoryManager:
    return MemoryManager(store, user_id_of(state, config))


def domain_brief() -> str:
    from .. import services
    types = "\n".join(f"- {k}: {v['label']}" for k, v in services.DOMAIN["types"].items())
    kinds = "\n".join(f"- {k}: {v['label']} / {v['rlabel']}" for k, v in services.DOMAIN["kinds"].items())
    return f"Bazanın mövzusu: {services.DOMAIN['subtitle']}\nYazı tipləri:\n{types}\nƏlaqə növləri:\n{kinds}"
