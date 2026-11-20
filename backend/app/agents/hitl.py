"""Human-in-the-Loop (Урок #32): общая пара узлов review → commit для Curator и Examiner (шпаргалки).

review ничего не пишет и только ставит граф на паузу (interrupt): при возобновлении узел выполняется заново с начала,
поэтому побочные эффекты допустимы только в commit. На 3D-сцене пауза выглядит как «призрачный узел» и карточка
[Approve / Edit / Reject]; граф продолжится после ответа пользователя (Command(resume=...)).
"""
from __future__ import annotations

import logging

from langchain_core.messages import AIMessage
from langgraph.types import interrupt

from .. import services
from . import data
from .events import emit, status
from .state import AgentState

log = logging.getLogger("vectmap.agents.hitl")


def review_node(state: AgentState) -> dict:
    prop = state.get("proposal") or {}
    status("hitl", "waiting_approval")
    decision = interrupt({"type": "approval", "title": prop.get("title", "Yeni yazı"), "proposal": prop})
    if not isinstance(decision, dict):
        decision = {"decision": "approve" if decision else "reject"}
    return {"decision": decision}


def after_review(state: AgentState) -> str:
    return "commit" if (state.get("decision") or {}).get("decision") in ("approve", "edit") else "rejected"


def rejected_node(state: AgentState) -> dict:
    emit({"type": "rejected"})
    return {"messages": [AIMessage("Yaxşı, bazaya heç nə əlavə etmirəm.")], "result": {"created": [], "relations": 0}}


def prop_meta_lens(prop: dict, name: str):
    for e in prop.get("entities", []):
        if (e.get("name") or "").strip() == name:
            return (e.get("meta") or {}).get("lens")
    return None


def commit_node(state: AgentState, config=None) -> dict:
    """Единственное место записи в БД: создаёт сущности (с эмбеддингами) и связи через services."""
    dec = state.get("decision") or {}
    prop = dec["proposal"] if dec.get("decision") == "edit" and dec.get("proposal") else state.get("proposal") or {}
    ids: dict[str, int] = {}
    created, skipped = [], []
    for e in prop.get("entities", []):
        name = (e.get("name") or "").strip()
        if not name or e.get("type") not in services.DOMAIN["types"]:
            continue
        if e.get("duplicate_of") and not e.get("keep_duplicate"):
            ids[name.casefold()] = e["duplicate_of"]
            skipped.append(name)
            continue
        meta = {"ai_draft": True, **(e.get("meta") or {})}
        nid = services.create_entity(e["type"], name, e.get("summary", ""), meta)
        ids[name.casefold()] = nid
        created.append({"id": nid, "name": name, "type": e["type"]})
    n_rel = 0
    edges: list[dict] = []

    def resolve(ref):
        if isinstance(ref, int):
            return ref
        key = str(ref).strip().casefold()
        return ids.get(key) or data.find_by_name(str(ref))

    for r in prop.get("relations", []):
        a, b = resolve(r.get("src")), resolve(r.get("dst"))
        if a and b and a != b and r.get("kind") in services.DOMAIN["kinds"]:
            if services.create_relation(a, b, r["kind"]) is not None:
                n_rel += 1
                k = services.DOMAIN["kinds"][r["kind"]]
                edges.append({"a": a, "b": b, "kind": r["kind"], "label": k["label"], "rlabel": k["rlabel"]})
    # дельта для фронтенда: полные данные новых узлов и рёбер, чтобы карта обновилась без F5
    for c in created:
        c["deg"] = sum(1 for ed in edges if c["id"] in (ed["a"], ed["b"]))
        c["lens"] = (prop_meta_lens(prop, c["name"]))
    emit({"type": "committed", "created": created, "relations": n_rel, "edges": edges})
    msg = f"Əlavə olunan yazılar: {len(created)}, əlaqələr: {n_rel}." + (f" Dublikatlar buraxıldı: {', '.join(skipped)}." if skipped else "")
    return {"messages": [AIMessage(msg)], "result": {"created": created, "relations": n_rel, "skipped": skipped}}
