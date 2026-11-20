"""HTTP API. Bütün marşrutlar /api altındadır."""
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from . import db, llm, notion_ingestor, services, vectorstore
from .embeddings import get_embedder
from .services import DOMAIN

router = APIRouter(prefix="/api")


def _check_types(types: list[str] | None):
    for t in types or []:
        if t not in DOMAIN["types"]:
            raise HTTPException(422, f"Naməlum tip: {t}")


@router.get("/health")
def health():
    return {"ok": True, "vector_mode": db.vector_mode, "embedder": get_embedder().signature}


@router.get("/ai/status")
def ai_status_ep():
    """İki AI (Claude / GPT), təklif olunan modellər və açarın backend/.env-də mövcudluğu. Açarların özü açıqlanmır."""
    return llm.ai_status()


@router.get("/ai/estimate")
def ai_estimate(provider: str | None = Query(None), model: str | None = Query(None), task: str = Query("chat")):
    """Göndərməzdən əvvəl: 1 AI sorğusunun təxmini qiyməti (göstərici üçün). Daxili parser — $0.00."""
    return llm.estimate(provider, model, task)


@router.get("/meta")
def meta():
    return {**DOMAIN, "vector_mode": db.vector_mode, "embedder": get_embedder().signature}


@router.get("/stats")
def stats():
    with db.pool.connection() as c:
        by_type = {r["type"]: r["n"] for r in c.execute("SELECT type, count(*) n FROM entities GROUP BY type").fetchall()}
        rel = c.execute("SELECT count(*) n FROM relations").fetchone()["n"]
        by_kind = {r["kind"]: r["n"] for r in c.execute("SELECT kind, count(*) n FROM relations GROUP BY kind").fetchall()}
    return {"entities": sum(by_type.values()), "relations": rel, "by_type": by_type, "by_kind": by_kind}


@router.get("/graph")
def graph():
    """Xəritə üçün bütün qraf: qovşaqlar (embedding proyeksiyasından 3D koordinatlarla) və kənarlar."""
    with db.pool.connection() as c:
        nodes = c.execute(
            """SELECT e.id, e.type, e.name, COALESCE(d.deg, 0)::int AS deg, e.meta->>'lens' AS lens,
                      e.meta->>'node_level' AS lvl, COALESCE((e.meta->>'parent_id')::bigint, (e.meta->>'parent_lesson_id')::bigint) AS parent,
                      e.meta->>'month' AS month, e.meta->>'lesson_type' AS ltype, (e.meta->>'lesson_number')::int AS num,
                      COALESCE(e.meta->>'label', e.name) AS label, e.meta->>'lesson_key' AS lkey, e.meta->>'youtube_url' AS yt,
                      COALESCE(NULLIF(e.meta->>'theme',''), CASE WHEN e.meta->>'topics' LIKE '%:%' THEN NULLIF(btrim(split_part(e.meta->>'topics', ':', 1)), '') END) AS theme
               FROM entities e
               LEFT JOIN (SELECT id, count(*) AS deg FROM
                            (SELECT src AS id FROM relations UNION ALL SELECT dst FROM relations) x
                          GROUP BY id) d ON d.id = e.id
               ORDER BY e.id"""
        ).fetchall()
        edges = c.execute("SELECT id, src AS a, dst AS b, kind, label, rlabel, reason FROM relations ORDER BY id").fetchall()
    xyz = vectorstore.layout_3d()
    for n in nodes:
        n["px"], n["py"], n["pz"] = xyz.get(n["id"], (0.0, 0.0, 0.0))
    return {"nodes": nodes, "edges": edges}


@router.get("/entities/{entity_id}")
def entity(entity_id: int):
    with db.pool.connection() as c:
        e = c.execute("SELECT id, type, name, summary, meta, created_at FROM entities WHERE id=%s", (entity_id,)).fetchone()
        if not e:
            raise HTTPException(404, "Yazı tapılmadı")
        nb = c.execute(
            """SELECT r.id AS relation_id, r.kind, o.id, o.type, o.name, r.reason, o.summary AS osummary,
                      o.meta->>'parent_id' AS parent_id,
                      o.meta->>'node_level' AS lvl, o.meta->>'lesson_key' AS lkey,
                      CASE WHEN r.src = %(id)s THEN r.label ELSE r.rlabel END AS label
               FROM relations r
               JOIN entities o ON o.id = CASE WHEN r.src = %(id)s THEN r.dst ELSE r.src END
               WHERE r.src = %(id)s OR r.dst = %(id)s
               ORDER BY r.kind, o.name""",
            {"id": entity_id},
        ).fetchall()
    subs = []
    if (e["meta"] or {}).get("node_level") == "main":      # подноды урока: кликабельный список разделов по порядку
        with db.pool.connection() as c:
            subs = c.execute(
                """SELECT id, name, summary, (meta->>'section_index')::int AS idx FROM entities
                   WHERE type='topic' AND meta->>'lesson_key' = %s ORDER BY (meta->>'section_index')::int, id""",
                ((e["meta"] or {}).get("lesson_key"),)).fetchall()
    return {**e, "neighbors": nb, "subs": subs}


@router.get("/entities/{entity_id}/semantic-fanout")
def semantic_fanout(entity_id: int, per: int = Query(3, ge=1, le=4, description="budaqdakı qovşaq sayı: əsas + alt budaqlar")):
    """Созвездие из 8 смысловых веток вокруг узла: фундамент, методы, инструменты, применение, математика, конспекты, история
    и семантический мост (pgvector k-NN). Ветки есть у любого узла: недостающие добираются через 2-hop и косинусную близость."""
    from . import fanout
    try:
        return fanout.compute(entity_id, per)
    except KeyError:
        raise HTTPException(404, "Yazı tapılmadı") from None


@router.get("/search")
def search(
    q: str = Query(..., min_length=1),
    limit: int = Query(10, ge=1, le=50),
    type: list[str] | None = Query(None),
):
    """Семантический поиск: ближайшие по смыслу сущности."""
    _check_types(type)
    hits = services.seed_hits(q, limit, type)
    if not hits:
        return {"query": q, "results": []}
    with db.pool.connection() as c:
        rows = {r["id"]: r for r in c.execute(
            "SELECT id, type, name, summary FROM entities WHERE id = ANY(%s)", ([i for i, _ in hits],)).fetchall()}
    from . import hybrid
    try:
        idx = hybrid.get()
        direct = {i: w for i, _, w in idx.text_search(q, 50, set(type) if type else None)}
    except Exception:                       # noqa: BLE001
        idx, direct = None, {}
    out = []
    for i, s in hits:
        if i not in rows:
            continue
        x = {**rows[i], "score": round(s, 4)}
        if idx is not None and i in idx.tx:
            t = idx.tx[i]
            if t["level"] and t["level"] != "main":               # подузел/ветка/заметка → к какому уроку относится
                x["lesson"] = idx.lesson_of.get(t["lkey"]) or t["title"] or ""
        if i in direct:
            x["match"] = direct[i]
        out.append(x)
    return {"query": q, "results": out}


@router.get("/associate")
def associate(
    q: str = Query(..., min_length=1),
    seeds: int = Query(3, ge=1, le=10),
    hops: int = Query(2, ge=1, le=4),
    limit: int = Query(40, ge=1, le=200),
):
    """Поиск по согласованности связей: смысл находит старт, граф расширяет до родственников/окружения."""
    return {"query": q, **services.associate(q, seeds=seeds, hops=hops, limit=limit)}


@router.get("/associate/smart")
def associate_smart(
    q: str = Query(..., min_length=1, max_length=500),
    provider: str | None = Query(None, description="anthropic | openai"),
    model: str | None = Query(None, description="seçilmiş provayderin modeli (məcburi)"),
    limit: int = Query(40, ge=1, le=200),
):
    """Умный ассоциативный поиск (LangGraph): LLM уточняет запрос, поиск расширяется сам и объясняет найденное.
    Старый /associate остаётся без изменений и не требует LLM."""
    from .llm import LLMUnavailable
    try:
        from . import associate_graph  # импорт здесь: без langgraph остальной API работает как раньше
        return associate_graph.run(q, provider=llm.make_spec(provider, model) if provider else None, limit=limit)
    except ImportError as e:
        raise HTTPException(503, "langgraph quraşdırılmayıb: pip install -r requirements-llm.txt") from e
    except llm.AIError:
        raise
    except LLMUnavailable as e:
        raise HTTPException(503, str(e)) from e


class SimilarIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=1000)
    limit: int = Field(20, ge=1, le=100)
    types: list[str] | None = None


@router.post("/similar")
def similar(body: SimilarIn):
    """«Найти похожее на выделенное»: ближайшие по смыслу к среднему вектору группы."""
    _check_types(body.types)
    return {"count": len(body.ids), "results": services.similar(body.ids, body.limit, body.types)}


class EntityIn(BaseModel):
    type: str
    name: str = Field(min_length=1, max_length=200)
    summary: str = Field("", max_length=4000)
    meta: dict = Field(default_factory=dict)


class RelationIn(BaseModel):
    src: int
    dst: int
    kind: str
    label: str | None = None
    rlabel: str | None = None


@router.post("/entities", status_code=201)
def create_entity(body: EntityIn):
    if body.type not in DOMAIN["types"]:
        raise HTTPException(422, f"Naməlum tip: {body.type}")
    return {"id": services.create_entity(body.type, body.name, body.summary, body.meta)}


class AiDraftIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    type: str | None = None
    hint: str = Field("", max_length=1000)
    provider: str | None = None
    model: str | None = Field(None, description="seçilmiş provayderin modeli (məcburi)")


class AiCommitIn(BaseModel):
    thread_id: str
    approve: bool = True
    summary: str | None = Field(None, max_length=4000)
    type: str | None = None
    relations: list[int] | None = Field(None, description="saxlanılacaq təklif olunan əlaqələrin nömrələri; yoxdursa — hamısı")


@router.post("/entities/ai-draft")
def entity_ai_draft(body: AiDraftIn):
    """Addım 1: AI yazının qaralamasını yazır, dublikatları axtarır və əlaqələr təklif edir. Bazaya HEÇ NƏ yazılmır."""
    from .llm import LLMUnavailable
    _check_types([body.type] if body.type else None)
    try:
        from . import entity_graph  # импорт здесь: без langgraph остальной API работает как раньше
    except ImportError as e:
        raise HTTPException(503, "langgraph quraşdırılmayıb: pip install -r requirements-llm.txt") from e
    try:
        return entity_graph.start(body.name, body.type, body.hint, llm.make_spec(body.provider, body.model) if body.provider else None)
    except llm.AIError:
        raise
    except LLMUnavailable as e:
        raise HTTPException(503, str(e)) from e
    except entity_graph.LLMFailed as e:
        raise HTTPException(502, f"LLM qaralama yaza bilmədi: {e}") from e


@router.post("/entities/ai-commit", status_code=201)
def entity_ai_commit(body: AiCommitIn):
    """Addım 2: istifadəçi təsdiqləyir (mətn/tip/əlaqələr dəyişdirilə bilər) və ya imtina edir (approve=false)."""
    _check_types([body.type] if body.type else None)
    try:
        from . import entity_graph
    except ImportError as e:
        raise HTTPException(503, "langgraph quraşdırılmayıb: pip install -r requirements-llm.txt") from e
    try:
        return entity_graph.finish(body.thread_id, body.approve, body.summary, body.type, body.relations)
    except entity_graph.UnknownThread as e:
        raise HTTPException(404, "Qaralama tapılmadı və ya köhnəlib (server yenidən başladılıb?): ai-draft-ı yenidən işə salın") from e
    except entity_graph.AlreadyFinished as e:
        raise HTTPException(409, "Bu qaralama artıq təsdiqlənib və ya rədd edilib") from e


@router.delete("/entities/{entity_id}")
def delete_entity(entity_id: int):
    """Kurs qovşağı (dərs / alt mövzu / budaq / qeyd) budaqları ilə birlikdə silinir; qalan yazılar adi qaydada."""
    from . import course_edit
    try:
        return course_edit.delete_node(entity_id)
    except course_edit.NotFound as e:
        raise HTTPException(404, "Yazı tapılmadı") from e


@router.post("/relations", status_code=201)
def create_relation(body: RelationIn):
    if body.kind not in DOMAIN["kinds"]:
        raise HTTPException(422, f"Naməlum əlaqə növü: {body.kind}")
    if body.src == body.dst:
        raise HTTPException(422, "Qovşağın özü ilə əlaqəsinə icazə verilmir")
    try:
        rid = services.create_relation(body.src, body.dst, body.kind, body.label, body.rlabel)
    except Exception as e:  # нарушение внешнего ключа — одной из сущностей нет
        raise HTTPException(404, "Yazılardan biri mövcud deyil") from e
    if rid is None:
        raise HTTPException(409, "Belə əlaqə artıq var")
    return {"id": rid}


# ---------------------------------------------------------------------------------------------------- уроки курса (Notion)
class LessonIn(BaseModel):
    title: str = Field("", max_length=200, description="«#2 Lesson»")
    month: str = ""
    lesson_type: str = "Main"
    youtube_url: str = ""
    topics: str = Field("", max_length=400)
    theme: str = Field("", max_length=80)
    text: str = Field("", max_length=400_000, description="Notion səhifəsinin mətni (Ctrl+C → Ctrl+V), xassə başlığı ilə və ya onsuz")
    use_llm: bool = True
    provider: str | None = Field(None, description="anthropic | openai | offline (tokensiz daxili parser)")
    model: str | None = Field(None, description="seçilmiş provayderin modeli (AI seçildikdə məcburi)")


class BatchFile(BaseModel):
    name: str = Field(max_length=500)
    text: str | None = None
    b64: str | None = Field(None, description="faylın base64 məzmunu (.zip və binar fayllar üçün)")


class BatchIn(BaseModel):
    files: list[BatchFile] = Field(min_length=1, max_length=400)
    use_llm: bool = True
    provider: str | None = None
    model: str | None = None


class ResumeBatchIn(BaseModel):
    provider: str | None = None
    model: str | None = None
    local: bool = Field(False, description="True — qalan dərsləri daxili parserlə yüklə")


@router.get("/lessons")
def lessons_list():
    return {"lessons": notion_ingestor.list_lessons()}


@router.post("/lessons", status_code=201)
def lesson_create(body: LessonIn):
    """Один урок: свойства из формы + текст страницы Notion → Main-узел, подноды, внутренние и меж-урочные связи."""
    if not body.text.strip() and not body.topics.strip():
        raise HTTPException(422, "Dərsin mətnini yapışdırın (və ya heç olmasa Topics sahəsinə mövzu yazın)")
    doc = notion_ingestor.parse_notion_text(
        body.text, title=body.title, month=body.month, ltype=body.lesson_type, url=body.youtube_url, topics=body.topics, theme=body.theme)
    if not doc.title or doc.title == "Lesson":
        raise HTTPException(422, "Dərsin nömrəsini/adını göstərin, məsələn «#2 Lesson»")
    return notion_ingestor.ingest_lesson(doc, body.use_llm, body.provider, body.model)


@router.post("/lessons/batch", status_code=202)
def lessons_batch(body: BatchIn):
    """Пакет: несколько .md/.txt/.html/.csv или .zip из Notion (Export → Markdown & CSV). Обрабатывается в фоне по очереди."""
    try:
        return notion_ingestor.start_batch([f.model_dump() for f in body.files], body.use_llm, body.provider, body.model)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/lessons/batch/{job_id}")
def lessons_batch_state(job_id: str, since: int = Query(0, ge=0)):
    st = notion_ingestor.job_state(job_id, since)
    if not st:
        raise HTTPException(404, "Tapşırıq tapılmadı (server yenidən başladılıb?)")
    return st


@router.post("/lessons/batch/{job_id}/resume")
def lessons_batch_resume(job_id: str, body: ResumeBatchIn):
    """Очередь остановилась из-за ключа/квоты: продолжить с того же урока другим ИИ или локальным парсером."""
    try:
        st = notion_ingestor.resume_batch(job_id, body.provider, body.model, body.local)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    if not st:
        raise HTTPException(404, "Tapşırıq tapılmadı (server yenidən başladılıb?)")
    return st


@router.delete("/lessons/{lesson_id}")
def lesson_delete(lesson_id: int):
    n = notion_ingestor.delete_lesson(lesson_id)
    if not n:
        raise HTTPException(404, "Dərs tapılmadı")
    return {"deleted": n}


class LessonUpdateIn(BaseModel):
    title: str | None = Field(None, max_length=200)
    month: str | None = None
    lesson_type: str | None = None
    date: str | None = None
    youtube_url: str | None = None
    topics: str | None = Field(None, max_length=400)
    theme: str | None = Field(None, max_length=80)
    summary: str | None = Field(None, max_length=2000)
    text: str | None = Field(None, max_length=400_000, description="dərsin tam mətni; dəyişibsə bölmələr yenidən qurulur")
    nodes: list[dict] | None = Field(None, description="alt mövzu / budaq / qeyd redaktələri: [{id, name?, summary?, content?, delete?}]")


class NodeEditIn(BaseModel):
    name: str | None = Field(None, max_length=200)
    summary: str | None = Field(None, max_length=4000)
    content: str | None = Field(None, max_length=60_000)


class AddNodeIn(BaseModel):
    parent_id: int
    name: str = Field(min_length=1, max_length=200)
    summary: str = Field("", max_length=4000)
    content: str = Field("", max_length=60_000)
    links: list[dict] = Field(default_factory=list, description="təsdiqlənmiş əlaqələr: [{target_id, reason}]")


class CandidatesIn(BaseModel):
    parent_id: int | None = None
    name: str = Field("", max_length=200)
    text: str = Field("", max_length=60_000)
    provider: str | None = Field(None, description="anthropic | openai | offline")
    model: str | None = None


def _ce(fn, *a):
    from . import course_edit as ce
    try:
        return fn(*a)
    except ce.NotFound as e:
        raise HTTPException(404, str(e)) from e
    except ce.Conflict as e:
        raise HTTPException(409, str(e)) from e
    except ce.Invalid as e:
        raise HTTPException(422, str(e)) from e


@router.get("/lessons/{lesson_id}/full")
def lesson_full(lesson_id: int):
    """Oxu/redaktə pəncərəsi üçün dərsin tam məzmunu: mətn, alt mövzular (budaqları ilə), qeydlər, dərslərarası əlaqələr."""
    from . import course_edit
    return _ce(course_edit.lesson_full, lesson_id)


@router.put("/lessons/{lesson_id}")
def lesson_update(lesson_id: int, body: LessonUpdateIn):
    """Dərsi PostgreSQL-də yeniləyir: metadata, mətn, vektorlar, alt mövzular; ardıcıllıq və dərslərarası əlaqələr yenidən hesablanır."""
    from . import course_edit
    return _ce(course_edit.update_lesson, lesson_id, body.model_dump(exclude_unset=True))


@router.put("/nodes/{node_id}")
def node_update(node_id: int, body: NodeEditIn):
    from . import course_edit
    return _ce(course_edit.update_node, node_id, body.model_dump(exclude_unset=True))


@router.post("/nodes", status_code=201)
def node_add(body: AddNodeIn):
    """Alt mövzuya/budağa → budaq (3-cü səviyyə); dərsə → qeyd. links — müəllimin təsdiqlədiyi dərslərarası əlaqələr."""
    from . import course_edit
    return _ce(course_edit.add_node, body.model_dump())


@router.post("/nodes/link-candidates")
def node_link_candidates(body: CandidatesIn):
    """Yeni əlavəni digər dərslərlə müqayisə edir və namizəd əlaqələr qaytarır. Bazaya heç nə yazılmır."""
    from . import course_edit
    return _ce(course_edit.link_candidates, body.model_dump())


class ManualRelIn(BaseModel):
    source_id: int | str
    target_id: int | str
    reason: str = Field("", max_length=600)


@router.post("/relations/manual", status_code=201)
def relation_manual(body: ManualRelIn):
    """🔗 Əl ilə əlaqə: iki mövcud qovşağı müəllimin səbəbi ilə birləşdirir (PostgreSQL, AI xərci $0.00)."""
    from . import course_edit
    return _ce(course_edit.manual_relation, body.source_id, body.target_id, body.reason)


@router.delete("/relations/{relation_id}")
def relation_delete(relation_id: int):
    from . import course_edit
    return _ce(course_edit.delete_relation, relation_id)


@router.post("/lessons/clear")
def lessons_clear():
    """Очистить всю сферу (все уроки и подноды)."""
    return {"deleted": notion_ingestor.clear_course()}


@router.post("/admin/reindex")
def reindex():
    return {"reindexed": services.reindex_all()}
