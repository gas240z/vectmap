import pytest

pytest.importorskip("langgraph")
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import entity_graph as E, services, api
from app.entity_graph import Draft, Proposals, Rel


class FakeLLM:
    def __init__(self, draft=None, props=None, fail_draft=False, fail_props=False):
        self.d, self.p, self.fd, self.fp = draft, props, fail_draft, fail_props
    def with_structured_output(self, schema):
        o = self
        class S:
            def invoke(self, msgs):
                if schema is Draft:
                    if o.fd: raise TimeoutError("boom")
                    return o.d
                if o.fp: raise TimeoutError("boom")
                return o.p
        return S()


NB = [
    {"id": 1, "type": "method", "name": "Backprop", "summary": "x", "score": 0.5},
    {"id": 2, "type": "concept", "name": "Attention", "summary": "y", "score": 0.9},   # дубль по сходству
    {"id": 3, "type": "tool", "name": "PyTorch", "summary": "z", "score": 0.4},
]


@pytest.fixture
def env(monkeypatch):
    created, rels = [], []
    monkeypatch.setattr(services, "create_entity", lambda t, n, s, m=None: created.append((t, n, s, m)) or 100 + len(created))
    monkeypatch.setattr(services, "create_relation", lambda a, b, k, *r: rels.append((a, b, k)) or 500 + len(rels))
    monkeypatch.setattr(E, "get_llm", lambda p: None)
    def install(llm, neighbors=NB):
        E._graph = E.build_graph(lambda p: llm, fetch=lambda text: neighbors)
        E._threads.clear()
    yield install, created, rels
    E._graph = None


GOOD = FakeLLM(Draft(type="concept", summary="Механизм внимания."),
               Proposals(items=[Rel(other_id=1, kind="builds_on", direction="out"),
                                Rel(other_id=999, kind="builds_on", direction="out"),   # нет такого соседа
                                Rel(other_id=3, kind="nope", direction="out"),          # нет такого вида
                                Rel(other_id=3, kind="implemented_in", direction="sideways"),
                                Rel(other_id=3, kind="implemented_in", direction="in"),
                                Rel(other_id=3, kind="implemented_in", direction="in")]))  # повтор


def test_pause_writes_nothing_and_filters(env):
    install, created, rels = env
    install(GOOD)
    r = E.start("Attention", None, "", "anthropic")
    assert r["draft"] == {"type": "concept", "summary": "Механизм внимания."}
    assert [d["id"] for d in r["duplicates"]] == [2]
    assert [(p["other_id"], p["kind"], p["direction"]) for p in r["proposals"]] == [(1, "builds_on", "out"), (3, "implemented_in", "in")]
    assert r["proposals"][0]["label"] == "основа" and r["proposals"][1]["label"] == "реализует"
    assert created == [] and rels == []


def test_approve_subset_and_edits(env):
    install, created, rels = env
    install(GOOD)
    tid = E.start("Attention", None, "", "anthropic")["thread_id"]
    out = E.finish(tid, True, summary="Правка", type_="method", relations=[1])
    assert created == [("method", "Attention", "Правка", {"ai_draft": True})]
    assert rels == [(3, 101, "implemented_in")]            # direction=in: сосед -> новая
    assert out["created_id"] == 101 and out["cancelled"] is False


def test_approve_all_by_default_and_direction_out(env):
    install, created, rels = env
    install(GOOD)
    tid = E.start("Attention", None, "", "anthropic")["thread_id"]
    E.finish(tid, True)
    assert rels == [(101, 1, "builds_on"), (3, 101, "implemented_in")]
    assert created[0][:3] == ("concept", "Attention", "Механизм внимания.")


def test_reject_creates_nothing_and_thread_gone(env):
    install, created, rels = env
    install(GOOD)
    tid = E.start("Attention", None, "", "anthropic")["thread_id"]
    assert E.finish(tid, False)["cancelled"] is True
    assert created == [] and rels == []
    with pytest.raises(E.UnknownThread):
        E.finish(tid, True)


def test_unknown_thread(env):
    install, *_ = env
    install(GOOD)
    with pytest.raises(E.UnknownThread):
        E.finish("nope", True)


def test_user_type_wins_and_bad_llm_type_fails(env):
    install, *_ = env
    install(FakeLLM(Draft(type="zzz", summary="s"), Proposals()))
    assert E.start("A", "person", "", "anthropic")["draft"]["type"] == "person"
    install(FakeLLM(Draft(type="zzz", summary="s"), Proposals()))
    with pytest.raises(E.LLMFailed):
        E.start("A", None, "", "anthropic")


def test_draft_failure_is_llmfailed_and_proposal_failure_is_soft(env):
    install, *_ = env
    install(FakeLLM(fail_draft=True))
    with pytest.raises(E.LLMFailed):
        E.start("A", None, "", "anthropic")
    install(FakeLLM(Draft(type="note", summary="s"), fail_props=True))
    r = E.start("A", None, "", "anthropic")
    assert r["proposals"] == [] and r["draft"]["type"] == "note"


def test_no_neighbors_no_proposal_call(env):
    install, *_ = env
    install(FakeLLM(Draft(type="note", summary="s"), fail_props=True), neighbors=[])
    r = E.start("A", None, "", "anthropic")
    assert r["proposals"] == [] and r["duplicates"] == []


def test_same_name_same_type_is_duplicate_even_if_far(env):
    install, *_ = env
    install(FakeLLM(Draft(type="method", summary="s"), Proposals()))
    r = E.start("backprop", "method", "", "anthropic")
    assert [d["id"] for d in r["duplicates"]] == [1, 2]   # 1: то же имя и тип; 2: сходство 0.9


def test_thread_cap(env, monkeypatch):
    install, *_ = env
    install(GOOD)
    monkeypatch.setattr(E, "MAX_THREADS", 2)
    ids = [E.start("A", None, "", "anthropic")["thread_id"] for _ in range(3)]
    assert len(E._threads) == 2
    with pytest.raises(E.UnknownThread):
        E.finish(ids[0], True)
    E.finish(ids[2], False)


def test_api_flow(env, monkeypatch):
    install, created, rels = env
    install(GOOD)
    monkeypatch.setattr(E, "resolve_provider", lambda p=None: "anthropic")
    app = FastAPI(); app.include_router(api.router); c = TestClient(app)
    r = c.post("/api/entities/ai-draft", json={"name": "Attention"})
    assert r.status_code == 200
    tid = r.json()["thread_id"]
    assert c.post("/api/entities/ai-commit", json={"thread_id": tid, "relations": [0]}).status_code == 201
    assert c.post("/api/entities/ai-commit", json={"thread_id": tid}).status_code == 404
    assert c.post("/api/entities/ai-commit", json={"thread_id": "x"}).status_code == 404
    assert c.post("/api/entities/ai-draft", json={"name": "A", "type": "bogus"}).status_code == 422
    assert len(created) == 1 and rels == [(101, 1, "builds_on")]


def test_api_errors(env, monkeypatch):
    install, *_ = env
    app = FastAPI(); app.include_router(api.router); c = TestClient(app)
    install(FakeLLM(fail_draft=True))
    monkeypatch.setattr(E, "resolve_provider", lambda p=None: "anthropic")
    assert c.post("/api/entities/ai-draft", json={"name": "A"}).status_code == 502
    monkeypatch.undo()
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"): monkeypatch.delenv(k, raising=False)
    from app.llm import get_llm; get_llm.cache_clear()
    E._graph = None
    r = c.post("/api/entities/ai-draft", json={"name": "A"})
    assert r.status_code == 503 and "KEY" in r.json()["detail"]
