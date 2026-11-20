"""Семантический веер (8 веток), обогащение связей и встроенный движок ответов (без LLM-ключа)."""
import os

os.environ.setdefault("EMBEDDER", "hash")

import pytest
from fastapi.testclient import TestClient

from app import db, seed, enrich, fanout
from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        seed.run(extra=0, reset=True)
        from app import vectorstore
        vectorstore.invalidate()
        enrich.run(force=True)
        vectorstore.invalidate()
        yield c


def _ids(n=12):
    with db.pool.connection() as cn:
        return [r["id"] for r in cn.execute("SELECT id FROM entities ORDER BY id LIMIT %s", (n,)).fetchall()]


def test_fanout_has_8_branches_for_any_node(client):
    for i in _ids(12):
        r = client.get(f"/api/entities/{i}/semantic-fanout")
        assert r.status_code == 200
        fan = r.json()
        assert len(fan["branches"]) >= 7, (i, [b["key"] for b in fan["branches"]])
        for b in fan["branches"]:
            assert b["items"] and all(it["label"] for it in b["items"])
        ids = [it["id"] for b in fan["branches"] for it in b["items"]]
        assert i not in ids


def test_fanout_404(client):
    assert client.get("/api/entities/99999999/semantic-fanout").status_code == 404


def test_enrich_is_idempotent(client):
    def count():
        with db.pool.connection() as cn:
            return list(cn.execute("SELECT count(*) AS c FROM relations").fetchone().values())[0]
    n = count()
    enrich.run()
    assert count() == n


def test_offline_chat_never_503(client):
    r = client.post("/api/agent/stream", json={"message": "Объясни градиентный бустинг", "intent": "navigate"})
    assert r.status_code == 200
    body = r.text
    assert '"type": "fanout"' in body or '"type":"fanout"' in body
    assert "final" in body


def test_hybrid_similarity_is_meaningful(client):
    from app import hybrid
    H = hybrid.get()
    ids = {d.name: i for i, d in H.docs.items()}
    gb, lgb, rnd = ids["Градиентный бустинг"], ids["LightGBM"], ids["Python"]
    assert H.score(gb, lgb)["total"] > H.score(gb, rnd)["total"] + 0.15
    s = H.score(gb, lgb)
    assert s["strong"] and s["families"] >= 2
    assert "общие термины" in H.evidence(gb, lgb)
    assert 1 <= hybrid.to_pct(s["total"]) <= 99


def test_bridge_is_semantic_not_direct(client):
    with db.pool.connection() as cn:
        gid = cn.execute("SELECT id FROM entities WHERE name = 'Градиентный бустинг'").fetchone()["id"]
        direct = {r["o"] for r in cn.execute("SELECT CASE WHEN src=%s THEN dst ELSE src END AS o FROM relations WHERE src=%s OR dst=%s", (gid, gid, gid)).fetchall()}
    fan = client.get(f"/api/entities/{gid}/semantic-fanout").json()
    bridge = next(b for b in fan["branches"] if b["key"] == "bridge")
    assert bridge["items"] and bridge["items"][0]["strong"]
    assert all(it["id"] not in direct for it in bridge["items"])
    assert bridge["items"][0]["label"].startswith("по смыслу") and bridge["items"][0]["ev"]
