"""Обогащение графа: плотность смысловых связей (чтобы у каждого узла было 7–8 осмысленных веток).

    python -m app.enrich            # из папки backend; идемпотентно, повторный запуск ничего не дублирует
    python -m app.enrich --force    # пересчитать, даже если база не менялась

Что делает (всё — обычные строки relations, видимые на карте и в обходе графа):
  1. «упоминает» (mentions): если название узла встречается в описании/деталях/фактах другого узла
     («Трансформер» → «Self-Attention», «PyTorch», «BERT»…) — между ними появляется связь. Так между методами,
     понятиями, инструментами и датасетами возникают связи, которые автор конспектов подразумевал, но не оформил.
  2. «по смыслу» (semantic): узлам, у которых меньше TARGET_DEGREE соседей, добираются ближайшие по эмбеддингам
     (pgvector / REAL[]) узлы; в подписи связи — процент близости. Хабы не раздуваются: лимит на степень цели.
Заметки (type=note) не обогащаются: у них своя роль листьев; веера для них строит fanout.py по смыслу.
Вызывается при старте сервера (SEED_ON_START) после seed и срезов; пересчёт только если изменились данные.
"""
from __future__ import annotations

import hashlib
import logging
import re

import numpy as np

from .config import settings
from . import db, fanout, hybrid, services, vectorstore

log = logging.getLogger("vectmap.enrich")

TARGET_DEGREE = 8              # цель: столько разных соседей у узла (по числу веток fan-out)
MAX_SEMANTIC = 5               # не больше стольких «по смыслу»-связей на узел за один проход
MAX_MENTIONS = 5               # не больше упоминаний на исходный узел
TARGET_DEG_CAP = 16            # цели, у которых уже столько соседей, новых «по смыслу» не получают (не раздуваем хабы)
VERSION = "enrich-v2"          # v2: «по смыслу» ранжируется гибридной оценкой (hybrid.py), а не чистым косинусом
SEM_MIN = 0.20                 # минимальная гибридная оценка для «по смыслу»-связи
SEM_FAMILIES = 2               # и согласие стольких независимых семейств сигналов
SRC_TYPES = {"method", "concept", "tool", "dataset", "milestone", "course", "person"}
DST_TYPES = {"method", "concept", "tool", "dataset"}
SKIP_NAME = re.compile(r"^(Модуль|Курс|Урок|Конспект|Карточка|Шпаргалка|Задача)\b")


def _norm(s: str) -> str:
    return (s or "").casefold().replace("ё", "е")


def _patterns(name: str) -> list[re.Pattern]:
    """Названия -> регулярки по основам слов (падежи: «трансформера», «градиентного спуска»). Короткие и общие — не берём."""
    if SKIP_NAME.match(name):
        return []
    alts = [re.sub(r"\s*\(.*?\)", "", name).strip()]
    alts += re.findall(r"\(([^)]+)\)", name)                 # «Свёрточная нейросеть (CNN)» -> обе формы
    out = []
    for a in alts:
        a = _norm(a)
        words = re.findall(r"[a-zа-я0-9+#.\-]+", a)
        if not words:
            continue
        latin = bool(re.search(r"[a-z]", a))
        if len(a) < (3 if latin else 6):
            continue
        parts = []
        for w in words:
            if re.search(r"[а-я]", w) and len(w) >= 6:
                w = w[:-2]                                    # грубая основа
            parts.append(re.escape(w) + (r"\w*" if re.search(r"[а-я]", w) else ""))
        out.append(re.compile(r"(?<![\w])" + r"[\s\-]+".join(parts) + r"(?![\w])"))
    return out


def _text(row) -> str:
    m = row["meta"] or {}
    facts = " ".join(f"{k} {v}" for k, v in (m.get("facts") or []) if isinstance(v, str))
    return _norm(f"{row['summary']} {m.get('details', '')} {facts}")


def rev() -> str:
    return hashlib.sha1(f"{VERSION}|{db.kv_get('content_rev')}|{db.kv_get('embed_sig')}".encode()).hexdigest()[:16]


def run(force: bool = False) -> dict:
    if not settings.legacy_seed:
        return {"disabled": "старый демо-контент отключён (курс LTC Lab); для ручного запуска задайте ALLOW_LEGACY_SEED=1"}
    cur_rev = rev()
    if not force and db.kv_get("enrich_rev") == cur_rev:
        return {"skipped": True}
    with db.pool.connection() as c:
        c.execute("DELETE FROM relations WHERE kind = 'semantic'")      # пересчитываем целиком: старые (чисто эмбеддинговые) заменяются гибридными
    hybrid.invalidate()
    with db.pool.connection() as c:
        ents = c.execute("SELECT id, type, name, summary, meta FROM entities ORDER BY id").fetchall()
        rels = c.execute("SELECT src, dst FROM relations").fetchall()
    nb: dict[int, set[int]] = {e["id"]: set() for e in ents}
    for r in rels:
        nb.setdefault(r["src"], set()).add(r["dst"]); nb.setdefault(r["dst"], set()).add(r["src"])
    before_edges = len(rels)
    by_id = {e["id"]: e for e in ents}

    # ---- 1. упоминания
    pats = {e["id"]: _patterns(e["name"]) for e in ents if e["type"] in DST_TYPES}
    pats = {i: p for i, p in pats.items() if p}
    n_mention = 0
    new_pairs: list[tuple[int, int, str, str, str]] = []     # (src, dst, kind, label, rlabel)
    for e in ents:
        if e["type"] not in SRC_TYPES:
            continue
        txt = _text(e)
        if len(txt) < 30:
            continue
        found = []
        for tid, ps in pats.items():
            if tid == e["id"] or tid in nb[e["id"]]:
                continue
            cnt = sum(len(p.findall(txt)) for p in ps)
            if cnt:
                found.append((cnt, tid))
        found.sort(reverse=True)
        for _, tid in found[:MAX_MENTIONS]:
            new_pairs.append((e["id"], tid, "mentions", "qeyd edir", "qeyd olunur"))
            nb[e["id"]].add(tid); nb[tid].add(e["id"])
            n_mention += 1

    # ---- 2. смысловые связи до TARGET_DEGREE
    n_sem = 0
    need = [e for e in ents if e["type"] != "note" and len(nb[e["id"]]) < TARGET_DEGREE]
    if need:
        H = hybrid.get()
        for e in sorted(need, key=lambda x: len(nb[x["id"]])):
            room = min(MAX_SEMANTIC, TARGET_DEGREE - len(nb[e["id"]]))
            if room <= 0:
                continue
            for tid in H.candidates(e["id"], 40):
                if room <= 0:
                    break
                t = by_id.get(tid)
                if (not t or t["type"] == "note" or tid in nb[e["id"]] or len(nb[tid]) >= TARGET_DEG_CAP
                        or (e["type"] == "person" and t["type"] == "person")):   # описания учёных шаблонны: «сходство» было бы шумом
                    continue
                sc = H.score(e["id"], tid)
                if sc["total"] < SEM_MIN or sc["families"] < SEM_FAMILIES:
                    continue
                lab = f"məna yaxınlığı {hybrid.to_pct(sc['total'])}%"
                new_pairs.append((e["id"], tid, "semantic", lab, lab))
                nb[e["id"]].add(tid); nb[tid].add(e["id"])
                room -= 1; n_sem += 1

    with db.pool.connection() as c:
        with c.cursor() as cur:
            cur.executemany(
                "INSERT INTO relations(src,dst,kind,label,rlabel,weight) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT (src,dst,kind) DO NOTHING",
                [(a, b, k, l, rl, services.DOMAIN["kinds"][k]["weight"]) for a, b, k, l, rl in new_pairs])
    vectorstore.invalidate()
    hybrid.invalidate()
    db.kv_set("enrich_rev", cur_rev)
    degs = [len(v) for v in nb.values()] or [0]
    res = {"mentions": n_mention, "semantic": n_sem, "relations_before": before_edges, "relations_after": before_edges + len(new_pairs),
           "avg_degree": round(sum(degs) / len(degs), 2),
           "nodes_below_target": sum(1 for e in ents if e["type"] != "note" and len(nb[e["id"]]) < TARGET_DEGREE)}
    log.info("Обогащение графа: %s", res)
    return res


if __name__ == "__main__":
    import argparse

    from .embeddings import get_embedder

    logging.basicConfig(level=logging.INFO)
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    db.check_connection()
    emb = get_embedder()
    db.open_pool()
    try:
        db.init_schema(emb.dim)
        print(run(force=args.force))
    finally:
        db.close_pool()
