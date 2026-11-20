import pytest

pytest.importorskip("langgraph")
from fastapi import FastAPI
from fastapi.testclient import TestClient
from types import SimpleNamespace

from app import associate_graph as G, services, api
from app.associate_graph import Plan


class FakeLLM:
    def __init__(self, plan=None, fail_plan=False, fail_text=False):
        self.plan, self.fail_plan, self.fail_text = plan, fail_plan, fail_text
    def with_structured_output(self, schema):
        outer = self
        class S:
            def invoke(self, msgs):
                if outer.fail_plan: raise TimeoutError("boom")
                return outer.plan
        return S()
    def invoke(self, msgs):
        if self.fail_text: raise TimeoutError("boom")
        return SimpleNamespace(content="Объяснение по путям.")


def res(n):
    return [{"id": i, "type": "method", "name": f"N{i}", "summary": "", "score": 1.0, "hops": 1, "seed": i == 0,
             "path": [0, i], "path_names": ["A", f"N{i}"], "steps": ["связано"]} for i in range(n)]


def make(monkeypatch, fn):
    calls = []
    def fake(q, **kw):
        calls.append((q, kw))
        return fn(q, kw)
    monkeypatch.setattr(services, "associate", fake)
    return calls


def go(llm, q="что нужно знать перед трансформером"):
    g = G.build_graph(lambda p: llm)
    return g.invoke({"query": q, "provider": "anthropic", "limit": 40, "seeds_n": 3, "floor": 0.12,
                     "attempt": 0, "retry": False, "trace": []})


def test_happy_path_single_attempt(monkeypatch):
    calls = make(monkeypatch, lambda q, kw: {"seeds": [{"id": 0}], "results": res(8)})
    out = go(FakeLLM(Plan(query="трансформер", start_types=["method", "bogus"], hops=2)))
    assert len(calls) == 1
    assert calls[0][0] == "трансформер"
    assert calls[0][1]["seed_types"] == ["method"]          # неизвестный тип отброшен
    assert out["explanation"] == "Объяснение по путям."
    assert out.get("attempt", 0) == 0


def test_retries_widen_then_stop(monkeypatch):
    calls = make(monkeypatch, lambda q, kw: {"seeds": [{"id": 0}], "results": res(2)})
    out = go(FakeLLM(Plan(query="x", start_types=[], hops=9)))
    assert len(calls) == 3                                    # 1 + MAX_RETRIES
    hops = [c[1]["hops"] for c in calls]
    assert hops == [3, 4, 4]                                  # hops=9 урезан до 3, затем +1 до потолка 4
    assert calls[1][1]["floor"] < calls[0][1]["floor"]
    assert out["attempt"] == 2 and out["explanation"]


def test_retry_stops_when_enough(monkeypatch):
    calls = make(monkeypatch, lambda q, kw: {"seeds": [{"id": 0}], "results": res(2 if kw["hops"] < 3 else 7)})
    go(FakeLLM(Plan(query="x", start_types=[], hops=2)))
    assert [c[1]["hops"] for c in calls] == [2, 3]


def test_no_seeds_falls_back_to_original_query(monkeypatch):
    calls = make(monkeypatch, lambda q, kw: {"seeds": [], "results": []})
    go(FakeLLM(Plan(query="придумка", start_types=["person"], hops=2)), q="исходный")
    assert calls[0][0] == "придумка" and calls[1][0] == "исходный" and calls[1][1]["seed_types"] is None


def test_llm_failures_degrade_gracefully(monkeypatch):
    calls = make(monkeypatch, lambda q, kw: {"seeds": [{"id": 0}], "results": res(6)})
    out = go(FakeLLM(fail_plan=True, fail_text=True), q="исходный")
    assert calls[0][0] == "исходный"
    assert out["explanation"] is None and len(out["results"]) == 6


def test_empty_results_no_explain_call(monkeypatch):
    make(monkeypatch, lambda q, kw: {"seeds": [], "results": []})
    out = go(FakeLLM(Plan(query="x", start_types=[], hops=1)))
    assert out["explanation"] is None


def test_api_503_without_key(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"): monkeypatch.delenv(k, raising=False)
    from app.llm import get_llm; get_llm.cache_clear()
    app = FastAPI(); app.include_router(api.router)
    c = TestClient(app)
    for prov in (None, "openai", "anthropic"):
        r = c.get("/api/associate/smart", params={"q": "x", **({"provider": prov} if prov else {})})
        assert r.status_code == 503 and "KEY" in r.json()["detail"]
    assert c.get("/api/associate/smart", params={"q": "x", "provider": "zzz"}).status_code == 503
