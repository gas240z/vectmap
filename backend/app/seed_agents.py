"""Добавляет срез «15 Агенты и LangGraph» (уроки #29–#34) в УЖЕ заполненную базу. Идемпотентно: повторный запуск ничего не дублирует.

    python -m app.seed_agents          # из папки backend

На пустой базе те же записи попадают в неё обычным seed (они подключены в seed_data.entity_rows / relation_rows),
а этот модуль тогда просто ничего не находит для добавления. Вызывается и при старте сервера (SEED_ON_START).
Записи пользователя и любые правки существующих узлов не затрагиваются: ищем по паре (тип, название).
"""
import logging

from .config import settings
from . import db, services, vectorstore
from .content import agents as AG

log = logging.getLogger("vectmap.seed_agents")


def run() -> dict:
    if not settings.legacy_seed:
        return {"disabled": "старый демо-контент отключён (курс LTC Lab); для ручного запуска задайте ALLOW_LEGACY_SEED=1"}
    from . import seed_data as D

    with db.pool.connection() as c:
        have = {(r["type"], r["name"]): r["id"] for r in c.execute("SELECT id, type, name FROM entities").fetchall()}
    key_to_tn = {k: (t, n) for k, t, n, _, _ in D.entity_rows()}   # ключ демо-данных -> (тип, название)

    ids: dict[str, int] = {}
    added = 0
    for key, typ, name, summary, meta in AG.rows():
        found = have.get((typ, name))
        if found:
            ids[key] = found
            continue
        ids[key] = services.create_entity(typ, name, summary, meta)
        have[(typ, name)] = ids[key]
        added += 1

    def ref(key: str) -> int | None:
        if key in ids:
            return ids[key]
        tn = key_to_tn.get(key)
        return have.get(tn) if tn else None

    rel_added = skipped = 0
    for a, b, kind in AG.relations():
        ia, ib = ref(a), ref(b)
        if not ia or not ib:
            skipped += 1                      # узла базы нет (например, пользователь его удалил) — связь пропускаем
            continue
        if services.create_relation(ia, ib, kind) is not None:
            rel_added += 1
    vectorstore.invalidate()
    res = {"entities_added": added, "relations_added": rel_added, "relations_skipped": skipped}
    if added or rel_added:
        log.info("Срез «%s»: %s", AG.LENS_NAME, res)
    return res


if __name__ == "__main__":
    from .embeddings import get_embedder

    logging.basicConfig(level=logging.INFO)
    db.check_connection()
    emb = get_embedder()
    db.open_pool()
    try:
        db.init_schema(emb.dim)
        print(run())
    finally:
        db.close_pool()
