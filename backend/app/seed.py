"""Заполнение БД демо-данными (учебная база «Нейросети и машинное обучение»).

    python -m app.seed                # залить демо-данные (если база пуста)
    python -m app.seed --reset        # СНАЧАЛА резервная копия в backups/, затем удалить таблицы и залить заново
    python -m app.seed --reset --no-backup   # то же без копии
    python -m app.seed --extra 250    # + 250 синтетических заметок (проверка производительности карты)
    python -m app.seed --refresh      # обновить тексты демо-записей в уже заполненной базе (записи не удаляет)
"""
import argparse
import hashlib
import json
import logging
import random

from . import backup, db, services, vectorstore
from .config import settings
from .embeddings import get_embedder
from . import seed_data as D

log = logging.getLogger("vectmap.seed")

# Связи, которые были в прежних версиях демо-данных по ошибке: при обновлении базы удаляются
OBSOLETE_RELATIONS = [("minsky", "rosenblatt", "coauthor")]   # были научными оппонентами, а не соавторами


def content_rev() -> str:
    """Отпечаток демо-данных: меняется, когда правятся тексты или связи в seed_data/content."""
    blob = json.dumps([D.entity_rows(), D.relation_rows()], ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def _bulk_insert(items):
    """items: [(key, type, name, summary, meta)] -> {key: id}; эмбеддинги считаются одним батчем."""
    emb = get_embedder()
    vecs = emb.embed([services.entity_text(n, s) for _, _, n, s, _ in items])
    cast = "vector" if db.vector_mode == "pgvector" else "real[]"
    ids = {}
    with db.pool.connection() as c:
        for (key, t, name, summary, meta), v in zip(items, vecs):
            ids[key] = c.execute(
                f"INSERT INTO entities(type,name,summary,meta,embedding) VALUES(%s,%s,%s,%s::jsonb,%s::{cast}) RETURNING id",
                (t, name, summary, json.dumps(meta, ensure_ascii=False), db.vec_param(v)),
            ).fetchone()["id"]
    return ids


def _synthetic(rng: random.Random, n: int, topic_keys: list[str]):
    """Нагрузочная проверка: n синтетических заметок, каждая привязана к 1–2 случайным темам."""
    kinds = ["Конспект", "Задача", "Карточка", "Закладка", "Вопрос"]
    ents, rels = [], []
    for i in range(n):
        key = f"x{i}"
        t1 = rng.choice(topic_keys)
        ents.append((key, "note", f"{rng.choice(kinds)} №{i + 1}", f"Синтетическая заметка для проверки производительности, тема: {t1}.", {"synthetic": True}))
        rels.append((key, t1, "note_on"))
        if rng.random() < 0.4:
            t2 = rng.choice(topic_keys)
            if t2 != t1:
                rels.append((key, t2, "note_on"))
    return ents, rels


def run(extra: int | None = None, reset: bool = False) -> dict:
    if not settings.legacy_seed:
        return {"disabled": "старый демо-контент отключён (курс LTC Lab); для ручного запуска задайте ALLOW_LEGACY_SEED=1"}
    extra = settings.seed_extra if extra is None else extra
    with db.pool.connection() as c:
        if reset:
            c.execute("TRUNCATE relations, entities RESTART IDENTITY CASCADE")
        if c.execute("SELECT count(*) AS n FROM entities").fetchone()["n"] > 0:
            return {"skipped": True}

    D.validate()
    items = D.entity_rows()
    rels = D.relation_rows()
    if extra > 0:
        e2, r2 = _synthetic(random.Random(42), extra, [k for k, *_ in D.METHODS] + [k for k, *_ in D.CONCEPTS])
        items += e2
        rels += r2

    ids = _bulk_insert(items)
    n_rel = 0
    for a, b, kind in rels:
        if services.create_relation(ids[a], ids[b], kind) is not None:
            n_rel += 1
    vectorstore.invalidate()
    db.kv_set("embed_sig", get_embedder().signature)
    db.kv_set("content_rev", content_rev())
    return {"entities": len(ids), "relations": n_rel}


def refresh(force: bool = False) -> dict:
    if not settings.legacy_seed:
        return {"disabled": "старый демо-контент отключён (курс LTC Lab); для ручного запуска задайте ALLOW_LEGACY_SEED=1"}
    """Без сброса базы: обновляет описания и meta демо-записей (по типу и имени), пересчитывает их эмбеддинги,
    добавляет недостающие демо-связи и убирает ошибочные. Записи пользователя и удалённые им демо-записи не трогает."""
    rev = content_rev()
    if not force and db.kv_get("content_rev") == rev:
        return {"skipped": True}
    D.validate()
    rows = D.entity_rows()
    with db.pool.connection() as c:
        have = {(r["type"], r["name"]): r for r in c.execute("SELECT id, type, name, summary, meta FROM entities").fetchall()}
    ids, changed, emb_ids = {}, [], []
    for key, t, name, summary, meta in rows:
        cur = have.get((t, name))
        if not cur:
            continue
        ids[key] = cur["id"]
        new_meta = {**(cur["meta"] or {}), **meta}
        if cur["summary"] != summary or cur["meta"] != new_meta:
            changed.append((summary, json.dumps(new_meta, ensure_ascii=False), cur["id"]))
            if cur["summary"] != summary:
                emb_ids.append((cur["id"], name, summary))
    with db.pool.connection() as c:
        with c.cursor() as cur:
            if changed:
                cur.executemany("UPDATE entities SET summary=%s, meta=%s::jsonb WHERE id=%s", changed)
            if emb_ids:
                vecs = get_embedder().embed([services.entity_text(n, s) for _, n, s in emb_ids])
                cast = "vector" if db.vector_mode == "pgvector" else "real[]"
                cur.executemany(f"UPDATE entities SET embedding=%s::{cast} WHERE id=%s",
                                [(db.vec_param(v), i) for v, (i, _, _) in zip(vecs, emb_ids)])
            removed = 0
            for a, b, kind in OBSOLETE_RELATIONS:
                if a in ids and b in ids:
                    removed += cur.execute("DELETE FROM relations WHERE src=%s AND dst=%s AND kind=%s",
                                           (ids[a], ids[b], kind)).rowcount
    added = 0
    for a, b, kind in D.relation_rows():
        if a in ids and b in ids and services.create_relation(ids[a], ids[b], kind) is not None:
            added += 1
    vectorstore.invalidate()
    db.kv_set("content_rev", rev)
    return {"updated": len(changed), "reembedded": len(emb_ids), "relations_added": added, "relations_removed": removed}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--extra", type=int, default=None)
    ap.add_argument("--no-backup", action="store_true", help="не делать копию перед --reset")
    ap.add_argument("--refresh", action="store_true", help="обновить тексты демо-записей без сброса базы")
    args = ap.parse_args()
    db.check_connection()
    if args.reset and not args.no_backup:
        try:
            print("Резервная копия сохранена:", backup.make_backup())
        except RuntimeError as e:
            raise SystemExit(f"\nСброс отменён: копию сделать не удалось, данные не тронуты.\n{e}")
    if args.reset:
        db.drop_all()  # заодно решает смену модели эмбеддингов/режима векторов
    db.open_pool()
    db.init_schema(get_embedder().dim)
    res = run(extra=args.extra, reset=args.reset)
    print(res)
    if args.refresh or res.get("skipped"):
        print("Обновление текстов:", refresh(force=args.refresh))
    db.close_pool()
