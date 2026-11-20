"""HTTP/SSE API агентов. Маршруты под /api/agent.

Поток событий (text/event-stream, по одному JSON в `data:`), поле type:
  agent_status  {agent, step, ...}          — какой агент сейчас работает (пилюля над поиском)
  node_start / node_end {node, ms}          — телеметрия узлов графа
  llm {model, tokens_in, tokens_out, cost}  — токены и стоимость запроса
  tool_start / tool_end {tool, ms}          — цепочка вызовов инструментов
  sonar {ids}                               — волна по просматриваемым узлам
  viewport {mode, focus_node_ids, ...}      — команда агента 3D-сцене
  action {focused_nodes, highlighted_path, suggested_view_mode, confidence_score}
  message {text}                            — ответ агента
  judge {groundedness, answer_relevance, path_completeness, ...}
  interrupt {kind: approval|exam_question, ...} — граф ждёт человека → POST /resume
  exam_result {score, mastered, review, feedback}
  token {id, node, text}                    — очередной фрагмент ответа (стриминг); итог придёт событием message
  committed {created, relations, edges}     — в базу записаны новые узлы и связи: фронтенд добавляет их на карту сам (graphlive.js)
  final {answer, action, judge, interrupted}, telemetry_total {ms, tokens_in, tokens_out, cost}, error {message}
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langgraph.types import Command
from pydantic import BaseModel, Field

from ..llm import OFFLINE, AIError, AIValidationError, LLMUnavailable, ai_status, available_providers, classify, get_llm, make_spec, resolve_provider
from .. import db
from . import chatdb
from . import data
from .common import text_of
from .memory import MemoryManager
from .runtime import get_runtime
from .settings import settings
from .telemetry import TelemetryHandler

log = logging.getLogger("vectmap.agents.api")
router = APIRouter(prefix="/api/agent")


# узлы агента-исполнителя, чьи токены — это текст ответа (create_agent: "model", prebuilt: "agent"); остальные вызовы LLM — служебные
STREAM_NODES = {"model", "agent"}


class StreamIn(BaseModel):
    message: str = Field("", max_length=8000)
    thread_id: str | None = None
    provider: str | None = Field(None, description="anthropic | openai | offline (bazada daxili axtarış); göstərilməyibsə — daxili mühərrik")
    model: str | None = Field(None, description="seçilmiş provayderin modeli (məcburi), məs. claude-haiku-4-5-20251001 və ya gpt-4o-mini")
    exam_provider: str | None = Field(None, description="imtahan/hakim üçün ayrıca provayder (yoxdursa — çatın modeli)")
    exam_model: str | None = None
    ui: dict = Field(default_factory=dict, description="{lens, view_mode, sel_id, active_ids, intent?, text?}")


class ResumeIn(BaseModel):
    thread_id: str
    resume: dict = Field(description="approval: {decision: approve|edit|reject, proposal?}; imtahan: {answer} və ya {decision: stop}")
    provider: str | None = None
    model: str | None = None
    exam_provider: str | None = Field(None, description="imtahan/hakim üçün ayrıca provayder (yoxdursa — çatın modeli)")
    exam_model: str | None = None
    ui: dict = Field(default_factory=dict)


def _user(request: Request) -> str:
    return request.headers.get("x-user-id") or settings.default_user


def _check_llm(provider: str | None, model: str | None = None) -> str:
    """Спецификация «провайдер:модель» для запроса.
    • provider="offline" — встроенный поиск по БД без токенов;
    • провайдер выбран явно, но ключа нет → AIError(KEY_MISSING): интерфейс покажет карточку с кнопками;
    • провайдер не указан и ключей нет → встроенный движок, как раньше."""
    if (provider or "").strip().lower() == OFFLINE:
        return "offline"
    if not provider:
        return "offline"             # AI seçilməyib: daxili mühərrik (gizli .env əvəzetməsi yoxdur)
    spec = resolve_provider(make_spec(provider, model))     # model məcburidir → AIValidationError (422)
    get_llm(spec)                    # AIError(KEY_MISSING) / LLMUnavailable (paket yoxdur)
    return spec


def _exam_spec(body) -> str | None:
    """İmtahan/hakim üçün ayrıca seçim: None — çatın modeli istifadə olunur."""
    if not body.exam_provider:
        return None
    return _check_llm(body.exam_provider, body.exam_model)


def _error_stream(ae: AIError, thread_id: str | None):
    async def gen():
        yield _sse({"type": "start", "thread_id": thread_id or "", "checkpointer": "-"})
        yield _sse({"type": "ai_error", **ae.as_dict()})
        yield _sse({"type": "final", "answer": "", "action": {}, "judge": {}, "route": {}, "interrupted": False})
    return _response(gen())


def _sse(obj: dict) -> str:
    return "data: " + json.dumps(obj, ensure_ascii=False, default=str) + "\n\n"


async def _persist(thread_id: str, user: str, role: str, text: str, meta: dict | None = None) -> None:
    """Запись реплики в chat_messages. История — вторична: любой сбой БД не должен ломать ответ агента."""
    if db.pool is None:
        return
    try:
        await asyncio.to_thread(chatdb.add_message, thread_id, user, role, text, json.loads(json.dumps(meta or {}, default=str)))
    except Exception:  # noqa: BLE001
        log.exception("chat_messages: не записано")


def _token_event(chunk) -> dict | None:
    try:
        msg, meta = chunk
    except (TypeError, ValueError):
        return None
    if not isinstance(msg, AIMessageChunk) or msg.tool_call_chunks or (meta or {}).get("langgraph_node") not in STREAM_NODES:
        return None
    text = text_of(msg.content)
    if not text:
        return None
    return {"type": "token", "id": msg.id, "node": meta.get("langgraph_node"), "text": text}


async def _run(request: Request, inputs, thread_id: str, provider: str, ui: dict, user: str, user_text: str | None = None,
               exam: str | None = None):
    rt = get_runtime()
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()

    def sink(ev):                      # вызывается и из потоков узлов графа
        loop.call_soon_threadsafe(q.put_nowait, ev)

    handler = TelemetryHandler(sink)
    config = {
        "configurable": {"thread_id": thread_id, "user_id": user, "provider": provider, "exam_spec": exam, "ui": ui},
        "callbacks": [handler],
        "tags": ["vectmap", "multi-agent"],
        "metadata": {"user_id": user, "session": thread_id, "ui_lens": ui.get("lens"), "view_mode": ui.get("view_mode")},
        "recursion_limit": 40,
    }

    seen: set = set()
    saved: list[tuple[str, dict]] = []      # (текст, meta) ответов ассистента этого хода — в chat_messages
    if user_text:
        await _persist(thread_id, user, "user", user_text)

    def keep(text: str, meta: dict | None = None):
        text = (text or "").strip()
        if text and all(text != t for t, _ in saved):
            saved.append((text, meta or {}))

    async def pump():
        try:
            async for _ns, mode, chunk in rt.graph.astream(
                    inputs, config, stream_mode=["custom", "updates", "messages"], subgraphs=True):
                if mode == "custom":
                    sink(chunk)
                    continue
                if mode == "messages":     # токены ответа: только текст модели (вызовы инструментов и JSON-ответы отсекаются)
                    ev = _token_event(chunk)
                    if ev:
                        sink(ev)
                    continue
                for node, upd in chunk.items():
                    if node == "__interrupt__":
                        for it in upd:
                            key = getattr(it, "id", None) or id(it)
                            if key in seen:            # пауза подграфа приходит и из подграфа, и из родителя
                                continue
                            seen.add(key)
                            val = it.value if isinstance(it.value, dict) else {"value": it.value}
                            sink({**val, "type": "interrupt", "kind": val.get("type")})
                    elif isinstance(upd, dict):
                        for m in upd.get("messages") or []:
                            if isinstance(m, AIMessage) and text_of(m.content).strip():
                                keep(text_of(m.content))
                                sink({"type": "message", "node": node, "text": text_of(m.content).strip()})
        except Exception as e:  # noqa: BLE001
            ae = e if isinstance(e, AIError) else classify(e, provider)
            if ae is not None:             # кончились токены / ключ недействителен / rate limit: точный ответ вместо «Ошибка агента»
                log.warning("ИИ %s: %s", ae.provider, ae.code)
                sink({"type": "ai_error", **ae.as_dict()})
                keep(ae.message, {"err": True, "ai_error": ae.as_dict()})
            else:
                log.exception("agent run failed")
                sink({"type": "error", "message": f"{type(e).__name__}: {e}"})
                keep(f"Agent xətası: {type(e).__name__}: {e}", {"err": True})
        finally:
            try:
                st = await rt.graph.aget_state(config)
                v = st.values or {}
                if v.get("answer"):
                    keep(v["answer"])
                meta = {"action": v.get("action") or {}, "judge": v.get("judge") or {}, "route": v.get("route") or {}}
                if saved:                       # метаданные (маршрут на графе, оценка судьи) — к последнему ответу хода
                    saved[-1] = (saved[-1][0], {**saved[-1][1], **meta})
                sink({"type": "final", "answer": v.get("answer", ""), "action": v.get("action") or {},
                      "judge": v.get("judge") or {}, "route": v.get("route") or {},
                      "interrupted": bool(getattr(st, "interrupts", ()) or st.next), "usage": handler.usage(provider)})
            except Exception:  # noqa: BLE001
                pass
            for text, meta in saved:
                await _persist(thread_id, user, "assistant", text, meta)
            sink(handler.totals())
            sink(None)

    task = asyncio.create_task(pump())
    yield _sse({"type": "start", "thread_id": thread_id, "checkpointer": rt.kind})
    yield _sse({"type": "engine", "mode": "offline" if provider == "offline" else "llm", "provider": provider})
    try:
        while True:
            try:
                ev = await asyncio.wait_for(q.get(), timeout=15)
            except asyncio.TimeoutError:
                if await request.is_disconnected():
                    break
                yield ": keep-alive\n\n"
                continue
            if ev is None:
                break
            yield _sse(ev)
    finally:
        if not task.done():
            task.cancel()


def _response(gen) -> StreamingResponse:
    return StreamingResponse(gen, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/stream")
async def stream(body: StreamIn, request: Request):
    """Новый ход диалога. thread_id сохраняет контекст между запросами и перезагрузками страницы."""
    thread = body.thread_id or uuid.uuid4().hex
    try:
        provider = _check_llm(body.provider, body.model)
        exam = _exam_spec(body)
    except AIError as ae:
        return _error_stream(ae, thread)
    except AIValidationError as e:
        raise HTTPException(422, str(e)) from e
    except LLMUnavailable as e:
        raise HTTPException(503, str(e)) from e
    text = body.message.strip()
    if not text and not body.ui.get("intent"):
        raise HTTPException(422, "Boş mesaj")
    inputs = {"messages": [HumanMessage(text or "(interfeysdən əməliyyat)")], "ui": body.ui, "user_id": _user(request)}
    return _response(_run(request, inputs, thread, provider, body.ui, _user(request), user_text=text or body.ui.get("intent"), exam=exam))


@router.post("/resume")
async def resume(body: ResumeIn, request: Request):
    """Ответ человека на паузу графа: Approve / Edit / Reject или ответ на вопрос экзамена."""
    try:
        provider = _check_llm(body.provider, body.model)
        exam = _exam_spec(body)
    except AIError as ae:
        return _error_stream(ae, body.thread_id)
    except AIValidationError as e:
        raise HTTPException(422, str(e)) from e
    except LLMUnavailable as e:
        raise HTTPException(503, str(e)) from e
    rt = get_runtime()
    st = await rt.graph.aget_state({"configurable": {"thread_id": body.thread_id}})
    if not st.values:
        raise HTTPException(404, "Dialoq tapılmadı (server Postgres-checkpointer olmadan yenidən başladılıb?)")
    if not (getattr(st, "interrupts", ()) or st.next):
        raise HTTPException(409, "Qraf hazırda heç nə gözləmir")
    r = body.resume or {}
    said = r.get("answer") or ("✗ Rədd edildi" if r.get("decision") == "reject" else "İmtahan dayandırıldı" if r.get("decision") == "stop"
                               else "✓ Düzəlişlərlə təsdiqləndi" if r.get("decision") == "edit" else "✓ Təsdiqləndi")
    return _response(_run(request, Command(resume=r), body.thread_id, provider, body.ui, _user(request), user_text=said, exam=exam))


@router.get("/thread/{thread_id}")
async def thread(thread_id: str):
    """Восстановление диалога после перезагрузки страницы: сообщения и ожидающая пауза."""
    st = await get_runtime().graph.aget_state({"configurable": {"thread_id": thread_id}})
    if not st.values:
        raise HTTPException(404, "Dialoq tapılmadı")
    msgs = [{"role": "user" if m.type == "human" else "assistant", "text": text_of(m.content)}
            for m in st.values.get("messages", []) if m.type in ("human", "ai") and text_of(m.content).strip()]
    pending = [it.value for it in getattr(st, "interrupts", ())]
    return {"thread_id": thread_id, "messages": msgs, "pending": pending, "action": st.values.get("action") or {}}


@router.get("/mastery")
async def mastery(request: Request):
    """Оценка освоения по узлам (0..10): фронтенд красит узлы зелёным/красным."""
    mem = MemoryManager(get_runtime().store, _user(request))
    return {"mastery": {str(k): v["score"] for k, v in (await asyncio.to_thread(mem.get_mastery)).items()}}


@router.get("/topology")
async def topology():
    """Топология LangGraph для панели «граф исполнения»."""
    g = get_runtime().graph.get_graph(xray=1)
    return {"nodes": [{"id": n.id, "name": n.name} for n in g.nodes.values()],
            "edges": [{"source": e.source, "target": e.target, "conditional": bool(e.conditional)} for e in g.edges]}


@router.get("/health")
async def health():
    rt = get_runtime()
    return {"ok": True, "checkpointer": rt.kind, "providers": available_providers(), "langsmith": settings.langsmith,
            "engine": "llm" if available_providers() else "offline", "ai": ai_status()}


# ---------------------------------------------------------------------------------------------- история чатов (PostgreSQL)
def _need_db():
    if db.pool is None:
        raise HTTPException(503, "Verilənlər bazası əlçatmazdır")


@router.get("/chat/sessions")
async def chat_sessions(request: Request):
    _need_db()
    return {"sessions": await asyncio.to_thread(chatdb.sessions, _user(request))}


@router.get("/chat/sessions/{session_id}")
async def chat_session(session_id: str, request: Request):
    _need_db()
    msgs = await asyncio.to_thread(chatdb.messages, session_id, _user(request))
    if msgs is None:
        raise HTTPException(404, "Çat tapılmadı")
    return {"id": session_id, "messages": msgs}


@router.delete("/chat/sessions/{session_id}")
async def chat_session_delete(session_id: str, request: Request):
    _need_db()
    if not await asyncio.to_thread(chatdb.delete_session, session_id, _user(request)):
        raise HTTPException(404, "Çat tapılmadı")
    return {"ok": True}


@router.delete("/chat/sessions")
async def chat_sessions_clear(request: Request):
    """Очистить всю историю чатов пользователя."""
    _need_db()
    return {"deleted": await asyncio.to_thread(chatdb.delete_all, _user(request))}


@router.get("/memory")
async def memory_dashboard(request: Request, thread_id: str | None = None):
    """Дашборд памяти (Урок #30): short-term / long-term / semantic / episodic."""
    rt = get_runtime()
    mem = MemoryManager(rt.store, _user(request))
    short = {"messages": 0, "last": [], "ui": {}}
    if thread_id:
        st = await rt.graph.aget_state({"configurable": {"thread_id": thread_id}})
        ms = [m for m in (st.values or {}).get("messages", []) if m.type in ("human", "ai") and text_of(m.content).strip()]
        short = {"messages": len(ms), "last": [{"role": "user" if m.type == "human" else "assistant", "text": text_of(m.content)[:160]} for m in ms[-4:]],
                 "ui": (st.values or {}).get("ui") or {}}

    def collect():
        prof, mast, eps = mem.get_profile(), mem.get_mastery(), mem.recent_episodes(None, 8)
        ids = {i for i in mast} | {n for e in eps for n in (e.get("node_ids") or e.get("path") or [])}
        nm = data.names(list(ids)) if ids else {}
        return prof, mast, eps, nm

    prof, mast, eps, nm = await asyncio.to_thread(collect)
    mastery = sorted(({"id": i, "name": nm.get(i, str(i)), "score": v["score"], "n": v.get("n", 1)} for i, v in mast.items()),
                     key=lambda r: r["score"])
    return {
        "short_term": short,
        "long_term": {"profile": prof, "mastery": mastery[:12], "mastered": sum(1 for r in mastery if r["score"] >= 7), "total": len(mastery)},
        "semantic": {"source": "entities + relations (pgvector)", **await asyncio.to_thread(_kb_counts)},
        "episodic": [{"kind": e.get("kind"), "ts": e.get("ts"), "score": e.get("score"), "q": e.get("q"),
                      "nodes": [{"id": n, "name": nm.get(n, str(n))} for n in (e.get("node_ids") or e.get("path") or [])[:6]]} for e in eps],
    }


def _kb_counts() -> dict:
    with db.pool.connection() as c:
        e = c.execute("SELECT count(*) n, count(embedding) v FROM entities").fetchone()
        r = c.execute("SELECT count(*) n FROM relations").fetchone()
    return {"entities": e["n"], "vectors": e["v"], "relations": r["n"]}
