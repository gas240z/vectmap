// LTC Lab: kurs filtrləri (sol panel) və «📥 Dərsləri yüklə» pəncərəsi: tək dərs · toplu yükləmə · idarəetmə.
import { S, $, esc, monthThemes } from "./state.js";
import { api } from "./api.js";
import { appendGraph, liveSync } from "./graphlive.js";
import { AI, loadAI, aiPanelHtml, bindAiPanel, lessonAi, otherOf, setAI, prov, fmtUsd, fmtTok } from "./ai.js";

const MONTHS = ["1st month", "2nd Month", "3rd Month", "4th month", "5th month"];
const ORD = { 1: "ci", 2: "ci", 3: "cü", 4: "cü", 5: "ci" };
const monthLabel = (m) => { const k = String(m || "").trim().match(/^(\d)/); return k ? `${k[1]}-${ORD[k[1]] || "ci"} ay` : m; };   // saxlanmış açar dəyişmir, yalnız görünən ad
const TYPES = ["Main", "Mentor"];
const TYPE_LABEL = { Main: "Əsas dərslər (Main)", Mentor: "Mentor dərsləri (Mentor)" };

// ---------------------------------------------------------------- фильтры
function counts() {
  const c = { month: {}, ltype: {}, lessons: 0, subs: 0, themes: {} };
  for (const n of S.N) {
    if (n.lvl === "main") { c.lessons++; if (n.month) { c.month[n.month] = (c.month[n.month] || 0) + 1; if (n.theme) (c.themes[n.month] ||= new Set()).add(n.theme); } if (n.ltype) c.ltype[n.ltype] = (c.ltype[n.ltype] || 0) + 1; }
    else if (n.lvl === "sub") c.subs++;
  }
  return c;
}

export function renderFilters() {
  if (!$("#cf") || !S.N) return;
  const c = counts(), f = S.course;
  const months = (S.meta && S.meta.course && S.meta.course.months) || MONTHS;
  const opt = (cls, val, label, n, on) => `<button class="cfo ${on ? "on" : ""} ${n === 0 ? "off" : ""}" data-f="${cls}" data-v="${esc(val ?? "")}"><span>${esc(label)}</span><em>${n ?? ""}</em></button>`;
  const folder = (m) => { const k = c.month[m] || 0; return `<button class="cfo mf ${f.month === m ? "on" : ""} ${k === 0 ? "off" : ""}" data-f="month" data-v="${esc(m)}"><span class="fi">${f.month === m ? "📂" : "📁"}</span><span class="ft">${esc(monthLabel(m))}</span><em>${k} dərs${c.themes[m] && c.themes[m].size ? ` · ${c.themes[m].size} mövzu` : ""}</em></button>`; };
  $("#cf-month").innerHTML = opt("month", "", "Bütün aylar", c.lessons, !f.month) + months.map(folder).join("");
  $("#cf-type").innerHTML = opt("ltype", "", "Bütün növlər", c.lessons, !f.ltype) + TYPES.map((t) => opt("ltype", t, TYPE_LABEL[t], c.ltype[t] || 0, f.ltype === t)).join("");
  $("#cf-level").innerHTML = opt("level", "main", "Yalnız əsas mövzular (Dərslər)", c.lessons, f.level === "main") + opt("level", "all", "Dərslər + Alt mövzular", c.lessons + c.subs, f.level !== "main");
  window.dispatchEvent(new Event("vm:filters"));
  $("#cf-stat").textContent = c.lessons ? `Sferada: ${c.lessons} dərs · ${c.subs} alt mövzu · ${S.E.length} əlaqə` : "Sfera boşdur — ilk dərsi «Dərsləri yüklə» düyməsi ilə yükləyin.";
}

function bindFilters() {
  $("#cf").addEventListener("click", (e) => {
    const b = e.target.closest(".cfo"); if (!b) return;
    const k = b.dataset.f, v = b.dataset.v;
    const was = S.course[k];
    S.course[k] = k === "level" ? v : (was === v ? null : v || null);
    if (k === "month" && S.course.month && S.hooks.openMonth) S.hooks.openMonth(S.course.month);   // 1-ci addım: sferanı süzür və ayın qovluğunu açır
    if (S.sel && !visibleSel()) S.hooks.back();
    renderFilters();
  });
}
const visibleSel = () => { const c = S.course, n = S.sel; return !(c.level === "main" && n.lvl && n.lvl !== "main") && !(c.month && n.month && n.month !== c.month) && !(c.ltype && n.ltype && n.ltype !== c.ltype); };

// ---------------------------------------------------------------- рост сферы
function dropStaleEdges(serverEdges) {            // порядок уроков мог измениться: убираем связи, которых больше нет на сервере
  const keep = new Set(serverEdges.map((d) => `${d.kind}|${d.a < d.b ? d.a + "-" + d.b : d.b + "-" + d.a}`));
  const dead = S.E.filter((e) => (e.kind === "next_lesson" || e.kind === "cross_lesson") && !keep.has(`${e.kind}|${e.key}`));
  if (!dead.length) return;
  const set = new Set(dead);
  S.E = S.E.filter((e) => !set.has(e));
  for (const n of S.N) n.nb = n.nb.filter((o) => !set.has(o.e));
  for (const n of S.N) n.deg = n.nb.length;
}

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
// Təhlil bitəndə pəncərə bağlanır, sonra sferada bütün yeni qovşaqların yaranma animasiyası görünür
async function closeThenSync(mainId) {
  close(); await wait(380);                                  // pəncərənin sönməsini gözlə — animasiya arxada itməsin
  await syncAndFocus(mainId);
}

async function syncAndFocus(mainId) {
  try { await liveSync({ focusId: mainId }); } catch (_) { await S.hooks.reload(mainId); }   // yeni qovşaqlar valideynindən yay effekti ilə çıxır
  renderFilters();
}

function grow(res) {
  if (res.replaced) return false;
  appendGraph({ nodes: res.nodes, edges: res.edges });
  return true;
}

// ---------------------------------------------------------------- окно
let box, tab = "quick", job = null;
const el = (h) => { const d = document.createElement("div"); d.innerHTML = h.trim(); return d.firstChild; };

function build() {
  box = el(`<div id="lm"><div class="box">
    <span class="x" id="lm-x">×</span>
    <h2>📥 Dərsləri yüklə</h2><div class="sb2">Əsas qovşaq = dərs, alt qovşaqlar = bölmələr. Dərs daxilindəki və dərslər arasındakı əlaqələr avtomatik qurulur.</div>
    <div class="tabs2"><button data-t="quick" class="on">1 · Tək dərs əlavə et</button><button data-t="batch">2 · Toplu yükləmə (.md / .zip)</button><button data-t="manage">3 · Yüklənmiş dərslər</button></div>
    <div class="pane on" data-p="quick">
      <div class="row2"><div><label>Nömrə / ad</label><input id="lq-title" placeholder="#2 Lesson"></div>
        <div><label>Ay</label><select id="lq-month">${MONTHS.map((m) => `<option value="${m}">${monthLabel(m)}</option>`).join("")}</select></div>
        <div><label>Dərs növü</label><select id="lq-type"><option value="Main">Main</option><option value="Mentor">Mentor</option></select></div></div>
      <label>Mövzu (ay daxilində qrup — boş qalsa «Topics» xassəsindən götürülür)</label><input id="lq-theme" list="lq-themes" placeholder="məs. Python-a Giriş" autocomplete="off"><datalist id="lq-themes"></datalist>
      <label>YouTube linki (məcburi deyil)</label><input id="lq-yt" placeholder="https://youtu.be/…">
      <label>Dərsin mətni (Notion səhifəsini kopyalayın: Ctrl+C → Ctrl+V)</label><textarea id="lq-text" placeholder="Lesson type: Main&#10;Month: 1st month&#10;Date: 07/07/2026&#10;…&#10;&#10;## 1. Dəyişənlər — Məlumatı Saxlamaq&#10;…"></textarea>
      ${aiPanelHtml("ai-q")}
      <button class="btn" id="lq-go">Sferaya əlavə et</button><div class="msg" id="lq-msg"></div><div class="usage" id="lq-use"></div><div id="lq-err"></div></div>
    <div class="pane" data-p="batch">
      <div class="drop" id="lb-drop">.md / .txt / .html faylları və ya Notion-dan .zip bura sürüşdürün<br><small>Export → Markdown &amp; CSV · Lesson type / Month / Date / Topics / Link xassələri avtomatik oxunur</small><input id="lb-file" type="file" multiple accept=".md,.txt,.html,.htm,.csv,.zip" hidden></div>
      <div class="files" id="lb-files"></div>
      ${aiPanelHtml("ai-b")}
      <button class="btn" id="lb-go" disabled>Emal et</button>
      <div class="bar" id="lb-bar" hidden><i></i></div><div class="msg" id="lb-msg"></div><div class="usage" id="lb-use"></div><div id="lb-err"></div><div class="log" id="lb-log"></div></div>
    <div class="pane" data-p="manage"><div id="lg-list"></div><button class="btn red" id="lg-clear">Bütün sferanı təmizlə</button><div class="msg" id="lg-msg"></div></div>
  </div></div>`);
  document.body.appendChild(box);
  bindAiPanel($("#ai-q")); bindAiPanel($("#ai-b"));
  box.addEventListener("mousedown", (e) => { if (e.target === box) close(); });
  $("#lm-x").onclick = close;
  box.querySelectorAll(".tabs2 button").forEach((b) => (b.onclick = () => setTab(b.dataset.t)));
  $("#lq-go").onclick = quick;
  const fillThemes = () => { $("#lq-themes").innerHTML = monthThemes($("#lq-month").value).map((t) => `<option value="${esc(t)}">`).join(""); $("#lq-theme").placeholder = monthThemes($("#lq-month").value).slice(0, 3).join(", ") || "məs. Python-a Giriş"; };
  $("#lq-month").onchange = fillThemes; fillThemes();
  const drop = $("#lb-drop"), fi = $("#lb-file");
  drop.onclick = () => fi.click();
  fi.onchange = () => pick(fi.files);
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); pick(e.dataTransfer.files); };
  $("#lb-go").onclick = batch;
  $("#lg-clear").onclick = clearAll;
  addEventListener("keydown", (e) => { if (e.key === "Escape" && box.classList.contains("open")) close(); });
}

function open(t) { if (!box) build(); if (!AI.ready) loadAI(); box.classList.add("open"); setTab(t || tab); }
function close() { box.classList.remove("open"); }
function setTab(t) {
  tab = t;
  box.querySelectorAll(".tabs2 button").forEach((b) => b.classList.toggle("on", b.dataset.t === t));
  box.querySelectorAll(".pane").forEach((p) => p.classList.toggle("on", p.dataset.p === t));
  if (t === "manage") manage();
}
const usageLine = (u) => !u ? "" : u.local || u.provider === "offline" ? "1 dərs xərci: 0 token · $0.00 (lokal)"
  : `1 dərs xərci: ${fmtTok(u.input_tokens)} in / ${fmtTok(u.output_tokens)} out token · ${fmtUsd(u.cost_usd)}`;
const totalLine = (u) => !u ? "" : `Cəmi xərc: ${u.calls === 0 && !u.cost_usd ? "$0.00 (lokal)" : fmtUsd(u.cost_usd)}${u.unpriced ? " (+ qiyməti naməlum sorğular)" : ""} · ${fmtTok(u.input_tokens)} in / ${fmtTok(u.output_tokens)} out token`;
const say = (id, text, cls) => { const m = $(id); m.textContent = text; m.className = "msg " + (cls || ""); };

// красная карточка: точная причина + быстрые кнопки (токены кончились / ключ недействителен / rate limit / нет ключа)
function errCard(box_, info, { title = "", onSwitch, onLocal, onRetry, localLabel }) {
  const o = otherOf(info.provider), ok = !!(o && (info.other_ready ?? o.key));
  box_.innerHTML = `<div class="aierr"><b>${esc(info.message || info.detail)}</b>${title ? `<div class="aisub">Dayandığımız yer: ${esc(title)}</div>` : ""}
    <div class="aibtns"><button data-e="sw" ${ok ? "" : "disabled"} title="${ok ? "" : "İkinci AI üçün backend/.env faylında açar təyin edilməyib"}">İkinci AI ilə davam et${o ? " (" + esc(o.vendor) + " " + esc(o.label) + ")" : ""}</button>
    ${info.code === "RATE_LIMIT" ? `<button data-e="rt">Təkrarla</button>` : ""}<button data-e="lo">${esc(localLabel)}</button></div></div>`;
  const q = (k) => box_.querySelector(`[data-e=${k}]`);
  if (q("sw")) q("sw").onclick = () => { box_.innerHTML = ""; setAI({ provider: o.id }, "ingest"); onSwitch(lessonAi()); };
  if (q("rt")) q("rt").onclick = () => { box_.innerHTML = ""; onRetry(); };
  q("lo").onclick = () => { box_.innerHTML = ""; onLocal(); };
}

// --- вкладка 1
async function quick(over) {
  const body = { title: $("#lq-title").value.trim(), month: $("#lq-month").value, lesson_type: $("#lq-type").value, theme: $("#lq-theme").value.trim(), youtube_url: $("#lq-yt").value.trim(), text: $("#lq-text").value, ...lessonAi(), ...(over || {}) };
  if (!body.title && !body.text.trim()) return say("#lq-msg", "Dərsin nömrəsini (məsələn «#2 Lesson») yazın və mətni yapışdırın.", "err");
  const b = $("#lq-go"); b.disabled = true; $("#lq-err").innerHTML = "";
  say("#lq-msg", body.provider === "offline" ? "Dərs daxili parserlə təhlil olunur…" : `Dərs ${prov(body.provider).vendor} · ${body.model} ilə təhlil olunur…`);
  try {
    const r = await api.addLesson(body);
    say("#lq-msg", `Hazırdır: «${r.label || r.name}» — ${r.subs} alt mövzu, ${r.edges.length} əlaqə${r.replaced ? " (dərs əvəz olundu)" : ""} · ${r.model === "builtin" ? "daxili parser" : r.model} · ${r.ms} ms`, "ok");
    $("#lq-text").value = ""; $("#lq-use").textContent = usageLine(r.usage);
    b.disabled = false;
    await closeThenSync(r.main_id);                         // pəncərə bağlanır → qovşaqların yaranma animasiyası
    renderFilters();
    return;
  } catch (e) {
    if (e.info && e.info.code) {                            // ошибка ключа/квоты выбранного ИИ — урок не записан, ничего не потеряно
      say("#lq-msg", "", ""); $("#lq-use").textContent = "";
      errCard($("#lq-err"), e.info, { localLabel: "Daxili parserlə yüklə", onSwitch: (o) => quick(o), onRetry: () => quick(over), onLocal: () => quick({ provider: "offline", model: null, use_llm: false }) });
    } else say("#lq-msg", String(e.message || e), "err");
  }
  b.disabled = false;
}

// --- вкладка 2
let picked = [];
const b64 = (f) => new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(String(r.result).split(",")[1] || ""); r.onerror = rej; r.readAsDataURL(f); });
function pick(list) {
  picked = [...list].filter((f) => /\.(md|markdown|txt|html?|csv|zip)$/i.test(f.name));
  $("#lb-files").innerHTML = picked.length ? picked.map((f) => `• ${esc(f.name)} <span class="dim">${Math.round(f.size / 1024)} KB</span>`).join("<br>") : "Uyğun fayl yoxdur.";
  $("#lb-go").disabled = !picked.length;
}
const bctx = { id: null, since: 0, reload: false, grew: null };
async function batch() {
  const go = $("#lb-go"); go.disabled = true; $("#lb-log").textContent = ""; $("#lb-err").innerHTML = ""; const bar = $("#lb-bar"); bar.hidden = false; bar.firstChild.style.width = "2%";
  say("#lb-msg", "Fayllar oxunur…");
  try {
    const files = [];
    for (const f of picked) files.push(/\.zip$/i.test(f.name) ? { name: f.name, b64: await b64(f) } : { name: f.name, text: await f.text() });
    const job = await api.batchStart(files, lessonAi());
    Object.assign(bctx, { id: job.id, since: 0, reload: false, grew: null });
    await poll();
  } catch (e) {
    if (e.info && e.info.code) errCard($("#lb-err"), e.info, { localLabel: "Daxili parserlə yüklə", onSwitch: (o) => batch(), onRetry: () => batch(), onLocal: () => { setAI({ provider: "offline" }, "ingest"); batch(); } });
    else say("#lb-msg", String(e.message || e), "err");
  }
  go.disabled = !picked.length;
}

// опрос очереди; при остановке из-за ключа/квоты — красная карточка, уже загруженные уроки остаются на сфере
async function poll() {
  const bar = $("#lb-bar");
  for (;;) {
    const st = await api.batchState(bctx.id, bctx.since); bctx.since = st.next;
    for (const r of st.results) bctx.grew = r.main_id;
    bar.firstChild.style.width = Math.max(3, (st.done / st.total) * 100) + "%";
    $("#lb-log").textContent = st.items.map((i) => `${{ done: "✓", running: "…", queued: "·", error: "✗", paused: "⏸" }[i.status]} ${i.title}${i.subs != null ? " — " + i.subs + " alt mövzu" : ""}${i.error ? " — " + i.error : ""}${i.usage && i.status === "done" ? "  [" + usageLine(i.usage) + "]" : ""}`).join("\n")
      + (st.skipped && st.skipped.length ? "\nKeçildi: " + st.skipped.join(", ") : "");
    $("#lb-use").textContent = totalLine(st.usage);
    renderFilters();
    if (st.status === "paused") {
      say("#lb-msg", `Dərs ${st.pause.index + 1} / ${st.total} üzərində dayandı: yüklənib ${st.done}, qalıb ${st.pause.remaining}`, "err");
      errCard($("#lb-err"), st.pause, {
        title: st.pause.title, localLabel: `Qalan ${st.pause.remaining} dərsi lokal parserlə yüklə`,
        onSwitch: (o) => resumeBatch(o), onRetry: () => resumeBatch(lessonAi()),
        onLocal: () => resumeBatch({ local: true }),
      });
      if (bctx.reload) { await S.hooks.reload(null); bctx.reload = false; renderFilters(); }
      return;
    }
    say("#lb-msg", st.status === "done" ? `Hazırdır: ${st.done} / ${st.total}` : `Emal olunur: ${st.done + 1} / ${st.total} — ${st.current}`);
    if (st.status === "done") {
      const bad = st.items.some((i) => i.status === "error");
      if (bad) {                                             // xəta var: pəncərə açıq qalır, nəticə göstərilir
        if (bctx.reload) await S.hooks.reload(null); else if (bctx.grew) await syncAndFocus(bctx.grew);
        renderFilters();
        say("#lb-msg", `Xətalarla hazırdır: ${st.total} dərsdən ${st.items.filter((i) => i.status === "done").length}`, "err");
        return;
      }
      say("#lb-msg", `Hazırdır: yüklənən dərslər — ${st.done}`, "ok");
      if (bctx.reload) { close(); await wait(380); await S.hooks.reload(null); } else await closeThenSync(bctx.grew);
      renderFilters();
      return;
    }
    await new Promise((r) => setTimeout(r, 700));
  }
}
async function resumeBatch(body) {
  try { await api.batchResume(bctx.id, body); say("#lb-msg", "Eyni dərsdən davam edirəm…"); await poll(); }
  catch (e) {
    if (e.info && e.info.code) errCard($("#lb-err"), e.info, { localLabel: "Lokal parserlə tamamla", onSwitch: (o) => resumeBatch(o), onRetry: () => resumeBatch(body), onLocal: () => resumeBatch({ local: true }) });
    else say("#lb-msg", String(e.message || e), "err");
  }
}

// --- вкладка 3
async function manage() {
  const L = $("#lg-list"); L.textContent = "Yüklənir…";
  try {
    const { lessons } = await api.lessons();
    L.innerHTML = lessons.length ? lessons.map((l) => `<div class="ll"><div><b>${esc(l.name)}</b><small>${esc(l.month || "")}${l.theme ? " · " + esc(l.theme) : ""} · ${esc(l.type || "")} · ${l.subs} alt mövzu${l.date ? " · " + esc(l.date) : ""}</small></div><button data-d="${l.id}">Sil</button></div>`).join("") : `<div class="note">Hələ heç bir dərs yoxdur.</div>`;
    L.querySelectorAll("button[data-d]").forEach((b) => (b.onclick = async () => {
      if (!confirm("Dərs alt mövzuları və əlaqələri ilə birlikdə silinsin?")) return;
      try { await api.deleteLesson(+b.dataset.d); await liveSync(); renderFilters(); manage(); } catch (e) { say("#lg-msg", String(e.message || e), "err"); }
    }));
  } catch (e) { L.textContent = ""; say("#lg-msg", String(e.message || e), "err"); }
}
async function clearAll() {
  if (!confirm("BÜTÜN sfera təmizlənsin: bütün dərslər, alt mövzular və əlaqələr? Geri qaytarmaq olmaz.")) return;
  try { const r = await api.clearLessons(); await S.hooks.reload(null); renderFilters(); manage(); say("#lg-msg", `Silinən qovşaqlar: ${r.deleted}`, "ok"); } catch (e) { say("#lg-msg", String(e.message || e), "err"); }
}

// ---------------------------------------------------------------- старт
addEventListener("vm:ready", () => { bindFilters(); renderFilters(); $("#upl").onclick = () => open("quick"); if ($("#uplnav")) $("#uplnav").onclick = () => open("quick"); });
addEventListener("vm:graph-changed", () => renderFilters());
S.hooks.openUpload = open;
