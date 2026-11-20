// AI seçimi: ayrı ssenarilər üçün BAĞIMSIZ seçimlər (provayder + model), hər biri localStorage-də ayrıca saxlanılır:
//   chat_model   — AI çat (çat başlığındakı [AI ▾ | Model ▾])
//   ingest_model — dərslərin Notion-dan yüklənməsi (yükləmə pəncərəsi)
//   exam_model   — imtahan və hakim (imtahan kartı)
// Heç bir model .env-də saxlanılmır: backend həmişə provider/model-i sorğudan alır. Hazır siyahıdan başqa, «✏️ Öz modelini yaz...»
// ilə istənilən model adı yazıla bilər. Açarların statusu (yaşıl/boz nöqtə) GET /api/ai/status-dan gəlir; açarları server vermir.
// Göndərməzdən əvvəl 1 sorğunun təxmini qiyməti GET /api/ai/estimate ilə hesablanır (qiymət cədvəli yalnız backend-də).
const KEYS = { chat: "chat_model", ingest: "ingest_model", exam: "exam_model" };
const CUSTOM = "__custom__", INHERIT = "inherit", OFFLINE = "offline";
const FALLBACK = {
  providers: [
    { id: "anthropic", label: "Claude", vendor: "Anthropic", key: false, models: ["claude-sonnet-4-6", "claude-haiku-4-5-20251001", "claude-opus-4-6"] },
    { id: "openai", label: "GPT", vendor: "OpenAI", key: false, models: ["gpt-4o", "gpt-4o-mini", "o3-mini"] },
  ],
};
const FIRST = { anthropic: "claude-sonnet-4-6", openai: "gpt-4o-mini" };       // yalnız interfeysin ilk açılışı üçün təklif (serverə gizli əvəzetmə yox)

const fresh = (provider) => ({ provider, model: FIRST[provider] || "", builtin: false, custom: false, last: {} });
export const AI = { status: FALLBACK, ready: false, chat: fresh("anthropic"), ingest: fresh("anthropic"), exam: { ...fresh(""), provider: "inherit", model: "" } };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const TASKS = ["chat", "ingest", "exam"];

export const prov = (id) => AI.status.providers.find((p) => p.id === id) || AI.status.providers[0];
export const otherOf = (id) => AI.status.providers.find((p) => p.id !== id);
const inList = (p, m) => prov(p).models.includes(m);

for (const t of TASKS) {
  try {
    const o = JSON.parse(localStorage.getItem(KEYS[t]) || "null");
    if (o && typeof o === "object") AI[t] = { ...AI[t], ...o, last: o.last || {} };
  } catch (_) { /* ilk açılış */ }
}
const save = (t) => { try { localStorage.setItem(KEYS[t], JSON.stringify(AI[t])); } catch (_) { /* gizli rejim */ } };
const emit = (t) => dispatchEvent(new CustomEvent("vm:ai", { detail: { task: t } }));

function fix(t) {                                           // seçim həmişə etibarlıdır: provayder iki-dən biri (və ya inherit/offline), model boş deyil
  const s = AI[t];
  if (s.provider === "inherit" && t === "exam") { s.builtin = false; return; }
  if (s.provider === OFFLINE || s.builtin) { s.provider = OFFLINE; s.builtin = true; return; }
  if (!AI.status.providers.some((p) => p.id === s.provider)) s.provider = AI.status.providers[0].id;
  if (!s.model) s.model = s.last[s.provider] || FIRST[s.provider] || prov(s.provider).models[0];
  if (!s.custom && !inList(s.provider, s.model)) s.custom = true;      // yadda saxlanmış sərbəst model
}
TASKS.forEach(fix);

/** patch: {provider?, model?, custom?}. Provayder dəyişəndə həmin provayderdə axırıncı seçilmiş (və ya ilk) model qoyulur. */
export function setAI(patch, task = "chat") {
  const s = AI[task];
  if (patch.provider === OFFLINE) { s.builtin = true; s.provider = OFFLINE; }
  else if (patch.provider === INHERIT && task === "exam") { s.provider = INHERIT; s.builtin = false; }
  else if (patch.provider) {
    if (!s.builtin && s.provider !== INHERIT && s.model) s.last[s.provider] = s.model;
    s.builtin = false; s.provider = patch.provider;
    s.model = patch.model || s.last[patch.provider] || FIRST[patch.provider] || prov(patch.provider).models[0];
    s.custom = !inList(s.provider, s.model);
  } else if (patch.model !== undefined) {
    s.model = String(patch.model).trim();
    if (!s.custom || inList(s.provider, s.model)) s.custom = !inList(s.provider, s.model);
  }
  if (patch.custom !== undefined) s.custom = !!patch.custom;
  if (s.provider !== OFFLINE && s.provider !== INHERIT && s.model) s.last[s.provider] = s.model;
  fix(task); save(task); emit(task);
}

export async function loadAI() {
  try { const r = await fetch("/api/ai/status"); if (r.ok) AI.status = await r.json(); } catch (_) { /* backend əlçatmazdır: ilkin dəyərlər */ }
  TASKS.forEach(fix); AI.ready = true; TASKS.forEach(emit);
  return AI.status;
}

/** Sorğu cütü: HƏMİŞƏ interfeysdə seçilmiş provider + model (daxili rejimdə — offline). */
const pair = (s) => (s.builtin || s.provider === OFFLINE ? { provider: OFFLINE, model: null } : { provider: s.provider, model: s.model });
export const selection = (over = {}) => ({ ...pair(AI.chat), ...over });              // çat
export const lessonAi = () => { const p = pair(AI.ingest); return { ...p, use_llm: p.provider !== OFFLINE }; };   // dərs yükləmə
export function examSelection() {                                                         // imtahan/hakim: seçilməyibsə çatın modeli
  const s = AI.exam;
  if (s.provider === INHERIT) return {};
  const p = pair(s);
  return { exam_provider: p.provider, exam_model: p.model };
}
export const current = (task) => (task === "exam" && AI.exam.provider === INHERIT ? pair(AI.chat) : pair(AI[task]));

// ---------- qiymət göstəricisi ----------
const costCache = new Map();
export const fmtUsd = (v) => (v == null ? "—" : v === 0 ? "$0.00" : v >= 0.001 ? "$" + v.toFixed(4) : "$" + Number(v.toFixed(5)).toString());
export const fmtTok = (n) => Number(n || 0).toLocaleString("en-US");
export async function estimate(task) {
  const p = current(task);
  const key = `${p.provider}|${p.model}|${task}`;
  if (costCache.has(key)) return costCache.get(key);
  let label = p.provider === OFFLINE ? "1 sorğu = $0.00 (lokal)" : "1 sorğu ≈ …";
  try {
    const q = new URLSearchParams({ task });
    if (p.provider !== OFFLINE) { q.set("provider", p.provider); q.set("model", p.model || ""); }
    const r = await fetch("/api/ai/estimate?" + q); if (r.ok) label = (await r.json()).label;
  } catch (_) { /* göstərici məcburi deyil */ }
  costCache.set(key, label);
  return label;
}

// ---------- [AI ▾ | Model ▾] seçici ----------
function selectorHtml(task, local) {
  const s = AI[task], P = AI.status.providers, off = s.builtin || s.provider === OFFLINE, inh = s.provider === INHERIT;
  const p = off || inh ? null : prov(s.provider);
  const provOpts = `${task === "exam" ? `<option value="${INHERIT}"${inh ? " selected" : ""}>↩ Çatın modeli</option>` : ""}${P.map((x) => `<option value="${x.id}"${!off && !inh && x.id === s.provider ? " selected" : ""}>${x.key ? "🟢" : "⚪"} ${esc(x.label)}</option>`).join("")}<option value="${OFFLINE}"${off ? " selected" : ""}>${esc(local)}</option>`;
  const dot = p ? `<i class="kd ${p.key ? "ok" : ""}" title="${p.key ? "Açar backend/.env faylında təyin edilib" : "Açar backend/.env faylında təyin edilməyib"}"></i>` : `<i class="kd ok" title="${inh ? "Çatın modeli istifadə olunur" : "Tokensiz, lokal"}"></i>`;
  const modelSel = p ? `<select class="am" aria-label="Model">${p.models.map((m) => `<option${!s.custom && m === s.model ? " selected" : ""}>${esc(m)}</option>`).join("")}<option value="${CUSTOM}"${s.custom ? " selected" : ""}>✏️ Öz modelini yaz...</option></select>${s.custom ? `<input class="amx" type="text" value="${esc(s.model)}" placeholder="Sərbəst model adı" spellcheck="false" aria-label="Sərbəst model adı">` : ""}` : "";
  return `<span class="aipill" data-task="${task}" title="Bu ssenarinin AI-ı: ${p ? esc(p.vendor) + " · " + esc(s.model) : off ? "daxili (tokensiz)" : "çatla eyni"}">${dot}
    <select class="ap" aria-label="AI">${provOpts}</select>${modelSel}</span><span class="aicost" data-cost="${task}"></span>`;
}

/** Seçicini konteynerə çəkir və həmin ssenari üçün başqa seçicilərlə sinxron saxlayır. */
export function mountSelector(root, task, opts = {}) {
  const local = opts.local || (task === "ingest" ? "Daxili parser (tokensiz)" : "Daxili axtarış (tokensiz)");
  const paint = () => {
    root.innerHTML = selectorHtml(task, local);
    const ap = root.querySelector(".ap"), am = root.querySelector(".am"), amx = root.querySelector(".amx");
    ap.onchange = () => setAI({ provider: ap.value }, task);
    if (am) am.onchange = () => (am.value === CUSTOM ? setAI({ custom: true }, task) : setAI({ model: am.value, custom: false }, task));
    if (amx) {
      const apply = () => { if (amx.value.trim()) setAI({ model: amx.value.trim(), custom: true }, task); };
      amx.onchange = apply; amx.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); apply(); } };
      if (opts.focusCustom !== false && root._focusX) { amx.focus(); amx.select(); }
    }
    root._focusX = false;
    estimate(task).then((t) => { const c = root.querySelector(".aicost"); if (c) c.textContent = t; });
  };
  root.addEventListener("change", (e) => { if (e.target.classList && e.target.classList.contains("am") && e.target.value === CUSTOM) root._focusX = true; }, true);
  paint();
  addEventListener("vm:ai", (e) => { const t = e.detail && e.detail.task; if ((!t || t === task || (task === "exam" && t === "chat")) && root.isConnected) paint(); });
  return paint;
}

// ---------- dərs yükləmə pəncərəsi üçün panel ----------
/** Yükləmədən əvvəl AI seçimi: Claude / GPT / daxili parser + model + 1 sorğu qiyməti. ingest_model-ə bağlıdır. */
export const aiPanelHtml = (id) => `<div class="aipanel" id="${id}"><div class="aipt">Dərsləri hansı AI təhlil edib əlaqələri quracaq:</div><div class="aislot"></div></div>`;
export const bindAiPanel = (root) => mountSelector(root.querySelector(".aislot"), "ingest", { local: "Daxili parser (tokensiz)" });
