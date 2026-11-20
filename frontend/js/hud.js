// HUD мультиагентной системы: сворачиваемые стеклянные панели, хлебные крошки, быстрые ИИ-кнопки в карточке узла,
// статус-пилюля «Supervisor → Graph Navigator → LLM-as-Judge», диалог с агентом, Mini Trace Viewer, карточки Approve/Edit/Reject
// и экзамена, вид топологии LangGraph. Подключается отдельным модулем и не меняет main.js: ждёт, пока карта загрузится.
import { S, $, esc } from "./state.js";
import { setMode } from "./graph.js";
import { agent, send, resume, agentApi } from "./agentclient.js";
import { AI, loadAI, mountSelector, setAI, prov, otherOf, fmtUsd, fmtTok } from "./ai.js";
import { agentFx } from "./agentfx.js";
import { appendGraph } from "./graphlive.js";
import { initOrbitStudio, toggleStudio } from "./orbitstudio.js";
import { initMotion } from "./motion.js";
import { renderMd, chipHtml } from "./md.js";
import { openFan, closeFan, fanMapHtml } from "./constellation.js";

const WORKERS = { navigator: "Graph Navigator", curator: "Curator", examiner: "Socratic Examiner", hitl: "Human Review" };
const NODE_RU = { supervisor: "Supervisor", navigator: "Navigator", curator: "Curator", examiner: "Examiner", judge: "Judge" };

const run = { trace: new Map(), tools: [], found: new Set(), tin: 0, tout: 0, cost: 0, ms: 0, stage: { sup: "", wrk: "", jdg: "" }, worker: "", model: "" };
let dock, pill, msgs = [], pending = null, judgeRep = null, lastIds = [];

const fmtMs = (ms) => (ms >= 1000 ? (ms / 1000).toFixed(1) + " san" : Math.round(ms) + " ms");
const nodeById = (id) => S.byId.get(id);
const nameOf = (id) => (nodeById(id) ? nodeById(id).name : "#" + id);

function resetRun() {
  run.trace = new Map(); run.tools = []; run.found = new Set(); run.tin = run.tout = 0; run.cost = 0; run.ms = 0;
  run.stage = { sup: "", wrk: "", jdg: "" }; run.worker = ""; run.model = ""; judgeRep = null; run.fan = null;
}

// ======================================================= панели: сворачивание, zen-режим =======================================================
function initFolds() {
  const mk = (id, cls, txt, title) => {
    const b = document.createElement("button");
    b.id = id; b.className = "foldbtn m"; b.textContent = txt; b.title = title; document.body.appendChild(b);
    b.onclick = () => { document.body.classList.toggle(cls); b.textContent = document.body.classList.contains(cls) ? (id === "fold-left" ? "›" : "‹") : (id === "fold-left" ? "‹" : "›"); };
  };
  mk("fold-left", "cl", "‹", "Filtr panelini yığ");
  mk("fold-right", "cr", "›", "Sağ paneli yığ");
  addEventListener("keydown", (e) => {
    const tag = (document.activeElement && document.activeElement.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === "h" || e.key === "H" || e.key === "р" || e.key === "Р") document.body.classList.toggle("zen");   // H — спрятать весь интерфейс
  });
}

// ======================================================= хлебные крошки =======================================================
const trail = [];
function initCrumbs() {
  const el = document.createElement("div"); el.id = "crumbs"; el.className = "m"; document.body.appendChild(el);
  let last = null;
  const draw = () => {
    el.classList.toggle("show", trail.length > 0);
    el.innerHTML = trail.map((n, i) => `<span class="cr${i === trail.length - 1 ? " cur" : ""}" data-i="${i}" title="${esc(n.name)}">${esc(n.name.length > 22 ? n.name.slice(0, 21) + "…" : n.name)}</span>`).join('<i>›</i>') +
      (trail.length > 1 ? `<span class="cr x" data-clear title="Tarixçəni təmizlə">×</span>` : "");
  };
  el.onclick = (e) => {
    if (e.target.dataset.clear !== undefined) { trail.length = 0; draw(); return; }
    const c = e.target.closest("[data-i]"); if (!c) return;
    const n = trail[+c.dataset.i]; if (n) { last = n; S.hooks.pick(n); }
  };
  setInterval(() => {                                    // история переходов по выбранным узлам (клик, поиск, ответы агента)
    const n = S.sel;
    if (n && n !== last) {
      last = n;
      const at = trail.indexOf(n);
      if (at >= 0) trail.splice(at + 1); else { trail.push(n); if (trail.length > 8) trail.shift(); }
      draw();
    } else if (!n && last) last = null;
  }, 160);
}

// ======================================================= срез по тегу (meta.lens) =======================================================
function initLensTags() {
  $("#tabs").addEventListener("click", () => setTimeout(() => {            // основной обработчик (main.js) уже отработал
    const t = document.querySelector("#tabs .tab.on");
    const lens = t && S.meta.lenses[t.dataset.i];
    S.hlTag = lens && lens.tag ? lens.tag : null;
  }, 0));
  $("#types").addEventListener("click", () => setTimeout(() => { S.hlTag = null; }, 0));
  $("#ars").addEventListener("click", () => setTimeout(() => {
    const t = document.querySelector("#tabs .tab.on");
    const lens = t && S.meta.lenses[t.dataset.i];
    S.hlTag = lens && lens.tag ? lens.tag : null;
  }, 0));
}

// ======================================================= быстрые ИИ-кнопки в карточке узла =======================================================
export const QUICK = [
  ["chat", "💬", "Bu qovşaq haqqında AI-dan soruş", (n) => ({ message: `«${n.name}» haqqında danış: bu nədir, bazadakı əsas detallar və düsturlar, qovşaq qonşularla necə bağlıdır.`, intent: "navigate", ui: { sel_id: n.id, focus_sel: true } })],
  ["orbit", "🪐", "Orbit mərkəzinə qoy", (n) => ({ mode: "orbit" })],
  ["sheet", "📝", "Konspekt yarat", (n) => ({ message: `«${n.name}» qovşağının əlaqələri üzrə şpargalka yarat.`, intent: "cheatsheet", ui: { sel_id: n.id } })],
  ["exam", "🎯", "Məni yoxla (İmtahan)", (n) => ({ message: `Məni «${n.name}» mövzusu üzrə yoxla.`, intent: "exam", ui: { sel_id: n.id } })],
];
function initQuick() {
  // кнопки рисует panels.js внизу карточки; здесь — только делегированный клик
  $("#right").addEventListener("click", (e) => {
    const b = e.target.closest("[data-q]"); if (!b || !S.sel) return;
    const spec = QUICK.find((q) => q[0] === b.dataset.q)[3](S.sel);
    if (spec.mode) { if (S.mode !== spec.mode) setMode(spec.mode); S.orbitHint = true; showStudio(true); return; }   // узел уже выбран — он становится центральной звездой
    ask(spec.message, spec.intent, spec.ui);
  });
}

// ======================================================= быстрые кнопки пустого чата (по загруженным дерсам) =======================================================
const CHATQ = [
  ["📘", "Yüklənmiş dərslərin ümumi xülasəsini ver", () => ({ message: "Yüklənmiş bütün dərslərin ümumi xülasəsini ver: hər dərs üzrə əsas mövzular, alt mövzular və müəllim qeydləri.", intent: "navigate" })],
  ["🔗", "Dərslər arasındakı əsas əlaqələri izah et", () => ({ message: "Yüklənmiş dərslər arasındakı əsas əlaqələri izah et: hansı mövzular bir-birinə söykənir və hansı dərsdən hansına keçid var.", intent: "navigate" })],
  ["💡", "Seçilmiş mövzunu sadə misallarla başa sal", () => S.sel
    ? { message: `«${S.sel.name}» mövzusunu yüklənmiş dərsə əsaslanaraq sadə misallarla başa sal.`, intent: "navigate", ui: { sel_id: S.sel.id, focus_sel: true } }
    : { message: "Dərslərdən ən vacib mövzunu seç və onu sadə misallarla başa sal.", intent: "navigate" }],
  ["🎯", "Bu dərs üzrə mənə 3 sual ver", () => S.sel
    ? { message: `«${S.sel.name}» üzrə mənə 3 sual ver və cavablarımı yoxla.`, intent: "exam", ui: { sel_id: S.sel.id } }
    : { message: "Yüklənmiş dərslər üzrə mənə 3 sual ver və cavablarımı yoxla.", intent: "exam" }],
];

// всплывающее уведомление внизу экрана
let toastTimer = 0;
export function toast(text, kind = "ok") {
  let t = document.getElementById("toast");
  if (!t) { t = document.createElement("div"); t.id = "toast"; t.setAttribute("role", "status"); t.setAttribute("aria-live", "polite"); document.body.appendChild(t); }
  t.textContent = text; t.className = "show " + kind;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), 3200);
}

// ======================================================= диалог и пилюля =======================================================
let sessions = [];
const el = (id) => document.getElementById(id);

function buildDock() {
  pill = document.createElement("div"); pill.id = "apill"; pill.className = "glass m"; document.body.appendChild(pill);
  pill.onclick = (e) => { if (e.target.closest("[data-topo]")) return showTopology(); openChat(); };
  dock = document.createElement("div"); dock.id = "adock"; dock.className = "glass";
  dock.innerHTML = `
    <div class="ch">
      <div class="ch-t"><b>💬 AI çat</b><span id="aeng" class="eng" title="Cavab mühərriki"></span>
        <span class="acts"><button data-act="topo" title="LangGraph icra qrafı">qraf</button><button data-act="close" title="Bağla (Esc)">×</button></span></div>
      <div class="ch-r"><select id="asess" title="Çat tarixçəsi (PostgreSQL)"></select>
        <button data-act="new" title="Yeni çat">＋</button><button data-act="del" title="Bu çatı sil">🗑</button>
        <span id="aipill"></span></div>
      <div id="astrip" class="m"></div>
    </div>
    <div class="cb">
      <div id="achat"></div><div id="aquick"></div><div id="acard"></div><div id="ajudge"></div><details id="atracew"><summary class="m dim">İzləmə · tokenlər · xərc</summary><div id="atrace"></div></details>
    </div>
    <form id="aform"><textarea id="ain" rows="1" placeholder="Yüklənmiş dərslər haqqında soruşun… (Enter — göndər)" autocomplete="off"></textarea><button class="send" title="Göndər">➤</button></form>`;
  document.body.appendChild(dock);
  dock.querySelector(".ch").onclick = (e) => {
    const a = e.target.closest("[data-act]"); if (!a) return;
    const k = a.dataset.act;
    if (k === "topo") showTopology();
    else if (k === "new") newChat();
    else if (k === "del") deleteChat();
    else closeChat();
  };
  $("#asess").onchange = async (e) => {
    const v = e.target.value;
    if (v === "__new") return newChat();
    if (v === "__clear") {
      if (confirm("Bütün çat tarixçəsi verilənlər bazasından silinsin?")) { const r = await agentApi.delAll().then(() => true).catch(() => false); newChat(); toast(r ? "Bütün çat tarixçəsi silindi" : "Tarixçəni təmizləmək mümkün olmadı", r ? "ok" : "err"); }
      else paintSessions();
      return;
    }
    openSession(v);
  };
  loadAI().then(() => mountSelector($("#aipill"), "chat"));
  const ta = $("#ain");
  const fit = () => { ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, 140) + "px"; };
  ta.oninput = fit;
  ta.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#aform").requestSubmit(); } };
  $("#aform").onsubmit = (e) => {
    e.preventDefault();
    if (agent.busy) { agent.abort(); return; }                 // кнопка работает как «стоп», пока агент отвечает
    const v = ta.value.trim(); if (v) { ta.value = ""; fit(); ask(v); }
  };
  $("#achat").onclick = (e) => {                               // клик по чипу узла: камера летит к нему и выделяет его
    const c = e.target.closest("[data-nid]"); if (!c) return;
    const n = S.byId.get(+c.dataset.nid); if (!n) return;
    S.hooks.pick(n); agentFx.flyTo([n.id]); agentFx.sonar([n.id]);
    if (innerWidth < 900) closeChat();
  };
  $("#aquick").onclick = (e) => { const b = e.target.closest("[data-cq]"); if (!b) return; const sp = CHATQ[+b.dataset.cq][2](); openChat(); ask(sp.message, sp.intent, sp.ui || {}); };
  addEventListener("keydown", (e) => { if (e.key === "Escape" && dock.classList.contains("show") && !e.target.closest("input,select")) closeChat(); });
  $("#achat").addEventListener("click", (e) => { const b = e.target.closest("[data-aiact]"); if (b) aiAction(b.dataset.aiact); });
  // кнопка в шапке и плавающая кнопка справа внизу
  const nav = $("#nav"), b = document.createElement("span"); b.id = "chatnav"; b.innerHTML = "💬 AI Çat"; b.title = "Bilik bazanız üzrə AI çat (PostgreSQL)"; b.onclick = () => (dock.classList.contains("show") ? closeChat() : openChat());
  nav.insertBefore(b, nav.firstChild);
  const fab = document.createElement("button"); fab.id = "chatfab"; fab.innerHTML = "<b>💬</b><span>AI çat</span>"; fab.onclick = () => openChat(); document.body.appendChild(fab);
  // кнопка «Вид орбит» над нижними режимами
  const ob = document.createElement("button"); ob.id = "orbbtn"; ob.className = "m"; ob.textContent = "🎨 Orbit görünüşü"; ob.title = "Orbit mövzuları və sürüşdürücülər";
  ob.onclick = () => { if (S.mode !== "orbit") setMode("orbit"); showStudio(!(el("vstudio") && el("vstudio").classList.contains("show"))); };
  document.body.appendChild(ob);
}

function openChat() { dock.classList.add("show"); document.body.classList.add("chat-open"); loadSessions(); setTimeout(() => $("#ain") && $("#ain").focus(), 60); paint(); }
function closeChat() { dock.classList.remove("show"); document.body.classList.remove("chat-open"); }
function showStudio(on) { toggleStudio(on); }

function newChat() {
  agent.abort(); agent.newThread(); msgs = []; pending = null; resetRun(); streamMsg = null;
  agentFx.route(null); agentFx.ghost(null); agentFx.clearMarks(); S.relFocus = null; S.pathEdges = null; closeFan("chat");
  paintSessions(); paint();
}
async function deleteChat() {
  let ok = true;
  if (agent.thread) { const r = await agentApi.delSession(agent.thread).catch(() => null); ok = !!(r && r.ok); }
  newChat(); loadSessions();
  toast(ok ? "Çat silindi" : "Çatı bazadan silmək mümkün olmadı — pəncərə təmizləndi", ok ? "ok" : "err");
}
async function loadSessions() {
  try { sessions = (await agentApi.sessions()).sessions || []; } catch (_) { sessions = []; }
  paintSessions();
}
function paintSessions() {
  const s = $("#asess"); if (!s) return;
  const cur = agent.thread, has = sessions.some((x) => x.id === cur);
  s.innerHTML = `<option value="__new"${!cur ? " selected" : ""}>＋ Yeni çat</option>` +
    (cur && !has ? `<option value="${esc(cur)}" selected>Cari çat</option>` : "") +
    sessions.map((x) => `<option value="${esc(x.id)}"${x.id === cur ? " selected" : ""}>${esc(x.title.length > 44 ? x.title.slice(0, 43) + "…" : x.title)} · ${x.n}</option>`).join("") +
    (sessions.length ? `<option value="__clear">🗑 Bütün tarixçəni təmizlə…</option>` : "");
}
async function openSession(id) {
  agent.abort(); agent.setThread(id); pending = null; resetRun(); streamMsg = null;
  try {
    const r = await agentApi.session(id);
    msgs = (r.messages || []).map((m) => ({ role: m.role, text: m.text, meta: m.meta || {}, err: !!(m.meta && m.meta.err) }));
    const last = [...msgs].reverse().find((m) => m.meta && m.meta.action && (m.meta.action.focused_nodes || []).length);
    lastIds = last ? last.meta.action.focused_nodes : [];
  } catch (_) { msgs = []; }
  try { const t = await agentApi.thread(id); const p = (t.pending || [])[0]; if (p) pending = { ...p, kind: p.type }; } catch (_) { /* тред потерян — остаётся история из БД */ }
  paintSessions(); paint();
}

function ask(message, intent = null, ui = {}) {
  if (!message) return;
  openChat();
  msgs.push({ role: "user", text: message.replace(/^\(.*\)$/, "").slice(0, 600) });
  pending = null; resetRun(); streamMsg = null; paint();
  send({ message, intent, ui });
}

// ---------- отрисовка ----------
function paint() { paintPill(); paintChat(); paintCard(); paintJudge(); paintTrace(); }

function stageHtml(label, state) { return `<span class="as ${state || ""}">${esc(label)}</span>`; }
function paintPill() {
  const active = agent.busy || run.trace.size || msgs.length;
  pill.classList.toggle("show", !!active);
  const w = run.worker || "Graph Navigator";
  const strip = $("#astrip");
  if (strip) strip.innerHTML = stageHtml("Supervisor", run.stage.sup) + "<i>→</i>" + stageHtml(w, run.stage.wrk) + "<i>→</i>" + stageHtml("Judge", run.stage.jdg) +
    (agent.busy ? `<span class="live">● cavab verir</span>` : "");
  if (!active) return;
  pill.innerHTML = stageHtml("Supervisor", run.stage.sup) + "<i>→</i>" + stageHtml(w, run.stage.wrk) + "<i>→</i>" + stageHtml("LLM-as-Judge", run.stage.jdg) +
    `<span class="cnt" title="Tapılan/baxılan qovşaqlar">${run.found.size ? "◉ " + run.found.size : "◌ 0"}</span><button data-topo title="LangGraph icra qrafı">qraf</button>`;
}

// ---- потоковый вывод: токены с сервера (token) копятся в m.full, а на экране текст «доезжает» плавно (по кадрам) ----
const RM = matchMedia("(prefers-reduced-motion: reduce)").matches;
let midSeq = 0, streamMsg = null, streamId = null, jsonId = null;

function typeInto(m, full) {
  m.full = full;
  if (RM) { m.text = full; m.typing = false; return; }
  m.typing = true;
  if (m.raf) return;
  const step = () => {
    const gap = m.full.length - m.text.length;
    if (gap > 0) m.text = m.full.slice(0, m.text.length + Math.max(1, Math.ceil(gap / 10)));   // чем больше отставание, тем быстрее
    const el = $("#achat") && $("#achat").querySelector(`[data-mid="${m.mid}"]`);
    if (el) { el.innerHTML = renderMd(m.text); const c = $("#achat"); c.scrollTop = c.scrollHeight; }
    if (m.text.length < m.full.length || m.open) m.raf = requestAnimationFrame(step);
    else { m.raf = 0; m.typing = false; if (el) { el.classList.remove("typing"); el.innerHTML = msgInner(m); } }
  };
  m.raf = requestAnimationFrame(step);
}

/** Текст ответа: токены (partial=true) дописывают текущий «печатающийся» пузырь, готовое сообщение — завершает его. */
function streamText(text, id, partial) {
  if (!streamMsg) { streamMsg = { role: "assistant", text: "", full: "", mid: "m" + ++midSeq, open: true }; streamId = id || null; msgs.push(streamMsg); paint(); }
  else if (partial && id && streamId && id !== streamId) { streamMsg.text = ""; streamMsg.full = ""; streamId = id; }   // новый вызов модели в том же ходе
  if (partial) { typeInto(streamMsg, streamMsg.full + text); return; }
  streamMsg.open = false; typeInto(streamMsg, text);   // готовый ответ — источник истины
}
const endStream = () => { if (streamMsg) { streamMsg.open = false; typeInto(streamMsg, streamMsg.full); } streamMsg = null; streamId = null; };

function msgInner(m) {
  const body = m.role === "user" ? esc(m.text).replace(/\n/g, "<br>") : renderMd(m.text);
  const ids = m.role === "assistant" && m.meta && m.meta.action ? (m.meta.action.focused_nodes || []).filter((i) => S.byId.has(i)).slice(0, 6) : [];
  const row = ids.length ? `<div class="am-on"><span class="m dim">qrafda</span>${ids.map((i) => chipHtml(S.byId.get(i))).join("")}</div>` : "";
  const fan = m.role === "assistant" && !m.typing && m.meta ? (m.meta.fan || (m.meta.action && m.meta.action.fanout)) : null;
  const map = fan && (fan.branches || []).length ? fanMapHtml(fan) : "";
  const u = m.role === "assistant" && m.usage ? usageHtml(m.usage) : "";
  return body + map + row + u;
}
function usageHtml(u) {
  const cost = u.local ? "$0.00 (lokal)" : fmtUsd(u.cost_usd);
  return `<div class="am-use">🤖 ${esc(u.model || "daxili parser")} · Giriş: ${fmtTok(u.input_tokens)} token · Çıxış: ${fmtTok(u.output_tokens)} token · 1 sorğu xərci: ${cost}</div>`;
}
function refreshMsg(m) { if (m.typing) return; const el = $("#achat") && $("#achat").querySelector(`[data-mid="${m.mid}"]`); if (el) el.innerHTML = msgInner(m); }

function aiErrHtml(m) {
  const e = m.aiErr, o = otherOf(e.provider), last = !!(agent.last && agent.last.message !== undefined);
  const sw = o && o.key ? `<button data-aiact="switch" title="Sorğunu ${esc(o.vendor)} vasitəsilə təkrarla">İkinci AI-a keç (${esc(o.label)})</button>`
    : `<button disabled title="${esc(o ? o.vendor : "İkinci AI")} üçün backend/.env faylında açar təyin edilməyib">İkinci AI-a keç — açar yoxdur</button>`;
  const rt = e.code === "RATE_LIMIT" ? `<button data-aiact="retry">Təkrarla</button>` : "";
  return `<div class="aierr"><b>${esc(e.message)}</b><div class="aibtns">${sw}${rt}<button data-aiact="offline">Daxili bazada axtarışla cavab ver</button></div></div>`;
}

function aiAction(act) {
  const last = agent.last; if (!last) return;
  const i = msgs.map((m) => !!m.aiErr).lastIndexOf(true);
  const e = i >= 0 ? msgs[i].aiErr : null;
  if (i >= 0) msgs.splice(i, 1);                                    // карточка ошибки заменяется новым ответом
  resetRun(); streamMsg = null; pending = null;
  if (act === "offline") { send(last, { provider: "offline", model: null }); }
  else if (act === "switch" && e) { const o = otherOf(e.provider); setAI({ provider: o.id }); send(last); }
  else send(last);
  paint();
}

function msgHtml(m) {
  if (m.aiErr) return `<div class="am assistant err">${aiErrHtml(m)}</div>`;
  return `<div class="am ${m.role}${m.err ? " err" : ""}${m.typing ? " typing" : ""}"${m.mid ? ` data-mid="${m.mid}"` : ""}>${msgInner(m)}</div>`;
}

function paintChat() {
  const dots = agent.busy && !pending && !msgs.some((m) => m.typing);   // точки «думает» — пока ответ ещё не начал печататься
  $("#achat").innerHTML = msgs.map(msgHtml).join("") + (dots ? `<div class="am assistant dots"><span></span><span></span><span></span></div>` : "");
  const c = $("#achat"); c.scrollTop = c.scrollHeight;
  const q = $("#aquick");
  const show = !msgs.length;
  q.style.display = show ? "" : "none";
  if (show) q.innerHTML = `<div class="m dim aiq-h">Yüklənmiş dərslər üzrə sürətli suallar</div><div class="cq-g">` +
    CHATQ.map(([ic, t], i) => `<button class="cq" data-cq="${i}"><b>${ic}</b><span>${esc(t)}</span></button>`).join("") + `</div>`;
  const send = $("#aform .send"); if (send) { send.textContent = agent.busy ? "■" : "➤"; send.title = agent.busy ? "Dayandır" : "Göndər"; }
}

function paintJudge() {
  const j = judgeRep, el = $("#ajudge");
  if (!j) { el.innerHTML = ""; return; }
  const bar = (l, v) => `<div class="jr"><span>${l}</span><div><i class="${v >= 0.75 ? "hi" : v >= 0.5 ? "mid" : "lo"}" style="width:${Math.round(v * 100)}%"></i></div><b>${Math.round(v * 100)}%</b></div>`;
  el.innerHTML = `<div class="m dim sh">LLM-hakim</div>${bar("Qovşaqlara əsaslanma", j.groundedness)}${bar("Uyğunluq", j.answer_relevance)}${bar("Marşrutun tamlığı", j.path_completeness)}` +
    ((j.unsupported_claims || []).length ? `<div class="jw">Qrafda dəstəyi yoxdur: ${j.unsupported_claims.map(esc).join("; ")}</div>` : "") + (j.rationale ? `<div class="jn">${esc(j.rationale)}</div>` : "");
}

function paintTrace() {
  const el = $("#atrace"), w = $("#atracew");
  if (w) w.style.display = run.trace.size || run.tools.length ? "" : "none";
  if (!run.trace.size && !run.tools.length) { el.innerHTML = ""; return; }
  const rows = [...run.trace.entries()], max = Math.max(1, ...rows.map(([, v]) => v.ms || 0));
  el.innerHTML = `<div class="m dim sh">Mini izləmə paneli</div>` +
    rows.map(([k, v]) => `<div class="tr${v.run ? " run" : ""}${v.err ? " bad" : ""}"><span>${esc(NODE_RU[k] || k)}</span><div><i style="width:${v.run ? 100 : Math.max(3, ((v.ms || 0) / max) * 100)}%"></i></div><b>${v.run ? "…" : fmtMs(v.ms)}</b></div>`).join("") +
    (run.tools.length ? `<div class="tools">${run.tools.map((t) => `<span class="tl${t.run ? " run" : ""}" title="${esc(t.input || "")}">${esc(t.name)}${t.ms != null ? " · " + fmtMs(t.ms) : ""}</span>`).join("<i>›</i>")}</div>` : "") +
    `<div class="tot m">token ${fmtTok(run.tin)}↑ ${fmtTok(run.tout)}↓ · ${fmtUsd(run.cost)}${run.ms ? " · " + fmtMs(run.ms) : ""}${run.model ? " · " + esc(run.model) : ""}</div>`;
}

// ---------- карточки: Approve/Edit/Reject и экзамен ----------
function paintCard() {
  const el = $("#acard");
  if (!pending) { el.innerHTML = ""; return; }
  if (pending.kind === "approval") el.innerHTML = approvalHtml(pending), bindApproval(el);
  else if (pending.kind === "exam_question") el.innerHTML = examHtml(pending), bindExam(el);
}

function approvalHtml(p) {
  const prop = p.proposal || {};
  const types = Object.keys(S.T);
  const ents = (prop.entities || []).map((e, i) => `
    <div class="pe" data-i="${i}">
      <div class="pe-h"><select data-f="type">${types.map((t) => `<option value="${t}"${t === e.type ? " selected" : ""}>${esc(S.T[t].label)}</option>`).join("")}</select>
        <input data-f="name" value="${esc(e.name)}"></div>
      <textarea data-f="summary" rows="2">${esc(e.summary || "")}</textarea>
      ${e.duplicate_of ? `<label class="dup"><input type="checkbox" data-f="keep"${e.keep_duplicate ? " checked" : ""}> «${esc(nameOf(e.duplicate_of))}» ilə oxşardır (${Math.round((e.similarity || 0) * 100)}%) — yenə də yarat</label>` : ""}
    </div>`).join("");
  const rels = (prop.relations || []).map((r) => `<span class="rc">${esc(r.src)} <em>${esc((S.K[r.kind] || {}).label || r.kind)}</em> ${esc(r.dst)}</span>`).join("");
  return `<div class="appr"><div class="m dim sh">Qərar tələb olunur · ${esc(p.title || "yeni qeyd")}</div>${ents}${rels ? `<div class="rels">${rels}</div>` : ""}
    <div class="ab"><button data-d="approve" class="ok">Approve</button><button data-d="edit">Edit → saxla</button><button data-d="reject" class="no">Reject</button></div></div>`;
}
function bindApproval(el) {
  el.querySelectorAll("[data-d]").forEach((b) => (b.onclick = () => {
    const d = b.dataset.d, base = JSON.parse(JSON.stringify(pending.proposal || {}));
    if (d === "edit") {
      el.querySelectorAll(".pe").forEach((row) => {
        const e = base.entities[+row.dataset.i], v = (f) => row.querySelector(`[data-f="${f}"]`);
        e.name = v("name").value.trim() || e.name; e.summary = v("summary").value.trim(); e.type = v("type").value;
        if (v("keep")) e.keep_duplicate = v("keep").checked;
      });
    } else if (d === "approve") el.querySelectorAll(".pe [data-f=keep]").forEach((c) => { base.entities[+c.closest(".pe").dataset.i].keep_duplicate = c.checked; });
    const payload = d === "reject" ? { decision: "reject" } : { decision: d, proposal: base };
    msgs.push({ role: "user", text: d === "reject" ? "✗ Rədd edildi" : d === "edit" ? "✓ Düzəlişlərlə təsdiqləndi" : "✓ Təsdiqləndi" });
    pending = null; agentFx.ghost(null); paint(); resume(payload);
  }));
}

function examHtml(p) {
  const names = (p.target_node_ids || []).map(nameOf).slice(0, 4).map((n) => `<span class="rc">${esc(n)}</span>`).join("");
  return `<div class="exam"><div class="m dim sh">Blits-imtahan · sual ${p.i} / ${p.n}</div><div class="q">${esc(p.question)}</div>${names ? `<div class="rels">${names}</div>` : ""}
    <div class="exsel"><span class="m dim">İmtahan modeli</span><span id="exmodel"></span></div><textarea id="exa" rows="3" placeholder="Cavabınız…"></textarea><div class="ab"><button data-x="go" class="ok">Cavabla</button><button data-x="stop">Bitir</button></div></div>`;
}
function bindExam(el) {
  mountSelector(el.querySelector("#exmodel"), "exam", { compact: true });
  const ta = el.querySelector("#exa"); setTimeout(() => ta && ta.focus(), 50);
  el.querySelector("[data-x=go]").onclick = () => {
    const v = ta.value.trim(); if (!v) return ta.focus();
    msgs.push({ role: "user", text: v }); pending = null; paint(); resume({ answer: v });
  };
  el.querySelector("[data-x=stop]").onclick = () => { pending = null; paint(); resume({ decision: "stop" }); };
  ta.onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) el.querySelector("[data-x=go]").click(); };
}

// ======================================================= события потока =======================================================
const lc = (s) => String(s || "").toLowerCase();
function applyViewport(mode) { if (S.cons && S.cons.source === "chat") return; if (mode && S.mode !== mode && ["network", "orbit", "clusters", "flow", "holdings", "vectors"].includes(mode)) setMode(mode); }
function pathKeys(ids) {
  const set = new Set();
  for (let i = 1; i < ids.length; i++) { const a = ids[i - 1], b = ids[i]; set.add(a < b ? `${a}-${b}` : `${b}-${a}`); }
  return set;
}
function showAction(a) {
  const focus = (a.focused_nodes || []).filter((id) => S.byId.has(id)), path = (a.highlighted_path || []).filter((id) => S.byId.has(id));
  lastIds = [...new Set([...path, ...focus])];
  focus.concat(path).forEach((id) => run.found.add(id));
  const cons = S.cons && S.cons.source === "chat";                  // созвездие уже ведёт камеру и подсветку
  if (path.length > 1 && !cons) { S.pathEdges = pathKeys(path); agentFx.route(path); } else agentFx.route(null);
  if (lastIds.length && !cons) {
    S.relFocus = { c: new Set(focus.map(nodeById)), all: new Set(lastIds.map(nodeById)) };    // подсветка найденного без карточки
    agentFx.flyTo(lastIds);
  }
  applyViewport(a.suggested_view_mode);
}

function onEvent(ev) {
  switch (ev.type) {
    case "run_start": agentFx.clearRoute(); S.pathEdges = null; S.relFocus = null; closeFan("chat"); run.fan = null; break;
    case "engine": { const e = $("#aeng"); if (e) { e.textContent = ev.mode === "offline" ? "daxili mühərrik" : "LLM"; e.className = "eng " + (ev.mode === "offline" ? "off" : "llm"); e.title = ev.mode === "offline" ? "Model seçilməyib və ya əlçatan deyil: cavabı PostgreSQL üzərində daxili semantik mühərrik qurur" : "Cavabı xarici model PostgreSQL məlumatları əsasında qurur"; } break; }
    case "fanout": {
      if (!(ev.branches || []).length) break;
      run.fan = ev; S.relFocus = null;
      ev.branches.forEach((b) => b.items.forEach((i) => run.found.add(i.id)));
      const fc = ev.center && S.byId.get(ev.center.id);
      if (fc) { if (S.sel) S.hooks.back(); openFan(ev, { source: "chat", seq: true, chain: ev.chain }); agentFx.sonar([fc.id]); }
      break;
    }
    case "agent_status": {
      const a = ev.agent;
      if (a === "supervisor") { run.stage.sup = ev.step === "route" ? "done" : "on"; if (ev.to) run.worker = WORKERS[ev.to] || run.worker; if (ev.step === "route") run.stage.wrk = "on"; }
      else if (a === "judge") { run.stage.sup = run.stage.wrk = "done"; run.stage.jdg = "on"; }
      else { run.stage.sup = "done"; run.stage.wrk = "on"; run.worker = WORKERS[a] || run.worker; }
      break;
    }
    case "node_start": run.trace.set(ev.node, { run: true, ms: 0 }); break;
    case "node_end": run.trace.set(ev.node, { ms: ev.ms, err: ev.error }); break;
    case "llm": run.tin += ev.tokens_in || 0; run.tout += ev.tokens_out || 0; run.cost += ev.cost || 0; run.model = ev.model || run.model; break;
    case "tool_start": run.tools.push({ name: ev.tool, input: ev.input, run: true }); break;
    case "tool_end": { const t = [...run.tools].reverse().find((x) => x.name === ev.tool && x.run); if (t) { t.run = false; t.ms = ev.ms; } break; }
    case "sonar": (ev.ids || []).forEach((id) => run.found.add(id)); agentFx.sonar(ev.ids); break;
    case "viewport": {
      applyViewport(ev.mode);
      const ids = (ev.focus_node_ids || []).filter((id) => S.byId.has(id));
      if (ids.length) { agentFx.flyTo(ids); ids.forEach((id) => run.found.add(id)); }
      if ((ev.highlight_edges || []).length) { S.pathEdges = new Set(ev.highlight_edges.map(([a, b]) => (a < b ? `${a}-${b}` : `${b}-${a}`))); }
      break;
    }
    case "action": showAction(ev); break;
    case "token":
      if (!ev.text || jsonId === ev.id) return;
      if (!streamMsg && ev.text.trimStart().startsWith("{")) { jsonId = ev.id; return; }   // структурный JSON-ответ модели — не для чата
      streamText(ev.text, ev.id, true); return;   // точечное обновление DOM, полная перерисовка не нужна
    case "message":
      if (ev.text) {
        if (streamMsg) { streamText(ev.text, null, false); streamMsg = null; streamId = null; }
        else if (!msgs.some((m) => (m.full || m.text) === ev.text)) { const m = { role: "assistant", text: "", mid: "m" + ++midSeq }; msgs.push(m); typeInto(m, ev.text); }
      }
      break;
    case "judge": judgeRep = ev; run.stage.jdg = "done"; break;
    case "interrupt":
      pending = ev; run.stage.wrk = "on";
      if (ev.kind === "approval") {
        const prop = ev.proposal || {}, near = new Set();
        for (const e of prop.entities || []) if (e.duplicate_of) near.add(e.duplicate_of);
        for (const r of prop.relations || []) for (const nm of [r.src, r.dst]) { const n = S.N.find((x) => lc(x.name) === lc(nm)); if (n) near.add(n.id); }
        agentFx.ghost({ label: (prop.entities && prop.entities[0] && prop.entities[0].name) || ev.title, near: [...near] });
        agentFx.sonar([...near]);
      }
      break;
    case "exam_result": {
      agentFx.marks(ev.mastered, ev.review);
      const col = ev.score >= 7 ? "✓" : ev.score >= 5 ? "~" : "✗";
      msgs.push({ role: "assistant", text: `${col} Qiymət ${ev.score}/10. ${ev.feedback || ""}`.trim() });
      break;
    }
    case "committed": {
      const made = ev.created || [], n = made.length;
      let fresh = [];
      try { fresh = appendGraph({ nodes: made.map((c) => ({ id: c.id, name: c.name, type: c.type, lens: c.lens, summary: c.summary })), edges: ev.edges || [] }); } catch (e) { console.warn("appendGraph", e); }
      const live = fresh.length === n;
      msgs.push({ role: "assistant", text: `Bazaya əlavə olundu: ${n} qeyd, əlaqə: ${ev.relations || 0}.` + (live ? " Qovşaq artıq xəritədədir." : " Yeni qovşaqları görmək üçün xəritəni yeniləyin (F5) — dialoq saxlanılacaq.") });
      agentFx.ghost(null);
      if (fresh.length) { agentFx.flyTo(fresh.map((f) => f.id)); agentFx.sonar(fresh.map((f) => f.id)); }
      break;
    }
    case "rejected": agentFx.ghost(null); break;
    case "telemetry_total": run.ms = ev.ms || run.ms; run.tin = ev.tokens_in ?? run.tin; run.tout = ev.tokens_out ?? run.tout; run.cost = ev.cost ?? run.cost; break;
    case "final":
      endStream();
      { const lastA = [...msgs].reverse().find((m) => m.role === "assistant" && !m.kind); if (lastA && !ev.interrupted && ((ev.action && (ev.action.focused_nodes || []).length) || run.fan)) lastA.meta = { ...(lastA.meta || {}), ...(ev.action ? { action: ev.action } : {}), ...(run.fan ? { fan: run.fan } : {}) }; if (lastA) refreshMsg(lastA); }
      if (ev.answer && !msgs.some((m) => (m.full || m.text) === ev.answer) && !ev.interrupted) msgs.push({ role: "assistant", text: ev.answer });
      if (ev.usage && !ev.interrupted) { const la = [...msgs].reverse().find((m) => m.role === "assistant" && !m.kind && !m.aiErr); if (la) { la.usage = ev.usage; refreshMsg(la); } }
      if (!ev.interrupted) { run.stage = { sup: "done", wrk: "done", jdg: run.stage.jdg || "done" }; agentFx.ghost(null); }
      if (ev.route && ev.route.intent === "exam") agentApi.mastery().then((m) => agentFx.loadMastery(m.mastery)).catch(() => {});
      break;
    case "ai_error": {            // кончились токены / ключ недействителен / rate limit / нет ключа: карточка с кнопками
      endStream(); pending = null;
      msgs.push({ role: "assistant", text: ev.message, err: true, aiErr: ev });
      break;
    }
    case "error": endStream(); msgs.push({ role: "assistant", text: "Agent xətası: " + ev.message, err: true }); pending = null; break;
    case "run_end": endStream(); loadSessions(); if (!pending) { for (const v of run.trace.values()) v.run = false; for (const t of run.tools) t.run = false; } break;
    default: return;
  }
  paint();
}

// ======================================================= топология LangGraph =======================================================
async function showTopology() {
  let g;
  try { g = await agentApi.topology(); } catch (e) { msgs.push({ role: "assistant", text: "Topologiya əlçatan deyil: " + e.message, err: true }); dock.classList.add("show"); return paint(); }
  const ids = g.nodes.map((n) => n.id), out = new Map(ids.map((i) => [i, []]));
  g.edges.forEach((e) => out.get(e.source) && out.get(e.source).push(e));
  const level = new Map([["__start__", 0]]), q = ["__start__"];
  while (q.length) { const a = q.shift(); for (const e of out.get(a) || []) if (!level.has(e.target)) { level.set(e.target, level.get(a) + 1); q.push(e.target); } }
  ids.forEach((i) => level.has(i) || level.set(i, 0));
  const cols = [], pos = new Map(), W = 150, H = 26, GX = 54, GY = 14;
  ids.forEach((i) => { const l = level.get(i); (cols[l] = cols[l] || []).push(i); });
  cols.forEach((c, x) => c && c.forEach((i, y) => pos.set(i, [x * (W + GX) + 12, y * (H + GY) + 12])));
  const w = cols.length * (W + GX), h = Math.max(...cols.map((c) => (c ? c.length : 0))) * (H + GY) + 24;
  const ran = (id) => run.trace.has(id) || [...run.trace.keys()].some((k) => id.split(":").pop() === k);
  const label = (id) => (id === "__start__" ? "START" : id === "__end__" ? "END" : id.replace(/^.*:/, ""));
  const edges = g.edges.map((e) => {
    const a = pos.get(e.source), b = pos.get(e.target); if (!a || !b) return "";
    const x1 = a[0] + W, y1 = a[1] + H / 2, x2 = b[0], y2 = b[1] + H / 2, back = x2 <= x1, mx = (x1 + x2) / 2;
    const d = back ? `M${a[0] + W / 2},${a[1] + H} C${a[0] + W / 2},${a[1] + H + 30} ${b[0] + W / 2},${b[1] - 30} ${b[0] + W / 2},${b[1]}` : `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`;
    return `<path d="${d}" class="te${e.conditional ? " c" : ""}" marker-end="url(#ar)"/>`;
  }).join("");
  const nodes = ids.map((i) => { const p = pos.get(i); return `<g transform="translate(${p[0]},${p[1]})" class="tn${ran(i) ? " ran" : ""}${i.startsWith("__") ? " io" : ""}"><rect width="${W}" height="${H}" rx="6"/><text x="${W / 2}" y="${H / 2 + 3.5}" text-anchor="middle">${esc(label(i).slice(0, 22))}</text></g>`; }).join("");
  let m = $("#atopo"); if (m) m.remove();
  m = document.createElement("div"); m.id = "atopo"; m.className = "glass show";
  m.innerHTML = `<div class="gh m"><span>İcra qrafı · LangGraph</span><button data-x>×</button></div><div class="gb"><div class="tw"><svg width="${w}" height="${h}"><defs><marker id="ar" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 8,4 0,8z"/></marker></defs>${edges}${nodes}</svg></div>
    <div class="m dim tleg"><span class="tn ran"><i></i></span> son sorğuda icra olunub &nbsp; <span class="te c"><i></i></span> şərti keçid</div></div>`;
  document.body.appendChild(m);
  m.querySelector("[data-x]").onclick = () => m.remove();
}

// ======================================================= запуск =======================================================
async function restoreThread() {
  if (!agent.thread) { paint(); return; }
  await openSession(agent.thread);               // история из PostgreSQL; ожидающая пауза графа (Approve/экзамен) — из чекпоинтера
  if (msgs.length || pending) { openChat(); }
}

(async function boot() {
  await new Promise((res) => { const t = setInterval(() => { if (S.meta && S.byId && $("#right")) { clearInterval(t); res(); } }, 150); });
  initFolds(); initCrumbs(); initLensTags(); initQuick(); buildDock(); initOrbitStudio(); initMotion();
  agent.on(onEvent);
  agentApi.mastery().then((m) => agentFx.loadMastery(m.mastery)).catch(() => { /* агенты не подключены */ });
  restoreThread(); paint();
  window.VectAgent = { ask, show: openChat, hide: closeChat, S, get msgs() { return msgs; } };   // S — для отладки из консоли
})();
