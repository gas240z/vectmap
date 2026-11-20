"""Тесты мультиагентного графа без БД и без реальных LLM: данные и модель подменяются заглушками."""
import pytest

pytest.importorskip("langgraph")
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command

from app import services
from app.agents import curator, data, examiner, hitl, navigator, supervisor
from app.agents.memory import MemoryManager
from app.agents.schemas import (ExamGrade, ExamQuestion, GradeResult, GraphActionPayload, JudgeReport, Proposal,
                                ProposedEntity, ProposedRelation, Route)

NODES = {
    1: {"id": 1, "type": "method", "name": "Бэкпроп", "summary": "Обратное распространение ошибки.", "meta": {}},
    2: {"id": 2, "type": "concept", "name": "Градиент", "summary": "Вектор частных производных.", "meta": {}},
    3: {"id": 3, "type": "method", "name": "Адам", "summary": "Адаптивный оптимизатор.", "meta": {}},
    4: {"id": 4, "type": "tool", "name": "LangGraph", "summary": "Графы агентов.", "meta": {}},
}


class FakeLLM:
    """with_structured_output(schema) -> заранее заданное значение; invoke -> обычный текст."""
    def __init__(self, **by_schema):
        self.by = by_schema
        self.calls = []

    def with_structured_output(self, schema):
        outer = self
        class S:
            def invoke(self, msgs):
                outer.calls.append(schema.__name__)
                v = outer.by[schema.__name__]
                if isinstance(v, Exception):
                    raise v
                return v(msgs) if callable(v) else v
        return S()

    def invoke(self, msgs):
        self.calls.append("text")
        return AIMessage("• пункт 1\n• пункт 2\nСвязи: A → B")


class FakeReact:
    def __init__(self, payload): self.payload = payload
    def invoke(self, inputs, config=None):
        return {"messages": [*inputs["messages"], AIMessage("Градиент нужен для бэкпропа.")], "structured_response": self.payload}


@pytest.fixture
def env(monkeypatch):
    created, rels = [], []
    monkeypatch.setattr(data, "search_nodes", lambda q, k=8, lens=None, types=None, ms=None: [
        {"id": i, "type": n["type"], "name": n["name"], "summary": n["summary"], "score": 0.8 - i / 20} for i, n in list(NODES.items())[:k]])
    monkeypatch.setattr(data, "neighborhood", lambda i, d=1, k=None: {"nodes": [{**NODES[j], "hop": 1} for j in NODES if j != i][:2], "edges": []})
    monkeypatch.setattr(data, "get_nodes", lambda ids: [NODES[i] for i in ids if i in NODES])
    monkeypatch.setattr(data, "names", lambda ids: {i: NODES[i]["name"] for i in ids if i in NODES})
    monkeypatch.setattr(data, "find_by_name", lambda n: next((i for i, v in NODES.items() if v["name"].lower() == n.lower()), None))
    monkeypatch.setattr(services, "create_entity", lambda t, n, s, m=None: created.append((t, n, s, m)) or 100 + len(created))
    monkeypatch.setattr(services, "create_relation", lambda a, b, k, *r: rels.append((a, b, k)) or 500 + len(rels))
    monkeypatch.setattr("app.agents.common.provider_of", lambda cfg: "anthropic", raising=False)
    for mod in (navigator, curator, examiner, supervisor):
        monkeypatch.setattr(mod, "provider_of", lambda cfg: "anthropic", raising=False)
    monkeypatch.setattr(supervisor, "judge_provider", lambda p: p)
    monkeypatch.setattr(examiner, "judge_provider", lambda p: p)
    store = InMemoryStore()

    def make(llm, react=None):
        return supervisor.build_graph(InMemorySaver(), store, llm_factory=lambda p: llm,
                                      react_factory=lambda *_: react or FakeReact(GraphActionPayload()))
    return make, created, rels, store


def cfg(tid="t1", ui=None):
    return {"configurable": {"thread_id": tid, "user_id": "u1", "provider": "anthropic", "ui": ui or {}}}


JUDGE = JudgeReport(groundedness=0.9, answer_relevance=0.8, path_completeness=0.7)


def test_navigator_flow_filters_ids_and_judges(env):
    make, *_ = env
    llm = FakeLLM(Route=Route(agent="navigator", intent="navigate", reason="q"),
                  GradeResult=GradeResult(relevant_ids=[1, 2, 3, 999], score=0.9), JudgeReport=JUDGE)
    payload = GraphActionPayload(focused_nodes=[2, 777], highlighted_path=[2, 1, 888], suggested_view_mode="orbit", confidence_score=0.8)
    g = make(llm, FakeReact(payload))
    out = g.invoke({"messages": [HumanMessage("как градиент связан с бэкпропом?")], "ui": {}}, cfg())
    assert out["action"]["focused_nodes"] == [2]                 # выдуманные id отброшены
    assert out["action"]["highlighted_path"] == [2, 1]
    assert out["action"]["suggested_view_mode"] == "orbit"
    assert out["judge"]["groundedness"] == 0.9
    assert out["route"]["agent"] == "navigator"
    assert "GradeResult" in llm.calls and llm.calls.count("Rewrite") == 0


def test_self_reflective_loop_rewrites_then_synthesizes(env):
    make, *_ = env
    n = {"k": 0}
    def grade(_):
        n["k"] += 1
        return GradeResult(relevant_ids=[1], score=0.2, missing="нет связей")      # всегда плохо
    llm = FakeLLM(Route=Route(agent="navigator", intent="navigate", reason="q"), GradeResult=grade,
                  Rewrite=navigator.Rewrite(query="новый запрос"), JudgeReport=JUDGE)
    out = make(llm).invoke({"messages": [HumanMessage("странный вопрос")], "ui": {}}, cfg())
    assert n["k"] == 3 and out["rewrites"] == 2 and out["query"] == "новый запрос"    # 1 попытка + 2 переписывания, потом синтез


def test_forced_intent_skips_llm_router(env):
    make, *_ = env
    llm = FakeLLM(GradeResult=GradeResult(relevant_ids=[1, 2, 3], score=1.0), JudgeReport=JUDGE)   # Route не задан: вызов упал бы
    out = make(llm).invoke({"messages": [HumanMessage("объясни")], "ui": {"intent": "navigate"}}, cfg())
    assert out["route"]["reason"].startswith("выбрано кнопкой")


def test_router_falls_back_to_heuristics(env):
    make, *_ = env
    llm = FakeLLM(Route=RuntimeError("лимиты"), GradeResult=GradeResult(relevant_ids=[1, 2, 3], score=1.0), JudgeReport=JUDGE)
    out = make(llm).invoke({"messages": [HumanMessage("где шпаргалка по Адаму")], "ui": {"active_ids": [3]}}, cfg("t-h"))
    assert out["route"]["intent"] == "cheatsheet"


def test_curator_hitl_pause_writes_nothing_then_approve_commits(env):
    make, created, rels, _ = env
    prop = Proposal(entities=[ProposedEntity(name="Checkpointing", type="concept", summary="Сохранение состояния графа."),
                              ProposedEntity(name="Мусор", type="нет-такого-типа", summary="x")],
                    relations=[ProposedRelation(src="Checkpointing", dst="LangGraph", kind="part_of"),
                               ProposedRelation(src="Checkpointing", dst="LangGraph", kind="выдуманная")])
    llm = FakeLLM(Route=Route(agent="curator", intent="curate", reason="q"), Proposal=prop)
    g = make(llm)
    out = g.invoke({"messages": [HumanMessage("добавь в граф конспект про чекпойнты")], "ui": {}}, cfg("t-c"))
    assert created == [] and rels == []                           # пауза: в БД пока ничего
    intr = out["__interrupt__"][0].value
    assert intr["type"] == "approval" and [e["name"] for e in intr["proposal"]["entities"]] == ["Checkpointing"]
    done = g.invoke(Command(resume={"decision": "approve"}), cfg("t-c"))
    assert [c[1] for c in created] == ["Checkpointing"] and rels == [(101, 4, "part_of")]
    assert done["result"]["relations"] == 1


def test_curator_reject_and_edit(env):
    make, created, rels, _ = env
    prop = Proposal(entities=[ProposedEntity(name="Узел", type="concept", summary="s")], relations=[])
    llm = FakeLLM(Route=Route(agent="curator", intent="curate", reason="q"), Proposal=prop)
    g = make(llm)
    g.invoke({"messages": [HumanMessage("добавь это в граф")], "ui": {}}, cfg("t-r"))
    g.invoke(Command(resume={"decision": "reject"}), cfg("t-r"))
    assert created == []
    g.invoke({"messages": [HumanMessage("добавь это в граф")], "ui": {}}, cfg("t-e"))
    edited = {"entities": [{"name": "Узел (правка)", "type": "concept", "summary": "лучше"}], "relations": []}
    g.invoke(Command(resume={"decision": "edit", "proposal": edited}), cfg("t-e"))
    assert [c[1] for c in created] == ["Узел (правка)"]


def test_exam_loop_updates_memory_and_emits_marks(env):
    make, _, _, store = env
    llm = FakeLLM(Route=Route(agent="examiner", intent="exam", reason="q"),
                  ExamQuestion=ExamQuestion(question="Почему нужен градиент?", target_node_ids=[2, 1, 999], expected_points=["направление роста"]),
                  ExamGrade=ExamGrade(score=8, mastered_node_ids=[2, 555], review_node_ids=[1, 2], feedback="Хорошо."))
    g = make(llm)
    c = cfg("t-x", {"active_ids": [1, 2]})
    first = g.invoke({"messages": [HumanMessage("проверь меня")], "ui": {"active_ids": [1, 2]}}, c)
    q = first["__interrupt__"][0].value
    assert q["type"] == "exam_question" and q["target_node_ids"] == [2, 1] and q["i"] == 1
    second = g.invoke(Command(resume={"answer": "потому что направление роста"}), c)
    assert second["__interrupt__"][0].value["i"] == 2                                     # следующий вопрос
    g.invoke(Command(resume={"answer": "ответ 2"}), c)
    last = g.invoke(Command(resume={"decision": "stop"}), c)
    assert "__interrupt__" not in last
    mem = MemoryManager(store, "u1")
    ms = mem.get_mastery()
    assert ms[2]["n"] == 2 and 0 < ms[2]["score"] <= 8 and ms[1]["n"] == 2
    assert len(mem.recent_episodes("exam_answer")) == 2


def test_memory_mastery_ema_and_weakest():
    mem = MemoryManager(InMemoryStore(), "u")
    mem.update_mastery([1], 10); mem.update_mastery([1], 0)
    assert mem.get_mastery()[1]["score"] == pytest.approx(6.5)            # 10·0.65 + 0·0.35
    mem.update_mastery([2], 3)
    assert mem.weakest([1, 2, 3], 2) == [3, 2]                            # не оценённый 3 — самый слабый
    mem.log_episode("exam_answer", {"score": 2, "node_ids": [2]})
    assert mem.mistakes() == [2]


def test_telemetry_cost_and_nodes():
    from app.agents.telemetry import TelemetryHandler, cost_usd
    from uuid import uuid4
    ev = []
    h = TelemetryHandler(ev.append)
    rid = uuid4()
    h.on_chain_start({}, {}, run_id=rid, metadata={"langgraph_node": "grade"}, name="grade")
    h.on_chain_end({}, run_id=rid)
    assert ev[0]["type"] == "node_start" and ev[1]["node"] == "grade" and ev[1]["ms"] >= 0
    assert cost_usd("claude-sonnet-5-5", 1_000_000, 0) == pytest.approx(3.0)


# ---------------- HTTP / SSE ----------------
def _events(resp):
    import json
    return [json.loads(l[6:]) for l in resp.iter_lines() if l.startswith("data: ")]


def test_sse_stream_interrupt_and_resume(env, monkeypatch):
    from contextlib import AsyncExitStack
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.agents import router as R
    from app.agents.runtime import AgentRuntime, set_runtime

    make, created, _, _ = env
    prop = Proposal(entities=[ProposedEntity(name="Handoff", type="concept", summary="Передача управления.")],
                    relations=[ProposedRelation(src="Handoff", dst="LangGraph", kind="part_of")])
    llm = FakeLLM(Route=Route(agent="curator", intent="curate", reason="q"), Proposal=prop)
    set_runtime(AgentRuntime(make(llm), None, None, "memory", AsyncExitStack()))
    monkeypatch.setattr(R, "_check_llm", lambda p: "anthropic")
    app = FastAPI(); app.include_router(R.router)
    c = TestClient(app)
    with c.stream("POST", "/api/agent/stream", json={"message": "добавь это в граф", "thread_id": "sse1"}) as r:
        ev = _events(r)
    types = [e["type"] for e in ev]
    assert types[0] == "start" and "agent_status" in types and "interrupt" in types and types.count("interrupt") == 1 and types[-1] == "telemetry_total"
    fin = next(e for e in ev if e["type"] == "final")
    assert fin["interrupted"] is True and created == []
    ap = next(e for e in ev if e["type"] == "interrupt")
    assert ap["kind"] == "approval" and ap["proposal"]["entities"][0]["name"] == "Handoff"
    with c.stream("POST", "/api/agent/resume", json={"thread_id": "sse1", "resume": {"decision": "approve"}}) as r:
        ev2 = _events(r)
    com = next(e for e in ev2 if e["type"] == "committed")
    assert com["created"][0]["name"] == "Handoff" and com["created"][0]["deg"] == 1
    # дельта для карты без F5: рёбра с подписями из domain.json и id новой сущности
    assert com["edges"] == [{"a": com["created"][0]["id"], "b": 4, "kind": "part_of",
                             "label": services.DOMAIN["kinds"]["part_of"]["label"], "rlabel": services.DOMAIN["kinds"]["part_of"]["rlabel"]}]
    assert created[0][1] == "Handoff"
    assert c.post("/api/agent/resume", json={"thread_id": "sse1", "resume": {}}).status_code == 409
    assert c.post("/api/agent/resume", json={"thread_id": "нет", "resume": {}}).status_code == 404
    th = c.get("/api/agent/thread/sse1").json()
    assert th["messages"][0]["role"] == "user" and th["pending"] == []
    assert any(n["name"] for n in c.get("/api/agent/topology").json()["nodes"])
    set_runtime(None)


def test_token_event_filters_service_chunks():
    from langchain_core.messages import AIMessageChunk
    from app.agents.router import _token_event
    ok = _token_event((AIMessageChunk(content="При", id="m1"), {"langgraph_node": "model"}))
    assert ok == {"type": "token", "id": "m1", "node": "model", "text": "При"}
    assert _token_event((AIMessageChunk(content="x", id="m1"), {"langgraph_node": "grade"})) is None          # служебный узел
    assert _token_event((AIMessageChunk(content="", id="m1", tool_call_chunks=[{"name": "t", "args": "{", "id": "1", "index": 0}]),
                         {"langgraph_node": "model"})) is None                                                # вызов инструмента
    assert _token_event((AIMessageChunk(content=[{"type": "text", "text": "Блок"}], id="m2"), {"langgraph_node": "model"}))["text"] == "Блок"
    assert _token_event("мусор") is None


def test_streaming_tokens_through_nested_agent():
    """create_agent внутри синхронного узла: токены должны доходить до внешнего astream (то, на чём стоит SSE)."""
    import asyncio
    from typing import TypedDict
    from langchain.agents import create_agent
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
    from langgraph.graph import END, START, StateGraph
    from app.agents.router import _token_event

    class St(TypedDict, total=False):
        a: str

    agent = create_agent(GenericFakeChatModel(messages=iter([AIMessage("Привет из стрима")])), [], system_prompt="x")

    def node(state, config):
        return {"a": agent.invoke({"messages": [("user", "hi")]}, config)["messages"][-1].content}

    g = StateGraph(St); g.add_node("synthesize", node); g.add_edge(START, "synthesize"); g.add_edge("synthesize", END)
    app = g.compile()

    async def run():
        out = []
        async for _ns, mode, ch in app.astream({}, {}, stream_mode=["updates", "messages"], subgraphs=True):
            if mode == "messages" and _token_event(ch):
                out.append(_token_event(ch)["text"])
        return out

    toks = asyncio.run(run())
    assert len(toks) > 1 and "".join(toks) == "Привет из стрима"
