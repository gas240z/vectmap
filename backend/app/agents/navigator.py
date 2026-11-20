"""Navigator: поиск по смыслу и связям, мосты между темами, управление камерой (уроки #29 и #32).

    retrieve ─► grade ─┬─(мало связей / низкая релевантность, есть попытки)─► rewrite ─► retrieve   (Self-Reflective RAG)
                       └─► synthesize (ReAct-агент с инструментами + Structured Output) ─► END
"""
from __future__ import annotations

import logging
from typing import Literal

from langchain_core.messages import AIMessage
from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore
from pydantic import BaseModel, Field

from .. import fanout
from . import data, offline
from .common import last_user_text, memory, provider_of, text_of
from .events import emit, sonar, status
from .schemas import GradeResult, GraphActionPayload
from .settings import settings
from .state import AgentState
from .tools import TOOLS

log = logging.getLogger("vectmap.agents.navigator")

MIN_RELEVANT = 3          # меньше релевантных узлов — считаем, что связей мало
BRIDGE_SEEDS = 3          # у скольких лучших узлов подтягиваем соседей (мосты)
BRIDGE_LIMIT = 6


class Rewrite(BaseModel):
    query: str = Field(description="bilik bazasının dilində yeni qısa axtarış sorğusu")


def make_react_agent(llm, tools, system_prompt: str, schema):
    """LangChain ≥1.0: create_agent; более старые версии: langgraph.prebuilt.create_react_agent.
    Без ключа LLM (или при её сбое) — встроенный Semantic Graph RAG: тот же интерфейс, ответ строится по БД (offline.py)."""
    if getattr(llm, "is_offline", False):
        return offline.OfflineReact(system_prompt)
    if isinstance(llm, offline.HybridLLM):
        real = llm.real
        if real is None:
            return offline.OfflineReact(system_prompt)
        return offline.FallbackAgent(_real_react(real, tools, system_prompt, schema), system_prompt)
    return _real_react(llm, tools, system_prompt, schema)


def _real_react(llm, tools, system_prompt: str, schema):
    try:
        from langchain.agents import create_agent
        return create_agent(llm, tools, system_prompt=system_prompt, response_format=schema)
    except ImportError:  # pragma: no cover
        from langgraph.prebuilt import create_react_agent
        return create_react_agent(llm, tools, prompt=system_prompt, response_format=schema)


SYNTH_SYSTEM = """Sən — Graph Navigator: «LTC Lab — AI - Synapse» kursunun yüklənmiş dərsləri üzrə şəxsi bələdçisən (3D xəritə).
Bilik bazası: əsas dərslər (Main/Mentor), onların alt mövzuları və budaqları, müəllim qeydləri və YouTube keçidləri. Başqa mənbən yoxdur.
Azərbaycan dilində, qısa və konkret cavab ver, YALNIZ yüklənmiş dərslərə əsaslanaraq: aşağıda tapılanlara və alətlərlə əldə edəcəklərinə.
Dərslərdə lazımi məlumat yoxdursa, açıq de və hansı dərsin/mövzunun çatışdığını göstər; uydurma. Hər fikir üçün hansı dərsdən (məs. «#2 Lesson») gəldiyini qeyd et.
Dərsin YouTube keçidi varsa, uyğun yerdə təklif et. Müəllim qeydlərini ayrıca «Müəllim qeydi» kimi ver.
Yazıları adları ilə çağır — bazada yazıldığı kimi DƏQİQ (interfeys adları kliklənən çiplərə çevirir və kamera qovşağa uçur).
Cavabı Markdown ilə tərtib et: qısa abzaslar, siyahılar, **qalın**, düsturlar $…$ içində, kod ``` içində.
Alətlər: semantic_vector_search — dərs/alt mövzu/qeydləri tap; traverse_graph_neighborhood — qovşağın ətrafı və ya iki dərs/mövzu arasında ən qısa yol
(target_id) — «A B ilə necə əlaqəlidir» suallarında istifadə et; control_3d_viewport — nəticəni xəritədə göstər.
Sonda strukturlaşdırılmış nəticə qaytar: focused_nodes — cavabın əsas qovşaqları, highlighted_path — mühakimənin sıralanmış marşrutu
(id-lər əvvəldən sona, yalnız real id-lər), suggested_view_mode — cavabın ən yaxşı göründüyü xəritə rejimi
(orbit — «bir mövzunun ətrafında nə var», flow — dərslərin ardıcıllığı, clusters — qruplar, network — ümumi baxış), confidence_score.

{memory}

Tapılan yazılar (id | tip | ad | oxşarlıq):
{found}

Dərs konteksti (id → dərs, səviyyə, YouTube):
{lessons}

Cavabın mənalı ağacı — mərkəzi mövzu ətrafında 8 budaq (3D qrafda indi açılır):
{fan}

Cavabın quruluşu: «Mövzunun mahiyyəti» → «Budaqlar üzrə təhlil» (1–8 sırası ilə: qovşağın adı bazadakı kimi DƏQİQ və onun nə üçün əlaqəli olduğunu izah edən bir cümlə)
→ «Dərslər arasında əlaqə / praktik nəticə». Yuxarıdakı siyahılarda və alətlərdə olmayan qovşaqlar uydurma.
"""


def build(llm_factory, react_factory=make_react_agent):
    def retrieve(state: AgentState, config) -> dict:
        ui = state.get("ui") or {}
        q = state.get("query") or last_user_text(state)
        status("navigator", "retrieve", query=q)
        rows = data.search_nodes(q, settings.top_k, ui.get("lens"))
        if ui.get("focus_sel") and isinstance(ui.get("sel_id"), int):   # «Спросить ИИ об этом узле»: сам узел и его связи из БД идут первыми
            try:
                nb = data.neighborhood(ui["sel_id"], 1)["nodes"]
                ctx_rows = [{"id": n["id"], "type": n["type"], "name": n["name"], "summary": n["summary"],
                             "score": 1.0 if n["hop"] == 0 else 0.9} for n in sorted(nb, key=lambda n: n["hop"])[:14]]
                have = {r["id"] for r in ctx_rows}
                rows = ctx_rows + [r for r in rows if r["id"] not in have][:max(0, settings.top_k - 3)]
            except Exception as e:  # noqa: BLE001
                log.warning("sel context: %s", e)
        sonar([r["id"] for r in rows], "axtarış")
        # мосты: ближайшее окружение лучших находок (так всплывают неочевидные связи между темами)
        have = {r["id"] for r in rows}
        extra: list[dict] = []
        for r in rows[:BRIDGE_SEEDS]:
            try:
                for n in data.neighborhood(r["id"], 1)["nodes"]:
                    if n["id"] not in have and len(extra) < BRIDGE_LIMIT:
                        have.add(n["id"])
                        extra.append({"id": n["id"], "type": n["type"], "name": n["name"],
                                      "summary": n["summary"], "score": None, "bridge_of": r["id"]})
            except Exception as e:  # noqa: BLE001 — мосты — бонус, не обязанность
                log.warning("bridges: %s", e)
        if extra:
            sonar([n["id"] for n in extra], "körpülər")
        return {"query": q, "retrieved": rows + extra}

    def grade(state: AgentState, config) -> dict:
        rows = state.get("retrieved") or []
        status("navigator", "grade", found=len(rows))
        if not rows:
            return {"relevance": 0.0, "missing": "heç nə tapılmadı"}
        listing = "\n".join(f"- id={r['id']} {r['name']}: {(r['summary'] or '')[:160]}" for r in rows)
        try:
            g: GradeResult = llm_factory(provider_of(config)).with_structured_output(GradeResult).invoke([
                ("system", "Sən bilik qrafında axtarış nəticələrini qiymətləndirirsən. Suala real aid olan yazıların id-lərini seç "
                           "və tapılanın sualı nə qədər əhatə etdiyini 0..1 ilə qiymətləndir. Əlaqələndirici anlayışlar çatmırsa — "
                           "hansılar olduğunu missing sahəsində yaz."),
                ("user", f"Sual: {last_user_text(state)}\n\nTapılanlar:\n{listing}"),
            ])
            ids = {r["id"] for r in rows}
            keep = [i for i in g.relevant_ids if i in ids]
            kept = [r for r in rows if r["id"] in keep] or rows[:MIN_RELEVANT]
            return {"relevance": g.score, "missing": g.missing, "retrieved": kept}
        except Exception as e:  # noqa: BLE001 — без судьи доверяем сходству
            log.warning("grade: %s", e)
            sims = [r["score"] for r in rows if r.get("score") is not None][:3]
            return {"relevance": (sum(sims) / len(sims)) if sims else 0.0, "missing": ""}

    def decide(state: AgentState) -> Literal["rewrite", "synthesize"]:
        weak = state.get("relevance", 0) < settings.relevance_threshold or len(state.get("retrieved") or []) < MIN_RELEVANT
        return "rewrite" if weak and state.get("rewrites", 0) < settings.max_rewrites else "synthesize"

    def rewrite(state: AgentState, config) -> dict:
        n = state.get("rewrites", 0) + 1
        status("navigator", "rewrite", attempt=n)
        q = state.get("query") or last_user_text(state)
        try:
            out: Rewrite = llm_factory(provider_of(config)).with_structured_output(Rewrite).invoke([
                ("system", "Çatışmayanı tapmaq üçün bilik qrafına axtarış sorğusunu yenidən yaz: bazanın terminlərindən, "
                           "sinonimlərdən və qonşu anlayışlardan istifadə et. Yalnız yeni sorğunu qaytar."),
                ("user", f"İlkin sual: {last_user_text(state)}\nƏvvəlki sorğu: {q}\nÇatmadı: {state.get('missing') or 'aid yazılar'}"),
            ])
            q = out.query.strip() or q
        except Exception as e:  # noqa: BLE001
            log.warning("rewrite: %s", e)
        return {"query": q, "rewrites": n}

    def synthesize(state: AgentState, config, *, store: BaseStore) -> dict:
        status("navigator", "synthesize")
        ui = state.get("ui") or {}
        mem = memory(state, config, store)
        rows = state.get("retrieved") or []
        found = "\n".join(f"{r['id']} | {r['type']} | {r['name']} | {r['score'] if r['score'] is not None else 'körpü'}" for r in rows) or "(heç nə)"
        try:        # смысловое дерево ответа: 8 веток вокруг центрального понятия (без БД, например в тестах, просто нет)
            plan = offline.build_plan(last_user_text(state), ui, [r for r in rows if r.get("score") is not None] or rows)
        except Exception as e:  # noqa: BLE001
            log.warning("fanout plan: %s", e)
            plan = None
        fan = (plan or {}).get("fan")
        fan_c = None
        if fan:
            fan_c = fanout.compact(fan)
            emit({"type": "fanout", **fan_c, "mode": "chat", "mentions": plan["mentions"], "chain": plan["chain"]})
        try:
            lc = data.lesson_context([r["id"] for r in rows])
        except Exception as e:  # noqa: BLE001
            log.warning("lesson ctx: %s", e); lc = {}
        lessons = "\n".join(f"{i} | {v['lesson']} | {v['level']}" + (f" | {v['youtube']}" if v["youtube"] else "") for i, v in lc.items()) or "(yoxdur)"
        system = SYNTH_SYSTEM.format(memory=mem.prompt_block(ui), found=found, lessons=lessons, fan=offline.fan_prompt(fan))
        agent = react_factory(llm_factory(provider_of(config)), TOOLS, system, GraphActionPayload)
        if plan and hasattr(agent, "bind_plan"):
            agent.bind_plan(plan)
        res = agent.invoke({"messages": state["messages"]}, config)
        answer = ""
        for m in reversed(res["messages"]):
            if isinstance(m, AIMessage) and text_of(m.content).strip():
                answer = text_of(m.content).strip(); break
        payload = res.get("structured_response")
        action = payload.model_dump() if isinstance(payload, GraphActionPayload) else (payload or {})
        valid = {n["id"] for n in data.get_nodes(list({*action.get("focused_nodes", []), *action.get("highlighted_path", [])}))}
        action["focused_nodes"] = [i for i in action.get("focused_nodes", []) if i in valid]
        action["highlighted_path"] = [i for i in action.get("highlighted_path", []) if i in valid]
        if not action["focused_nodes"]:
            action["focused_nodes"] = [r["id"] for r in rows[:3]]
        if fan_c:
            action["fanout"] = fan_c
        emit({"type": "action", **action})
        if len(action["highlighted_path"]) > 1:
            mem.log_episode("route", {"path": action["highlighted_path"], "q": last_user_text(state)[:200]})
        # судья видит и узлы веток: ответ опирается на них так же, как на найденные поиском
        seen = {r["id"] for r in rows}
        branch_rows = [{"id": i["id"], "type": i["type"], "name": i["name"], "summary": "", "score": None, "bridge_of": plan["center"]}
                       for b in (fan_c or {}).get("branches", []) for i in b["items"] if i["id"] not in seen]
        return {"messages": [AIMessage(answer or "Qrafda uyğun yazı tapılmadı.")], "answer": answer, "action": action,
                "retrieved": rows + branch_rows}

    g = StateGraph(AgentState)
    g.add_node("retrieve", retrieve)
    g.add_node("grade", grade)
    g.add_node("rewrite", rewrite)
    g.add_node("synthesize", synthesize)
    g.add_edge(START, "retrieve")
    g.add_edge("retrieve", "grade")
    g.add_conditional_edges("grade", decide, {"rewrite": "rewrite", "synthesize": "synthesize"})
    g.add_edge("rewrite", "retrieve")
    g.add_edge("synthesize", END)
    return g.compile(name="navigator")
