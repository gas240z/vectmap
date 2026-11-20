"""Векторный поиск. pgvector — через SQL (HNSW). array — через numpy по кешу матрицы."""
import json

import numpy as np

from . import db

_cache: dict = {"ids": None, "types": None, "mat": None, "xyz": None}


def invalidate() -> None:
    _cache.update(ids=None, types=None, mat=None, xyz=None)


def parse_vec(s: str) -> list[float]:
    s = s.strip()
    if s.startswith("["):
        return json.loads(s)  # формат pgvector
    return [float(x) for x in s.strip("{}").split(",") if x]  # формат REAL[]


def _load() -> None:
    if _cache["ids"] is not None:
        return
    with db.pool.connection() as c:
        rows = c.execute(
            "SELECT id, type, embedding::text AS e FROM entities WHERE embedding IS NOT NULL ORDER BY id"
        ).fetchall()
    _cache["ids"] = np.array([r["id"] for r in rows], dtype=np.int64)
    _cache["types"] = np.array([r["type"] for r in rows], dtype=object)
    _cache["mat"] = (
        np.array([parse_vec(r["e"]) for r in rows], dtype=np.float32) if rows else np.zeros((0, 1), dtype=np.float32)
    )
    _cache["xyz"] = None


def search(qvec, limit: int = 10, types: list[str] | None = None) -> list[tuple[int, float]]:
    """Топ-N ближайших сущностей: [(id, cosine_similarity)] по убыванию."""
    if db.vector_mode == "pgvector":
        lit = db.vec_literal(qvec)
        where = "embedding IS NOT NULL" + (" AND type = ANY(%s)" if types else "")
        sql = f"SELECT id, 1 - (embedding <=> %s::vector) AS sim FROM entities WHERE {where} ORDER BY embedding <=> %s::vector LIMIT %s"
        params = [lit] + ([types] if types else []) + [lit, limit]
        with db.pool.connection() as c:
            return [(r["id"], float(r["sim"])) for r in c.execute(sql, params).fetchall()]

    _load()
    if len(_cache["ids"]) == 0:
        return []
    sims = _cache["mat"] @ np.asarray(qvec, dtype=np.float32)
    if types:
        sims = np.where(np.isin(_cache["types"], types), sims, -2.0)
    order = np.argsort(-sims)[:limit]
    return [(int(_cache["ids"][i]), float(sims[i])) for i in order if sims[i] > -1.5]


def layout_3d(radius: float = 430.0) -> dict[int, tuple[float, float, float]]:
    """Проекция эмбеддингов в 3D (PCA): близкие по смыслу записи оказываются рядом на сфере."""
    _load()
    if _cache["xyz"] is None:
        mat, ids = _cache["mat"], _cache["ids"]
        if len(ids) < 4:
            _cache["xyz"] = {int(i): (0.0, 0.0, 0.0) for i in ids}
        else:
            x = mat - mat.mean(axis=0)
            u, s, _ = np.linalg.svd(x, full_matrices=False)
            k = min(3, len(s))
            xyz = np.zeros((len(ids), 3), dtype=np.float32)
            xyz[:, :k] = u[:, :k] * s[:k]
            m = float(np.max(np.linalg.norm(xyz, axis=1))) or 1.0
            xyz *= radius / m
            _cache["xyz"] = {int(i): (float(a), float(b), float(c)) for i, (a, b, c) in zip(ids, xyz)}
    return _cache["xyz"]
