"""Curator (Архивариус): сырой конспект/статья → сущности и связи → HITL → запись в граф (уроки #32, #33).

    extract ─► dedupe ─► review (interrupt) ─┬─ approve / edit ─► commit ─► END
                                             └─ reject ─► rejected ─► END
"""
from __future__ import annotations

import logging

from langchain_core.messages import AIMessage
from langgraph.graph import END, START, StateGraph

from .. import services
from . import data
from .common import domain_brief, last_user_text, provider_of
from .events import status
from .hitl import after_review, commit_node, rejected_node, review_node
from .schemas import Proposal
from .settings import settings
from .state import AgentState

log = logging.getLogger("vectmap.agents.curator")
MAX_ENTITIES = 8


def sanitize(p: Proposal) -> dict:
    """Код — последний рубеж: типы и виды связей только из domain.json, без пустых и повторных имён."""
    seen, ents = set(), []
    for e in p.entities:
        name = e.name.strip()
        if name and e.type in services.DOMAIN["types"] and name.casefold() not in seen:
            seen.add(name.casefold())
            ents.append({"name": name[:200], "type": e.type, "summary": e.summary.strip()[:1500], "meta": {}})
        if len(ents) >= MAX_ENTITIES:
            break
    rels = [{"src": r.src.strip(), "dst": r.dst.strip(), "kind": r.kind} for r in p.relations
            if r.kind in services.DOMAIN["kinds"] and r.src.strip() and r.dst.strip() and r.src.strip() != r.dst.strip()]
    return {"entities": ents, "relations": rels}


def build(llm_factory):
    def extract(state: AgentState, config) -> dict:
        status("curator", "extract")
        ui = state.get("ui") or {}
        text = (ui.get("text") or last_user_text(state)).strip()
        try:
            out: Proposal = llm_factory(provider_of(config)).with_structured_output(Proposal).invoke([
                ("system",
                 f"Sən qraf bilik bazasının Arxivçisisən. İstifadəçi mətnindən ən vacib {MAX_ENTITIES}-a qədər yazını "
                 "(anlayışlar, metodlar, alətlər, konspektlər) və aralarındakı əlaqələri seç. Hər biri üçün qısa müstəqil təsvir "
                 "Azərbaycan dilində (2–3 cümlə), yalnız mətndə olan və ya mübahisəsiz olan. Tiplər və əlaqə növləri — yalnız siyahıdan. "
                 "Əlaqələrdə src və dst — yazıların adlarıdır (yeni və ya bazada artıq olan).\n\n" + domain_brief()),
                ("user", text[:8000]),
            ])
        except Exception as e:  # noqa: BLE001
            log.warning("extract: %s", e)
            return {"proposal": {"title": "Mətni təhlil etmək alınmadı", "entities": [], "relations": []}}
        return {"proposal": {"title": "Mətninizdən yeni yazılar", **sanitize(out)}}

    def dedupe(state: AgentState, config) -> dict:
        prop = dict(state.get("proposal") or {})
        status("curator", "dedupe", entities=len(prop.get("entities", [])))
        anchors_all: list[int] = []
        for e in prop.get("entities", []):
            near = data.search_nodes(f"{e['name']}. {e['summary']}", 5)
            for n in near:
                same = n["name"].strip().casefold() == e["name"].casefold() and n["type"] == e["type"]
                if same or (n["score"] or 0) >= settings.dup_similarity:
                    e["duplicate_of"] = n["id"]; break
            e["anchors"] = [n["id"] for n in near if n["id"] != e.get("duplicate_of")][:3]   # к ним «пристыкуется» призрачный узел
            anchors_all += e["anchors"]
        prop["anchors"] = anchors_all
        return {"proposal": prop}

    def after_dedupe(state: AgentState) -> str:
        return "review" if (state.get("proposal") or {}).get("entities") else "empty"

    def empty(state: AgentState) -> dict:
        return {"messages": [AIMessage("Mətndə qrafa əlavə edilməyə dəyər yazı tapılmadı.")]}

    g = StateGraph(AgentState)
    g.add_node("extract", extract)
    g.add_node("dedupe", dedupe)
    g.add_node("empty", empty)
    g.add_node("review", review_node)
    g.add_node("commit", commit_node)
    g.add_node("rejected", rejected_node)
    g.add_edge(START, "extract")
    g.add_edge("extract", "dedupe")
    g.add_conditional_edges("dedupe", after_dedupe, {"review": "review", "empty": "empty"})
    g.add_conditional_edges("review", after_review, {"commit": "commit", "rejected": "rejected"})
    for n in ("empty", "commit", "rejected"):
        g.add_edge(n, END)
    return g.compile(name="curator")
