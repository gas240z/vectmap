"""Supervisor Pattern (Урок #33): маршрутизация запроса к субагентам через Command(goto=...).

    START ─► supervisor ─┬─► navigator ─► judge ─► END
                         ├─► curator ─► END
                         └─► examiner ─► END
"""
from __future__ import annotations

import logging
import re
from typing import Literal

from langchain_core.messages import AIMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore
from langgraph.types import Command

from . import curator, examiner, navigator
from .common import exam_of, last_user_text, provider_of
from .events import emit, status
from .judge import judge_response
from .offline import hybrid_llm
from .schemas import Route
from .state import AgentState

log = logging.getLogger("vectmap.agents.supervisor")

# кнопки карточки узла передают intent прямо в ui — LLM для маршрутизации не нужна
INTENT_AGENT = {"navigate": "navigator", "chat": "navigator", "curate": "curator", "exam": "examiner", "cheatsheet": "examiner"}

# значения, которыми сбрасывается «рабочая память» хода (checkpointer хранит состояние между запросами)
TURN_RESET = {"query": "", "rewrites": 0, "retrieved": [], "relevance": 0.0, "missing": "", "action": {}, "answer": "",
              "proposal": {}, "decision": {}, "judge": {}, "result": {}}


def heuristic_route(text: str) -> Route:
    t = text.lower()
    if re.search(r"şpargalka|шпаргалк|çıxarış", t):
        return Route(agent="examiner", intent="cheatsheet", reason="şpargalka istəyir")
    if re.search(r"məni yoxla|imtahan|viktorina|sual ver|blits|провер(ь|ьте) меня|экзамен|викторин|задай вопрос|блиц", t):
        return Route(agent="examiner", intent="exam", reason="biliyin yoxlanmasını istəyir")
    if len(text) > 300 or re.search(r"(əlavə et|yaz|saxla|təhlil et|добавь|запиши|сохрани|разбери).{0,40}(bazaya|qrafa|konspekt|məqalə|mətn|в базу|в граф|конспект|статью|текст)", t):
        return Route(agent="curator", intent="curate", reason="qrafa əlavə etmək üçün materiala bənzəyir")
    return Route(agent="navigator", intent="navigate", reason="bilik bazası üzrə sual")


def build_graph(checkpointer: BaseCheckpointSaver | None = None, store: BaseStore | None = None,
                llm_factory=hybrid_llm, react_factory=navigator.make_react_agent):
    def supervisor(state: AgentState, config) -> Command[Literal["navigator", "curator", "examiner"]]:
        ui = state.get("ui") or {}
        text = last_user_text(state)
        forced = ui.get("intent")
        if forced in INTENT_AGENT:
            route = Route(agent=INTENT_AGENT[forced], intent=forced, reason="interfeysdə düymə ilə seçilib")
        else:
            try:
                route = llm_factory(provider_of(config)).with_structured_output(Route).invoke([
                    ("system", "Sən tədris qraf bilik bazasının multi-agent sisteminin Supervisor-usan. Alt-agenti seç.\n"
                               "navigator — bazanın məzmunu üzrə suallar, axtarış, izahlar, mövzular arası əlaqələr, xəritənin idarəsi.\n"
                               "curator — istifadəçi mətn/konspekt/məqalə verir və onu qrafa əlavə etmək istəyir.\n"
                               "examiner — biliyi yoxla (intent=exam) və ya şpargalka tərtib et (intent=cheatsheet)."),
                    ("user", text[:2000]),
                ])
            except Exception as e:  # noqa: BLE001 — маршрутизация не должна падать вместе с LLM
                log.warning("supervisor LLM: %s", e)
                route = heuristic_route(text)
        if route is None:                              # model strukturlu cavab qaytarmadı
            route = heuristic_route(text)
        status("supervisor", "route", to=route.agent, intent=route.intent, reason=route.reason)
        return Command(goto=route.agent, update={"route": route.model_dump(), **TURN_RESET})

    def judge(state: AgentState, config) -> dict:
        answer = state.get("answer") or ""
        if not answer:
            return {}
        status("judge", "evaluate")
        rep = judge_response(llm_factory(exam_of(config)), last_user_text(state), answer, state.get("retrieved") or [])
        emit({"type": "judge", **rep.model_dump()})
        return {"judge": rep.model_dump()}

    g = StateGraph(AgentState)
    g.add_node("supervisor", supervisor, destinations=("navigator", "curator", "examiner"))
    g.add_node("navigator", navigator.build(llm_factory, react_factory))
    g.add_node("curator", curator.build(llm_factory))
    g.add_node("examiner", examiner.build(llm_factory))
    g.add_node("judge", judge)
    g.add_edge(START, "supervisor")
    g.add_edge("navigator", "judge")
    g.add_edge("judge", END)
    g.add_edge("curator", END)
    g.add_edge("examiner", END)
    return g.compile(checkpointer=checkpointer, store=store, name="vectmap_supervisor")
