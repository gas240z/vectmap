"""Socratic Tutor & Examiner: срезы «Экзамен» и «Шпаргалка» (уроки #30, #33, #34).

    plan ─┬─(exam)──► ask ─► answer (interrupt) ─► grade ─┬─(ещё вопросы)─► ask …
          │                                                └─► END
          └─(cheatsheet)─► compose ─► review (interrupt) ─► commit ─► END

* адаптивность: вопросы строятся по самым слабым узлам из Long-term Memory (mastery) и ошибкам из Episodic Memory;
* оценка 1–10 даёт LLM-as-a-Judge, освоенные узлы подсвечиваются зелёным, слабые — красным (событие exam_result);
* шпаргалка — это новая запись типа note: сохраняется только после Approve.
"""
from __future__ import annotations

import logging

from langchain_core.messages import AIMessage
from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore
from langgraph.types import interrupt

from . import data
from .common import exam_of, last_user_text, memory, provider_of, text_of
from .events import emit, status
from .hitl import after_review, commit_node, rejected_node, review_node
from .judge import grade_exam_answer
from .schemas import ExamQuestion
from .settings import settings
from .state import AgentState

log = logging.getLogger("vectmap.agents.examiner")
CHEAT_NODES = 14


def _targets(state: AgentState, mem) -> list[int]:
    ui = state.get("ui") or {}
    ids = [i for i in (ui.get("active_ids") or []) if isinstance(i, int)]
    if not ids and ui.get("sel_id"):
        ids = [ui["sel_id"]]
    if ids:
        sub = {n["id"] for i in ids[:3] for n in data.neighborhood(i, 1)["nodes"]} if len(ids) < 4 else set(ids)
        pool = list(dict.fromkeys([*ids, *sub]))
    else:  # ничего не выделено: тренируем слабое места, а если их ещё нет — то, что найдётся в срезе
        pool = mem.weakest(None, 8) or [r["id"] for r in data.search_nodes(last_user_text(state) or "əsaslar", 8, ui.get("lens"))] \
            or data.top_nodes(ui.get("lens"), 8)
    return pool


def _context(ids: list[int]) -> list[dict]:
    out = []
    for n in data.get_nodes(ids):
        m = n.get("meta") or {}
        out.append({"id": n["id"], "name": n["name"], "summary": (n["summary"] or "") + (" " + m["details"] if m.get("details") else "")})
    return out


def build(llm_factory):
    def plan(state: AgentState, config, *, store: BaseStore) -> dict:
        mem = memory(state, config, store)
        intent = (state.get("route") or {}).get("intent", "exam")
        ids = _targets(state, mem)
        status("examiner", intent, nodes=len(ids))
        return {"exam": {"mode": "cheatsheet" if intent == "cheatsheet" else "exam", "node_ids": ids, "i": 0,
                         "n": settings.exam_questions, "history": [], "stop": False}}

    def after_plan(state: AgentState) -> str:
        return "compose" if state["exam"]["mode"] == "cheatsheet" else "ask"

    # ---------------- шпаргалка ----------------
    def compose(state: AgentState, config) -> dict:
        ex = state["exam"]
        status("examiner", "compose")
        ids = ex["node_ids"][:CHEAT_NODES]
        nodes = _context(ids)
        if not nodes:
            return {"proposal": {"title": "Şpargalka", "entities": [], "relations": []}}
        listing = "\n".join(f"[{n['id']}] {n['name']}: {n['summary'][:400]}" for n in nodes)
        try:
            msg = llm_factory(exam_of(config)).invoke([
                ("system", "Bilik altqrafı üzrə yığcam şpargalka tərtib et: 6–12 qısa bənd (tərif, düstur və ya "
                           "qayda, nə vaxt tətbiq olunur, nə ilə qarışdırılır), sonra əsas asılılıqlarla «Əlaqələr:» sətri. Yalnız "
                           "verilən yazılara əsaslan, Azərbaycan dilində, girişsiz."),
                ("user", listing),
            ])
            body = text_of(msg.content).strip()
        except Exception as e:  # noqa: BLE001
            log.warning("compose: %s", e)
            body = "\n".join(f"• {n['name']}: {n['summary'][:140]}" for n in nodes)
        main = nodes[0]["name"]
        return {"proposal": {
            "title": f"Şpargalka · {main}",
            "entities": [{"name": f"Şpargalka · {main}", "type": "note", "summary": body[:3000],
                          "meta": {"kind": "şpargalka", "points": [p.strip("•- ").strip() for p in body.splitlines() if p.strip()][:14]},
                          "anchors": ids[:6]}],
            "relations": [{"src": f"Şpargalka · {main}", "dst": n["id"], "kind": "note_on"} for n in nodes[:8]],
            "anchors": ids[:6]}}

    # ---------------- экзамен ----------------
    def ask(state: AgentState, config, *, store: BaseStore) -> dict:
        ex = dict(state["exam"])
        mem = memory(state, config, store)
        pool = ex["node_ids"]
        focus = mem.weakest(pool, 3) or pool[:3]
        status("examiner", "ask", i=ex["i"] + 1, of=ex["n"])
        nodes = _context(focus)
        weak_hint = "Tələbə əvvəllər bunlarda səhv edib: " + ", ".join(data.names(mem.mistakes(4)).values()) if mem.mistakes(4) else ""
        asked = "\n".join(f"- {q}" for q in ex["history"]) or "—"
        try:
            q: ExamQuestion = llm_factory(exam_of(config)).with_structured_output(ExamQuestion).invoke([
                ("system", "Sən Sokrat üslubunda imtahançısan. Anlayışı yoxlayan BİR açıq sual ver (əzbər tərif yox: "
                           "«niyə», «nə ilə fərqlənir», «... olarsa nə baş verər»). Yalnız verilən yazılara əsaslan. "
                           "target_node_ids — yalnız siyahıdan id. expected_points — etalon cavabın 3–5 tezisi. "
                           "Artıq verilmiş sualları təkrarlama. " + weak_hint),
                ("user", "Yazılar:\n" + "\n".join(f"[{n['id']}] {n['name']}: {n['summary'][:500]}" for n in nodes) + f"\n\nArtıq soruşulub:\n{asked}"),
            ])
            valid = {n["id"] for n in nodes}
            q.target_node_ids = [i for i in q.target_node_ids if i in valid] or list(valid)
        except Exception as e:  # noqa: BLE001
            log.warning("ask: %s", e)
            n0 = nodes[0] if nodes else {"id": 0, "name": "mövzu", "summary": ""}
            q = ExamQuestion(question=f"Öz sözlərinizlə izah edin: {n0['name']}.", target_node_ids=[n0["id"]],
                             expected_points=[n0["summary"][:200]])
        ex.update(question=q.question, expected=q.expected_points, targets=q.target_node_ids)
        return {"exam": ex}

    def answer(state: AgentState) -> dict:
        ex = dict(state["exam"])
        reply = interrupt({"type": "exam_question", "question": ex["question"], "i": ex["i"] + 1, "n": ex["n"],
                           "target_node_ids": ex["targets"]})
        text = str((reply.get("answer") if isinstance(reply, dict) else reply) or "").strip()
        ex["answer"] = text
        ex["stop"] = bool(isinstance(reply, dict) and reply.get("decision") == "stop")
        return {"exam": ex}

    def grade(state: AgentState, config, *, store: BaseStore) -> dict:
        ex = dict(state["exam"])
        mem = memory(state, config, store)
        status("examiner", "grade")
        if ex.get("stop"):
            return {"exam": {**ex, "i": ex["n"]}, "messages": [AIMessage("İmtahan dayandırıldı.")]}
        nodes = _context(ex["targets"])
        res = grade_exam_answer(llm_factory(exam_of(config)), ex["question"], ex["expected"], ex["answer"], nodes)
        mem.update_mastery(ex["targets"], float(res.score))
        mem.log_episode("exam_answer", {"q": ex["question"][:300], "score": res.score, "node_ids": ex["targets"],
                                         "mastered": res.mastered_node_ids, "review": res.review_node_ids})
        emit({"type": "exam_result", "score": res.score, "mastered": res.mastered_node_ids,
              "review": res.review_node_ids, "feedback": res.feedback})
        ex["history"] = [*ex["history"], ex["question"]]
        ex["i"] += 1
        return {"exam": ex, "messages": [AIMessage(f"Qiymət: {res.score}/10. {res.feedback}")]}

    def more(state: AgentState) -> str:
        ex = state["exam"]
        return "ask" if ex["i"] < ex["n"] else "end"

    g = StateGraph(AgentState)
    g.add_node("plan", plan)
    g.add_node("compose", compose)
    g.add_node("review", review_node)
    g.add_node("commit", commit_node)
    g.add_node("rejected", rejected_node)
    g.add_node("ask", ask)
    g.add_node("answer", answer)
    g.add_node("grade", grade)
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", after_plan, {"compose": "compose", "ask": "ask"})
    g.add_edge("compose", "review")
    g.add_conditional_edges("review", after_review, {"commit": "commit", "rejected": "rejected"})
    g.add_edge("commit", END)
    g.add_edge("rejected", END)
    g.add_edge("ask", "answer")
    g.add_edge("answer", "grade")
    g.add_conditional_edges("grade", more, {"ask": "ask", "end": END})
    return g.compile(name="examiner")
