"""Интеграционные тесты против настоящего PostgreSQL.

    set DATABASE_URL=postgresql://vectmap:vectmap@localhost:5432/vectmap
    pytest -q

ВНИМАНИЕ: тест очищает таблицы entities/relations в указанной базе. Используйте отдельную БД.
"""
import os

os.environ.setdefault("EMBEDDER", "hash")

import pytest
from fastapi.testclient import TestClient

from app import seed
from app import seed_data as D
from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        seed.run(extra=0, reset=True)
        from app import vectorstore
        vectorstore.invalidate()
        yield c


TOTAL = len(D.entity_rows())


def names(results):
    return [r["name"] for r in results]


def test_health_and_meta(client):
    h = client.get("/api/health").json()
    assert h["ok"] and h["vector_mode"] in ("pgvector", "array")
    m = client.get("/api/meta").json()
    assert {"method", "concept", "dataset", "tool", "course", "person", "milestone", "note"} == set(m["types"])
    assert all(t["role"] for t in m["types"].values())           # визуальная роль каждого типа задана в одном конфиге
    assert len(m["lenses"]) == 15 and "builds_on" in m["kinds"]
    assert m["featured"]["lens"] in [l["name"] for l in m["lenses"]]


def test_seed_data_is_consistent():
    n, r = D.validate()
    assert n == TOTAL and TOTAL > 500 and r > 1200


def test_stats_and_graph(client):
    s = client.get("/api/stats").json()
    assert s["entities"] == TOTAL
    assert s["relations"] > 1200 and set(s["by_type"]) == set(client.get("/api/meta").json()["types"])
    g = client.get("/api/graph").json()
    assert len(g["nodes"]) == TOTAL
    ids = {n["id"] for n in g["nodes"]}
    assert all(e["a"] in ids and e["b"] in ids for e in g["edges"])
    assert all((n["px"] ** 2 + n["py"] ** 2 + n["pz"] ** 2) ** 0.5 <= 431 for n in g["nodes"])
    assert any(abs(n["pz"]) > 1 for n in g["nodes"])  # раскладка действительно трёхмерная
    degs = sorted((n["deg"] for n in g["nodes"]), reverse=True)
    assert all(150 <= d <= 300 for d in degs[:3]) and degs[3] < 60   # ровно три гигантских хаба


def test_semantic_search_ranks_and_finds_by_name(client):
    r = client.get("/api/search", params={"q": "Обратное распространение ошибки", "limit": 5}).json()["results"]
    assert "Обратное распространение ошибки" in names(r)
    assert [x["score"] for x in r] == sorted((x["score"] for x in r), reverse=True)
    assert client.get("/api/search", params={"q": "переобучение", "limit": 5}).json()["results"]


def test_search_type_filter_and_nothing_found(client):
    r = client.get("/api/search", params={"q": "переобучение", "type": "note"}).json()["results"]
    assert r and all(x["type"] == "note" for x in r)
    assert "Конспект · Переобучение" in names(r)
    assert client.get("/api/search", params={"q": "qqqzzzxxx"}).json()["results"] == []
    assert client.get("/api/search", params={"q": "трансформер", "type": "nope"}).status_code == 422


def test_associate_expands_by_dependencies(client):
    res = client.get("/api/associate", params={"q": "Обратное распространение ошибки", "hops": 2}).json()
    got = {r["name"]: r for r in res["results"]}
    assert res["seeds"]
    assert got["Обратное распространение ошибки"]["hops"] == 0 and got["Обратное распространение ошибки"]["seed"]
    chain = got["Правило цепочки"]                      # backprop опирается на правило цепочки
    assert chain["hops"] == 1 and chain["steps"] == ["основа"]
    assert any(r["type"] == "person" for r in res["results"])   # через авторов достигаются учёные
    steps = [s for r in res["results"] for s in r["steps"]]
    assert steps and all(isinstance(s, str) and s for s in steps)
    far = [r for r in res["results"] if r["hops"] == 2]
    near = [r for r in res["results"] if r["hops"] == 0]
    assert far and near and max(r["score"] for r in far) < max(r["score"] for r in near)


def test_associate_hops_limit(client):
    one = client.get("/api/associate", params={"q": "Трансформер", "hops": 1}).json()["results"]
    two = client.get("/api/associate", params={"q": "Трансформер", "hops": 2}).json()["results"]
    assert max(r["hops"] for r in one) <= 1
    assert len(two) >= len(one)


def test_entity_card_labels_are_directional(client):
    g = client.get("/api/graph").json()
    tr = next(n for n in g["nodes"] if n["name"] == "Трансформер")
    card = client.get(f"/api/entities/{tr['id']}").json()
    by_name = {n["name"]: n["label"] for n in card["neighbors"]}
    assert by_name["Self-Attention"] == "основа"          # трансформер опирается на self-attention
    assert by_name["Ашиш Васвани"] == "автор"
    ba = next(n for n in g["nodes"] if n["name"] == "Self-Attention")
    back = {n["name"]: n["label"] for n in client.get(f"/api/entities/{ba['id']}").json()["neighbors"]}
    assert back["Трансформер"] == "надстройка"            # а с обратной стороны подпись другая
    assert client.get("/api/entities/999999").status_code == 404


def test_create_relation_and_delete(client):
    a = client.post("/api/entities", json={"type": "note", "name": "Тестовая заметка", "summary": "скрытый марковский процесс"}).json()["id"]
    b = client.post("/api/entities", json={"type": "concept", "name": "Тестовое понятие"}).json()["id"]
    assert client.post("/api/entities", json={"type": "nope", "name": "x"}).status_code == 422
    assert client.post("/api/relations", json={"src": a, "dst": b, "kind": "note_on"}).status_code == 201
    assert client.post("/api/relations", json={"src": a, "dst": b, "kind": "note_on"}).status_code == 409
    assert client.post("/api/relations", json={"src": a, "dst": a, "kind": "related"}).status_code == 422
    assert client.post("/api/relations", json={"src": a, "dst": 999999, "kind": "related"}).status_code == 404
    found = client.get("/api/search", params={"q": "скрытый марковский процесс"}).json()["results"]
    assert "Тестовая заметка" in names(found)  # новая сущность сразу доступна поиску
    assert client.delete(f"/api/entities/{a}").status_code == 204
    assert client.delete(f"/api/entities/{a}").status_code == 404
    client.delete(f"/api/entities/{b}")
    assert "Тестовая заметка" not in names(client.get("/api/search", params={"q": "скрытый марковский процесс"}).json()["results"])


def test_reindex(client):
    assert client.post("/api/admin/reindex").json()["reindexed"] == TOTAL


def test_similar_to_selection(client):
    g = client.get("/api/graph").json()
    by_name = {n["name"]: n["id"] for n in g["nodes"]}
    group = [by_name["Adam"], by_name["Метод импульса (Momentum)"], by_name["RMSProp"]]
    r = client.post("/api/similar", json={"ids": group, "limit": 15}).json()
    assert r["count"] == 3 and 0 < len(r["results"]) <= 15
    assert all(x["id"] not in group for x in r["results"])           # выделенное не возвращается
    only = client.post("/api/similar", json={"ids": group, "types": ["method"]}).json()["results"]
    assert only and all(x["type"] == "method" for x in only)
    assert client.post("/api/similar", json={"ids": []}).status_code == 422
    assert client.post("/api/similar", json={"ids": group, "types": ["nope"]}).status_code == 422


def test_friendly_connection_error(monkeypatch):
    from app import db
    from app.config import Settings
    import dataclasses
    bad = dataclasses.replace(db.settings, database_url="postgresql://postgres:wrong@127.0.0.1:1/nope")
    monkeypatch.setattr(db, "settings", bad)
    with pytest.raises(RuntimeError) as e:
        db.check_connection()
    assert "НЕ УДАЛОСЬ ПОДКЛЮЧИТЬСЯ" in str(e.value) and "wrong" not in str(e.value)  # пароль не печатается


def test_backup_makes_restorable_dump(tmp_path, monkeypatch):
    from app import backup
    if not backup.find_pg_dump():
        pytest.skip("pg_dump не установлен")
    monkeypatch.setattr(backup, "BACKUP_DIR", tmp_path)
    out = backup.make_backup()
    text = out.read_text(encoding="utf-8")
    assert out.parent == tmp_path and "CREATE TABLE public.entities" in text and "DROP TABLE IF EXISTS" in text


def test_every_entity_has_content(client):
    g = client.get("/api/graph").json()
    by_name = {n["name"]: n["id"] for n in g["nodes"]}
    adam = client.get(f"/api/entities/{by_name['Adam']}").json()
    assert adam["meta"]["details"] and adam["meta"]["formula"] and adam["meta"]["facts"]
    card = client.get(f"/api/entities/{by_name['Карточка · Adam']}").json()
    assert card["summary"].endswith("?") and card["meta"]["answer"]
    summaries = [r[3] for r in D.entity_rows() if r[1] == "note"]
    assert len(set(summaries)) == len(summaries)                     # у заметок нет одинаковых шаблонных текстов


def test_refresh_updates_existing_base_without_reset(client):
    from app import db, seed
    with db.pool.connection() as c:
        c.execute("UPDATE entities SET summary='старый текст', meta='{}'::jsonb WHERE name='Adam'")
    assert seed.refresh(force=True)["updated"] >= 1
    with db.pool.connection() as c:
        row = c.execute("SELECT summary, meta FROM entities WHERE name='Adam'").fetchone()
    assert row["summary"] != "старый текст" and row["meta"]["details"]
    assert seed.refresh() == {"skipped": True}                       # повторно — ничего не делает
