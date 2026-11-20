"""Добавление записи с ИИ на LangGraph, с паузой на подтверждение человеком.

    draft ──► find_similar ──► propose ──► review ──(отказ)──► END
                                              │  ▲
                                   interrupt: │  │ resume (решение пользователя)
                                              ▼  │
                                           commit ──► END

* draft         — LLM пишет описание (summary) и, если тип не задан, выбирает тип записи.
* find_similar  — ближайшие по смыслу записи (тем же эмбеддером, что и поиск) + пометка возможных дублей.
* propose       — LLM предлагает связи новой записи с найденными соседями. Выбирать можно ТОЛЬКО из соседей
                  и из видов связей domain.json: всё остальное код отбрасывает.
* review        — граф останавливается (interrupt) и отдаёт черновик. Ничего не пишется в базу.
* commit        — после подтверждения создаёт запись и выбранные связи через services.create_entity / create_relation.

Состояние хранится в памяти процесса (InMemorySaver): после перезапуска сервера незавершённые черновики пропадают —
для интерактивного «черновика на пару минут» этого достаточно.
"""
from __future__ import annotations

import logging
import threading
import uuid
from collections import deque
from typing import TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field

from . import db, services, vectorstore
from .llm import get_llm, resolve_provider

log = logging.getLogger("vectmap.entity_graph")

NEIGHBORS = 12          # сколько ближайших записей смотрим
DUP_SIMILARITY = 0.85   # от этого сходства запись считается возможным дублем
MAX_PROPOSALS = 6
MAX_THREADS = 100       # сколько черновиков держим в памяти


class LLMFailed(RuntimeError):
    """LLM настроена, но не смогла написать черновик (сеть, лимиты, неверный ответ)."""


class Draft(BaseModel):
    type: str = Field(description="Ключ типа записи из списка")
    summary: str = Field(description="Yazının təsviri, Azərbaycan dilində 2–4 cümlə, yalnız yoxlanıla bilən faktlar")


class Rel(BaseModel):
    other_id: int = Field(description="id записи из списка соседей")
    kind: str = Field(description="Ключ вида связи из списка")
    direction: str = Field(description="out — связь идёт ОТ новой записи к соседу, in — ОТ соседа к новой записи")


class Proposals(BaseModel):
    items: list[Rel] = Field(default_factory=list)


class State(TypedDict, total=False):
    name: str
    type: str | None
    hint: str
    provider: str
    draft: dict                 # {"type", "summary"}
    neighbors: list[dict]       # ближайшие записи
    duplicates: list[dict]
    proposals: list[dict]
    decision: dict              # ответ пользователя при возобновлении
    result: dict
    trace: list[str]


def _note(state: State, msg: str) -> list[str]:
    return [*state.get("trace", []), msg]


def _domain_brief() -> str:
    types = "\n".join(f"- {k}: {v['label']}" for k, v in services.DOMAIN["types"].items())
    return f"Bazanın mövzusu: {services.DOMAIN['subtitle']}\nYazı tipləri:\n{types}"


def _kinds_brief() -> str:
    # label — кем приходится СОСЕД записи-источнику; rlabel — наоборот
    return "\n".join(
        f"- {k}: əlaqə A-dan B-yə gedirsə, B — A üçün «{v['label']}», A isə B üçün «{v['rlabel']}»"
        for k, v in services.DOMAIN["kinds"].items()
    )


# ---------- доступ к базе (отдельно, чтобы подменять в тестах) ----------
def fetch_neighbors(text: str, k: int = NEIGHBORS) -> list[dict]:
    """Ближайшие записи к тексту: [{id,type,name,summary,score}], только выше порога шума."""
    hits = [(i, s) for i, s in vectorstore.search(services.embed_query(text), k) if s >= services.min_similarity()]
    if not hits:
        return []
    with db.pool.connection() as c:
        rows = {r["id"]: r for r in c.execute(
            "SELECT id, type, name, summary FROM entities WHERE id = ANY(%s)", ([i for i, _ in hits],)).fetchall()}
    return [{**rows[i], "score": round(s, 4)} for i, s in hits if i in rows]


def _is_duplicate(name: str, type_: str, n: dict) -> bool:
    same_name = n["name"].strip().casefold() == name.strip().casefold()
    return (same_name and n["type"] == type_) or n["score"] >= DUP_SIMILARITY


def build_graph(llm_factory=get_llm, fetch=None, checkpointer=None):
    """llm_factory(provider) -> chat-модель; fetch(text) -> соседи. Параметры нужны для тестов."""
    fetch = fetch or fetch_neighbors

    def draft(state: State) -> State:
        want = state.get("type")
        try:
            llm = llm_factory(state["provider"]).with_structured_output(Draft)
            d: Draft = llm.invoke([
                ("system",
                 "Sən qraf bilik bazasını aparmağa kömək edirsən. Yeni yazının təsvirini yaz: Azərbaycan dilində 2–4 cümlə, "
                 "yalnız əmin olduğun şeyləri; il, ad və rəqəm uydurma. "
                 + (f"Yazı tipi artıq seçilib: {want}. " if want else "Uyğun yazı tipini seç, açarlar siyahısından dəqiq biri. ")
                 + "\n\n" + _domain_brief()),
                ("user", f"Ad: {state['name']}\nİstifadəçi ipucu: {state.get('hint') or '—'}"),
            ])
        except Exception as e:
            # LLMUnavailable (нет ключа/пакета) пробрасывается как есть — это 503, а не сбой модели
            from .llm import LLMUnavailable
            if isinstance(e, LLMUnavailable):
                raise
            raise LLMFailed(f"{type(e).__name__}: {e}") from e
        type_ = want if want in services.DOMAIN["types"] else d.type
        if type_ not in services.DOMAIN["types"]:
            raise LLMFailed(f"Model naməlum tip seçdi: {d.type!r}")
        summary = d.summary.strip()[:4000]
        return {"draft": {"type": type_, "summary": summary}, "trace": _note(state, f"qaralama: tip {type_}, {len(summary)} simvol")}

    def find_similar(state: State) -> State:
        dr = state["draft"]
        neighbors = fetch(services.entity_text(state["name"], dr["summary"]))
        dups = [n for n in neighbors if _is_duplicate(state["name"], dr["type"], n)]
        return {"neighbors": neighbors, "duplicates": dups,
                "trace": _note(state, f"oxşarların axtarışı: qonşu {len(neighbors)}, mümkün dublikat {len(dups)}")}

    def propose(state: State) -> State:
        neighbors = state.get("neighbors", [])
        if not neighbors:
            return {"proposals": [], "trace": _note(state, "təklif: qonşu yoxdur, əlaqə təklif olunmur")}
        listing = "\n".join(f"- id={n['id']} [{n['type']}] {n['name']}: {n['summary'][:160]}" for n in neighbors)
        try:
            llm = llm_factory(state["provider"]).with_structured_output(Proposals)
            out: Proposals = llm.invoke([
                ("system",
                 "YENİ yazının mövcud yazılarla əlaqələrini təklif et. Yalnız qonşular siyahısından id və yalnız siyahıdakı əlaqə növü "
                 f"açarlarını seç; ən əminlərindən {MAX_PROPOSALS}-dən çox olmasın. Əmin əlaqə yoxdursa — "
                 "boş siyahı qaytar. direction: out — əlaqə yeni yazıdan qonşuya, in — qonşudan yeni yazıya gedir.\n\n"
                 "Əlaqə növləri:\n" + _kinds_brief()),
                ("user", f"Yeni yazı: [{state['draft']['type']}] {state['name']}: {state['draft']['summary']}\n\n"
                         f"Qonşular:\n{listing}"),
            ])
            items = out.items
        except Exception as e:   # связи — приятное дополнение: без них запись всё равно можно создать
            log.warning("propose: LLM не ответила (%s)", e)
            return {"proposals": [], "trace": _note(state, f"təklif: LLM cavab vermədi ({type(e).__name__}), əlaqə yoxdur")}

        by_id = {n["id"]: n for n in neighbors}
        seen, clean = set(), []
        for r in items:
            key = (r.other_id, r.kind, r.direction)
            if (r.other_id not in by_id or r.kind not in services.DOMAIN["kinds"]
                    or r.direction not in ("out", "in") or key in seen):
                continue
            seen.add(key)
            n = by_id[r.other_id]
            k = services.DOMAIN["kinds"][r.kind]
            clean.append({"other_id": n["id"], "other_name": n["name"], "other_type": n["type"], "kind": r.kind,
                          "direction": r.direction,
                          "label": k["label"] if r.direction == "out" else k["rlabel"]})
            if len(clean) >= MAX_PROPOSALS:
                break
        return {"proposals": clean, "trace": _note(state, f"təklif: {len(items)} əlaqədən {len(clean)} təklif olundu")}

    def review(state: State) -> State:
        # Узел без побочных эффектов: при возобновлении он выполняется заново с самого начала.
        decision = interrupt({
            "name": state["name"], "draft": state["draft"],
            "duplicates": state.get("duplicates", []), "proposals": state.get("proposals", []),
        })
        return {"decision": decision or {}, "trace": _note(state, "yoxlama: qərar alındı")}

    def after_review(state: State) -> str:
        return "commit" if state.get("decision", {}).get("approve") else END

    def commit(state: State) -> State:
        dec = state["decision"]
        dr = state["draft"]
        type_ = dec.get("type") or dr["type"]
        if type_ not in services.DOMAIN["types"]:
            raise ValueError(f"Naməlum tip: {type_}")
        summary = dec.get("summary") if dec.get("summary") is not None else dr["summary"]
        props = state.get("proposals", [])
        picked = dec.get("relations")
        chosen = props if picked is None else [props[i] for i in picked if 0 <= i < len(props)]
        new_id = services.create_entity(type_, state["name"], summary, {"ai_draft": True})
        rel_ids = []
        for p in chosen:
            src, dst = (new_id, p["other_id"]) if p["direction"] == "out" else (p["other_id"], new_id)
            rid = services.create_relation(src, dst, p["kind"])
            rel_ids.append({"id": rid, "other_id": p["other_id"], "kind": p["kind"], "direction": p["direction"]})
        return {"result": {"created_id": new_id, "relations": rel_ids},
                "trace": _note(state, f"təsdiq: yazı {new_id}, əlaqə {len([r for r in rel_ids if r['id']])}")}

    g = StateGraph(State)
    g.add_node("draft", draft)
    g.add_node("find_similar", find_similar)
    g.add_node("propose", propose)
    g.add_node("review", review)
    g.add_node("commit", commit)
    g.add_edge(START, "draft")
    g.add_edge("draft", "find_similar")
    g.add_edge("find_similar", "propose")
    g.add_edge("propose", "review")
    g.add_conditional_edges("review", after_review, {"commit": "commit", END: END})
    g.add_edge("commit", END)
    return g.compile(checkpointer=checkpointer or InMemorySaver())


# ---------- публичный интерфейс для API ----------
class UnknownThread(KeyError):
    pass


class AlreadyFinished(RuntimeError):
    pass


_graph = None
_lock = threading.Lock()
_threads: deque[str] = deque()


def _get_graph():
    global _graph
    with _lock:
        if _graph is None:
            _graph = build_graph()
        return _graph


def _pending(graph, config) -> dict | None:
    snap = graph.get_state(config)
    for t in snap.tasks:
        for it in t.interrupts:
            return it.value
    return None


def start(name: str, type_: str | None = None, hint: str = "", provider: str | None = None) -> dict:
    """Запустить граф до паузы. Возвращает черновик, возможные дубли и предложенные связи."""
    prov = resolve_provider(provider)
    get_llm(prov)  # быстрый отказ с понятным текстом, если нет ключа/пакета
    graph = _get_graph()
    thread_id = uuid.uuid4().hex
    config = {"configurable": {"thread_id": thread_id}}
    with _lock:
        _threads.append(thread_id)
        while len(_threads) > MAX_THREADS:
            graph.checkpointer.delete_thread(_threads.popleft())
    graph.invoke({"name": name.strip(), "type": type_, "hint": hint, "provider": prov, "trace": []}, config)
    payload = _pending(graph, config)
    snap = graph.get_state(config)
    return {"thread_id": thread_id, "provider": prov, **(payload or {}), "trace": snap.values.get("trace", [])}


def finish(thread_id: str, approve: bool = True, summary: str | None = None, type_: str | None = None,
           relations: list[int] | None = None) -> dict:
    """Возобновить граф с решением пользователя. approve=False — отказ, в базу ничего не пишется."""
    graph = _get_graph()
    config = {"configurable": {"thread_id": thread_id}}
    snap = graph.get_state(config)
    if not snap.values:
        raise UnknownThread(thread_id)
    if _pending(graph, config) is None:
        raise AlreadyFinished(thread_id)
    final = graph.invoke(Command(resume={"approve": approve, "summary": summary, "type": type_, "relations": relations}), config)
    graph.checkpointer.delete_thread(thread_id)
    with _lock:
        if thread_id in _threads:
            _threads.remove(thread_id)
    if not approve:
        return {"cancelled": True, "created_id": None, "relations": []}
    return {"cancelled": False, **final["result"]}
