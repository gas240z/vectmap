"""Hybrid AI Engine: xarici LLM (açar varsa və cavab verirsə) → əks halda daxili Semantic Graph RAG mühərriki.

Встроенный движок целиком опирается на нашу PostgreSQL (entities + relations + эмбеддинги pgvector / REAL[]) и никогда не
падает из-за отсутствия ключа: он считает вектор запроса, находит центральное понятие, раскрывает 8 смысловых веток
(fanout.py), САМ пишет структурированный русский ответ, оценивает экзаменационные ответы, судит собственные ответы и
готовит «призрачные» узлы для Human-in-the-Loop.

Как он встраивается в существующий граф агентов без единой правки логики Supervisor / Curator / Examiner / Judge:

  OfflineLLM   — объект с тем же интерфейсом, что у чат-модели: with_structured_output(Схема).invoke(...) и invoke(...).
                 Умеет все схемы, которые просят агенты: Route, GradeResult, Rewrite, Proposal, ExamQuestion, ExamGrade, JudgeReport.
  HybridLLM    — пробует настоящую модель; на ЛЮБУЮ ошибку (нет ключа, сеть, неверные параметры модели) отвечает OfflineLLM.
  OfflineReact — замена ReAct-агента навигатора: те же инструменты-данные, тот же формат результата (ответ + GraphActionPayload),
                 токены ответа стримятся событиями `token`; вокруг центрального узла раскрывается созвездие из 8 веток (`fanout`).
"""
from __future__ import annotations

import logging
import re
import time
import uuid

from langchain_core.messages import AIMessage

from .. import db, enrich, fanout, services, vectorstore
from ..llm import AIError, LLMUnavailable, classify, get_llm
from . import data
from .events import emit, sonar, status
from .schemas import (ExamGrade, ExamQuestion, GradeResult, GraphActionPayload, JudgeReport, Proposal, ProposedEntity,
                      ProposedRelation, Route)

log = logging.getLogger("vectmap.agents.offline")

# ------------------------------------------------------------------------------------------------ текст
_STOP = set("""и в во на с со по из у к о об а но это что как для за от до не же или the a an of and to in is
что как какой какая какие какое чем когда где зачем почему такое такой такая такие расскажи объясни объясните покажи
скажи опиши опишите дай нужно надо можно ли бы был была были есть быть мне мой моя мои про при между через над под
без его её их это эти этот эта тот та те так также еще ещё уже очень более менее все всё весь вся свои свой своими
связаны связан связана связано связь связи
və ilə bir bu o nə necə hansı niyə haqqında üçün də da ki isə amma və ya olan olur ola idi var yox mənə danış izah izahat göstər de say
əlaqəli əlaqə əlaqələr arasında""".split())


def _n(s: str) -> str:
    return (s or "").casefold().replace("ё", "е")


def stems(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-zа-яəıöüşçğ0-9]+", _n(text)):
        if w in _STOP or len(w) < 3:
            continue
        out.add(w[:5] if len(w) >= 6 else w)
    return out


def _cut(text: str, n: int) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip())
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"


def first_sentences(text: str, k: int = 2, limit: int = 420) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip())
    parts = re.findall(r".+?(?:[.!?](?=\s|$)|$)", t)
    s = " ".join(p.strip() for p in parts[:k] if p.strip())
    return s if len(s) <= limit else s[: limit - 1].rstrip(" ,;:") + "…"


def one_sentence(text: str, limit: int = 190) -> str:
    return first_sentences(text, 1, limit)


def _split_msgs(msgs) -> tuple[str, str]:
    """Сообщения в виде [(role, text)] / BaseMessage -> (system, user)."""
    sys_t, usr_t = [], []
    for m in msgs if isinstance(msgs, (list, tuple)) else [msgs]:
        if isinstance(m, (tuple, list)) and len(m) == 2:
            role, txt = m
        else:
            role, txt = getattr(m, "type", "user"), getattr(m, "content", str(m))
        if not isinstance(txt, str):
            txt = "".join(b.get("text", "") for b in txt if isinstance(b, dict))
        (sys_t if role in ("system",) else usr_t).append(txt)
    return "\n".join(sys_t), "\n".join(usr_t)


# ------------------------------------------------------------------------------------------------ имена узлов в запросе
_idx_cache: dict = {"n": -1, "rows": []}


def _name_index() -> list[dict]:
    with db.pool.connection() as c:
        n = c.execute("SELECT count(*) AS n FROM entities").fetchone()["n"]
        if _idx_cache["n"] == n:
            return _idx_cache["rows"]
        rows = c.execute(
            """SELECT e.id, e.type, e.name, (SELECT count(*) FROM relations r WHERE r.src=e.id OR r.dst=e.id) AS deg
               FROM entities e WHERE e.type <> 'note'""").fetchall()
    idx = []
    for r in rows:
        ps = enrich._patterns(r["name"])
        if ps:
            idx.append({**r, "pats": ps})
    _idx_cache.update(n=n, rows=idx)
    return idx


def find_mentions(query: str, limit: int = 4) -> list[int]:
    """Узлы, названия которых встречаются в запросе («Как связаны Трансформеры, ReAct Agent и LangGraph?» -> 3 узла), по порядку."""
    q = _n(query)
    spans = []
    for r in _name_index():
        for p in r["pats"]:
            m = p.search(q)
            if m:
                spans.append((m.start(), m.end(), r["id"], r["deg"]))
                break
    spans.sort(key=lambda s: (-(s[1] - s[0]), -s[3]))           # длинное название важнее вложенного («Нейронные сети» vs «Сеть»)
    taken: list[tuple] = []
    for s in spans:
        if all(s[1] <= t[0] or s[0] >= t[1] for t in taken):
            taken.append(s)
    taken.sort(key=lambda s: s[0])
    return [s[2] for s in taken][:limit]


# ------------------------------------------------------------------------------------------------ план ответа
def _node_rows(ids: list[int]) -> dict[int, dict]:
    return {n["id"]: n for n in data.get_nodes(ids)}


def build_plan(query: str, ui: dict | None, rows: list[dict] | None = None) -> dict:
    """Центр ответа, упомянутые понятия, маршрут между ними и веер из 8 веток."""
    ui = ui or {}
    rows = rows or data.search_nodes(query, 8, ui.get("lens"))
    mentions = find_mentions(query)
    center = None
    if ui.get("focus_sel") and isinstance(ui.get("sel_id"), int):
        center = ui["sel_id"]
        mentions = [center] + [m for m in mentions if m != center]
    elif mentions:
        center = mentions[0]
    else:
        pick = next((r for r in rows if r["type"] != "note"), rows[0] if rows else None)
        center = pick["id"] if pick else None
    fan = None
    if center is not None:
        try:
            fan = fanout.compute(center)
        except Exception:  # noqa: BLE001
            log.exception("fanout")
    chain: list[int] = []
    if len(mentions) >= 2:
        for a, b in zip(mentions, mentions[1:]):
            p = data.shortest_path(a, b)
            chain += [i for i in p if not chain or i != chain[-1]]
    return {"query": query, "ui": ui, "rows": rows, "mentions": mentions, "center": center, "fan": fan, "chain": chain}


def fan_prompt(fan: dict | None) -> str:
    """Блок для системного промпта настоящей LLM: те же 8 веток, что рисуются на графе."""
    if not fan:
        return "(mərkəzi anlayış tapılmadı)"
    lines = [f"Mərkəzi anlayış: {fan['node']['name']} ({fan['node']['type']})."]
    for b in fan["branches"]:
        if b["items"]:
            lines.append(f"{b['n']}. {b['title']}: " + "; ".join(f"{i['name']} [{i['label']}]" for i in b["items"]))
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------ объяснение связей
def _why(center: str, it: dict) -> str:
    t, k, d = it["name"], it.get("kind"), it.get("dir")
    if it["src"] == "hop2" and it.get("ev") and it.get("label", "").startswith("məna yaxınlığı"):
        return f"mənaca yaxındır ({it['ev']}); qrafdakı yol {it.get('via')} üzərindən keçir"
    if it["src"] == "hop2":
        return f"əlaqə {it.get('via')} üzərindən gedir: {center} ↔ {it.get('via')} ↔ {t}"
    if it["src"] == "knn" or not k:
        ev = it.get("ev")
        return "mənaca yaxındır, lakin qrafda birbaşa əlaqə yoxdur" + (f" ({ev})" if ev else "")
    T = {
        ("builds_on", "out"): f"{center} {t} üzərində qurulub", ("builds_on", "in"): f"{t} {center} üzərində qurulub",
        ("prerequisite", "out"): f"{center} mövzusunu anlamaq üçün {t} bilinməlidir", ("prerequisite", "in"): f"{t} öyrənmək üçün {center} bilinməlidir",
        ("part_of", "out"): f"{center} özündə {t} daxil edir", ("part_of", "in"): f"{center} — {t} hissəsidir",
        ("uses", "out"): f"{center} {t} istifadə edir", ("uses", "in"): f"{t} {center} istifadə edir",
        ("invented_by", "out"): f"{center} müəllifi — {t}", ("invented_by", "in"): f"{center} {t} yaradıb",
        ("mentor", "out"): f"{t} — {center} tələbəsidir", ("mentor", "in"): f"{t} — {center} müəllimidir",
        ("coauthor", "out"): f"{t} — həmmüəllifdir", ("coauthor", "in"): f"{t} — həmmüəllifdir",
        ("implemented_in", "out"): f"{center} {t} daxilində həyata keçirilir", ("implemented_in", "in"): f"{t} {center} daxilində həyata keçirilir",
        ("evaluated_on", "out"): f"{center} {t} üzərində yoxlanılır", ("evaluated_on", "in"): f"{center} üzərində {t} yoxlanılır",
        ("taught_in", "out"): f"{center} özündə {t} mövzusunu daxil edir", ("taught_in", "in"): f"{center} {t} daxilində öyrənilir",
        ("milestone_of", "out"): f"{center} — {t} mövzusunun mərhələsidir", ("milestone_of", "in"): f"{t} — {center} mövzusunun mərhələsidir",
        ("note_on", "out"): f"{center} — {t} mövzusu üzrə konspektdir", ("note_on", "in"): f"{t} — {center} mövzusu üzrə konspektdir",
        ("related", "out"): f"{center} {t} ilə əlaqəlidir", ("related", "in"): f"{center} {t} ilə əlaqəlidir",
        ("alternative", "out"): f"{t} — {center} üçün alternativdir", ("alternative", "in"): f"{t} — {center} üçün alternativdir",
        ("for_exam", "out"): f"{t} {center} üzrə imtahana hazırlığa daxildir", ("for_exam", "in"): f"{center} imtahana hazırlayır: {t}",
        ("mentions", "out"): f"{center} {t} qeyd edir", ("mentions", "in"): f"{t} {center} qeyd edir",
        ("semantic", "out"): f"{t} mənaca {center} mövzusuna yaxındır", ("semantic", "in"): f"{t} mənaca {center} mövzusuna yaxındır",
        ("next_lesson", "out"): f"{center} dərsindən sonra {t} gəlir", ("next_lesson", "in"): f"{t} dərsindən sonra {center} gəlir",
        ("sub_link", "out"): f"{center} mövzusunda {t} istifadə olunur", ("sub_link", "in"): f"{t} mövzusunda {center} istifadə olunur",
        ("cross_lesson", "out"): f"{center} və {t} dərslərarası əlaqəlidir", ("cross_lesson", "in"): f"{center} və {t} dərslərarası əlaqəlidir",
        ("contains", "out"): f"{center} özündə {t} daxil edir", ("contains", "in"): f"{t} — {center} dərsinin alt mövzusudur",
    }
    return T.get((k, d)) or T.get((k, "out")) or f"{center} {t} ilə əlaqəlidir"


def _first_formula(fm: str) -> str:
    return re.split(r";\s+", fm or "")[0].strip()


def _facts(meta: dict) -> dict[str, str]:
    return {k: v for k, v in (meta.get("facts") or []) if isinstance(k, str) and isinstance(v, str)}


def _rel_between(a: int, b: int) -> str:
    """a-nın b ilə əlaqəsi — budaqlarla eyni etiketlə (məs. «tələb edir →», «istifadə olunur →»)."""
    with db.pool.connection() as c:
        r = c.execute("SELECT src, kind, label, rlabel FROM relations WHERE (src=%s AND dst=%s) OR (src=%s AND dst=%s) "
                      "ORDER BY (kind='semantic'), weight DESC LIMIT 1", (a, b, b, a)).fetchone()
    if not r:
        return "əlaqəlidir"
    return fanout._verb(r["kind"], "out" if r["src"] == a else "in") or (r["label"] if r["src"] == a else r["rlabel"])


def _bridge_md(plan: dict) -> str:
    ids = plan["mentions"]
    names = data.names(list({*ids, *plan["chain"]}))
    md = ["### 🔗 Əlaqə: " + ", ".join(names.get(i, "?") for i in ids), ""]
    done = []
    for a, b in zip(ids, ids[1:]):
        p = data.shortest_path(a, b)
        if len(p) < 2:
            md.append(f"- **{names.get(a)}** və **{names.get(b)}**: qrafda birbaşa yol yoxdur.")
            continue
        parts = [names.get(p[0], "?")]
        for x, y in zip(p, p[1:]):
            parts.append(f"—({_rel_between(x, y)})→ {names.get(y, '?')}")
        md.append(f"- {' '.join(parts)}  _(addım: {len(p) - 1})_")
        done += p
    mids = [i for i in dict.fromkeys(done) if i not in ids][:3]
    if mids:
        rows = _node_rows(mids)
        md.append("")
        md.append("Əlaqələndirici halqalar: " + "; ".join(f"**{rows[i]['name']}** — {one_sentence(rows[i]['summary'], 110)}" for i in mids if i in rows))
    return "\n".join(md)


# ------------------------------------------------------------------------------------------------ Markdown-ответ
def compose_answer(plan: dict) -> str:
    fan, q = plan["fan"], plan["query"]
    if not fan:
        near = []
        try:
            near = [(i, s) for i, s in vectorstore.search(services.embed_query(q), 3)]
        except Exception:  # noqa: BLE001
            pass
        rows = _node_rows([i for i, _ in near])
        hint = "\n".join(f"- **{rows[i]['name']}** — {one_sentence(rows[i]['summary'], 120)}" for i, _ in near if i in rows)
        return ("Bilik qrafında bu sorğuya uyğun yazı tapılmadı. "
                "Mövzunu, anlayışı və ya alətin adını daha dəqiq yazın." + (f"\n\nMənaca ən yaxın:\n{hint}" if hint else ""))
    node = fan["node"]
    name, meta = node["name"], node["meta"] or {}
    md: list[str] = []
    # --- 1. суть
    md.append(f"### 🎯 Mahiyyət: {name}")
    md.append("")
    md.append(node["summary"].strip())
    if meta.get("details"):
        md += ["", first_sentences(meta["details"], 2, 480)]
    facts = _facts(meta)
    if facts:
        md += ["", *[f"- **{k}:** {v}" for k, v in list(facts.items())[:5]]]
    if len(plan["mentions"]) >= 2:
        md += ["", _bridge_md(plan)]
    # --- 2. 8 веток
    md += ["", "### 🗺 8 mənalı budaq üzrə təhlil", ""]
    for b in fan["branches"]:
        if not b["items"]:
            continue
        main, subs = b["items"][0], b["items"][1:]
        line = f"{b['n']}. **{b['icon']} {b['title']}** — **{main['name']}**"
        if main.get("summary"):
            line += f": {main['summary']}"
        md.append(line)
        md.append(f"   _{main['label']}_ {_why(name, main)}.")
        if subs:
            md.append("   Həmçinin: " + "; ".join(f"{s['name']} _({s['label']})_" for s in subs) + ".")
    # --- 3. формулы и вывод
    md += ["", "### 📐 Düsturlar və praktik nəticə", ""]
    fm = meta.get("formula")
    if fm:
        md += [f"- ${p.strip()}$" for p in re.split(r";\s+", fm) if p.strip()][:4]
    by = {b["key"]: b["items"] for b in fan["branches"]}
    mfm = next((i for i in by.get("math", []) if i.get("formula")), None)
    if mfm and mfm["id"] != node["id"]:
        extra = _node_rows([mfm["id"]]).get(mfm["id"])
        if extra and (extra["meta"] or {}).get("formula"):
            md.append(f"- «Riyaziyyat» budağından ({mfm['name']}): ${_first_formula(extra['meta']['formula'])}$")
    steps = []
    if by.get("foundation"):
        steps.append(f"əsasdan başlayın — {by['foundation'][0]['name']}")
    if by.get("tools"):
        code = facts.get("Kodda") or facts.get("В коде")
        steps.append(f"{by['tools'][0]['name']} ilə həyata keçirin" + (f" (`{code}`)" if code else ""))
    app = by.get("application", [])
    if app:
        steps.append(f"{app[0]['name']} üzərində yoxlayın")
    if by.get("notes"):
        steps.append(f"{by['notes'][0]['name']} qeydi ilə möhkəmləndirin")
    if steps:
        md += ["", f"**Praktik nəticə.** {name}: " + "; ".join(steps) + "."]
    if facts.get("Mənfi cəhətlər") or facts.get("Минусы"):
        md += [f"**Məhdudiyyətlər:** {facts.get('Mənfi cəhətlər') or facts['Минусы']}."]
    st = fan["stats"]
    md += ["", f"_Cavab bilik bazasından yığılıb: 8 budaqdan {st['branches']} · birbaşa əlaqə {st['direct']} · 2 addımla {st['hop2']} · mənaca {st['semantic']}._"]
    return "\n".join(md)


def _chunks(text: str, size: int = 4):
    """Кусочки ответа по несколько слов вместе с пробелами/переводами строк — как токены потока."""
    toks = re.findall(r"\s*\S+", text)
    for i in range(0, len(toks), size):
        yield "".join(toks[i : i + size])


def stream_text(text: str, node: str = "model") -> None:
    sid = "off-" + uuid.uuid4().hex[:12]
    for ch in _chunks(text):
        emit({"type": "token", "id": sid, "node": node, "text": ch})
        time.sleep(0.012)


# ------------------------------------------------------------------------------------------------ ReAct-замена навигатора
class OfflineReact:
    """Интерфейс как у create_agent(...): invoke({"messages": …}, config) -> {"messages": …, "structured_response": …}."""

    def __init__(self, system_prompt: str = "", plan: dict | None = None):
        self.system_prompt = system_prompt
        self.plan = plan

    def bind_plan(self, plan: dict) -> "OfflineReact":
        self.plan = plan
        return self

    def invoke(self, inputs: dict, config=None) -> dict:
        msgs = inputs["messages"]
        q = ""
        for m in reversed(msgs):
            if getattr(m, "type", "") == "human":
                q = m.content if isinstance(m.content, str) else str(m.content)
                break
        ui = ((config or {}).get("configurable") or {}).get("ui") or {}
        plan = self.plan or build_plan(q, ui)
        status("navigator", "synthesize", engine="graph-rag")
        answer = compose_answer(plan)
        stream_text(answer)
        fan = plan["fan"]
        center = plan["center"]
        path = plan["chain"] if len(plan["chain"]) >= 2 else ([center] + [b["items"][0]["id"] for b in fan["branches"] if b["items"]] if fan else [])
        action = GraphActionPayload(
            focused_nodes=list(dict.fromkeys([i for i in [center, *plan["mentions"]] if i is not None])),
            highlighted_path=path[:12],
            suggested_view_mode="network",
            confidence_score=round(min(0.95, 0.4 + 0.07 * (fan["stats"]["branches"] if fan else 0)), 2))
        return {"messages": [*msgs, AIMessage(answer)], "structured_response": action}


# ------------------------------------------------------------------------------------------------ структурные ответы
def _parse_nodes_block(text: str) -> list[dict]:
    out = []
    for m in re.finditer(r"^\s*(?:-\s*)?(?:\[(\d+)\]|id=(\d+))\s*(.+?):\s*(.*)$", text, re.M):
        out.append({"id": int(m.group(1) or m.group(2)), "name": m.group(3).strip(), "summary": m.group(4).strip()})
    return out


def _route(sys_t: str, usr: str) -> Route:
    from .supervisor import heuristic_route          # локально: supervisor сам импортирует модуль навигатора
    return heuristic_route(usr)


def _grade(sys_t: str, usr: str) -> GradeResult:
    q = re.search(r"Sual:\s*(.+?)\n\nTapılanlar:", usr, re.S)
    qs = stems(q.group(1)) if q else set()
    rows = _parse_nodes_block(usr.split("Tapılanlar:", 1)[-1])
    rel = [r["id"] for i, r in enumerate(rows) if (qs & stems(f"{r['name']} {r['summary']}")) or i < 4]
    hit = sum(1 for r in rows if qs & stems(f"{r['name']} {r['summary']}"))
    score = min(1.0, 0.5 + 0.12 * hit) if rows else 0.0
    return GradeResult(relevant_ids=rel, score=round(score, 2), missing="" if score >= 0.6 else "əlaqəli anlayışlar lazımdır")


def _rewrite(sys_t: str, usr: str):
    from .navigator import Rewrite
    q = re.search(r"İlkin sual:\s*(.+?)\nƏvvəlki", usr, re.S)
    words = re.findall(r"[A-Za-zА-Яа-яЁёƏəİıÖöÜüŞşÇçĞğ0-9\-+#]+", q.group(1) if q else usr)
    core = [w for w in words if _n(w) not in _STOP]
    return Rewrite(query=" ".join(core) or (q.group(1) if q else usr))


_TOPIC_RE = re.compile(r"(?:konspekt\w*|qeyd\w*|kart\w*|yazı\w*|конспект|заметк\w*|карточк\w*|запис\w*)\s+(?:haqqında|barədə|mövzusunda|üçün|про|о|об|по|на тему|для)\s+(.+?)(?:\s+(?:və|и)\s+(?:yoxla|təsdiq|göstər|əlavə|провер|одобр|покаж|добав)\w*.*|[.?!]|$)", re.I | re.S)
_TOPIC2_RE = re.compile(r"(?:haqqında|barədə|mövzusunda|про|о|об|на тему)\s+(.+?)(?:\s+(?:və|и)\s+(?:yoxla|təsdiq|göstər|əlavə|провер|одобр|покаж|добав)\w*.*|[.?!]|$)", re.I | re.S)


def _topic_of(text: str) -> str:
    t = text.strip()
    m = _TOPIC_RE.search(t) or _TOPIC2_RE.search(t)
    topic = (m.group(1) if m else t).strip(" \"'«»")
    return topic[:80] or t[:80]


def _proposal(sys_t: str, usr: str) -> Proposal:
    """İstifadəçi mətnindən «xəyali» qovşaq: mövzu + bazanın real qovşaqlarına söykənmə. Approve-a qədər heç nə yazılmır."""
    text = usr.strip()
    short = len(text) < 280
    topic = _topic_of(text) if short else None
    q = re.sub(r"(?<=[a-zа-яё])(?=[A-ZА-ЯЁ])", " ", topic or text[:600])         # GraphRAG -> «Graph RAG»: так находятся RAG и графы
    floor = max(services.min_similarity() * 1.5, 0.2)
    by_id: dict[int, dict] = {}
    for i, n in _node_rows(find_mentions(q)).items():
        by_id[i] = {"id": i, "type": n["type"], "name": n["name"], "summary": n["summary"], "score": 1.0}
    for h in data.search_nodes(q, 8):
        if (h["score"] or 0) >= floor:
            by_id.setdefault(h["id"], h)
    hits = sorted(by_id.values(), key=lambda h: -(h["score"] or 0))
    related = [h for h in hits if h["type"] != "note"][:4] or hits[:4]
    ents: list[ProposedEntity] = []
    rels: list[ProposedRelation] = []
    exact = data.find_by_name(topic) if topic else None
    if short:
        parts = [f"{h['name']} — {one_sentence(h['summary'], 150).rstrip('.')}" for h in related[:3]]
        body = (f"«{topic}» mövzusu üzrə konspekt. " +
                ("Bazadan dayaq anlayışlar: " + "; ".join(parts) + ". " if parts else "Bazada yaxın yazı hələ yoxdur. ") +
                "Qonşu qovşaqlarla əlaqələr avtomatik qoyulub: saxlamazdan əvvəl yoxlayın və düzəldin.")
        title = f"Konspekt · {topic}"
        ents.append(ProposedEntity(name=title, type="note", summary=body[:1400],
                                   meta={"kind": "konspekt", "points": [p for p in parts]}))
        if not exact:
            seed = related[0] if related else None
            ents.append(ProposedEntity(
                name=topic, type="concept",
                summary=(f"{topic} — bazada hələ ayrıca qovşaq kimi tərtib olunmayan mövzudur. "
                         + (f"Ona ən yaxını {seed['name']}: {one_sentence(seed['summary'], 160)}" if seed else ""))[:600]))
            rels.append(ProposedRelation(src=title, dst=topic, kind="note_on"))
            for h in related[:2]:
                rels.append(ProposedRelation(src=topic, dst=h["name"], kind="related"))
        else:
            rels.append(ProposedRelation(src=title, dst=topic, kind="note_on"))
        for h in related[:3]:
            if h["name"] != topic:
                rels.append(ProposedRelation(src=title, dst=h["name"], kind="note_on"))
        return Proposal(entities=ents, relations=rels)
    # uzun mətn: konspekt + bazada olmayan terminlər
    sentences = re.split(r"(?<=[.!?])\s+", text)
    title = "Konspekt · " + re.sub(r"\s+", " ", sentences[0])[:60].rstrip(" .,;:")
    ents.append(ProposedEntity(name=title, type="note", summary=" ".join(sentences[:3])[:1400],
                               meta={"kind": "konspekt", "points": [s[:160] for s in sentences[:6]]}))
    known = {_n(h["name"]) for h in hits}
    terms = []
    for m in re.finditer(r"\b([A-Z][A-Za-z0-9]{2,}(?:[ -][A-Z][A-Za-z0-9]+)*|[А-ЯЁƏİÖÜŞÇĞ][а-яёəıöüşçğ]{3,}(?:\s[А-ЯЁƏİÖÜŞÇĞ][а-яёəıöüşçğ]+)?)\b", text):
        t = m.group(1)
        if _n(t) not in known and t not in terms and data.find_by_name(t) is None:
            terms.append(t)
    for t in terms[:3]:
        ctx = next((s for s in sentences if t in s), "")
        ents.append(ProposedEntity(name=t, type="concept", summary=ctx[:500] or f"Əlavə olunmuş mətndən termin: {t}."))
        rels.append(ProposedRelation(src=title, dst=t, kind="note_on"))
    for h in related[:3]:
        rels.append(ProposedRelation(src=title, dst=h["name"], kind="note_on"))
    return Proposal(entities=ents, relations=rels)


def _exam_question(sys_t: str, usr: str) -> ExamQuestion:
    nodes = _parse_nodes_block(usr.split("Yazılar:", 1)[-1].split("Artıq soruşulub:")[0])
    asked = [l for l in usr.split("Artıq soruşulub:", 1)[-1].splitlines() if l.strip().startswith("-") and len(l.strip()) > 2]
    if not nodes:
        raise ValueError("sual üçün yazı yoxdur")
    node = nodes[len(asked) % len(nodes)]
    row = _node_rows([node["id"]]).get(node["id"], {"meta": {}, "summary": node["summary"], "type": "concept", "name": node["name"]})
    meta = row.get("meta") or {}
    facts = _facts(meta)
    name = node["name"]
    pts: list[str] = [one_sentence(row["summary"], 160)]
    k = len(asked) % 3
    if k == 0:
        q = f"«{name}» nədir və hansı məsələni həll edir? Öz sözlərinizlə izah edin."
        if facts.get("Məsələ") or facts.get("Задача"):
            pts.append(f"məsələ: {facts.get('Məsələ') or facts['Задача']}")
        if meta.get("details"):
            pts.append(one_sentence(meta["details"], 160))
    elif k == 1:
        other = None
        try:
            nb = [n for n in data.neighborhood(node["id"], 1)["nodes"] if n["id"] != node["id"] and n["type"] == row["type"]]
            other = nb[0] if nb else None
        except Exception:  # noqa: BLE001
            pass
        if other:
            q = f"«{name}» «{other['name']}» ilə nə ilə fərqlənir və hər yanaşmanı nə vaxt seçərdiniz?"
            pts.append(f"{other['name']}: {one_sentence(other['summary'], 130)}")
        else:
            q = f"«{name}» hansı hallarda tətbiq olunur və seçimi alternativlərdən nə ilə üstündür?"
        if facts.get("Üstünlüklər") or facts.get("Плюсы"):
            pts.append(f"üstünlüklər: {facts.get('Üstünlüklər') or facts['Плюсы']}")
        if facts.get("Mənfi cəhətlər") or facts.get("Минусы"):
            pts.append(f"mənfi cəhətlər: {facts.get('Mənfi cəhətlər') or facts['Минусы']}")
    else:
        q = f"«{name}» məhdudiyyətlərini sadalayın və onlara məhəl qoyulmasa nə baş verəcəyini izah edin."
        if facts.get("Mənfi cəhətlər") or facts.get("Минусы"):
            pts.append(f"məhdudiyyətlər: {facts.get('Mənfi cəhətlər') or facts['Минусы']}")
        if meta.get("details"):
            pts.append(one_sentence(meta["details"], 170))
    if len(pts) < 3 and meta.get("formula"):
        pts.append("düstur: " + _first_formula(meta["formula"]))
    pts = [p.replace(";", ",") for p in pts if p.strip()][:5]
    return ExamQuestion(question=q, target_node_ids=[node["id"]], expected_points=pts)


def _exam_grade(sys_t: str, usr: str) -> ExamGrade:
    exp = re.search(r"Etalon tezislər:\s*(.+?)\n\nQovşaqlar:", usr, re.S)
    points = [p.strip() for p in (exp.group(1) if exp else "").split("; ") if p.strip()]
    ans = usr.split("Tələbənin cavabı:", 1)[-1].strip()
    nodes = _parse_nodes_block(usr.split("Qovşaqlar:", 1)[-1].split("Tələbənin cavabı:")[0])
    a = stems(ans)
    words = len(re.findall(r"\w+", ans))
    covered, missed, cov_sum = [], [], 0.0
    for p in points:
        ps = stems(re.sub(r"^[^:]{2,20}:\s*", "", p))
        share = len(ps & a) / len(ps) if ps else 0.0
        cov_sum += min(1.0, share / 0.5)
        (covered if share >= 0.4 else missed).append(p)
    cov = cov_sum / len(points) if points else 0.0
    score = 1 if words < 3 else max(1, min(10, round(1 + 9 * (0.75 * cov + 0.25 * min(1.0, words / 25)))))
    mastered, review = [], []
    for n in nodes:
        named = bool(stems(n["name"]) & a)
        own = stems(n["summary"])
        (mastered if score >= 6 and (named or (own and len(own & a) / len(own) >= 0.2)) else review).append(n["id"])
    if score >= 6 and not mastered and nodes:
        mastered = [nodes[0]["id"]]
        review = [n["id"] for n in nodes[1:]]
    fb = []
    if words < 3:
        fb.append("Cavab boşdur və ya çox qısadır — öz sözlərinizlə izah etməyə çalışın.")
    else:
        if covered:
            fb.append("Düzgün qeyd olunub: " + "; ".join(_cut(re.sub(r"^[^:]{2,20}:\s*", "", p), 90) for p in covered[:2]) + ".")
        if missed:
            fb.append("Buraxılıb: " + "; ".join(_cut(re.sub(r"^[^:]{2,20}:\s*", "", p), 90) for p in missed[:2]) + ".")
        if not covered and not missed:
            fb.append("Etalon tezislər olmadı, qiymət cavabın həcminə görədir.")
    if review:
        names = [n["name"] for n in nodes if n["id"] in review]
        fb.append("Təkrar edin: " + ", ".join(names[:3]) + ".")
    return ExamGrade(score=int(score), mastered_node_ids=mastered, review_node_ids=review, feedback=" ".join(fb)[:600])


def _judge(sys_t: str, usr: str) -> JudgeReport:
    q = (re.search(r"Sual:\s*(.+?)\n\nCavab verənə", usr, re.S) or [None, ""])[1]
    block = usr.split("Cavab verənə əlçatan qraf qovşaqları:", 1)[-1].split("\n\nCavab:", 1)[0]
    ans = usr.split("\n\nCavab:\n", 1)[-1]
    ids = [int(i) for i in re.findall(r"id=(\d+)", block)]
    full = " ".join(f"{n['name']} {n['summary']} {(n.get('meta') or {}).get('details', '')} "
                    f"{' '.join(f'{k} {v}' for k, v in (n.get('meta') or {}).get('facts', []) if isinstance(v, str))} "
                    f"{(n.get('meta') or {}).get('formula', '')}" for n in data.get_nodes(ids))
    base, a_st = stems(full + " " + q), stems(re.sub(r"_Cavab bilik bazasından.*", "", ans))
    ground = len(a_st & base) / len(a_st) if a_st else 0.0
    qs = stems(q)
    rel = (len(qs & a_st) / len(qs)) if qs else 0.7
    branches = len(re.findall(r"^\s*[1-8]\.\s+\*\*", ans, re.M))
    path = min(1.0, branches / 8) if branches else min(1.0, 0.3 + 0.1 * len(ids))
    loose = []
    for s in re.split(r"(?<=[.!?])\s+", re.sub(r"[#*_`$|]", "", ans))[:40]:
        ss = stems(s)
        if len(ss) >= 6 and len(ss & base) / len(ss) < 0.35:
            loose.append(s.strip()[:120])
    return JudgeReport(groundedness=round(min(1.0, ground), 2), answer_relevance=round(min(1.0, 0.35 + rel * 0.65), 2),
                       path_completeness=round(path, 2), unsupported_claims=loose[:3],
                       rationale=f"Daxili hakim: cavabdakı sözlərin {int(round(ground * 100))}%-i qraf qovşaqlarının təsvirində tapıldı; "
                                 f"təhlildəki budaqlar: 8-dən {branches or '—'}.")


def _cheatsheet(sys_t: str, usr: str) -> str:
    nodes = _parse_nodes_block(usr)
    rows = _node_rows([n["id"] for n in nodes])
    out, ids = [], set(rows)
    for n in nodes[:12]:
        r = rows.get(n["id"])
        if not r:
            continue
        meta = r["meta"] or {}
        line = f"• {r['name']} — {one_sentence(r['summary'], 150)}"
        fm = meta.get("formula")
        if fm:
            line += f" {'Kodda' if r['type'] == 'tool' else 'Düstur'}: {_first_formula(fm)}."
        out.append(line)
    links = []
    try:
        with db.pool.connection() as c:
            rel = c.execute("SELECT src, dst, label FROM relations WHERE src = ANY(%(i)s) AND dst = ANY(%(i)s) ORDER BY weight DESC LIMIT 6",
                            {"i": list(ids)}).fetchall()
        links = [f"{rows[x['src']]['name']} → {rows[x['dst']]['name']} ({x['label']})" for x in rel]
    except Exception:  # noqa: BLE001
        pass
    out.append("Əlaqələr: " + ("; ".join(links) if links else "—"))
    return "\n".join(out)


class _Structured:
    def __init__(self, handler):
        self.handler = handler

    def invoke(self, msgs, *a, **k):
        s, u = _split_msgs(msgs)
        return self.handler(s, u)


class OfflineLLM:
    """Чат-модель «из базы»: те же вызовы, что у настоящей LLM, но ответы строятся по графу знаний."""
    is_offline = True

    def with_structured_output(self, schema, **kw):
        name = getattr(schema, "__name__", str(schema))
        h = {"Route": _route, "GradeResult": _grade, "Rewrite": _rewrite, "Proposal": _proposal,
             "ExamQuestion": _exam_question, "ExamGrade": _exam_grade, "JudgeReport": _judge}.get(name)
        if h is None:
            raise LLMUnavailable(f"daxili mühərrik {name} sxemini bilmir")
        return _Structured(h)

    def invoke(self, msgs, *a, **k):
        s, u = _split_msgs(msgs)
        return AIMessage(_cheatsheet(s, u) if ("şpargalka" in _n(s) or "шпаргалк" in _n(s)) else one_sentence(u, 300))


# ------------------------------------------------------------------------------------------------ гибрид
_offline = OfflineLLM()
_notified: set[str] = set()


def _strict(e: Exception, provider: str | None = None) -> None:
    """Ключ/квота/лимит у выбранного ИИ — не прячем за встроенным движком: пусть пользователь решит (переключить ИИ или ответ из БД)."""
    ae = classify(e, provider)
    if ae is not None:
        raise ae


def _fell_back(why: Exception) -> None:
    msg = f"{type(why).__name__}: {str(why).splitlines()[0][:140] if str(why) else ''}"
    log.warning("LLM əlçatmazdır, daxili mühərrik cavab verir: %s", msg)
    if msg not in _notified:
        _notified.add(msg)
        emit({"type": "engine", "mode": "offline", "reason": msg})


class HybridLLM:
    """Настоящая модель, а при любом сбое (нет ключа/сети, отказ API) — встроенный движок. Контекст ошибки не теряется: см. лог."""
    is_offline = False

    def __init__(self, provider: str):
        self.provider = provider
        self._real = None
        self._err: Exception | None = None

    @property
    def real(self):
        if self._real is None and self._err is None:
            try:
                self._real = get_llm(self.provider)
            except AIError:
                raise
            except Exception as e:  # noqa: BLE001
                self._err = e
        return self._real

    def with_structured_output(self, schema, **kw):
        off = _offline.with_structured_output(schema)
        outer = self

        class S:
            def invoke(self, msgs, *a, **k):
                if outer.real is None:
                    return off.invoke(msgs)
                try:
                    return outer.real.with_structured_output(schema, **kw).invoke(msgs, *a, **k)
                except Exception as e:  # noqa: BLE001
                    _strict(e, outer.provider)
                    _fell_back(e)
                    return off.invoke(msgs)
        return S()

    def invoke(self, msgs, *a, **k):
        if self.real is None:
            return _offline.invoke(msgs)
        try:
            return self.real.invoke(msgs, *a, **k)
        except Exception as e:  # noqa: BLE001
            _strict(e, self.provider)
            _fell_back(e)
            return _offline.invoke(msgs)


def hybrid_llm(provider: str):
    return _offline if provider == "offline" else HybridLLM(provider)


class FallbackAgent:
    """Настоящий ReAct-агент; при сбое — OfflineReact с тем же планом ответа."""

    def __init__(self, primary, system_prompt: str):
        self.primary = primary
        self.offline = OfflineReact(system_prompt)

    def bind_plan(self, plan):
        self.offline.bind_plan(plan)
        return self

    def invoke(self, inputs, config=None):
        try:
            return self.primary.invoke(inputs, config)
        except Exception as e:  # noqa: BLE001 — GraphInterrupt сюда не попадает: пауз внутри ReAct-агента нет
            _strict(e)
            _fell_back(e)
            return self.offline.invoke(inputs, config)
