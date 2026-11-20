// LTC Lab: dərs qovluqları (sol panel), «Dərs oxuyucusu və redaktoru» pəncərəsi, alt mövzuya budaq / dərsə qeyd əlavə etmə,
// AI ilə əlaqə namizədləri (çekboks təsdiqi), qovşaq redaktəsi/silinməsi və əlaqənin silinməsi. Hamısı canlı: səhifə yenilənmir.
import { S, $, esc, courseOk, READONLY, fold, hl, monthThemes, NO_THEME } from "./state.js";
import { api } from "./api.js";
import { liveSync, pulsePair } from "./graphlive.js";
import { render as renderPanel } from "./panels.js";
import { renderMd } from "./md.js";
import { mountSelector, lessonAi, fmtUsd, fmtTok, loadAI, AI } from "./ai.js";
import { renderFilters } from "./lessons.js";

const MONTHS = ["1st month", "2nd Month", "3rd Month", "4th month", "5th month"];
const ORD = { 1: "ci", 2: "ci", 3: "cü", 4: "cü", 5: "ci" };
const monthLabel = (m) => { const k = String(m || "").trim().match(/^(\d)/); return k ? `${k[1]}-${ORD[k[1]] || "ci"} ay` : m || "—"; };
const el = (h) => { const d = document.createElement("div"); d.innerHTML = h.trim(); return d.firstChild; };
const msg = (root, text, kind = "") => { const m = root.querySelector(".em-msg"); if (m) { m.textContent = text || ""; m.className = "em-msg " + kind; } };
const tr = (s, n) => { s = String(s || ""); return s.length > n ? s.slice(0, n - 1) + "…" : s; };

// ------------------------------------------------------------------------------------------------ ayın qovluğu (2-ci addım üçün siyahı)
export function openMonth(month) {
  const mains = S.N.filter((n) => n.lvl === "main" && n.month === month && (!S.course.ltype || n.ltype === S.course.ltype)).sort((a, b) => (a.num ?? 1e9) - (b.num ?? 1e9) || a.id - b.id);
  const subs = new Map(), notes = new Map();
  for (const n of S.N) { if (n.lvl === "sub" && n.parent) subs.set(n.parent, (subs.get(n.parent) || 0) + 1); else if (n.lvl === "note" && n.parent) notes.set(n.parent, (notes.get(n.parent) || 0) + 1); }
  const row = (n) => {
    const yt = n.yt || "";
    return `<div class="mrow" data-open="${n.id}">
      <div class="mr-t"><b>${esc(n.label || n.name)}</b>
        <span class="pill ${n.ltype === "Mentor" ? "mentor" : "mainp"}">${esc(n.ltype || "Main")}</span></div>
      <div class="mr-m m dim"><span>Alt mövzular: <b>${subs.get(n.id) || 0}</b></span><span>Qeydlər: <b>${notes.get(n.id) || 0}</b></span></div>
      <div class="mr-a">${yt ? `<a class="yt sm" href="${esc(yt)}" target="_blank" rel="noopener" data-yt>▶ YouTube</a>` : ""}<button class="eb-btn" data-show="${n.id}">Sferada göstər</button></div></div>`;
  };
  const groups = new Map();
  for (const n of mains) { const t = n.theme || NO_THEME; if (!groups.has(t)) groups.set(t, []); groups.get(t).push(n); }
  const order = [...groups.keys()].sort((a, b) => (a === NO_THEME) - (b === NO_THEME) || Math.min(...groups.get(a).map((x) => x.num ?? 1e9)) - Math.min(...groups.get(b).map((x) => x.num ?? 1e9)));
  const named = order.filter((t) => t !== NO_THEME).length;
  const rows = order.map((t) => (named || t !== NO_THEME ? `<div class="mtheme"><span class="mt-n">${esc(t)}</span><em>${groups.get(t).length} dərs</em></div>` : "") + groups.get(t).map(row).join("")).join("");
  const m = modal(`<div class="rd-top"><span class="m dim">Papka</span><div class="rd-actions"><button class="eb-x" data-x>×</button></div></div>
    <h1 class="rd-title">📁 ${esc(monthLabel(month))} — Dərslər siyahısı</h1>
    <div class="m dim" style="margin-bottom:12px">${mains.length} dərs${named ? ` · ${named} mövzu` : ""}</div>
    <div class="mlist">${rows || `<div class="note">Bu ayda hələ dərs yoxdur.</div>`}</div>`, "month");
  m.addEventListener("click", (e) => {
    if (e.target.closest("[data-yt]")) return;
    const sh = e.target.closest("[data-show]");
    if (sh) { const n = S.byId.get(+sh.dataset.show); if (n) { m.close(); S.hooks.pick(n); } return; }
    const r = e.target.closest("[data-open]");
    if (r) { m.close(); openReader(+r.dataset.open, false, { month }); }   // 2-ci addım: dərsin tam oxuyucusu
  });
}

// ------------------------------------------------------------------------------------------------ ümumi pəncərə
function modal(html, cls = "") {
  const m = el(`<div class="em ${cls}"><div class="eb">${html}</div></div>`);
  document.body.appendChild(m);
  requestAnimationFrame(() => m.classList.add("open"));
  const close = () => { m.classList.remove("open"); setTimeout(() => m.remove(), 180); document.removeEventListener("keydown", esc_); };
  const esc_ = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", esc_);
  m.addEventListener("mousedown", (e) => { if (e.target === m) close(); });
  m.querySelectorAll("[data-x]").forEach((b) => (b.onclick = close));
  m.close = close;
  return m;
}
const field = (label, input) => `<label class="ef"><span class="m dim">${label}</span>${input}</label>`;

// ------------------------------------------------------------------------------------------------ oxuyucu / redaktor
export async function openReader(id, edit = false, opts = {}) {
  let d;
  try { d = await api.lessonFull(id); } catch (e) { return alert(String(e.message || e)); }
  const m = modal(`<div class="rd-loading">Yüklənir…</div>`, "reader");
  const paint = (editing) => { m.querySelector(".eb").innerHTML = editing ? editHtml(d, opts) : viewHtml(d, opts); (editing ? bindEdit : bindView)(m, d, paint, opts); };
  paint(edit && !READONLY);
}

function viewHtml(d, opts = {}) {
  const subHtml = (s) => `<section class="rs-sub" data-sid="${s.id}">
      <h3><span class="m dim">${s.idx != null ? s.idx : ""}</span> ${esc(s.name)}</h3>
      <div class="md">${renderMd(s.content || s.summary || "", { chips: false })}</div>
      ${(s.branches || []).map((b) => `<div class="rs-br"><h4>🌿 ${esc(b.name)}</h4><div class="md">${renderMd(b.content || b.summary || "", { chips: false })}</div></div>`).join("")}
    </section>`;
  const notes = (d.notes || []).map((n) => `<div class="rs-note"><b>📝 ${esc(n.name)}</b><div class="md">${renderMd(n.content || n.summary || "", { chips: false })}</div></div>`).join("");
  const links = (d.links || []).map((l) => `<span class="chip lk" data-goto="${l.id}" title="${esc(l.reason || "")}">${esc(l.label || "")} · ${esc(l.name)}</span>`).join("");
  const back = opts.month ? `<button class="eb-btn" data-back>← ${esc(monthLabel(opts.month))} qovluğuna qayıt</button>` : "";
  return `<div class="rd-top"><div class="rd-actions">${back}
      ${d.youtube_url ? `<a class="yt" href="${esc(d.youtube_url)}" target="_blank" rel="noopener">▶ YouTube-da izlə</a>` : ""}
      ${READONLY ? "" : `<button class="eb-btn" data-edit>✏️ Redaktə et</button>`}
      <button class="eb-x" data-x title="Bağla (Esc)">×</button></div></div>
    <h1 class="rd-title">${esc(d.label || d.name)}</h1>
    <div class="rd-meta">
      <span class="pill">${esc(monthLabel(d.month))}</span><span class="pill ${d.lesson_type === "Mentor" ? "mentor" : "mainp"}">${esc(d.lesson_type || "Main")}</span>
      ${d.date ? `<span class="pill">${esc(d.date)}</span>` : ""}${d.topics ? `<span class="pill soft">${esc(d.topics)}</span>` : ""}</div>
    ${d.summary ? `<p class="rd-sum">${esc(d.summary)}</p>` : ""}
    <div class="rd-body">${(d.subs || []).length ? d.subs.map(subHtml).join("") : `<div class="md">${renderMd(d.text || "", { chips: false })}</div>`}</div>
    ${notes ? `<div class="rd-notes"><div class="m dim">Müəllim qeydləri</div>${notes}</div>` : ""}
    ${links ? `<div class="rd-links"><div class="m dim">Digər dərslərlə əlaqələr</div>${links}</div>` : ""}`;
}

function bindView(m, d, paint, opts = {}) {
  const bk = m.querySelector("[data-back]"); if (bk) bk.onclick = () => { m.close(); openMonth(opts.month); };
  const b = m.querySelector("[data-edit]"); if (b) b.onclick = () => paint(true);
  m.querySelectorAll("[data-x]").forEach((x) => (x.onclick = m.close));
  m.querySelectorAll("[data-goto]").forEach((c) => (c.onclick = () => { const n = S.byId.get(+c.dataset.goto); if (n) { m.close(); S.hooks.pick(n); } }));
}

function editHtml(d, opts = {}) {
  const months = (S.meta && S.meta.course && S.meta.course.months) || MONTHS;
  const subs = (d.subs || []).map((s) => `<div class="es" data-sid="${s.id}">
      <div class="es-h"><input class="fld es-n" value="${esc(s.name)}" placeholder="Alt mövzunun adı"><button type="button" class="eb-btn red" data-sdel title="Bu alt mövzunu sil">🗑️</button></div>
      <textarea class="fld es-c" rows="4" placeholder="Mətn">${esc(s.content || s.summary || "")}</textarea>
      ${(s.branches || []).map((b) => `<div class="es es-b" data-sid="${b.id}"><div class="es-h"><span>🌿</span><input class="fld es-n" value="${esc(b.name)}"><button type="button" class="eb-btn red" data-sdel>🗑️</button></div><textarea class="fld es-c" rows="3">${esc(b.content || b.summary || "")}</textarea></div>`).join("")}
    </div>`).join("");
  const notes = (d.notes || []).map((n) => `<div class="es es-note" data-sid="${n.id}"><div class="es-h"><span>📝</span><input class="fld es-n" value="${esc(n.name)}"><button type="button" class="eb-btn red" data-sdel>🗑️</button></div><textarea class="fld es-c" rows="3">${esc(n.content || n.summary || "")}</textarea></div>`).join("");
  return `<div class="rd-top"><span class="m dim">✏️ Redaktə rejimi</span><div class="rd-actions"><button class="eb-btn" data-cancel>Ləğv et</button><button class="eb-btn pri" data-save>Yadda saxla</button><button class="eb-x" data-x>×</button></div></div>
    <div class="ed-grid">
      ${field("Başlıq / nömrə", `<input class="fld" id="ed-title" value="${esc(d.title || d.label || d.name)}">`)}
      ${field("Ay", `<select class="fld" id="ed-month">${months.map((x) => `<option value="${esc(x)}"${x === d.month ? " selected" : ""}>${monthLabel(x)}</option>`).join("")}</select>`)}
      ${field("Dərs növü", `<select class="fld" id="ed-type">${["Main", "Mentor"].map((x) => `<option${x === d.lesson_type ? " selected" : ""}>${x}</option>`).join("")}</select>`)}
      ${field("Tarix", `<input class="fld" id="ed-date" value="${esc(d.date || "")}">`)}
      ${field("YouTube keçidi", `<input class="fld" id="ed-yt" value="${esc(d.youtube_url || "")}" placeholder="https://youtu.be/…">`)}
      ${field("Mövzu (ayın qrupu)", `<input class="fld" id="ed-theme" list="ed-themes" value="${esc(d.theme || "")}" placeholder="məs. Python-a Giriş" autocomplete="off"><datalist id="ed-themes">${monthThemes(d.month).map((t) => `<option value="${esc(t)}">`).join("")}</datalist>`)}
      ${field("Mövzular (Topics)", `<input class="fld" id="ed-topics" value="${esc(d.topics || "")}">`)}
    </div>
    ${field("Qısa xülasə", `<textarea class="fld" id="ed-sum" rows="2">${esc(d.summary || "")}</textarea>`)}
    ${field("Dərsin tam mətni <i class='dim'>(dəyişsə, alt mövzular yenidən qurulur)</i>", `<textarea class="fld" id="ed-text" rows="9">${esc(d.text || "")}</textarea>`)}
    <div class="m dim ed-sec">Alt mövzular (hər birini ayrıca redaktə et / sil)</div><div id="ed-subs">${subs || `<div class="note">Alt mövzu yoxdur.</div>`}</div>
    ${notes ? `<div class="m dim ed-sec">Müəllim qeydləri</div><div id="ed-notes">${notes}</div>` : ""}
    <div class="em-msg"></div>`;
}

function bindEdit(m, d, paint, opts = {}) {
  m.querySelectorAll("[data-x]").forEach((x) => (x.onclick = m.close));
  m.querySelector("[data-cancel]").onclick = () => paint(false);
  m.querySelectorAll("[data-sdel]").forEach((b) => (b.onclick = () => { const row = b.closest(".es"); row.classList.toggle("del"); b.textContent = row.classList.contains("del") ? "↩︎" : "🗑️"; }));
  m.querySelector("[data-save]").onclick = async () => {
    const v = (id) => m.querySelector(id).value;
    const body = { title: v("#ed-title").trim(), month: v("#ed-month"), lesson_type: v("#ed-type"), date: v("#ed-date").trim(), youtube_url: v("#ed-yt").trim(), topics: v("#ed-topics").trim(), theme: v("#ed-theme").trim() };
    const sum = v("#ed-sum").trim(); if (sum !== (d.summary || "").trim()) body.summary = sum;   // dəyişməyibsə mətnə görə avtomatik yenilənsin
    const text = v("#ed-text"), textChanged = text.trim() !== (d.text || "").trim();
    if (textChanged) body.text = text;
    else {   // mətn dəyişməyibsə: yalnız dəyişən / silinən alt mövzu, budaq və qeydlər
      const orig = new Map(); const walk = (x) => { orig.set(x.id, x); (x.branches || []).forEach(walk); }; (d.subs || []).forEach(walk); (d.notes || []).forEach(walk);
      const nodes = [];
      m.querySelectorAll(".es").forEach((row) => {
        const id = +row.dataset.sid, o = orig.get(id); if (!o) return;
        if (row.classList.contains("del")) return nodes.push({ id, delete: true });
        const name = row.querySelector(".es-n").value.trim(), content = row.querySelector(".es-c").value;
        if (name !== o.name || content.trim() !== (o.content || o.summary || "").trim()) nodes.push({ id, name, content });
      });
      if (nodes.length) body.nodes = nodes;
    }
    const btn = m.querySelector("[data-save]"); btn.disabled = true; msg(m, "Yadda saxlanılır, vektorlar yenilənir…");
    try {
      const r = await api.updateLesson(d.id, body);
      msg(m, `Hazırdır${r.reparsed ? ` · ${r.subs} alt mövzu yenidən quruldu` : ""}`, "ok");
      await liveSync({ flashIds: [d.id], focusId: null });   // sferada işıq dalğası, adlar dərhal yenilənir
      const full = await api.lessonFull(d.id); Object.assign(d, full);
      setTimeout(() => paint(false), 350);
      renderFilters();
    } catch (e) { btn.disabled = false; msg(m, String(e.message || e), "err"); }
  };
}

// ------------------------------------------------------------------------------------------------ qovşağın redaktəsi
export async function openEdit(n) {
  if (READONLY) return;
  if (n.lvl === "main") return openReader(n.id, true);
  let d; try { d = await api.entity(n.id); } catch (e) { return alert(String(e.message || e)); }
  const mt = d.meta || {}, kind = n.lvl === "note" ? "📝 Müəllim qeydi" : n.lvl === "branch" ? "🌿 Budaq" : "Alt mövzu";
  const m = modal(`<div class="rd-top"><span class="m dim">✏️ ${kind} — redaktə</span><div class="rd-actions"><button class="eb-x" data-x>×</button></div></div>
    ${field("Ad", `<input class="fld" id="en-name" value="${esc(d.name)}">`)}
    ${field("Qısa təsvir", `<textarea class="fld" id="en-sum" rows="2">${esc(d.summary || "")}</textarea>`)}
    ${field("Mətn", `<textarea class="fld" id="en-content" rows="9">${esc(mt.content || "")}</textarea>`)}
    <div class="ed-btns"><button class="eb-btn" data-x>Ləğv et</button><button class="eb-btn pri" id="en-save">Yadda saxla</button></div><div class="em-msg"></div>`, "node");
  m.querySelector("#en-save").onclick = async () => {
    const b = m.querySelector("#en-save"); b.disabled = true; msg(m, "Saxlanılır…");
    try {
      await api.updateNode(n.id, { name: m.querySelector("#en-name").value.trim(), summary: m.querySelector("#en-sum").value.trim(), content: m.querySelector("#en-content").value });
      await liveSync({ flashIds: [n.id] }); m.close();
    } catch (e) { b.disabled = false; msg(m, String(e.message || e), "err"); }
  };
}

// ------------------------------------------------------------------------------------------------ əlavə et (budaq / qeyd) + AI əlaqə namizədləri
export async function openAdd(n) {
  if (READONLY) return;
  if (!AI.ready) loadAI();
  const isMain = n.lvl === "main";
  const title = isMain ? "➕ Dərsə yeni nod / qeyd əlavə et" : "➕ Bu alt mövzuya budaq əlavə et";
  const m = modal(`<div class="rd-top"><span class="m dim">${title}</span><div class="rd-actions"><button class="eb-x" data-x>×</button></div></div>
    <div class="ad-par m dim">${isMain ? "Dərs" : "Valideyn"}: <b>${esc(n.label || n.name)}</b> — ${isMain ? "yeni qeyd 📝 müəllim qeydi kimi" : "yeni 3-cü səviyyə budağı 🌿"} yaranacaq</div>
    ${field("Ad", `<input class="fld" id="ad-name" maxlength="200" placeholder="${isMain ? "Qeydin başlığı" : "Budağın adı"}" autocomplete="off">`)}
    ${field("Mətn", `<textarea class="fld" id="ad-text" rows="7" placeholder="${isMain ? "Müəllim qeydi…" : "Budağın izahı, nümunə, kod…"}"></textarea>`)}
    <label class="ad-chk"><input type="checkbox" id="ad-ai"> <span>Digər dərslərlə əlaqələri AI ilə yoxla</span></label>
    <div class="ad-ai" id="ad-aibox" hidden><div class="aipt">Əlaqələri hansı AI tapsın:</div><div id="ad-sel"></div></div>
    <div class="ad-cost m dim" id="ad-cost">Xərc: $0.00 (AI söndürülüb)</div>
    <div id="ad-cands"></div>
    <div class="ed-btns"><button class="eb-btn" data-x>Ləğv et</button><button class="eb-btn" id="ad-check" hidden>🔍 Əlaqələri yoxla</button><button class="eb-btn pri" id="ad-go">Yarat</button></div>
    <div class="em-msg"></div>`, "add");
  const q = (s) => m.querySelector(s);
  let cands = null;
  mountSelector(q("#ad-sel"), "ingest", { local: "Daxili müqayisə (tokensiz)" });
  q("#ad-ai").onchange = () => {
    const on = q("#ad-ai").checked;
    q("#ad-aibox").hidden = !on; q("#ad-check").hidden = !on; q("#ad-go").hidden = on && !cands;
    q("#ad-cost").textContent = on ? "Xərc: yoxlama zamanı göstəriləcək (yerli müqayisə — $0.00)" : "Xərc: $0.00 (AI söndürülüb)";
    if (!on) { cands = null; q("#ad-cands").innerHTML = ""; q("#ad-go").hidden = false; q("#ad-go").textContent = "Yarat"; }
  };
  const create = async (links) => {
    const name = q("#ad-name").value.trim();
    if (!name) { msg(m, "Adı yazın", "err"); return; }
    const b = q("#ad-go"); b.disabled = true; msg(m, "Yaradılır…");
    try {
      const r = await api.addNode({ parent_id: n.id, name, content: q("#ad-text").value.trim(), summary: "", links });
      m.close();
      await liveSync({ focusId: r.id });
    } catch (e) { b.disabled = false; msg(m, String(e.message || e), "err"); }
  };
  q("#ad-go").onclick = () => {
    if (!q("#ad-ai").checked) return create([]);
    const chosen = [...m.querySelectorAll(".cand-chk")].filter((c) => c.checked).map((c) => ({ target_id: +c.dataset.t, reason: c.dataset.r }));
    create(chosen);
  };
  q("#ad-check").onclick = async () => {
    const name = q("#ad-name").value.trim(), text = q("#ad-text").value.trim();
    if (!name && !text) { msg(m, "Əvvəlcə ad və ya mətn yazın", "err"); return; }
    const b = q("#ad-check"); b.disabled = true; msg(m, "AI digər dərslərlə müqayisə edir…");
    try {
      const ai = lessonAi(), body = { parent_id: n.id, name, text };
      if (ai.use_llm) { body.provider = ai.provider; body.model = ai.model; }
      const r = await api.linkCandidates(body); cands = r.candidates || [];
      const u = r.usage;
      q("#ad-cost").textContent = !u || u.local || u.provider === "offline" ? "Xərc: 0 token · $0.00 (yerli müqayisə)" : `Giriş / Çıxış: ${fmtTok(u.input_tokens)} / ${fmtTok(u.output_tokens)} token · 1 sorğu xərci: ${fmtUsd(u.cost_usd)}`;
      q("#ad-cands").innerHTML = cands.length
        ? `<div class="m dim ed-sec">Təklif olunan əlaqələr — lazım olanları işarələyin</div>` + cands.map((c, i) =>
          `<label class="cand"><input type="checkbox" class="cand-chk" data-t="${c.target_id}" data-r="${esc(c.reason || "")}" ${c.checked ? "checked" : ""}>
             <span class="cs">${"☑☐".charAt(c.checked ? 0 : 1)}</span><span><b>${esc(c.lesson_name)} — ${esc(c.target_name)}</b> <small>(Səbəb: ${esc(c.reason || "")})</small></span></label>`).join("")
        : `<div class="note">Digər dərslərlə güclü əlaqə tapılmadı — qeydi əlaqəsiz yarada bilərsiniz.</div>`;
      m.querySelectorAll(".cand-chk").forEach((c) => (c.onchange = () => { c.parentNode.querySelector(".cs").textContent = c.checked ? "☑" : "☐"; }));
      q("#ad-go").hidden = false; q("#ad-go").textContent = "Təsdiqlə və yarat"; msg(m, "");
    } catch (e) {
      if (e.info && e.info.code) msg(m, "AI açarı/kvotası problemi: " + e.message + " — «Daxili müqayisə»ni seçin.", "err"); else msg(m, String(e.message || e), "err");
    }
    b.disabled = false;
  };
  q("#ad-name").focus();
}

// ------------------------------------------------------------------------------------------------ əlaqənin silinməsi
async function delRelation(id) {
  if (READONLY) return;
  if (!confirm("Bu əlaqə silinsin?")) return;
  try { await api.deleteRelation(id); await liveSync(); } catch (e) { alert(String(e.message || e)); }
}

// ------------------------------------------------------------------------------------------------ 🔗 əl ilə əlaqə (AI xərci $0.00)
const REASONS = ["Əsas baza → Davamı", "Praktiki tətbiq", "Oxşar məntiq"];
function lessonOf(n) { let p = n, k = 0; while (p && p.lvl && p.lvl !== "main" && p.parent && k++ < 6) p = S.byId.get(p.parent); return p && p.lvl === "main" ? p : null; }
const lessonTag = (m) => (m.num != null ? `#${m.num} Lesson` : (m.label || m.name).slice(0, 16));
const LVL_AZ = { sub: "Alt mövzu", branch: "Budaq", note: "Qeyd" };
function relLabel(n) {
  if (n.lvl === "main") return { tag: `[${lessonTag(n)}]`, text: n.name.replace(/^#?\d+\s*(Lesson|Test)?\s*[—–-]\s*/i, "") || n.name };
  const m = lessonOf(n);
  return { tag: `[${m ? lessonTag(m) : "Qeyd"}${n.lvl ? " → " + (LVL_AZ[n.lvl] || "") : ""}]`, text: n.name };
}
export function openRel(n, box) {
  if (READONLY || !box) return;
  if (box.dataset.open === String(n.id)) { box.innerHTML = ""; box.dataset.open = ""; return; }   // ikinci klik — formu bağlayır
  box.dataset.open = String(n.id);
  let target = null;
  box.innerHTML = `<div class="rlf">
    <div class="m dim">Hədəf qovşağı seçin</div>
    <input class="fld" id="rl-q" placeholder="Axtarış: dərs, alt mövzu, qeyd…" autocomplete="off">
    <div class="rl-list" id="rl-list" hidden></div><div class="rl-pick" id="rl-pick" hidden></div>
    <div class="m dim" style="margin-top:10px">Əlaqə səbəbi</div>
    <textarea class="fld" id="rl-why" rows="2" placeholder="Niyə bu iki qovşaq bağlıdır?"></textarea>
    <div class="rl-tpl">${REASONS.map((r) => `<button type="button" class="chip" data-tpl="${esc(r)}">${esc(r)}</button>`).join("")}</div>
    <div class="rl-go"><button class="tb pri" id="rl-ok">Əlaqəni yarat</button><span class="m dim">AI xərci: $0.00</span></div>
    <div class="em-msg" id="rl-msg"></div></div>`;
  const q = (s) => box.querySelector(s), msgEl = q("#rl-msg"), say = (t, k = "") => { msgEl.textContent = t || ""; msgEl.className = "em-msg " + k; };
  const list = q("#rl-list"), inp = q("#rl-q");
  function fill() {
    const f = fold(inp.value.trim());
    const rows = S.N.filter((x) => x !== n && x.lvl !== undefined && x.t && (x.lvl || x.t === "lesson" || x.t === "topic"))
      .map((x) => { const l = relLabel(x), nm = fold(l.text + " " + l.tag); const pos = f ? nm.indexOf(f) : 0; return { x, l, pos, starts: f && fold(l.text).startsWith(f) }; })
      .filter((r) => !f || r.pos >= 0)
      .sort((a, b) => (b.starts ? 1 : 0) - (a.starts ? 1 : 0) || a.pos - b.pos || (a.x.num ?? 999) - (b.x.num ?? 999)).slice(0, 40);
    list.innerHTML = rows.map((r) => `<div class="rl-it" data-tid="${r.x.id}"><span class="m dim">${esc(r.l.tag)}</span> ${hl(r.l.text, inp.value)}</div>`).join("") || `<div class="rl-it dim">Heç nə tapılmadı</div>`;
    list.hidden = false;
  }
  inp.oninput = () => { target = null; q("#rl-pick").hidden = true; fill(); };
  inp.onfocus = fill;
  list.onclick = (e) => {
    const it = e.target.closest("[data-tid]"); if (!it) return;
    target = S.byId.get(+it.dataset.tid); if (!target) return;
    const l = relLabel(target); inp.value = ""; list.hidden = true;
    const p = q("#rl-pick"); p.hidden = false; p.innerHTML = `<span class="m dim">${esc(l.tag)}</span> <b>${esc(l.text)}</b> <button class="eb-x" title="Ləğv et">×</button>`;
    p.querySelector("button").onclick = () => { target = null; p.hidden = true; inp.focus(); fill(); };
    say("");
  };
  box.querySelectorAll("[data-tpl]").forEach((b) => (b.onclick = () => { q("#rl-why").value = b.dataset.tpl; q("#rl-why").focus(); }));
  q("#rl-ok").onclick = async () => {
    if (!target) return say("Əvvəlcə hədəf qovşağı seçin", "err");
    const why = q("#rl-why").value.trim(); if (!why) return say("Əlaqə səbəbini yazın", "err");
    const btn = q("#rl-ok"); btn.disabled = true; say("Yaradılır…");
    try {
      const e = await api.manualRelation({ source_id: String(n.id), target_id: String(target.id), reason: why });
      await liveSync();
      pulsePair(e.a, e.b);
      if (S.sel === n) { try { S.detail = await api.entity(n.id); } catch (_) { /* kart köhnə qalır */ } renderPanel(); }
      const nb = $("#relbox"); if (nb) { nb.dataset.open = ""; nb.innerHTML = `<div class="em-msg ok">✓ Əlaqə yaradıldı: ${esc(e.a_name)} ↔ ${esc(e.b_name)}</div>`; }
    } catch (err) { btn.disabled = false; say(String(err.message || err), "err"); }
  };
}

S.hooks.openRel = openRel;
S.hooks.openReader = (id) => openReader(id);
S.hooks.openMonth = openMonth;
S.hooks.openEdit = openEdit;
S.hooks.openAdd = openAdd;
S.hooks.delRelation = delRelation;
