import { S, $, esc, tv, READONLY } from "./state.js";
import { initPresentation } from "./presentation.js";
import { api } from "./api.js";
import { buildGraph, setMode, fit, MODES, computeBranches } from "./graph.js";
import { resize, initInput, draw, resetView, zoomBy, focusNode } from "./render.js";
import { openContextMenu } from "./menus.js";
import { closeMenu } from "./menu.js";
import { startIntro, revealAll } from "./intro.js";
import { render, bindPanelClicks, showError } from "./panels.js";
import { initTheme, toggleTheme } from "./theme.js";
import { resetSparks } from "./fx.js";
import { openFan, closeFan } from "./constellation.js";
import { liveSync } from "./graphlive.js";

// ---------- поиск (смысл / связи) ----------
let timer = null, reqId = 0, simReq = 0;

function setHits(data, query) {
  S.lasso = null; S.sim = null; simReq++;
  S.query = query; S.results = data.results;
  S.hits = new Map(); S.pathEdges = new Set();
  for (const r of data.results) {
    if (!S.byId.has(r.id)) continue;
    S.hits.set(r.id, r);
    if (r.path && r.path.length > 1) {
      for (let i = 1; i < r.path.length; i++) {
        const a = r.path[i - 1], b = r.path[i];
        S.pathEdges.add(a < b ? `${a}-${b}` : `${b}-${a}`);
      }
    }
  }
  if (S.smode !== "assoc") S.pathEdges = null;
  expandLessonHits();
}

// попадание в раздел урока → подсветить его Main-узел; попадание в Main → его разделы. Так видно, откуда ответ
function expandLessonHits() {
  if (!S.hits) return;
  const add = (n, score) => { if (n && !S.hits.has(n.id)) S.hits.set(n.id, { id: n.id, name: n.name, type: n.t, score, summary: "" }); };
  for (const [id, r] of [...S.hits]) {
    const n = S.byId.get(id);
    if (!n) continue;
    if (n.lvl && n.lvl !== "main" && n.parent) add(S.byId.get(n.parent), Math.min(1, (r.score || 0.5) * 0.9));
    else if (n.lvl === "main") for (const o of n.nb) if (o.n.lvl && o.n.lvl !== "main" && o.n.parent === n.id) add(o.n, (r.score || 0.5) * 0.6);
  }
}
S.hooks.expandHits = expandLessonHits;

function clearSearch() {
  reqId++; clearTimeout(timer);
  $("#q").value = "";
  if (!S.lasso) { S.hits = null; S.pathEdges = null; }
  S.results = []; S.query = "";
  render();
}
S.hooks.clearSearch = clearSearch;

async function runSearch() {
  const v = $("#q").value.trim();
  if (!v) return clearSearch();
  const id = ++reqId;
  try {
    const data = S.smode === "assoc" ? await api.associate(v, 2, 40) : await api.search(v);
    if (id !== reqId) return;
    setHits(data, v);
    if (!S.sel) render();
  } catch (e) {
    if (id === reqId) showError(String(e.message || e));
  }
}

// ---------- ЛКМ: лассо + «найти похожее по среднему вектору» ----------
async function onLasso(nodes) {
  S.lasso = new Set(nodes); S.sim = null; S.hits = null; S.pathEdges = null; S.sel = null; S.detail = null;
  render();
  const id = ++simReq;
  try {
    const d = await api.similar(nodes.map((n) => n.id).slice(0, 1000), 20);
    if (id !== simReq || !S.lasso) return;
    S.sim = d.results;
    S.hits = new Map(d.results.map((r) => [r.id, r]));
  } catch {
    if (id !== simReq) return;
    S.sim = [];
  }
  render();
}

function clearLasso() {
  simReq++; S.lasso = null; S.sim = null; S.lassoPts = null;
  if (!$("#q").value.trim()) { S.hits = null; S.pathEdges = null; }
  else runSearch();
  render();
}
S.hooks.lasso = onLasso; S.hooks.clearLasso = clearLasso;

// ---------- выбор ----------
function updateMd() {
  $("#md").textContent = S.mode + " · " + (S.sel ? S.sel.name : "icmal");
  $("#back").style.display = S.sel || S.mode !== "network" ? "inline-block" : "none";
}

// network и другие режимы: камера плавно приближается, чтобы ветвления выбранного узла читались (подписи не слипаются)
function frameBranches(n) {
  if (S.cam.panMode || n.nb.length > 60 || !n.nb.length) return;
  const d = n.nb.map((o) => Math.hypot(o.n.tx - n.tx, o.n.ty - n.ty, o.n.tz - n.tz) * 0.75).sort((a, b) => a - b);
  const k = Math.min(1.8, 320 / Math.max(120, d[Math.floor(d.length * 0.8)]));
  if (k > S.cam.tk) { if (S._kBefore == null) S._kBefore = S.cam.tk; S.cam.fx = S.cam.fy = 0; S.cam.tk = k; }
}

async function pick(n) {
  closeFan();
  S.sel = n; S.detail = null; S.relFocus = null;
  // орбита: узел уходит в центр, вокруг раскладываются все его ветвления. Остальные режимы (network, clusters…):
  // раскладка остаётся, ветвления раскрываются на месте — связи подсвечиваются, соседи плавно стягиваются к узлу
  if (S.mode === "orbit") setMode("orbit"); else { computeBranches(n); frameBranches(n); }
  updateMd(); render();
  if (S.mode !== "orbit") api.fanout(n.id).then((fan) => { if (S.sel === n) { S.fan = fan; openFan(fan, { source: "click" }); render(); } }).catch(() => {});
  focusNode(n);                       // внутри сферы камера пролетает к центру; в обзоре сфера остаётся как есть
  try {
    const d = await api.entity(n.id);
    if (S.sel === n) { S.detail = d; render(); }
  } catch { /* карточка останется без описания */ }
}

function back() {
  const had = S.sel;
  S.sel = null; S.detail = null; S.fan = null; closeFan("click");
  if (had) {
    if (S.mode === "orbit") setMode("orbit");
    else { S.ring1 = S.ring2 = null; if (S._kBefore != null && !S.cam.panMode) { S.cam.fx = S.cam.fy = 0; S.cam.tk = S._kBefore; } }
    S._kBefore = null;                                                                    // снять выбор, режим не меняем
  } else if (S.mode !== "network") setMode("network");                                    // кнопка «Назад» без выбора — к общей карте
  updateMd(); render();
}
S.hooks.pick = pick; S.hooks.back = back;
// клик по пустому месту: снимает подсветку связей, выбор, выделенную группу
S.hooks.emptyClick = () => {
  if (S.relFocus) S.relFocus = null;
  else if (S.sel) back();
  else if (S.cons) closeFan();
  else if (S.lasso) clearLasso();
};
S.hooks.menu = openContextMenu; S.hooks.closeMenu = closeMenu;

// ---------- верхнее меню: Карта / Индекс / О проекте / Добавить ----------
function setView(v) {
  S.view = v || null;
  if (v !== "add") S.addLink = null;
  document.querySelectorAll("#nav [data-v]").forEach((x) => {
    const on = (x.dataset.v || null) === S.view;
    x.classList.toggle("on", on);
    x.innerHTML = (on ? '<b class="y">●</b> ' : "") + x.textContent.replace(/^●\s*/, "");
  });
  if (S.sel) back(); else render();
  if (v) $("#right").scrollTop = 0;
}
S.hooks.setView = setView;

function renderTypes() {
  $("#types").innerHTML = S.TY.map((t) => `<div class="ty" data-t="${t}"><u class="tbg" style="${tv(S.T[t].color)}"></u>${esc(S.T[t].label)}<em>${S.stats.by_type[t] || 0}</em></div>`).join("");
}

// после добавления записи граф перечитывается целиком: раскладка зависит от всех связей
async function reloadGraph(focusId) {
  const [stats, graph] = await Promise.all([api.stats(), api.graph()]);
  S.stats = stats;
  S.sel = null; S.detail = null; S.hov = null; S.hoverEdge = null; S.relFocus = null; S.iso = null; S.hidden.clear();
  S.lasso = null; S.sim = null; S.hits = null; S.pathEdges = null; S.ring1 = S.ring2 = null; S._kBefore = null;
  buildGraph(graph); resetSparks(); renderTypes();
  setMode(S.mode, true);
  const n = S.byId.get(focusId);
  if (n) pick(n); else render();
}

async function addEntity(body, link, kind) {
  const { id } = await api.createEntity(body);
  if (link) await api.createRelation({ src: id, dst: link.id, kind });
  setView(null);
  await reloadGraph(id);
}
S.hooks.addEntity = addEntity;
S.hooks.reload = reloadGraph;

// ИИ-добавление: панель сама ходит в API через эти хуки, после создания записи обновляем карту
S.hooks.aiDraft = (body) => api.aiDraft(body);
S.hooks.aiCommit = (body) => api.aiCommit(body);
S.hooks.afterAiAdd = async (id) => { setView(null); await reloadGraph(id); };

async function removeEntity(n) {
  if (READONLY) return;
  if (!confirm(`«${n.name}» qeydi və onun bütün əlaqələri bazadan silinsin? Geri qaytarmaq olmaz.`)) return;
  try { await api.deleteEntity(n.id); await liveSync(); }
  catch (e) { showError(String(e.message || e)); }
}
S.hooks.removeEntity = removeEntity;
S.hooks.liveSync = liveSync;
S.hooks.refreshSel = async () => { const n = S.sel; if (!n) return; try { const d = await api.entity(n.id); if (S.sel === n) { S.detail = d; render(); } } catch { /* kart köhnə qalır */ } };

function setNames(v) {
  S.names = v;
  document.querySelectorAll("#names span").forEach((x) => x.classList.toggle("on", x.dataset.n === v));
}
function setAuto(on) {
  S.auto = !!on;
  document.querySelectorAll("#auto span").forEach((x) => x.classList.toggle("on", (x.dataset.a === "1") === S.auto));
}
S.hooks.setNames = setNames; S.hooks.setAuto = setAuto;

// ---------- старт ----------
async function boot() {
  initTheme();
  S.cv = $("#c"); S.ctx = S.cv.getContext("2d"); resize(); initInput(); bindPanelClicks();
  let graph;
  try {
    [S.meta, S.stats, graph] = await Promise.all([api.meta(), api.stats(), api.graph()]);
  } catch (e) {
    revealAll();
    return showError(String(e.message || e));
  }
  S.T = {}; S.K = S.meta.kinds;
  for (const [k, v] of Object.entries(S.meta.types)) S.T[k] = { label: v.label, color: v.color, shape: v.shape, role: v.role };
  S.TY = Object.keys(S.T);

  $("#logo").innerHTML = `${esc(S.meta.brand).replace(".", '<span class="y">.</span>')}<small class="m dim">Bilik bazası / ${new Date().getFullYear()} · ${esc(S.meta.vector_mode)}</small>`;
  $("#built").textContent = "Məlumat: " + new Date().toLocaleDateString("az-AZ");

  buildGraph(graph);

  $("#pills").innerHTML = MODES.map((m) => `<button data-m="${m}">○ ${m}</button>`).join("");
  $("#pills").onclick = (e) => { const m = e.target.dataset && e.target.dataset.m; if (m) setMode(m); };

  const ft = S.meta.featured || {};
  $("#ars").innerHTML = `<svg class="ico" viewBox="0 0 44 28" aria-hidden="true"><path d="M4 22 14 8 26 18 40 5M14 8 18 24 26 18" fill="none" style="stroke:var(--y2)" stroke-width="1"/><circle cx="4" cy="22" r="2.4" style="fill:var(--y)"/><circle cx="14" cy="8" r="3" style="fill:var(--y)"/><circle cx="26" cy="18" r="2" fill="#9fd8e8"/><circle cx="40" cy="5" r="2.6" fill="#a78bfa"/><circle cx="18" cy="24" r="1.8" fill="#ff4b1f"/></svg><div><b>${esc(ft.title || "")}</b> <span class="dim m" style="display:inline">${esc(ft.sub || "")}</span><span>${esc(ft.text || "")}</span></div>`;
  $("#q").placeholder = S.meta.search_hint || "Axtarış: mövzu, anlayış, məna...";
  $("#tabs").innerHTML = S.meta.lenses.map((l, i) => `<div class="tab ${l.hot ? "hot" : ""}" data-i="${i}"><i>${String(i + 1).padStart(2, "0")}</i>${esc(l.name)}</div>`).join("");
  $("#tabs").onclick = (e) => {
    const t = e.target.closest(".tab"); if (!t) return;
    const on = t.classList.contains("on");
    document.querySelectorAll(".tab").forEach((x) => x.classList.remove("on"));
    if (on) S.hl = null; else { t.classList.add("on"); S.hl = new Set(S.meta.lenses[t.dataset.i].types); }
  };
  renderTypes();
  $("#types").onclick = (e) => {
    const d = e.target.closest(".ty"); if (!d) return;
    document.querySelectorAll(".tab").forEach((x) => x.classList.remove("on"));
    S.hl = S.hl && S.hl.size === 1 && S.hl.has(d.dataset.t) ? null : new Set([d.dataset.t]);
  };
  $("#ars").onclick = () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.remove("on"));
    const ft = S.meta.featured || {};
    const t = S.meta.lenses.findIndex((l) => l.name === ft.lens);
    if (t >= 0) document.querySelectorAll(".tab")[t].classList.add("on");
    S.hl = new Set(ft.types || []);
  };

  document.querySelectorAll("#names span").forEach((s) => (s.onclick = () => setNames(s.dataset.n)));
  document.querySelectorAll("#auto span").forEach((s) => (s.onclick = () => setAuto(s.dataset.a === "1")));
  $("#back").onclick = back;
  document.querySelectorAll("#nav [data-v]").forEach((x) => (x.onclick = () => setView(x.dataset.v || null)));
  $("#zi").onclick = () => zoomBy(1.4);
  $("#zo").onclick = () => zoomBy(1 / 1.4);
  $("#zf").onclick = resetView;       // ◎ = сброс вида
  $("#zs").onclick = () => { try { document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen(); } catch (_) { /* не поддерживается */ } };

  initPresentation();
  $("#q").oninput = () => { clearTimeout(timer); timer = setTimeout(runSearch, 150); };   // canlı axtarış: 150 ms debounce, Enter lazım deyil
  $("#q").onkeydown = (e) => {
    if (e.key === "Enter") { clearTimeout(timer); runSearch().then(() => { if (S.results[0]) { const n = S.byId.get(S.results[0].id); if (n) pick(n); } }); }
    if (e.key === "Escape") { clearSearch(); if (S.lasso) clearLasso(); }
  };
  // клавиши: R — сброс вида, Space — пауза авто-вращения, Esc — снять выбор (меню закрывает menu.js раньше)
  addEventListener("keydown", (e) => {
    const tag = (document.activeElement && document.activeElement.tagName) || "";
    const typing = tag === "INPUT" || tag === "TEXTAREA";
    if (e.key === "Escape" && !typing) {
      S.relFocus = null;
      if (S.sel) back(); else if (S.view && !S.hits && !S.lasso) setView(null);
      clearSearch(); if (S.lasso) clearLasso();
    } else if (!typing && !e.ctrlKey && !e.metaKey && !e.altKey) {
      if (e.key === "r" || e.key === "R" || e.key === "к" || e.key === "К") resetView();
      else if (e.key === "t" || e.key === "T" || e.key === "е" || e.key === "Е") toggleTheme();
      else if (e.key === " " && tag !== "BUTTON") { e.preventDefault(); setAuto(!S.auto); }
    }
  });
  document.querySelectorAll("#smode span").forEach((s) => (s.onclick = () => {
    S.smode = s.dataset.s;
    document.querySelectorAll("#smode span").forEach((x) => x.classList.toggle("on", x === s));
    if ($("#q").value.trim()) runSearch();
  }));

  setMode("network");
  S.cam.k = S.cam.tk;
  render();
  window.dispatchEvent(new Event("vm:ready"));
  startIntro();                       // анимация загрузки (~3.5 с); при prefers-reduced-motion — сразу итоговый вид
  draw();
}

boot();
