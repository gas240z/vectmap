"""Бизнес-логика: создание сущностей/связей, переиндексация, поиск по ассоциациям (обход графа)."""
import json
from pathlib import Path

import numpy as np

from . import db, vectorstore
from .config import settings
from .embeddings import get_embedder

DOMAIN = json.loads((Path(__file__).parent / "domain.json").read_text(encoding="utf-8"))


def entity_text(name: str, summary: str) -> str:
    return f"{name}. {summary}".strip()


def min_similarity() -> float:
    return settings.min_similarity if settings.min_similarity is not None else get_embedder().min_similarity


def embed_query(q: str):
    return get_embedder().embed([q])[0]


def seed_hits(q: str, limit: int = 10, types: list[str] | None = None, floor: float | None = None) -> list[tuple[int, float]]:
    """Вектор + лексика (BM25 по основам слов): находит и по смыслу, и по точным терминам курса (в т.ч. Azərbaycan dili, ввод без ə/ı/ö).
    Возвращает [(id, оценка 0..1)] по убыванию."""
    from . import hybrid                     # импорт здесь: hybrid сам импортирует services
    floor = min_similarity() if floor is None else floor
    best: dict[int, float] = {i: s for i, s in vectorstore.search(embed_query(q), limit, types) if s >= floor}
    direct: dict[int, float] = {}
    try:
        idx = hybrid.get()
        for i, s in idx.lexical(q, limit, set(types) if types else None):
            if s >= 0.3:
                best[i] = max(best.get(i, 0.0), s)
        # прямой поиск по префиксу/подстроке (pyt → Python, dey → Dəyişənlər): никогда не отбрасывается порогом векторного сходства
        for i, s, _ in idx.text_search(q, 50, set(types) if types else None):
            direct[i] = s
            best[i] = max(best.get(i, 0.0), s)
    except Exception:                        # noqa: BLE001 — лексика бонус: без неё остаётся векторный поиск
        pass
    ranked = sorted(best.items(), key=lambda kv: -kv[1])
    keep = ranked[:limit]
    have = {i for i, _ in keep}
    keep += [(i, best[i]) for i in direct if i not in have][: max(0, 50 - len(keep))]   # все текстовые совпадения остаются в выдаче
    return sorted(keep, key=lambda kv: -kv[1])


# ---------- запись ----------
def create_entity(type_: str, name: str, summary: str = "", meta: dict | None = None) -> int:
    vec = get_embedder().embed([entity_text(name, summary)])[0]
    cast = "vector" if db.vector_mode == "pgvector" else "real[]"
    with db.pool.connection() as c:
        new_id = c.execute(
            f"INSERT INTO entities(type,name,summary,meta,embedding) VALUES(%s,%s,%s,%s::jsonb,%s::{cast}) RETURNING id",
            (type_, name, summary, json.dumps(meta or {}, ensure_ascii=False), db.vec_param(vec)),
        ).fetchone()["id"]
    vectorstore.invalidate()
    return new_id


def create_relation(src: int, dst: int, kind: str, label: str | None = None, rlabel: str | None = None,
                    reason: str = "") -> int | None:
    k = DOMAIN["kinds"][kind]
    with db.pool.connection() as c:
        row = c.execute(
            "INSERT INTO relations(src,dst,kind,label,rlabel,weight,reason) VALUES(%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (src,dst,kind) DO NOTHING RETURNING id",
            (src, dst, kind, label if label is not None else k["label"], rlabel if rlabel is not None else k["rlabel"], k["weight"], reason),
        ).fetchone()
    return row["id"] if row else None


def reindex_all() -> int:
    """Пересчитать эмбеддинги всех сущностей (после смены модели с той же размерностью)."""
    emb = get_embedder()
    with db.pool.connection() as c:
        rows = c.execute("SELECT id, name, summary FROM entities ORDER BY id").fetchall()
        if rows:
            vecs = emb.embed([entity_text(r["name"], r["summary"]) for r in rows])
            cast = "vector" if db.vector_mode == "pgvector" else "real[]"
            with c.cursor() as cur:
                cur.executemany(
                    f"UPDATE entities SET embedding=%s::{cast} WHERE id=%s",
                    [(db.vec_param(v), r["id"]) for v, r in zip(vecs, rows)],
                )
    vectorstore.invalidate()
    db.kv_set("embed_sig", emb.signature)
    return len(rows)


# ---------- ассоциативный поиск ----------
_WALK_SQL = """
WITH RECURSIVE walk(id, hops, score, path, labels) AS (
    SELECT s.id, 0, s.score, ARRAY[s.id], ARRAY[]::text[]
    FROM unnest(%(ids)s::bigint[], %(scores)s::float8[]) AS s(id, score)
  UNION ALL
    SELECT o.other, w.hops + 1, w.score * %(decay)s * r.weight, w.path || o.other,
           w.labels || (CASE WHEN r.src = w.id THEN r.label ELSE r.rlabel END)
    FROM walk w
    JOIN relations r ON (r.src = w.id OR r.dst = w.id)
    CROSS JOIN LATERAL (SELECT CASE WHEN r.src = w.id THEN r.dst ELSE r.src END AS other) o
    WHERE w.hops < %(hops)s
      AND NOT (o.other = ANY(w.path))
      AND w.score * %(decay)s * r.weight >= %(floor)s
),
best AS (
    SELECT DISTINCT ON (id) id, hops, score, path, labels FROM walk ORDER BY id, score DESC
)
SELECT b.id, e.type, e.name, e.summary, b.hops, b.score, b.path, b.labels
FROM best b JOIN entities e ON e.id = b.id
ORDER BY b.score DESC, b.hops
LIMIT %(limit)s
"""


def associate(q: str, seeds: int = 3, hops: int = 2, decay: float = 0.7, limit: int = 40, floor: float = 0.12,
              seed_types: list[str] | None = None):
    """1) семантически находим стартовые сущности; 2) расходимся по связям, затухая с каждым шагом.
    Так «мама» находит маму (смысл), а дальше достаются папа, сёстры, бабушки… (родство).
    seed_types — необязательный фильтр типов для СТАРТОВЫХ записей (его задаёт LangGraph-граф)."""
    # Стартуют обход «опорные» записи; мелкие листовые (role = small, например заметки) только достигаются по связям.
    if seed_types:
        seed_types = [t for t in seed_types if t in DOMAIN["types"]] or None
    if not seed_types:
        seed_types = [t for t, v in DOMAIN["types"].items() if v.get("role") != "small"] or None   # у курса: lesson + topic
    hits = seed_hits(q, seeds, seed_types)
    if not hits:
        return {"seeds": [], "results": []}
    # Нормировка: лучший старт ≈ 1, но слабое совпадение (<0.35) не раздуваем до единицы.
    base = max(hits[0][1], 0.35)
    seed_scores = [(i, min(1.0, s / base)) for i, s in hits]
    with db.pool.connection() as c:
        rows = c.execute(
            _WALK_SQL,
            {"ids": [i for i, _ in seed_scores], "scores": [s for _, s in seed_scores],
             "decay": decay, "hops": hops, "floor": floor, "limit": limit},
        ).fetchall()
        names = {}
        need = sorted({pid for r in rows for pid in r["path"]})
        if need:
            names = {r["id"]: r["name"] for r in c.execute("SELECT id, name FROM entities WHERE id = ANY(%s)", (need,)).fetchall()}
    seed_ids = {i for i, _ in seed_scores}
    results = [
        {
            "id": r["id"], "type": r["type"], "name": r["name"], "summary": r["summary"],
            "score": round(float(r["score"]), 4), "hops": r["hops"], "seed": r["id"] in seed_ids,
            "path": r["path"], "path_names": [names.get(p, "?") for p in r["path"]], "steps": r["labels"],
        }
        for r in rows
    ]
    return {"seeds": [{"id": i, "similarity": round(s, 4)} for i, s in hits], "results": results}


def similar(ids: list[int], limit: int = 20, types: list[str] | None = None):
    """Найти записи, ближайшие по смыслу к ЦЕНТРУ выделенной группы (среднему вектору)."""
    with db.pool.connection() as c:
        rows = c.execute("SELECT embedding::text AS e FROM entities WHERE id = ANY(%s) AND embedding IS NOT NULL", (ids,)).fetchall()
    if not rows:
        return []
    centroid = np.array([vectorstore.parse_vec(r["e"]) for r in rows], dtype=np.float32).mean(axis=0)
    norm = float(np.linalg.norm(centroid))
    if norm == 0:
        return []
    skip = set(ids)
    hits = [(i, s) for i, s in vectorstore.search(centroid / norm, limit + len(skip) + 5, types) if i not in skip][:limit]
    if not hits:
        return []
    with db.pool.connection() as c:
        info = {r["id"]: r for r in c.execute("SELECT id, type, name, summary FROM entities WHERE id = ANY(%s)", ([i for i, _ in hits],)).fetchall()}
    return [{**info[i], "score": round(s, 4)} for i, s in hits if i in info]
