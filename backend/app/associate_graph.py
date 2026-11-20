"""Умный ассоциативный поиск на LangGraph.

    analyze ──► search ──► check ──┬─(мало результатов и есть попытки)──► search   (шире: больше шагов, ниже порог)
                                   └─(достаточно / попытки кончились)──► explain ──► END

* analyze  — LLM переписывает запрос под термины базы, выбирает типы стартовых записей и число шагов по графу.
* search   — прежний services.associate (семантический поиск + рекурсивный обход связей в SQL).
* check    — без LLM: если результатов мало, расширяет поиск и повторяет (не больше MAX_RETRIES раз).
* explain  — LLM коротко объясняет по найденным путям, почему записи связаны с запросом.

Если LLM падает во время работы (сеть, лимиты), граф не ломается: используется исходный запрос и ответ без пояснения.
Если LLM вообще не настроена, run() бросает LLMUnavailable (API отвечает 503).
"""
from __future__ import annotations

import logging
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from . import services
from .llm import LLMUnavailable, get_llm, resolve_provider

log = logging.getLogger("vectmap.graph")

MIN_RESULTS = 5      # меньше — считаем, что поиск слишком узкий
MAX_RETRIES = 2      # сколько раз можно расширять поиск
EXPLAIN_TOP = 12     # сколько записей отдаём LLM для пояснения
MAX_HOPS = 4


class Plan(BaseModel):
    """Что LLM решает про запрос. Всё потом проверяется и обрезается кодом."""
    query: str = Field(description="Поисковый запрос, переформулированный под термины базы знаний (по-русски, коротко)")
    start_types: list[str] = Field(default_factory=list, description="Ключи типов записей, с которых начинать поиск; пусто = любые")
    hops: int = Field(2, description="Сколько шагов по связям пройти от найденных записей: 1–3")


class State(TypedDict, total=False):
    query: str
    provider: str
    limit: int
    # план и параметры поиска
    plan_query: str
    start_types: list[str] | None
    hops: int
    seeds_n: int
    floor: float
    attempt: int
    retry: bool          # решение check: повторить поиск шире
    # результат
    seeds: list[dict]
    results: list[dict]
    explanation: str | None
    trace: list[str]


def _domain_brief() -> str:
    types = "\n".join(f"- {k}: {v['label']}" for k, v in services.DOMAIN["types"].items())
    kinds = "\n".join(f"- {k}: {v['label']} / {v['rlabel']}" for k, v in services.DOMAIN["kinds"].items())
    return f"Тема базы: {services.DOMAIN['subtitle']}\nТипы записей:\n{types}\nВиды связей:\n{kinds}"


def _note(state: State, msg: str) -> list[str]:
    return [*state.get("trace", []), msg]


def build_graph(llm_factory=get_llm):
    """llm_factory(provider) -> chat-модель LangChain. Параметр нужен для тестов (подмена на заглушку)."""

    def analyze(state: State) -> State:
        q = state["query"]
        try:
            llm = llm_factory(state["provider"]).with_structured_output(Plan)
            plan: Plan = llm.invoke([
                ("system",
                 "Ты готовишь запрос к графовой базе знаний. Переформулируй вопрос пользователя коротким поисковым "
                 "запросом на языке базы, выбери типы записей, с которых стоит начать, и число шагов по связям "
                 "(1 — только ближайшее, 3 — широкий контекст). Используй только ключи типов из списка.\n\n" + _domain_brief()),
                ("user", q),
            ])
            types = [t for t in plan.start_types if t in services.DOMAIN["types"]] or None
            hops = max(1, min(int(plan.hops), 3))
            pq = plan.query.strip() or q
            return {"plan_query": pq, "start_types": types, "hops": hops,
                    "trace": _note(state, f"analyze: запрос «{pq}», типы {types or 'любые'}, шагов {hops}")}
        except LLMUnavailable:
            raise
        except Exception as e:  # сеть, лимиты, неверный ответ модели — работаем по исходному запросу
            log.warning("analyze: LLM недоступна (%s), используется исходный запрос", e)
            return {"plan_query": q, "start_types": None, "hops": 2,
                    "trace": _note(state, f"analyze: LLM не ответила ({type(e).__name__}), берём запрос как есть")}

    def search(state: State) -> State:
        out = services.associate(
            state["plan_query"], seeds=state["seeds_n"], hops=state["hops"],
            limit=state["limit"], floor=state["floor"], seed_types=state.get("start_types"),
        )
        n = len(out["results"])
        return {"seeds": out["seeds"], "results": out["results"],
                "trace": _note(state, f"search #{state.get('attempt', 0) + 1}: стартов {len(out['seeds'])}, "
                                      f"шагов {state['hops']}, порог {state['floor']:.2f} → {n} записей")}

    def check(state: State) -> State:
        """Решает, нужен ли повтор, и заранее готовит более широкие параметры следующей попытки."""
        attempt = state.get("attempt", 0)
        if len(state.get("results", [])) >= MIN_RESULTS or attempt >= MAX_RETRIES:
            return {"retry": False}
        upd: State = {"retry": True, "attempt": attempt + 1,
                      "hops": min(state["hops"] + 1, MAX_HOPS),
                      "floor": round(state["floor"] * 0.6, 3),
                      "seeds_n": min(state["seeds_n"] + 1, 6)}
        if not state.get("seeds"):   # даже стартов нет: возможно, LLM увела запрос не туда
            upd["plan_query"] = state["query"]
            upd["start_types"] = None
        upd["trace"] = _note(state, f"check: мало результатов, расширяю поиск (попытка {attempt + 1}/{MAX_RETRIES})")
        return upd

    def route(state: State) -> str:
        return "search" if state.get("retry") else "explain"

    def explain(state: State) -> State:
        results = state.get("results", [])
        if not results:
            return {"explanation": None, "trace": _note(state, "explain: нечего объяснять")}
        lines = []
        for r in results[:EXPLAIN_TOP]:
            path = " → ".join(r["path_names"])
            steps = ", ".join(r["steps"]) or "стартовая запись"
            lines.append(f"- {r['name']} [{r['type']}]: путь {path}; связи: {steps}")
        try:
            llm = llm_factory(state["provider"])
            msg = llm.invoke([
                ("system",
                 "Ты помогаешь учиться по графу знаний. По найденным записям и путям связей объясни по-русски, "
                 "в 3–6 предложениях, что нашлось и почему оно связано с вопросом. Опирайся ТОЛЬКО на переданные "
                 "пути и названия, ничего не выдумывай. Упоминай названия записей как есть."),
                ("user", f"Вопрос: {state['query']}\n\nНайдено:\n" + "\n".join(lines)),
            ])
            text = msg.content if isinstance(msg.content, str) else "".join(
                b.get("text", "") for b in msg.content if isinstance(b, dict))
            return {"explanation": text.strip() or None, "trace": _note(state, "explain: готово")}
        except Exception as e:
            log.warning("explain: LLM недоступна (%s)", e)
            return {"explanation": None, "trace": _note(state, f"explain: LLM не ответила ({type(e).__name__})")}

    g = StateGraph(State)
    g.add_node("analyze", analyze)
    g.add_node("search", search)
    g.add_node("check", check)
    g.add_node("explain", explain)
    g.add_edge(START, "analyze")
    g.add_edge("analyze", "search")
    g.add_edge("search", "check")
    g.add_conditional_edges("check", route, {"search": "search", "explain": "explain"})
    g.add_edge("explain", END)
    return g.compile()


_compiled = None


def run(query: str, provider: str | None = None, limit: int = 40) -> dict:
    """Запустить граф. Бросает LLMUnavailable, если провайдер не настроен."""
    global _compiled
    prov = resolve_provider(provider)
    get_llm(prov)  # быстрый отказ с понятным текстом, если нет ключа/пакета
    if _compiled is None:
        _compiled = build_graph()
    final = _compiled.invoke({
        "query": query, "provider": prov, "limit": limit,
        "seeds_n": 3, "floor": 0.12, "attempt": 0, "retry": False, "trace": [],
    })
    return {
        "query": query,
        "provider": prov,
        "plan": {"query": final.get("plan_query"), "start_types": final.get("start_types"), "hops": final.get("hops")},
        "attempts": final.get("attempt", 0) + 1,
        "seeds": final.get("seeds", []),
        "results": final.get("results", []),
        "explanation": final.get("explanation"),
        "trace": final.get("trace", []),
    }
