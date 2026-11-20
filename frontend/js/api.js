async function j(url, opts) {
  const r = await fetch(url, opts);
  if (!r.ok) {
    let msg = `${r.status} ${url}`, info = null;
    try { const b = await r.json(); if (b && typeof b.detail === "string") msg = b.detail; info = b; } catch (_) { /* тело не JSON */ }
    const err = new Error(msg); err.info = info; err.status = r.status;   // info.code: TOKENS_EXHAUSTED | KEY_EXPIRED_OR_INVALID | RATE_LIMIT | KEY_MISSING
    throw err;
  }
  return r.status === 204 ? null : r.json();
}
const qs = (o) => new URLSearchParams(o).toString();

export const api = {
  meta: () => j("/api/meta"),
  stats: () => j("/api/stats"),
  graph: () => j("/api/graph"),
  entity: (id) => j(`/api/entities/${id}`),
  fanout: (id, per = 3) => j(`/api/entities/${id}/semantic-fanout?per=${per}`),
  search: (q, limit = 20) => j(`/api/search?${qs({ q, limit })}`),
  similar: (ids, limit = 20) =>
    j("/api/similar", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids, limit }) }),
  createEntity: (body) =>
    j("/api/entities", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  createRelation: (body) =>
    j("/api/relations", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  deleteEntity: (id) => j(`/api/entities/${id}`, { method: "DELETE" }),
  associate: (q, hops = 2, limit = 60) => j(`/api/associate?${qs({ q, hops, limit })}`),
  // ИИ-добавление записи (LangGraph): черновик → подтверждение. Нужны ключи LLM и requirements-llm.txt
  aiDraft: (body) =>
    j("/api/entities/ai-draft", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  lessons: () => j("/api/lessons"),
  addLesson: (body) => j("/api/lessons", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  batchStart: (files, ai = {}) => j("/api/lessons/batch", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ files, ...ai }) }),
  batchResume: (id, body) => j(`/api/lessons/batch/${id}/resume`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  aiStatus: () => j("/api/ai/status"),
  batchState: (id, since = 0) => j(`/api/lessons/batch/${id}?since=${since}`),
  lessonFull: (id) => j(`/api/lessons/${id}/full`),
  updateLesson: (id, body) => j(`/api/lessons/${id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  updateNode: (id, body) => j(`/api/nodes/${id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  addNode: (body) => j("/api/nodes", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  linkCandidates: (body) => j("/api/nodes/link-candidates", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  manualRelation: (body) => j("/api/relations/manual", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  deleteRelation: (id) => j(`/api/relations/${id}`, { method: "DELETE" }),
  deleteLesson: (id) => j(`/api/lessons/${id}`, { method: "DELETE" }),
  clearLessons: () => j("/api/lessons/clear", { method: "POST" }),
  aiCommit: (body) =>
    j("/api/entities/ai-commit", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
};
