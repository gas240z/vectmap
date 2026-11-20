"""Kurs qovşaqlarının redaktəsi: dərsin yenilənməsi (PUT), alt mövzuya budaq / dərsə qeyd əlavə etmə,
AI ilə dərslərarası əlaqə namizədləri (istifadəçi təsdiqləyir), qovşaq və əlaqə silmə.

Səviyyələr: lesson (node_level=main) → topic (sub) → branch (3-cü səviyyə, parent_id = alt mövzu);
note (node_level=note) dərsin müəllim qeydidir, parent_id = dərs.
"""
from __future__ import annotations

import contextvars  # noqa: F401
import json
import logging
import re
import time

from . import db, notion_ingestor as NI, services, textutil, vectorstore
from .embeddings import get_embedder

log = logging.getLogger("vectmap.course_edit")


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class Invalid(Exception):
    pass


# ------------------------------------------------------------------------------------------------ ümumi köməkçilər
def _vec(name: str, summary: str, content: str = ""):
    return get_embedder().embed([f"{name}. {summary} {content[:500]}".strip()])[0]


def _set_vec(c, eid: int, vec) -> None:
    c.execute(f"UPDATE entities SET embedding=%s::{NI._vec_cast()} WHERE id=%s", (db.vec_param(vec), eid))


def _meta_update(c, eid: int, patch: dict) -> None:
    c.execute("UPDATE entities SET meta = meta || %s::jsonb WHERE id=%s", (json.dumps(patch, ensure_ascii=False), eid))


def node_json(eid: int, type_: str, name: str, summary: str, meta: dict) -> dict:
    return {"id": eid, "type": type_, "name": name, "summary": summary, "lens": meta.get("lens"), "lvl": meta.get("node_level"),
            "parent": meta.get("parent_id") or meta.get("parent_lesson_id"), "month": meta.get("month"), "ltype": meta.get("lesson_type"),
            "num": meta.get("lesson_number"), "label": meta.get("label") or name, "lkey": meta.get("lesson_key")}


def _invalidate() -> None:
    vectorstore.invalidate()
    from . import hybrid
    hybrid.invalidate()


def _get(c, eid: int):
    row = c.execute("SELECT id, type, name, summary, meta FROM entities WHERE id=%s", (eid,)).fetchone()
    if not row:
        raise NotFound("Qovşaq tapılmadı")
    row["meta"] = row["meta"] or {}
    return row


# ------------------------------------------------------------------------------------------------ dərsin tam məzmunu (oxu pəncərəsi)
def lesson_full(main_id: int) -> dict:
    with db.pool.connection() as c:
        m = c.execute("SELECT id, name, summary, meta FROM entities WHERE id=%s AND type='lesson'", (main_id,)).fetchone()
        if not m:
            raise NotFound("Dərs tapılmadı")
        mm = m["meta"] or {}
        rows = c.execute("SELECT id, type, name, summary, meta FROM entities WHERE meta->>'lesson_key'=%s AND id<>%s ORDER BY id",
                         (mm.get("lesson_key"), main_id)).fetchall()
        links = c.execute(
            """SELECT r.id AS relation_id, r.kind, r.reason, o.id, o.name, o.type,
                      CASE WHEN r.src = %(i)s THEN r.label ELSE r.rlabel END AS label
               FROM relations r JOIN entities o ON o.id = CASE WHEN r.src = %(i)s THEN r.dst ELSE r.src END
               WHERE (r.src = %(i)s OR r.dst = %(i)s) AND r.kind IN ('next_lesson','cross_lesson') ORDER BY r.kind, o.name""",
            {"i": main_id}).fetchall()

    def item(r):
        x = r["meta"] or {}
        return {"id": r["id"], "type": r["type"], "name": r["name"], "summary": r["summary"], "content": x.get("content") or "",
                "idx": x.get("section_index"), "points": x.get("points") or [], "level": x.get("node_level"),
                "parent_id": x.get("parent_id")}
    subs = sorted([item(r) for r in rows if (r["meta"] or {}).get("node_level") == "sub"], key=lambda s: (s["idx"] if s["idx"] is not None else 999, s["id"]))
    branches = [item(r) for r in rows if (r["meta"] or {}).get("node_level") == "branch"]
    for s in subs:
        s["branches"] = [b for b in branches if b["parent_id"] == s["id"]]
    notes = [item(r) for r in rows if (r["meta"] or {}).get("node_level") == "note"]
    return {
        "id": m["id"], "name": m["name"], "summary": m["summary"], "title": mm.get("title"), "label": mm.get("label"), "month": mm.get("month"),
        "lesson_type": mm.get("lesson_type"), "date": mm.get("date"), "youtube_url": mm.get("youtube_url"), "topics": mm.get("topics"), "theme": mm.get("theme") or NI.theme_from_topics(mm.get("topics") or ""),
        "text": mm.get("source_text") or "", "number": mm.get("lesson_number"), "key": mm.get("lesson_key"),
        "subs": subs, "notes": notes, "links": links,
    }


# ------------------------------------------------------------------------------------------------ dərsin yenilənməsi
def _delete_ids(c, ids: list[int]) -> list[int]:
    """Qovşaqları və onların bütün budaqlarını (parent_id zənciri) silir."""
    all_ids, frontier = set(ids), set(ids)
    while frontier:
        rows = c.execute("SELECT id FROM entities WHERE (meta->>'parent_id')::bigint = ANY(%s)", (list(frontier),)).fetchall()
        frontier = {r["id"] for r in rows} - all_ids
        all_ids |= frontier
    if all_ids:
        c.execute("DELETE FROM entities WHERE id = ANY(%s)", (list(all_ids),))
    return sorted(all_ids)


def update_lesson(main_id: int, p: dict) -> dict:
    t0 = time.time()
    removed: list[int] = []
    reparsed = False
    with db.pool.connection() as c:
        row = c.execute("SELECT id, name, summary, meta FROM entities WHERE id=%s AND type='lesson'", (main_id,)).fetchone()
        if not row:
            raise NotFound("Dərs tapılmadı")
        m = dict(row["meta"] or {})
        old_key = m.get("lesson_key")
        title = (p.get("title") if p.get("title") is not None else m.get("title") or "").strip()
        if not title:
            raise Invalid("Dərsin adı/nömrəsi boş ola bilməz")
        month = NI.norm_month(p["month"]) if p.get("month") is not None else (m.get("month") or "")
        ltype = NI.norm_ltype(p["lesson_type"]) if p.get("lesson_type") is not None else (m.get("lesson_type") or "Main")
        date, date_iso = NI.parse_date(p["date"]) if p.get("date") is not None else (m.get("date") or "", m.get("date_iso") or "")
        url = NI.norm_url(p["youtube_url"]) if p.get("youtube_url") is not None else (m.get("youtube_url") or "")
        topics = (p.get("topics") if p.get("topics") is not None else m.get("topics") or "").strip()
        theme = (p["theme"] if p.get("theme") is not None else (m.get("theme") or NI.theme_from_topics(topics))).strip()[:80]
        text_in = p.get("text")
        old_src = (m.get("source_text") or "").strip()
        body = text_in if text_in is not None else old_src
        new_text = text_in is not None and text_in.strip() != old_src
        if new_text:
            parsed = NI.parse_notion_text(text_in, title=title, month=month, ltype=ltype, url=url, topics=topics, theme=theme)
            body = parsed.body
        doc = NI.LessonDoc(title=title, number=NI.lesson_number(title), month=month, ltype=ltype, date=date, date_iso=date_iso,
                           url=url, topics=topics, theme=theme, body=body, source=m.get("source_file") or "")
        new_key = doc.key
        if new_key != old_key and c.execute("SELECT 1 FROM entities WHERE type='lesson' AND meta->>'lesson_key'=%s", (new_key,)).fetchone():
            raise Conflict(f"«{doc.short}» nömrəli/adlı dərs artıq mövcuddur ({new_key})")
        common = {"lesson_key": new_key, "lesson_number": doc.number, "month": month, "lesson_type": ltype, "lens": NI.LENS_BY_TYPE[ltype]}
        c.execute("UPDATE entities SET meta = meta || %s::jsonb WHERE meta->>'lesson_key'=%s", (json.dumps(common, ensure_ascii=False), old_key))
        existing = c.execute("SELECT id, name, summary, meta FROM entities WHERE type='topic' AND meta->>'lesson_key'=%s ORDER BY (meta->>'section_index')::int, id",
                             (new_key,)).fetchall()
        sub_ids = [r["id"] for r in existing]
        intro, drafts = "", []
        if new_text:
            reparsed = True
            intro, drafts = NI.build_subs(doc)
            for i, s in enumerate(drafts):
                patch = {"section_index": s.index, "kind": s.kind, "content": s.content[:20000], "details": s.plain[:2500], "points": s.points,
                         "code": s.code, "terms": s.terms, "keywords": s.keywords, "overview": s.overview, "lesson_label": doc.short}
                v = get_embedder().embed([f"{s.title}. {s.summary} {s.plain[:500]}"])[0]
                if i < len(existing):
                    sid = existing[i]["id"]
                    c.execute("UPDATE entities SET name=%s, summary=%s WHERE id=%s", (s.title, s.summary, sid))
                    _meta_update(c, sid, patch)
                    _set_vec(c, sid, v)
                else:
                    meta = {"node_level": "sub", "parent_lesson_id": main_id, **common, **patch}
                    sid = NI._insert_entity(c, "topic", s.title, s.summary, meta, v)
                    NI._link(c, main_id, sid, "contains", reason=f"{doc.short} dərsinin bölməsi")
                    sub_ids.append(sid)
            if len(existing) > len(drafts):                       # artıq bölmələr (və onların budaqları) silinir
                removed += _delete_ids(c, [r["id"] for r in existing[len(drafts):]])
                sub_ids = sub_ids[:len(drafts)]
        # ---- ayrı-ayrı qovşaqların redaktəsi (alt mövzular, budaqlar, qeydlər)
        for ed in p.get("nodes") or []:
            nid = ed.get("id")
            r = c.execute("SELECT id, name, summary, meta FROM entities WHERE id=%s AND meta->>'lesson_key'=%s AND id<>%s", (nid, new_key, main_id)).fetchone()
            if not r:
                continue
            if ed.get("delete"):
                removed += _delete_ids(c, [nid])
                continue
            _apply_node_edit(c, r, ed)
        removed = sorted(set(removed))
        subs_left = c.execute("SELECT id, name, summary, meta FROM entities WHERE type='topic' AND meta->>'lesson_key'=%s ORDER BY (meta->>'section_index')::int, id", (new_key,)).fetchall()
        titles = [r["name"] for r in subs_left]
        if p.get("summary") is not None:
            summary = p["summary"].strip()
        elif reparsed:
            summary = ((f"{topics}. " if topics else "") + textutil.first_sentences(NI.strip_md(intro or (drafts[0].plain if drafts else "")), 260)).strip()
        else:
            summary = row["summary"]
        main_meta = {"title": doc.short, "label": doc.label, "date": date, "date_iso": date_iso, "youtube_url": url, "topics": topics, "theme": theme,
                     "sub_count": len(subs_left), "points": titles[:12], "edited": True}
        if text_in is not None:
            main_meta["source_text"] = body[:NI.MAX_SOURCE]
        _meta_update(c, main_id, main_meta)
        c.execute("UPDATE entities SET name=%s, summary=%s WHERE id=%s", (doc.name, summary, main_id))
        _set_vec(c, main_id, _vec(doc.name, summary, " ".join(titles)))
        NI.relink_sequence(c)
        NI.recompute_main_cross(c)
    _invalidate()
    if reparsed and drafts:                                       # yeni bölmələr üçün daxili və dərslərarası əlaqələr
        try:
            with db.pool.connection() as c:
                ids_now = [r["id"] for r in c.execute("SELECT id FROM entities WHERE type='topic' AND meta->>'lesson_key'=%s ORDER BY (meta->>'section_index')::int, id", (new_key,)).fetchall()]
                if len(ids_now) == len(drafts):
                    NI._internal_fallback(c, drafts, ids_now, [])
                    NI._cross_links(c, doc, drafts, ids_now, main_id, False)
                NI.recompute_main_cross(c)
            _invalidate()
        except Exception:                                         # noqa: BLE001 — əlaqələr bonusdur
            log.exception("update_lesson: əlaqələrin yenilənməsi")
    return {"main_id": main_id, "key": new_key, "name": doc.name, "label": doc.label, "subs": len(titles), "reparsed": reparsed,
            "removed": removed, "ms": int((time.time() - t0) * 1000)}


def _apply_node_edit(c, row, ed: dict) -> None:
    name = (ed.get("name") if ed.get("name") is not None else row["name"]).strip() or row["name"]
    summary = ed.get("summary") if ed.get("summary") is not None else row["summary"]
    meta = dict(row["meta"] or {})
    patch = {}
    if ed.get("content") is not None:
        patch["content"] = ed["content"][:20000]
        patch["details"] = NI.strip_md(ed["content"])[:2500]
        if ed.get("summary") is None and ed["content"].strip():
            summary = textutil.first_sentences(NI.strip_md(ed["content"]), 300) or summary
    if meta.get("node_level") in ("branch", "note"):
        patch["label"] = name
    c.execute("UPDATE entities SET name=%s, summary=%s WHERE id=%s", (name, summary, row["id"]))
    if patch:
        _meta_update(c, row["id"], patch)
    _set_vec(c, row["id"], _vec(name, summary, patch.get("content", meta.get("content") or "")))


def update_node(eid: int, ed: dict) -> dict:
    """Alt mövzunun / budağın / qeydin redaktəsi (dərs üçün update_lesson istifadə olunur)."""
    with db.pool.connection() as c:
        row = _get(c, eid)
        if row["meta"].get("node_level") == "main":
            raise Invalid("Dərs PUT /api/lessons/{id} ilə yenilənir")
        _apply_node_edit(c, row, ed)
        r = _get(c, eid)
    _invalidate()
    return {"node": node_json(r["id"], r["type"], r["name"], r["summary"], r["meta"])}


# ------------------------------------------------------------------------------------------------ əlavə etmə
def add_node(p: dict) -> dict:
    """parent dərsdirsə → qeyd (note); alt mövzu/budaqdırsa → budaq (branch, parent_id = həmin qovşaq)."""
    name = (p.get("name") or "").strip()
    if not name:
        raise Invalid("Ad boş ola bilməz")
    summary = (p.get("summary") or "").strip()
    content = (p.get("content") or "").strip()
    if not summary and content:
        summary = textutil.first_sentences(NI.strip_md(content), 300)
    with db.pool.connection() as c:
        par = _get(c, int(p["parent_id"]))
        lvl = par["meta"].get("node_level")
        if lvl == "main":
            type_, level, kind, main_id = "note", "note", "note_on", par["id"]
        elif lvl in ("sub", "branch"):
            type_, level, kind, main_id = "branch", "branch", "branch", par["meta"].get("parent_lesson_id")
        else:
            raise Invalid("Yalnız dərsə, alt mövzuya və ya budağa əlavə etmək olar")
        pm = par["meta"]
        meta = {"node_level": level, "parent_id": par["id"], "parent_lesson_id": main_id, "lesson_key": pm.get("lesson_key"),
                "lesson_number": pm.get("lesson_number"), "month": pm.get("month"), "lesson_type": pm.get("lesson_type"), "lens": pm.get("lens"),
                "content": content[:20000], "details": NI.strip_md(content)[:2500], "label": name, "lesson_label": pm.get("lesson_label") or pm.get("title"),
                "added_by": "teacher"}
        nid = NI._insert_entity(c, type_, name, summary, meta, _vec(name, summary, content))
        edges = []
        e = NI._link(c, par["id"], nid, kind, reason=f"«{par['name']}» üçün əlavə: {name}"[:300])
        if e:
            edges.append(e)
        for lk in p.get("links") or []:                            # müəllimin təsdiqlədiyi dərslərarası əlaqələr
            tid = lk.get("target_id")
            if tid and c.execute("SELECT 1 FROM entities WHERE id=%s", (tid,)).fetchone():
                e = NI._link(c, nid, int(tid), "cross_lesson", reason=str(lk.get("reason") or "")[:600])
                if e:
                    edges.append(e)
        node = node_json(nid, type_, name, summary, meta)
    _invalidate()
    return {"id": nid, "node": node, "edges": edges, "level": level}


# ------------------------------------------------------------------------------------------------ AI əlaqə namizədləri
def link_candidates(p: dict) -> dict:
    """Yeni əlavənin mətnini digər dərslərlə müqayisə edir. provider yoxdursa/offline — tokensiz heuristika ($0.00)."""
    name, text = (p.get("name") or "").strip(), ((p.get("text") or "") + " " + (p.get("summary") or "")).strip()
    q = f"{name}. {text}".strip()
    if len(q) < 3:
        raise Invalid("Əlaqələri yoxlamaq üçün ad və ya mətn yazın")
    own_key = None
    with db.pool.connection() as c:
        if p.get("parent_id"):
            own_key = _get(c, int(p["parent_id"]))["meta"].get("lesson_key")
        hits = vectorstore.search(services.embed_query(q), 60, ["topic", "branch"])
        ids = [i for i, _ in hits]
        rows = {r["id"]: r for r in c.execute("SELECT id, type, name, summary, meta FROM entities WHERE id = ANY(%s)", (ids,)).fetchall()} if ids else {}
        mains = {(r["meta"] or {}).get("lesson_key"): r for r in c.execute("SELECT id, name, meta FROM entities WHERE type='lesson'").fetchall()}
    qtok = set(textutil.tokens(q))
    best: dict[str, dict] = {}
    for i, s in hits:
        r = rows.get(i)
        if not r:
            continue
        key = (r["meta"] or {}).get("lesson_key")
        if not key or key == own_key or key not in mains:
            continue
        if key in best and best[key]["score"] >= s:
            continue
        shared = sorted(qtok & set(textutil.tokens(f"{r['name']} {r['summary']} {(r['meta'] or {}).get('details', '')}")), key=len, reverse=True)
        sh = {t for t in shared if len(t) >= 4}
        shared, seen_w = [], set()
        for w in re.findall(r"\w{4,}", q):                       # göstərmək üçün orijinal sözlər (kök formaları yox)
            if set(textutil.tokens(w)) & sh and w.lower() not in seen_w:
                seen_w.add(w.lower()); shared.append(w)
        shared = shared[:4]
        m = mains[key]
        best[key] = {"lesson_id": m["id"], "lesson_name": m["name"], "target_id": r["id"], "target_name": r["name"], "score": round(float(s), 3),
                     "shared": shared}
    cands = sorted(best.values(), key=lambda x: -x["score"])[:6]
    usage = {"provider": "offline", "model": None, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "calls": 0, "local": True}
    ai_done = False
    spec = NI.ai_spec(p.get("provider"), p.get("model")) if p.get("provider") else None
    if spec and cands:
        from .llm import get_llm, make_usage, split_spec
        get_llm(spec)                                             # açar yoxdur/etibarsızdır → AIError
        acc = {"in": 0, "out": 0, "calls": 0, "ms": 0}
        tok_s, tok_u = NI._SEL.set(spec), NI._USE.set(acc)
        t0 = time.perf_counter()
        try:
            listing = "\n".join(f"[{i}] {c_['lesson_name']} › «{c_['target_name']}»: {rows[c_['target_id']]['summary'][:200]}" for i, c_ in enumerate(cands))
            out = NI._ask(NI._llm(), f"Yeni əlavə: «{name}». Mətn: {text[:1500]}\n\nDigər dərslərin namizəd mövzuları:\n{listing}\n\n"
                                     'JSON qaytar: {"links": [{"i": 0, "related": true, "reason": "yeni əlavənin həmin mövzu ilə nə əlaqəsi var (1 cümlə, Azərbaycan dilində)"}]}. '
                                     "related=true yalnız real məna əlaqəsi olduqda.")
        finally:
            NI._SEL.reset(tok_s)
            NI._USE.reset(tok_u)
        if isinstance(out, dict):
            ai_done = True
            for it in out.get("links") or []:
                try:
                    cd = cands[int(it["i"])]
                    cd["reason"], cd["checked"] = str(it.get("reason") or "")[:300], bool(it.get("related"))
                except (KeyError, ValueError, TypeError, IndexError):
                    continue
        pr, mo = split_spec(spec)
        usage = make_usage(pr, mo, acc["in"], acc["out"], int((time.perf_counter() - t0) * 1000), acc["calls"])
    for cd in cands:
        if "reason" not in cd:
            cd["reason"] = (f"Ortaq anlayışlar: {', '.join(cd['shared'])}" if cd["shared"] else f"Mənaca yaxındır (oxşarlıq {round(cd['score'] * 100)}%)")
            cd["checked"] = bool(cd["shared"]) and cd["score"] >= 0.15 if not ai_done else False
    return {"candidates": cands, "engine": "llm" if ai_done else "offline", "usage": usage}


# ------------------------------------------------------------------------------------------------ silmə
def delete_node(eid: int) -> dict:
    with db.pool.connection() as c:
        row = _get(c, eid)
    lvl = row["meta"].get("node_level")
    if lvl == "main":
        with db.pool.connection() as c:
            ids = [r["id"] for r in c.execute("SELECT id FROM entities WHERE meta->>'lesson_key'=%s", (row["meta"].get("lesson_key"),)).fetchall()]
        NI.delete_lesson(eid)
        return {"deleted": ids}
    with db.pool.connection() as c:
        ids = _delete_ids(c, [eid])
        main_id = row["meta"].get("parent_lesson_id")
        if lvl == "sub" and main_id:
            titles = [r["name"] for r in c.execute("SELECT name FROM entities WHERE type='topic' AND meta->>'lesson_key'=%s ORDER BY (meta->>'section_index')::int, id",
                                                   (row["meta"].get("lesson_key"),)).fetchall()]
            _meta_update(c, main_id, {"sub_count": len(titles), "points": titles[:12]})
            NI.recompute_main_cross(c)
    _invalidate()
    return {"deleted": ids}


def manual_relation(source_id, target_id, reason: str) -> dict:
    """Müəllim iki mövcud qovşağı əl ilə birləşdirir: AI çağırılmır (xərc $0.00). Növ — «dərslərarası əlaqə»."""
    try:
        a, b = int(source_id), int(target_id)
    except (TypeError, ValueError):
        raise Invalid("Qovşaq identifikatoru yanlışdır") from None
    reason = " ".join((reason or "").split())[:600]
    if a == b:
        raise Invalid("Qovşağı özü ilə birləşdirmək olmaz")
    if not reason:
        raise Invalid("Əlaqə səbəbini yazın")
    k = services.DOMAIN["kinds"]["cross_lesson"]
    with db.pool.connection() as c:
        rows = {r["id"]: r for r in c.execute("SELECT id, name FROM entities WHERE id = ANY(%s)", ([a, b],)).fetchall()}
        if a not in rows or b not in rows:
            raise NotFound("Qovşaqlardan biri tapılmadı")
        dup = c.execute("SELECT 1 FROM relations WHERE kind='cross_lesson' AND ((src=%s AND dst=%s) OR (src=%s AND dst=%s))", (a, b, b, a)).fetchone()
        if dup:
            raise Conflict("Bu iki qovşaq arasında artıq əlaqə mövcuddur")
        row = c.execute(
            "INSERT INTO relations(src,dst,kind,label,rlabel,weight,reason,manual) VALUES(%s,%s,'cross_lesson',%s,%s,%s,%s,TRUE) "
            "ON CONFLICT (src,dst,kind) DO NOTHING RETURNING id",
            (a, b, k["label"], k["rlabel"], k["weight"], reason)).fetchone()
        if not row:
            raise Conflict("Bu iki qovşaq arasında artıq əlaqə mövcuddur")
    _invalidate()
    return {"id": row["id"], "a": a, "b": b, "kind": "cross_lesson", "label": k["label"], "rlabel": k["rlabel"], "reason": reason,
            "manual": True, "a_name": rows[a]["name"], "b_name": rows[b]["name"], "ai_cost": 0.0}


def delete_relation(rid: int) -> dict:
    with db.pool.connection() as c:
        r = c.execute("DELETE FROM relations WHERE id=%s RETURNING src, dst, kind", (rid,)).fetchone()
        if not r:
            raise NotFound("Əlaqə tapılmadı")
    _invalidate()
    return {"deleted": 1, "a": r["src"], "b": r["dst"], "kind": r["kind"]}
