"""Настройки агентной части. Читаются из тех же переменных окружения / .env, что и остальной проект."""
import json
import os
from dataclasses import dataclass, field

import app.config  # noqa: F401  — подгружает .env в os.environ, как для всего проекта


def _f(name: str, default: float) -> float:
    return float(os.getenv(name, default))


def _prices() -> dict[str, tuple[float, float]]:
    """$ за 1M токенов (input, output) по подстроке имени модели. Значения по умолчанию — ПРИМЕРНЫЕ:
    сверьте с прайсом провайдера или задайте AGENT_PRICES='{"sonnet": [3, 15], "gpt-4o-mini": [0.15, 0.6]}'."""
    base = {"haiku": (1.0, 5.0), "sonnet": (3.0, 15.0), "opus": (5.0, 25.0), "gpt-4o-mini": (0.15, 0.6),
            "gpt-4.1": (2.0, 8.0), "gpt-4o": (2.5, 10.0), "default": (3.0, 15.0)}
    if os.getenv("AGENT_PRICES"):
        base.update({k: tuple(v) for k, v in json.loads(os.environ["AGENT_PRICES"]).items()})
    return base


@dataclass(frozen=True)
class AgentSettings:
    checkpointer: str = os.getenv("AGENT_CHECKPOINTER", "auto")   # auto | postgres | memory
    top_k: int = int(_f("AGENT_TOP_K", 8))
    relevance_threshold: float = _f("AGENT_RELEVANCE_THRESHOLD", 0.55)
    max_rewrites: int = int(_f("AGENT_MAX_REWRITES", 2))
    dup_similarity: float = _f("AGENT_DUP_SIMILARITY", 0.85)
    exam_questions: int = int(_f("AGENT_EXAM_QUESTIONS", 3))
    mastery_alpha: float = _f("AGENT_MASTERY_ALPHA", 0.35)       # скорость EMA оценки освоения
    langsmith: bool = os.getenv("LANGSMITH_TRACING", "").lower() in ("1", "true", "yes")
    default_user: str = os.getenv("AGENT_DEFAULT_USER", "local")
    prices: dict = field(default_factory=_prices)


settings = AgentSettings()
