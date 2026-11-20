"""Доступ агентов к базе знаний. Единственное место, где агенты знают про SQL и схему entities/relations.

Всё синхронно (как весь проект): узлы LangGraph выполняются в пуле потоков и не блокируют event loop.
Срезы («линзы» слева) — это domain.json → lenses: набор типов и необязательный tag (meta->>'lens').
"""
from __future__ import annotations

from .. import db, services, vectorstore


# ---------- срезы ----------
def lens_filter(lens: str | None) -> tuple[list[str] | None, str | None]:
    """Имя среза -> (типы, tag). Неизвестный срез = без фильтра."""
    if not lens:
        return None, None
    for item in services.DOMAIN.get("lenses", []):
        if item["name"].casefold() == lens.casefold():
            return list(item["types"]), item.get("tag")
    return None, None


# ---------- семантический поиск ----------
def search_nodes(query: str, top_k: int = 8, lens: str | None = None, entity_types: list[str] | None = None,
                 min_similarity: float | None = None) -> list[dict]:
    """[{id,type,name,summary,score}] по убыванию сходства. Порог шума — как у обычного поиска."""
    types, tag = lens_filter(lens)
    types = entity_types or types
    floor = services.min_similarity() if min_similarity is None else max(min_similarity, 0.0)
    over = top_k * (6 if tag else 1)                      # при фильтре по tag берём с запасом и отсеиваем
    hits = services.seed_hits(query, over, types, floor)      # вектор + лексика: ловит точные термины уроков (az/ru/en)
    if not hits:
        return []
    with db.pool.connection() as c:
        rows = {r["id"]: r for r in c.execute(
            "SELECT id, type, name, summary, meta->>'lens' AS lens FROM entities WHERE id = ANY(%s)",
            ([i for i, _ in hits],)).fetchall()}
    out = []
    for i, s in hits:
        r = rows.get(i)
        if not r or (tag and r["lens"] != tag):
            continue
        out.append({"id": r["id"], "type": r["type"], "name": r["name"], "summary": r["summary"], "score": round(s, 4)})
        if len(out) >= top_k:
            break
    return out


def top_nodes(lens: str | None = None, k: int = 8) -> list[int]:
    """Самые связанные узлы среза (без заметок) — запасной набор для экзамена и шпаргалки, когда ничего не выделено."""
    types, tag = lens_filter(lens)
    types = [t for t in (types or []) if t != "note"] or None
    with db.pool.connection() as c:
        rows = c.execute(
            """SELECT e.id FROM entities e WHERE e.type <> 'note' AND (%(t)s::text[] IS NULL OR e.type = ANY(%(t)s))
                 AND (%(g)s::text IS NULL OR e.meta->>'lens' = %(g)s)
               ORDER BY (SELECT count(*) FROM relations r WHERE r.src = e.id OR r.dst = e.id) DESC LIMIT %(k)s""",
            {"t": types, "g": tag, "k": k}).fetchall()
    return [r["id"] for r in rows]


def get_nodes(ids: list[int]) -> list[dict]:
    if not ids:
        return []
    with db.pool.connection() as c:
        rows = c.execute("SELECT id, type, name, summary, meta FROM entities WHERE id = ANY(%s)", (ids,)).fetchall()
    by = {r["id"]: r for r in rows}
    return [by[i] for i in ids if i in by]


def find_by_name(name: str) -> int | None:
    with db.pool.connection() as c:
        r = c.execute("SELECT id FROM entities WHERE lower(name)=lower(%s) ORDER BY id LIMIT 1", (name.strip(),)).fetchone()
    return r["id"] if r else None


# ---------- обход графа ----------
def neighborhood(node_id: int, depth: int = 1, kinds: list[str] | None = None) -> dict:
    """Узлы и рёбра в радиусе depth (связи неориентированные). hop = расстояние от node_id."""
    depth = max(1, min(int(depth), 4))
    sql = """
        WITH RECURSIVE walk(id, hop) AS (
            SELECT %(root)s::bigint, 0
          UNION
            SELECT CASE WHEN r.src = w.id THEN r.dst ELSE r.src END, w.hop + 1
            FROM walk w JOIN relations r ON (r.src = w.id OR r.dst = w.id)
            WHERE w.hop < %(depth)s AND (%(kinds)s::text[] IS NULL OR r.kind = ANY(%(kinds)s))
        )
        SELECT id, MIN(hop) AS hop FROM walk GROUP BY id
    """
    with db.pool.connection() as c:
        hops = {r["id"]: r["hop"] for r in c.execute(sql, {"root": node_id, "depth": depth, "kinds": kinds}).fetchall()}
        ids = list(hops)
        nodes = c.execute("SELECT id, type, name, summary FROM entities WHERE id = ANY(%s)", (ids,)).fetchall()
        edges = c.execute(
            "SELECT src, dst, kind FROM relations WHERE src = ANY(%(i)s) AND dst = ANY(%(i)s)"
            " AND (%(k)s::text[] IS NULL OR kind = ANY(%(k)s))", {"i": ids, "k": kinds}).fetchall()
    return {"nodes": [{**n, "hop": hops[n["id"]]} for n in nodes], "edges": [dict(e) for e in edges]}


def shortest_path(a: int, b: int, max_depth: int = 6) -> list[int]:
    """Кратчайший смысловой путь между двумя понятиями (связи неориентированные). Поиск в ширину по уровням: один SQL на уровень.
    Сначала без «слабых» связей по эмбеддингам (kind=semantic): мост через настоящие связи осмысленнее, чем через «похожесть»."""
    if a == b:
        return [a]
    for skip in (["semantic"], []):
        parent: dict[int, int] = {a: a}
        frontier = [a]
        with db.pool.connection() as c:
            for _ in range(max_depth):
                if not frontier:
                    break
                rows = c.execute(
                    "SELECT src, dst FROM relations WHERE (src = ANY(%(f)s) OR dst = ANY(%(f)s)) AND NOT (kind = ANY(%(s)s))",
                    {"f": frontier, "s": skip}).fetchall()
                nxt = []
                fs = set(frontier)
                for r in rows:
                    for u, v in ((r["src"], r["dst"]), (r["dst"], r["src"])):
                        if u in fs and v not in parent:
                            parent[v] = u
                            nxt.append(v)
                if b in parent:
                    path = [b]
                    while path[-1] != a:
                        path.append(parent[path[-1]])
                    return path[::-1]
                frontier = nxt
    return []


def names(ids: list[int]) -> dict[int, str]:
    if not ids:
        return {}
    with db.pool.connection() as c:
        return {r["id"]: r["name"] for r in c.execute("SELECT id, name FROM entities WHERE id = ANY(%s)", (ids,)).fetchall()}


def lesson_context(ids: list[int]) -> dict[int, dict]:
    """Контекст курса для узлов: к какому уроку относится запись, её уровень (урок / подтема / ветка / заметка), YouTube-ссылка."""
    if not ids:
        return {}
    with db.pool.connection() as c:
        rows = c.execute("SELECT id, type, name, meta FROM entities WHERE id = ANY(%s)", (ids,)).fetchall()
        main_ids = {int((r["meta"] or {}).get("parent_lesson_id") or 0) for r in rows if (r["meta"] or {}).get("node_level") != "main"}
        mains = {m["id"]: m for m in c.execute("SELECT id, name, meta FROM entities WHERE id = ANY(%s)", (list(main_ids - {0}) or [0],)).fetchall()}
    out = {}
    for r in rows:
        m = r["meta"] or {}
        lvl = m.get("node_level")
        main = r if lvl == "main" else mains.get(int(m.get("parent_lesson_id") or 0))
        mm = (main or {}).get("meta") or {}
        if not main:
            continue
        out[r["id"]] = {"level": lvl, "lesson_id": main["id"], "lesson": mm.get("label") or main["name"],
                        "youtube": mm.get("youtube_url") or "", "month": mm.get("month") or "", "lesson_type": mm.get("lesson_type") or ""}
    return out
