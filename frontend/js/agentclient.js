// Клиент мультиагентной системы: POST /api/agent/stream и /resume, ответ — SSE (fetch + ReadableStream).
// События раздаются подписчикам (hud.js, agentfx.js). Токены ответа не стримятся: сообщение приходит целиком по готовности узла.
import { S } from "./state.js";
import { selection, examSelection } from "./ai.js";

const KEY = "vm-thread";
const subs = new Set();
let ctrl = null;

export const agent = {
  thread: (() => { try { return localStorage.getItem(KEY) || null; } catch (_) { return null; } })(),
  busy: false,
  last: null,                     // последний запрос — для кнопок «повторить другим ИИ / ответить из БД»
  on(fn) { subs.add(fn); return () => subs.delete(fn); },
  setThread(id) { this.thread = id || null; try { id ? localStorage.setItem(KEY, id) : localStorage.removeItem(KEY); } catch (_) { /* ok */ } },
  newThread() { this.thread = null; try { localStorage.removeItem(KEY); } catch (_) { /* приватный режим */ } },
  abort() { if (ctrl) ctrl.abort(); },
};

const emit = (ev) => subs.forEach((fn) => { try { fn(ev); } catch (e) { console.error("agent subscriber", e); } });

/** Контекст интерфейса для агента: срез, режим, выбранный узел, найденные поиском узлы. */
export function uiContext(extra = {}) {
  const tab = document.querySelector("#tabs .tab.on");
  return {
    lens: tab && S.meta ? (S.meta.lenses[tab.dataset.i] || {}).name || null : null,
    view_mode: S.mode,
    sel_id: S.sel ? S.sel.id : null,
    active_ids: S.hits ? [...S.hits.keys()].slice(0, 40) : [],
    ...extra,
  };
}

async function run(url, body) {
  if (agent.busy) agent.abort();
  ctrl = new AbortController(); agent.busy = true;
  emit({ type: "run_start" });
  try {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal: ctrl.signal });
    if (!r.ok) {
      let msg = `${r.status}`;
      try { const b = await r.json(); if (b && b.detail) msg = typeof b.detail === "string" ? b.detail : JSON.stringify(b.detail); } catch (_) { /* не JSON */ }
      emit({ type: "error", message: msg });
      return;
    }
    const rd = r.body.getReader(), dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { done, value } = await rd.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
        const line = chunk.split("\n").find((l) => l.startsWith("data:"));
        if (!line) continue;
        let ev; try { ev = JSON.parse(line.slice(5)); } catch (_) { continue; }
        if (ev.type === "start" && ev.thread_id) { agent.thread = ev.thread_id; try { localStorage.setItem(KEY, ev.thread_id); } catch (_) { /* ok */ } }
        emit(ev);
      }
    }
  } catch (e) {
    if (e.name !== "AbortError") emit({ type: "error", message: String(e.message || e) });
  } finally {
    agent.busy = false; emit({ type: "run_end" });
  }
}

/** Новый ход: send({message, intent?, ui?}). intent — принудительный маршрут из кнопок карточки (explain|orbit|cheatsheet|exam|navigate|curate). */
export function send({ message = "", intent = null, ui = {} }, over = {}) {
  agent.last = { message, intent, ui };
  return run("/api/agent/stream", { message, thread_id: agent.thread, ...selection(over), ...examSelection(), ui: uiContext({ ...(intent ? { intent } : {}), ...ui }) });
}
/** Ответ человека на паузу: approval {decision, proposal?} или экзамен {answer} / {decision:"stop"}. */
export function resume(payload) {
  return run("/api/agent/resume", { thread_id: agent.thread, resume: payload, ...selection(), ...examSelection(), ui: uiContext() });
}

const J = async (u) => { const r = await fetch(u); if (!r.ok) throw new Error(r.status); return r.json(); };
export const agentApi = {
  health: () => J("/api/agent/health"),
  topology: () => J("/api/agent/topology"),
  mastery: () => J("/api/agent/mastery"),
  memory: (thread) => J("/api/agent/memory" + (thread ? "?thread_id=" + encodeURIComponent(thread) : "")),
  sessions: () => J("/api/agent/chat/sessions"),
  session: (id) => J("/api/agent/chat/sessions/" + encodeURIComponent(id)),
  delSession: (id) => fetch("/api/agent/chat/sessions/" + encodeURIComponent(id), { method: "DELETE" }),
  delAll: () => fetch("/api/agent/chat/sessions", { method: "DELETE" }),
  thread: (id) => J(`/api/agent/thread/${id}`),
};
