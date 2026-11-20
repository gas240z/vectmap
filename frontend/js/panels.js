// Правая панель: обзор / карточка сущности / результаты поиска.
import { S, $, esc, tv, READONLY, hl } from "./state.js";
import { fanMapHtml } from "./constellation.js";
import { selection } from "./ai.js";

const code = (n) => `${n.t.slice(0, 3).toUpperCase()}-${String(n.id).padStart(5, "0")}`;
const typeName = (t) => S.T[t].label;

export function render() {
  if (S.hooks.presUpdate) S.hooks.presUpdate();
  if (S.sel) return entity(S.sel);
  if (S.lasso) return lassoView();
  if (S.hits) return results();
  if (S.view === "index") return indexView();
  if (S.view === "about") return aboutView();
  if (S.view === "add") return addView();
  return overview();
}

function overview() {
  const st = S.stats, m = S.meta;
  const cnt = st.by_type || {};
  const legend = S.TY.map((t) => `<div class="lg"><u class="tbg" style="${tv(S.T[t].color)}"></u>${esc(S.T[t].label)}<em>${cnt[t] || 0}</em></div>`).join("");
  const bar = S.TY.filter((t) => cnt[t]).map((t) => `<div class="tbg" style="flex:${cnt[t]};${tv(S.T[t].color)}"></div>`).join("");
  $("#right").innerHTML = `
  <div class="m dim" style="display:flex;justify-content:space-between"><span>İndeks / İcmal</span><span>${esc(m.vector_mode)}</span></div>
  <h1>${esc(m.title)}</h1><div class="sub">${esc(m.subtitle)}</div>
  <div class="st"><div><b>${st.entities}</b><span class="m dim">Qeyd</span></div><div><b>${st.relations}</b><span class="m dim">Əlaqə</span></div><div><b>${Object.keys(st.by_kind).length}</b><span class="m dim">Əlaqə növü</span></div></div>
  <div class="big">${st.entities}<span class="m">indeksdə vektor</span></div>
  <div id="bar">${bar}</div>${legend}
  <div class="note">Embedder: ${esc(m.embedder)}. Axtarışdakı «Əlaqələr» rejimi əvvəlcə qeydi məna üzrə tapır, sonra əlaqələr və mühit üzrə genişlənir.</div>
  <div class="leg">Hər nöqtə — bir qeyd, rəng — növ: ${S.TY.map((t) => `<span class="tc" style="${tv(S.T[t].color)}">${esc(S.T[t].label.toLowerCase())}</span>`).join(", ")}. Xətlər əlaqə növünə görə rənglənir.</div>`;
}

function results() {
  const mode = S.smode === "assoc" ? "Əlaqələr" : "Məna";
  const rows = S.results.map((r, i) => {
    const n = S.byId.get(r.id);
    if (!n) return "";
    const why = r.path_names && r.path_names.length > 1
      ? `<small>${r.path_names.map((p, k) => (k ? `<span class="dim"> →${esc(r.steps[k - 1])}→ </span>` : "") + esc(p)).join("")}</small>`
      : r.summary ? `<small>${esc(r.summary)}</small>` : "";
    const where = r.lesson ? `<small class="rlsn">↳ ${esc(r.lesson)}</small>` : "";   // подузел → к какому уроку относится
    const mt = r.match === "text" || r.match === "summary" ? `<small class="rlsn">≈ ${r.match === "text" ? "mətndə tapıldı" : "təsvirdə tapıldı"}</small>` : "";
    return `<div class="res" data-id="${r.id}"><span class="m ty2 tc" style="${tv(S.T[r.type].color)}">${esc(typeName(r.type))}</span>
      <b class="rtt">${i + 1}. ${hl(r.name, S.query)}</b>${where}${mt}${why}<div class="sc"><i style="width:${Math.round(Math.min(1, r.score) * 100)}%"></i></div></div>`;
  }).join("");
  $("#right").innerHTML = `
  <div class="m dim" style="display:flex;justify-content:space-between"><span>Axtarış / ${mode}</span><span style="cursor:pointer" id="x">Sıfırla ×</span></div>
  <h1 style="font-size:28px">${esc(S.query)}</h1>
  <div class="m dim">${S.results.length} nəticə</div>
  ${rows || `<div class="note">Uyğun heç nə tapılmadı. Başqa ifadə və ya «Əlaqələr» rejimini yoxlayın.</div>`}`;
  $("#x").onclick = () => S.hooks.clearSearch();
}

function lassoView() {
  const nodes = [...S.lasso];
  const cnt = {};
  nodes.forEach((n) => (cnt[n.t] = (cnt[n.t] || 0) + 1));
  const used = S.TY.filter((t) => cnt[t]);
  const bar = used.map((t) => `<div class="tbg" style="flex:${cnt[t]};${tv(S.T[t].color)}"></div>`).join("");
  const legend = used.map((t) => `<div class="lg"><u class="tbg" style="${tv(S.T[t].color)}"></u>${esc(S.T[t].label)}<em>${cnt[t]}</em></div>`).join("");
  const top = [...nodes].sort((a, b) => b.deg - a.deg).slice(0, 12)
    .map((n) => `<span class="chip tbd" data-id="${n.id}" style="${tv(S.T[n.t].color)}">${esc(n.name)}</span>`).join("");
  const more = nodes.length > 12 ? `<span class="m dim"> və daha ${nodes.length - 12}</span>` : "";
  let sim;
  if (S.sim === null) sim = `<div class="note">Seçimin orta vektoru hesablanır…</div>`;
  else if (!S.sim.length) sim = `<div class="note">Yaxın heç nə tapılmadı.</div>`;
  else sim = S.sim.map((r, i) => `<div class="res" data-id="${r.id}"><span class="m ty2 tc" style="${tv(S.T[r.type].color)}">${esc(typeName(r.type))}</span>
      <b>${i + 1}. ${esc(r.name)}</b>${r.summary ? `<small>${esc(r.summary)}</small>` : ""}<div class="sc"><i style="width:${Math.round(Math.max(0, Math.min(1, r.score)) * 100)}%"></i></div></div>`).join("");
  $("#right").innerHTML = `
  <div class="m dim" style="display:flex;justify-content:space-between"><span>Seçim / lasso</span><span style="cursor:pointer" id="x">Sıfırla ×</span></div>
  <h1 style="font-size:30px">${nodes.length} qeyd</h1>
  <div id="bar">${bar}</div>${legend}
  <div class="m dim" style="margin:16px 0 8px">Tərkib</div><div>${top}${more}</div>
  <div class="m dim" style="margin:18px 0 4px">Seçimin mərkəzinə mənaca ən yaxınlar</div>${sim}`;
  $("#x").onclick = () => S.hooks.clearLasso();
}

function entity(n) {
  const d = S.detail && S.detail.id === n.id ? S.detail : null;
  const hit = S.hits && S.hits.get(n.id);
  const cnt = {};
  n.nb.forEach((o) => (cnt[o.n.t] = (cnt[o.n.t] || 0) + 1));
  const links = S.TY.filter((t) => cnt[t]).map((t) => `${cnt[t]} ${S.T[t].label.toLowerCase()}`).join(" · ") || "—";
  const STRUCT = new Set(["contains", "branch", "note_on", "next_lesson"]);   // quruluş əlaqələri silinmir
  const nbs = (d ? d.neighbors : n.nb.map((o) => ({ id: o.n.id, name: o.n.name, label: o.lab }))).map((o) =>
    `<div class="nb ${o.kind === "cross_lesson" ? "xl" : ""}" data-id="${o.id}" ${o.reason ? `title="${esc(o.reason)}"` : ""}><span class="m dim">${esc(o.label)}</span><span>${esc(o.lvl === "main" && o.label_full ? o.label_full : o.name)}</span>${!READONLY && o.relation_id && !STRUCT.has(o.kind) ? `<button class="xrel" data-rel="${o.relation_id}" title="Bu əlaqəni sil">[×]</button>` : ""}${o.reason && o.kind === "cross_lesson" ? `<small class="rs">${esc(o.reason)}</small>` : ""}</div>`).join("");
  const why = hit && hit.path_names && hit.path_names.length > 1
    ? `<div class="why">${hit.path_names.map((p, k) => (k ? `<span class="dim"> →${esc(hit.steps[k - 1])}→ </span>` : "") + esc(p)).join("")}</div>` : "";
  $("#right").innerHTML = `
  <div class="m dim" style="display:flex;justify-content:space-between"><span>Qeyd / ${esc(typeName(n.t))}</span><span style="cursor:pointer" id="x">Bağla ×</span></div>
  <div class="m tc" style="${tv(S.T[n.t].color)};margin-top:6px">● ${code(n)}</div>
  <h1 class="ent-h">${esc(n.name)}</h1>
  <div class="card"><div class="tag m"><span>Kart ${code(n)}</span><div><svg width="46" height="46"><circle cx="23" cy="23" r="16" fill="none" style="stroke:var(--l3)" stroke-width="3"/><circle cx="23" cy="23" r="6" class="tsv" style="${tv(S.T[n.t].color)}"/></svg></div><span>${esc(n.name.length > 14 ? n.name.slice(0, 13) + "…" : n.name)}</span></div></div>
  ${why}
  <div class="row"><span class="m dim">Növ</span><span>${esc(typeName(n.t))}</span></div>
  <div class="row"><span class="m dim">Əlaqələr</span><span>${esc(links)}</span></div>
  <div class="nums"><div><b>${n.deg}</b><span class="m dim">Əlaqə</span></div><div><b>${(n.deg / S.maxDeg * 100).toFixed(1)}%</b><span class="m dim">Mərkəzlilik</span></div><div><b>#${S.rank.indexOf(n) + 1}</b><span class="m dim">Rütbə</span></div></div>
  ${S.fan && S.fan.node && S.fan.node.id === n.id ? fanMapHtml(S.fan, { title: "Mənalar bürcü" }) : ""}
  ${d ? content(n, d) : `<div class="m dim">Təsvir</div><p class="desc">Yüklənir…</p>`}
  <div class="m dim" style="margin-top:14px">Əlaqəli qeydlər</div>${nbs}
  ${actionsHtml(n)}`;
  $("#x").onclick = () => S.hooks.back();
  $("#right").querySelectorAll(".fmap [data-nid]").forEach((b) => (b.onclick = () => { const o = S.byId.get(+b.dataset.nid); if (o) S.hooks.pick(o); }));
  bindActions(n);
  const ans = $("#ansb");
  if (ans) ans.onclick = () => { ans.parentNode.classList.toggle("open"); ans.textContent = ans.parentNode.classList.contains("open") ? "Cavabı gizlət" : "Cavabı göstər"; };
}

// ---------- kartın ən aşağısı: redaktə (müəllim) + 4 kompakt AI əməliyyatı ----------
const QBTN = [["chat", "💬", "Bu qovşaq haqqında AI-dan soruş"], ["orbit", "🪐", "Orbit mərkəzinə qoy"], ["sheet", "📝", "Konspekt yarat"], ["exam", "🎯", "Məni yoxla"]];
function actionsHtml(n) {
  const lvl = n.lvl;
  const addLabel = lvl === "main" ? "➕ Dərsə yeni nod / qeyd əlavə et" : lvl === "sub" || lvl === "branch" ? "➕ Bu alt mövzuya budaq əlavə et" : "";
  const teacher = READONLY ? "" : `<div class="tact">
    ${addLabel ? `<button class="tb" data-ta="add">${addLabel}</button>` : ""}
    ${lvl ? `<button class="tb" data-ta="edit">✏️ Redaktə et</button><button class="tb red" data-ta="del">🗑️ Sil</button>` : ""}
    <button class="tb" data-ta="rel">🔗 Əl ilə əlaqə yarat</button></div><div id="relbox"></div>`;
  return `${teacher}<div class="aiq compact"><div class="m dim aiq-h">Qovşaqla əməliyyatlar</div><div class="aiq-g">${QBTN.map(([k, ic, t]) => `<button data-q="${k}"><b>${ic}</b>${esc(t)}</button>`).join("")}</div></div>`;
}
function bindActions(n) {
  const r = $("#right");
  r.querySelectorAll("[data-ta]").forEach((b) => (b.onclick = () => {
    if (READONLY) return;
    const a = b.dataset.ta;
    if (a === "rel") S.hooks.openRel(n, $("#relbox")); else if (a === "add") S.hooks.openAdd(n); else if (a === "edit") S.hooks.openEdit(n); else if (a === "del") S.hooks.removeEntity(n);
  }));
  const rd = r.querySelector("[data-read]");
  if (rd) rd.onclick = () => S.hooks.openReader(+rd.dataset.read);
}

// Содержимое карточки из /api/entities/{id}: описание, подробности, формула, пункты конспекта, ответ, факты (meta из app/content)
function lessonContent(n, d) {
  const m = d.meta || {};
  const sec = (title, html) => `<div class="m dim sec">${title}</div>${html}`;
  let h = "";
  if (m.node_level === "main") {
    if (m.youtube_url) h += `<a class="yt" href="${esc(m.youtube_url)}" target="_blank" rel="noopener">▶ YouTube-da izlə</a>`;
    h += `<button class="rdbtn" data-read="${n.id}">📖 Dərsi tam aç</button>`;
    h += `<div class="facts">` + [["Ay", m.month], ["Dərs növü", m.lesson_type], ["Tarix", m.date], ["Nömrə", m.lesson_number != null ? "#" + m.lesson_number : ""], ["Bölmə sayı", m.sub_count]]
      .filter((r) => r[1]).map(([k, v]) => `<div class="row"><span class="m dim">${k}</span><span>${esc(v)}</span></div>`).join("") + `</div>`;
    if (m.topics && m.topics.length) h += sec("Mövzular (Topics)", `<p class="desc">${esc(Array.isArray(m.topics) ? m.topics.join(", ") : m.topics)}</p>`);
    if (d.subs && d.subs.length) h += sec("Alt mövzular", d.subs.map((s) => `<div class="nb sb" data-id="${s.id}"><span class="m dim">${s.idx ?? ""}</span><span>${esc(s.name)}</span></div>`).join(""));
    h += sec("Dərsin konspekti", `<p class="desc">${esc(d.summary || "")}</p>`);
    const notes = (d.neighbors || []).filter((o) => o.lvl === "note");
    if (notes.length) h += sec("Müəllim qeydləri", notes.map((o) => `<div class="nb nt" data-id="${o.id}"><span class="m dim">📝</span><span><b>${esc(o.name)}</b>${o.osummary ? `<small class="rs">${esc(o.osummary)}</small>` : ""}</span></div>`).join(""));
    if (m.source_text) h += `<details class="notes"><summary class="m">Dərsin tam mətni</summary><pre class="fml wrap">${esc(m.source_text)}</pre></details>`;
  } else if (m.node_level === "sub" || m.node_level === "branch" || m.node_level === "note") {
    const par = S.byId.get(m.node_level === "sub" ? m.parent_lesson_id : m.parent_id);
    if (par) h += `<div class="nb sb" data-id="${par.id}"><span class="m dim">${m.node_level === "note" ? "dərsin qeydidir" : m.node_level === "branch" ? "budaqdır" : "dərsə daxildir"}</span><span>${esc(par.label || par.name)}</span></div>`;
    const kids = (d.neighbors || []).filter((o) => o.lvl === "branch" && String(o.parent_id) === String(n.id));
    if (kids.length) h += sec("Budaqlar", kids.map((o) => `<div class="nb sb" data-id="${o.id}"><span class="m dim">🌿</span><span>${esc(o.name)}</span></div>`).join(""));
    h += sec("Təsvir", `<p class="desc">${esc(d.summary || "")}</p>`);
    if (m.points && m.points.length) h += sec("Əsas fikirlər", `<ul class="pts">${m.points.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>`);
    if (m.terms && m.terms.length) h += sec("Terminlər", `<ul class="pts">${m.terms.map((t) => `<li><b>${esc(t.term)}</b>${t.def ? " — " + esc(t.def) : ""}</li>`).join("")}</ul>`);
    if (m.code) h += sec("Kod", `<pre class="fml">${esc(Array.isArray(m.code) ? m.code.join("\n\n") : m.code)}</pre>`);
    if (m.content) h += `<details class="notes"><summary class="m">Bölmənin tam mətni</summary><pre class="fml wrap">${esc(m.content)}</pre></details>`;
  }
  return h;
}

function content(n, d) {
  const m = d.meta || {};
  if (m.node_level === "main" || m.node_level === "sub" || m.node_level === "branch" || m.node_level === "note") return lessonContent(n, d);
  const sec = (title, html) => `<div class="m dim sec">${title}</div>${html}`;
  let h = "";
  if (m.question) h += sec(m.kind === "вопрос" || m.kind === "sual" ? "İmtahan sualı" : "Kartın sualı", `<p class="desc">${esc(m.question)}</p>`);
  else h += sec("Təsvir", `<p class="desc">${esc(d.summary || "Təsvir doldurulmayıb.")}</p>`);
  if (m.answer) h += `<div class="ans"><button id="ansb" class="m">Cavabı göstər</button><p>${esc(m.answer)}</p></div>`;
  if (m.points && m.points.length) h += sec("Əsas fikirlər", `<ul class="pts">${m.points.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>`);
  if (m.details) h += sec("Ətraflı", `<p class="det">${esc(m.details)}</p>`);
  if (m.formula) h += sec(n.t === "tool" ? "Nümunə" : "Düstur", `<pre class="fml">${esc(m.formula)}</pre>`);
  const facts = (m.facts || []).filter((f) => f && f[1]);
  if (facts.length) h += `<div class="facts">${facts.map(([k, v]) => `<div class="row"><span class="m dim">${esc(k)}</span><span>${esc(v)}</span></div>`).join("")}</div>`;
  return h;
}

// ---------- Индекс: все записи по типам, с фильтром по имени ----------
let indexFilter = "";
function indexView() {
  const q = indexFilter.trim().toLowerCase();
  const groups = S.TY.map((t) => {
    const list = S.byT[t].filter((n) => !q || n.name.toLowerCase().includes(q)).sort((a, b) => a.name.localeCompare(b.name, "ru"));
    if (!list.length) return "";
    return `<div class="m tc ixh" style="${tv(S.T[t].color)}">${esc(S.T[t].label)} <span class="dim">${list.length}</span></div>` +
      list.map((n) => `<div class="ix" data-id="${n.id}">${esc(n.name)}<em>${n.deg}</em></div>`).join("");
  }).join("");
  $("#right").innerHTML = `
  <div class="m dim" style="display:flex;justify-content:space-between"><span>İndeks / bütün qeydlər</span><span style="cursor:pointer" id="x">Bağla ×</span></div>
  <h1 style="font-size:30px">İndeks</h1>
  <input id="ixq" class="fld" placeholder="Ada görə filtr…" autocomplete="off" value="${esc(indexFilter)}">
  <div id="ixl">${groups || `<div class="note">Heç nə tapılmadı.</div>`}</div>`;
  $("#x").onclick = () => S.hooks.setView(null);
  const inp = $("#ixq");
  inp.oninput = () => { indexFilter = inp.value; const pos = inp.selectionStart; indexView(); const f = $("#ixq"); f.focus(); f.setSelectionRange(pos, pos); };
}

// ---------- О проекте ----------
function aboutView() {
  const m = S.meta, st = S.stats;
  $("#right").innerHTML = `
  <div class="m dim" style="display:flex;justify-content:space-between"><span>Layihə haqqında</span><span style="cursor:pointer" id="x">Bağla ×</span></div>
  <h1 style="font-size:30px">${esc(m.brand)}</h1>
  <div class="sub">${esc(m.title)}</div>
  <p class="desc">${esc(m.subtitle)}</p>
  <p class="det">Hər nöqtə — tədris bazasının bir qeydidir: metod, anlayış, dataset, alət, kurs, alim, mərhələ və ya qeyd. Qeydlər PostgreSQL-də embeddinglərlə birgə saxlanılır,
  buna görə məna üzrə axtarmaq olar, qeydlər arasındakı əlaqələr isə tapılandan asılılıqlara və mühitə doğru genişlənməyə imkan verir.</p>
  <div class="m dim sec">İstifadə qaydası</div>
  <ul class="pts">
    <li>Nöqtəyə klik — kart: təsvir, düstur, faktlar və əlaqəli qeydlər</li>
    <li>«Məna» axtarışı — mənaca ən yaxınlar, «Əlaqələr» — məna + qrafda keçid</li>
    <li>Sağ klik — menyu, sağ klik + sürüşdürmə — lasso və «seçilənə oxşar»</li>
    <li>Soldakı filtrlər lazım olan növləri işıqlandırır, aşağıdakı rejimlər yerləşməni dəyişir</li>
    <li>Düymələr: R — görünüşü sıfırla, T — mövzu, boşluq — fırlanmanı dayandır, Esc — seçimi ləğv et</li>
  </ul>
  <div class="facts">
    <div class="row"><span class="m dim">Qeydlər</span><span>${st.entities}</span></div>
    <div class="row"><span class="m dim">Əlaqələr</span><span>${st.relations}</span></div>
    <div class="row"><span class="m dim">Embedder</span><span>${esc(m.embedder)}</span></div>
    <div class="row"><span class="m dim">Vektorlar</span><span>${esc(m.vector_mode === "pgvector" ? "pgvector (HNSW indeksi)" : "REAL[] massivləri, numpy-da axtarış")}</span></div>
    <div class="row"><span class="m dim">Texnologiyalar</span><span>FastAPI · PostgreSQL · Canvas 2D</span></div>
  </div>`;
  $("#x").onclick = () => S.hooks.setView(null);
}

// ---------- Добавить запись (POST /api/entities, затем по желанию POST /api/relations) ----------
let addMsg = "";
let aiState = null;   // черновик ИИ, ожидающий подтверждения: ответ /api/entities/ai-draft
function addView() {
  if (aiState) return aiReview();
  const kinds = Object.keys(S.K);
  const preset = S.addLink ? S.addLink.name : "";
  $("#right").innerHTML = `
  <div class="m dim" style="display:flex;justify-content:space-between"><span>Qeyd əlavə et</span><span style="cursor:pointer" id="x">Bağla ×</span></div>
  <h1 style="font-size:30px">Yeni qeyd</h1>
  <form id="addf" class="addf">
    <label class="m dim">Növ<select name="type" class="fld">${S.TY.map((t) => `<option value="${t}"${t === "note" ? " selected" : ""}>${esc(S.T[t].label)}</option>`).join("")}</select></label>
    <label class="m dim">Ad<input name="name" class="fld" required maxlength="200" autocomplete="off"></label>
    <label class="m dim">Təsvir<textarea name="summary" class="fld" rows="4" maxlength="4000"></textarea></label>
    <label class="m dim">Qeyd ilə əlaqələndir (məcburi deyil)<input name="link" class="fld" list="addl" autocomplete="off" value="${esc(preset)}" placeholder="adı yazmağa başlayın"></label>
    <datalist id="addl">${[...S.N].sort((a, b) => b.deg - a.deg).map((n) => `<option value="${esc(n.name)}">`).join("")}</datalist>
    <label class="m dim">Əlaqə növü<select name="kind" class="fld">${kinds.map((k) => `<option value="${k}"${k === "note_on" ? " selected" : ""}>${esc(S.K[k].label)} · ${esc(k)}</option>`).join("")}</select></label>
    <button class="m btn" type="submit">Xəritəyə əlavə et</button>
    <label class="m dim" style="display:flex;gap:8px;align-items:center;margin-top:10px"><input type="checkbox" id="aity"> növü AI seçsin</label>
    <button class="m btn" type="button" id="aib" title="AI təsvir yazacaq, dublikatları tapacaq və əlaqələr təklif edəcək. Yuxarıdakı təsvir ipucu kimi istifadə olunur. Qeyd yalnız sizin təsdiqinizdən sonra yaradılır">AI ilə doldur</button>
    <div class="note" id="addm">${esc(addMsg)}</div>
  </form>`;
  $("#x").onclick = () => { aiState = null; S.hooks.setView(null); };
  $("#aib").onclick = async () => {
    const f = new FormData($("#addf")), name = String(f.get("name")).trim();
    if (!name) { $("#addm").textContent = "Adı yazın — qalanını AI dolduracaq."; return; }
    const btn = $("#aib"); btn.disabled = true; $("#addm").textContent = "AI qaralama yazır…";
    try {
      const body = { name, hint: String(f.get("summary")).trim(), ...selection() };
      if (!$("#aity").checked) body.type = String(f.get("type"));
      aiState = await S.hooks.aiDraft(body);
      addView();
    } catch (err) {
      btn.disabled = false; $("#addm").textContent = "AI bacarmadı: " + (err.message || err);
    }
  };
  $("#addf").onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(e.target), name = String(f.get("name")).trim(), linkName = String(f.get("link")).trim();
    if (!name) return;
    const link = linkName ? S.N.find((n) => n.name === linkName) : null;
    if (linkName && !link) { $("#addm").textContent = "Əlaqə üçün qeyd tapılmadı — siyahıdan ad seçin."; return; }
    const btn = e.target.querySelector("button"); btn.disabled = true; $("#addm").textContent = "Saxlanılır…";
    try {
      addMsg = "";
      await S.hooks.addEntity({ type: f.get("type"), name, summary: String(f.get("summary")).trim() }, link, String(f.get("kind")));
    } catch (err) {
      btn.disabled = false; $("#addm").textContent = "Saxlamaq mümkün olmadı: " + (err.message || err);
    }
  };
}

// ---------- Проверка черновика ИИ: правим текст, снимаем лишние связи, подтверждаем ----------
function aiReview() {
  const a = aiState, d = a.draft;
  const dups = (a.duplicates || []).map((n) => `<li>${esc(n.name)} <span class="dim">· ${esc(S.T[n.type] ? typeName(n.type) : n.type)}, oxşarlıq ${Math.round(n.score * 100)}%</span></li>`).join("");
  const props = (a.proposals || []).map((p, i) =>
    `<label class="row" style="cursor:pointer;display:flex;justify-content:space-between;gap:14px;padding:6px 0"><span class="m dim"><input type="checkbox" class="aip" data-i="${i}" checked> ${esc(p.label)}</span><span>${esc(p.other_name)}</span></label>`).join("");
  $("#right").innerHTML = `
  <div class="m dim" style="display:flex;justify-content:space-between"><span>Qeyd əlavə et / AI qaralaması</span><span style="cursor:pointer" id="x">Bağla ×</span></div>
  <h1 style="font-size:30px">${esc(a.name)}</h1>
  ${dups ? `<div class="note"><b>Mümkün dublikatlar.</b> Xəritədə belə qeydin olmadığını yoxlayın:<ul class="pts">${dups}</ul></div>` : ""}
  <form id="aif" class="addf">
    <label class="m dim">Növ<select name="type" class="fld">${S.TY.map((t) => `<option value="${t}"${t === d.type ? " selected" : ""}>${esc(S.T[t].label)}</option>`).join("")}</select></label>
    <label class="m dim">Təsvir (redaktə etmək olar)<textarea name="summary" class="fld" rows="6" maxlength="4000">${esc(d.summary)}</textarea></label>
    <div class="m dim sec">Təklif olunan əlaqələr</div>
    ${props || `<div class="note">AI əmin olduğu əlaqə tapmadı — qeydi əlaqəsiz də yaratmaq olar.</div>`}
    <button class="m btn" type="submit">Qeydi yarat</button>
    <button class="m btn" type="button" id="aic">Ləğv et</button>
    <div class="note" id="addm"></div>
  </form>`;
  const close = (discard) => {
    if (discard) S.hooks.aiCommit({ thread_id: a.thread_id, approve: false }).catch(() => {});   // освободить черновик на сервере
    aiState = null;
  };
  $("#x").onclick = () => { close(true); S.hooks.setView(null); };
  $("#aic").onclick = () => { close(true); addView(); };
  $("#aif").onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(e.target), btn = e.target.querySelector("button[type=submit]");
    const relations = [...document.querySelectorAll(".aip")].filter((c) => c.checked).map((c) => +c.dataset.i);
    btn.disabled = true; $("#addm").textContent = "Saxlanılır…";
    try {
      const res = await S.hooks.aiCommit({
        thread_id: a.thread_id, approve: true, type: String(f.get("type")),
        summary: String(f.get("summary")).trim(), relations,
      });
      aiState = null;
      await S.hooks.afterAiAdd(res.created_id);
    } catch (err) {
      btn.disabled = false;
      const gone = /tapılmadı|köhnəlib|не найден|устарел/.test(err.message || "");
      if (gone) aiState = null;
      $("#addm").textContent = "Saxlamaq mümkün olmadı: " + (err.message || err) + (gone ? " — yenidən başlayın." : "");
    }
  };
}

export function bindPanelClicks() {
  $("#right").addEventListener("click", (e) => {
    const x = e.target.closest("[data-rel]");
    if (x) { e.stopPropagation(); if (!READONLY) S.hooks.delRelation(+x.dataset.rel); return; }
    const el = e.target.closest("[data-id]");
    if (!el) return;
    const n = S.byId.get(+el.dataset.id);
    if (n) S.hooks.pick(n);
  });
}

export function showError(msg) {
  $("#right").innerHTML = `<div class="err"><b>API əlçatan deyil.</b><br>${esc(msg)}<br><br>Serveri işə salın (<code>docker compose up</code> və ya <code>uvicorn app.main:app</code>) və səhifəni http://localhost:8000 ünvanında açın.</div>`;
}
