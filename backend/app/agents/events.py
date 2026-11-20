"""Живые события для фронтенда (stream_mode="custom"): sonar, viewport, agent_status, ...

emit() безопасен вне графа (в тестах и скриптах просто ничего не делает).
"""
from __future__ import annotations


def emit(event: dict) -> None:
    try:
        from langgraph.config import get_stream_writer

        get_stream_writer()(event)
    except Exception:  # noqa: BLE001 — вне контекста LangGraph писателя нет
        pass


def status(agent: str, step: str = "", **extra) -> None:
    """Статус для пилюли «Supervisor → Graph Navigator → LLM-as-Judge»."""
    emit({"type": "agent_status", "agent": agent, "step": step, **extra})


def sonar(ids: list[int], label: str = "") -> None:
    """Волна-«сонар» по просматриваемым узлам."""
    if ids:
        emit({"type": "sonar", "ids": list(ids), "label": label})
