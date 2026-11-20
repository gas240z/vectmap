// Живое добавление узлов и связей в уже построенную карту (после HITL Approve): без перезагрузки страницы.
// Не трогает раскладку и вид существующих узлов: новые встают рядом со своими соседями, затем пересчитывается текущий режим.
import { S, lightOf } from "./state.js";
import { setMode } from "./graph.js";
import { api } from "./api.js";
import { live } from "./liveanim.js";

const rnd = () => Math.random();

function place(n) {
  // сеть: центр масс уже стоящих соседей + небольшое смещение; без соседей — на краю облака
  const par = n.lvl && n.lvl !== "main" && n.parent ? S.byId.get(n.parent) : null;
  const nb = (par && par.nx !== undefined ? [par] : n.nb.map((o) => o.n)).filter((m) => m.nx !== undefined);
  let cx = 0, cy = 0, cz = 0;
  if (nb.length) { for (const m of nb) { cx += m.nx; cy += m.ny; cz += m.nz; } cx /= nb.length; cy /= nb.length; cz /= nb.length; }
  else { const a = rnd() * 6.283, R = (S.cloudR || 400) * 0.85; cx = Math.cos(a) * R; cy = (rnd() - 0.5) * R * 0.5; cz = Math.sin(a) * R; }
  const j = (par ? 52 : 26) + rnd() * 18, u = rnd() * 6.283, v = rnd() * 2 - 1, s = Math.sqrt(1 - v * v);
  n.nx = cx + Math.cos(u) * s * j; n.ny = cy + v * j; n.nz = cz + Math.sin(u) * s * j;
  n.x = n.nx; n.y = n.ny; n.z = n.nz;
  n.px = n.nx; n.py = n.ny; n.pz = n.nz;   // режим vectors: пока нет проекции эмбеддинга — рядом с соседями
}

function style(n) {
  const NS = window.NodeStyle;
  n.role = S.T[n.t].role || "main";
  if (n.lvl === "main") n.haze = true;
  n.phase = rnd();
  n.style = NS.styleFor(n.role, S.T[n.t].color);
  n.styleL = NS.styleFor(n.role, lightOf(n.style.color));
  n.haze = false;
  n.r = NS.radiusFor(n.role, n.lvl === "main" ? 1 : 0.5);
}

function edgeProps(e) {
  e.sgn = rnd() < 0.5 ? -1 : 1;
  e.k = (0.12 + rnd() * 0.13) * e.sgn;
  e.base = 0.12 + rnd() * 0.23; e.w0 = 0.5 + rnd() * 0.5; e.dash = false;
  if (e.kind === "contains") { e.base = 0.34; e.w0 = 0.9; } else if (e.kind === "cross_lesson") { e.dash = true; e.base = 0.3; e.w0 = 0.9; }
  else if (e.kind === "next_lesson") { e.base = 0.4; e.w0 = 1.3; }
  else if (e.kind === "branch") { e.base = 0.4; e.w0 = 1; } else if (e.kind === "note_on") { e.dash = true; e.base = 0.4; e.w0 = 1; }
  e.color = e.col; e.colorL = lightOf(e.color); e.hub = false;
  e.part = true; e.sp = 0.08 + rnd() * 0.12; e.ph = rnd();   // новые связи «бегут» частицами — заметно, что они свежие
  e.ax = e.ay = e.bx = e.by = 0; e.alpha = e.base; e.width = e.w0;
}

/** delta: {nodes:[{id,name,type,lens?}], edges:[{a,b,kind,label,rlabel}]}. Возвращает добавленные узлы (S.N-объекты). */
export function appendGraph(delta) {
  const fresh = [];
  for (const d of delta.nodes || []) {
    if (S.byId.has(d.id) || !S.T[d.type]) continue;
    const n = {
      i: S.N.length, id: d.id, t: d.type, name: d.name, deg: 0, lens: d.lens || null, lvl: d.lvl || null, parent: d.parent || null, month: d.month || null, ltype: d.ltype || null, num: d.num ?? null, label: d.label || d.name, lkey: d.lkey || null, yt: d.yt || null, theme: d.theme || null, summary: d.summary || "", fresh: performance.now(),
      px: 0, py: 0, pz: 0, x: 0, y: 0, z: 0, vx: 0, vy: 0, vz: 0, tx: 0, ty: 0, tz: 0, nb: [],
      sx: 0, sy: 0, sr: 0, sz: 0, sd: 1, ie: 1, is: 1, ia: 1,   // ie/is/ia: интро уже отыграно
    };
    S.N.push(n); S.byId.set(n.id, n); (S.byT[n.t] ||= []).push(n); fresh.push(n);
  }
  let added = 0;
  for (const d of delta.edges || []) {
    const a = S.byId.get(d.a), b = S.byId.get(d.b);
    if (!a || !b || a === b) continue;
    const key = d.a < d.b ? `${d.a}-${d.b}` : `${d.b}-${d.a}`;
    if (S.E.some((x) => x.key === key && x.kind === d.kind)) continue;
    const e = { id: d.id, a, b, kind: d.kind, lab: d.label, rlab: d.rlabel, reason: d.reason || "", col: (S.K[d.kind] || {}).color || "#888", k: 0, key };
    edgeProps(e);
    S.E.push(e); a.nb.push({ n: b, e, lab: e.lab }); b.nb.push({ n: a, e, lab: e.rlab });
    a.deg++; b.deg++; added++;
  }
  // рёбра уже есть → позиции соседей известны
  for (const n of fresh) { place(n); style(n); }
  if (S.stats) {   // счётчики боковой панели и легенды типов
    S.stats.entities = (S.stats.entities || 0) + fresh.length; S.stats.relations = (S.stats.relations || 0) + added;
    for (const n of fresh) S.stats.by_type[n.t] = (S.stats.by_type[n.t] || 0) + 1;
    for (const n of fresh) { const em = document.querySelector(`#types .ty[data-t="${n.t}"] em`); if (em) em.textContent = S.stats.by_type[n.t]; }
  }
  S.maxDeg = Math.max(1, ...S.N.map((n) => n.deg));
  S.rank = [...S.N].sort((a, b) => b.deg - a.deg);
  S.hub = S.rank[0] || S.hub;
  if (S.sel) S.selChanged = true;
  // пересчёт текущей раскладки: орбиты/кольца/координаты на лету, камера остаётся
  setMode(S.mode, true);
  window.dispatchEvent(new CustomEvent("vm:graph-changed", { detail: { nodes: fresh, edges: added } }));
  return fresh;
}


// ---------------------------------------------------------------------------------------------------------------
// Canlı sinxronizasiya: serverdəki qrafı yerli qrafla müqayisə edir və yalnız fərqi animasiya ilə tətbiq edir
// (yeni qovşaq/kənar — yaranma, dəyişən — işıq dalğası, silinən — əriyib yox olur). Səhifə yenilənmir, kamera dəyişmir.
const keyOf = (d) => (d.a < d.b ? `${d.a}-${d.b}` : `${d.b}-${d.a}`);

function dropEdges(list) {
  if (!list.length) return;
  const set = new Set(list);
  S.E = S.E.filter((e) => !set.has(e));
  for (const n of S.N) n.nb = n.nb.filter((o) => !set.has(o.e));
  for (const n of S.N) n.deg = n.nb.length;
}

function removeNodes(nodes) {
  const set = new Set(nodes);
  S.E = S.E.filter((e) => !set.has(e.a) && !set.has(e.b));
  for (const n of S.N) n.nb = n.nb.filter((o) => !set.has(o.n));
  S.N = S.N.filter((n) => !set.has(n));
  S.N.forEach((n, i) => { n.i = i; n.deg = n.nb.length; });
  for (const n of nodes) { S.byId.delete(n.id); if (S.byT[n.t]) S.byT[n.t] = S.byT[n.t].filter((x) => x !== n); }
  live.forget(nodes);
  S.hov = null; S.hoverEdge = null;
  if (S.hits) for (const n of nodes) S.hits.delete(n.id);
  S.maxDeg = Math.max(1, ...S.N.map((n) => n.deg));
  S.rank = [...S.N].sort((a, b) => b.deg - a.deg);
  S.hub = S.rank[0] || null;
  setMode(S.mode, true);                       // qonşular yumşaq şəkildə yenidən düzülür
}

/** opts: {focusId, flashIds: [id…], quiet}. Qaytarır {added, removed, changed, edges}. */
/** Əl ilə yaradılan əlaqə: iki qovşaqda işıq halqası (kənarın özü liveSync-də böyüyür və 3 impuls göndərir). */
export function pulsePair(aId, bId) {
  const a = S.byId.get(aId), b = S.byId.get(bId);
  if (a && b) live.flash([a, b], { kind: "wave", rings: 2, color: "#ff6bd6" });
}

export async function liveSync(opts = {}) {
  const [g, stats] = await Promise.all([api.graph(), api.stats().catch(() => null)]);
  const server = new Map(g.nodes.map((d) => [d.id, d]));
  const res = { added: [], removed: [], changed: [], edges: 0 };

  // 1) silinənlər
  const gone = S.N.filter((n) => !server.has(n.id));
  // 2) dəyişənlər
  for (const n of S.N) {
    const d = server.get(n.id); if (!d) continue;
    const label = d.label || d.name;
    if (n.name !== d.name || n.label !== label || n.num !== (d.num ?? null) || n.month !== (d.month || null) || n.ltype !== (d.ltype || null) || (n.yt || null) !== (d.yt || null) || (n.theme || null) !== (d.theme || null) || (opts.flashIds || []).includes(n.id)) {
      n.name = d.name; n.label = label; n.num = d.num ?? null; n.month = d.month || null; n.ltype = d.ltype || null; n.lkey = d.lkey || n.lkey; n.yt = d.yt || null; n.theme = d.theme || null;
      res.changed.push(n);
    }
  }
  // 3) köhnəlmiş kənarlar (məs. əlaqə silinib)
  const keep = new Set(g.edges.map((d) => `${d.kind}|${keyOf(d)}`)), goneSet = new Set(gone);
  const staleEdges = S.E.filter((e) => !goneSet.has(e.a) && !goneSet.has(e.b) && !keep.has(`${e.kind}|${e.key}`));
  // 4) yeni qovşaqlar + yeni kənarlar
  const fresh = g.nodes.filter((d) => !S.byId.has(d.id));
  const before = S.E.length;
  const nodes = appendGraph({ nodes: fresh, edges: g.edges.filter((d) => !goneSet.has(S.byId.get(d.a)) && !goneSet.has(S.byId.get(d.b))) });
  res.added = nodes; res.edges = S.E.length - before;
  if (nodes.length) live.spawn(nodes);
  const loose = S.E.slice(before).filter((e) => !e.lf);
  if (loose.length) live.growEdges(loose);
  // id-lər: mövcud kənarlara serverin relation id-sini yaz
  const eid = new Map(g.edges.map((d) => [`${d.kind}|${keyOf(d)}`, d.id]));
  for (const e of S.E) if (e.id == null) e.id = eid.get(`${e.kind}|${e.key}`);
  // dəyişənlər və onların uşaqları: işıq dalğası
  if (res.changed.length && !opts.quiet) {
    const seq = [];
    for (const n of res.changed) { seq.push(n); for (const o of n.nb) if (o.n.parent === n.id && !seq.includes(o.n)) seq.push(o.n); }
    live.flash(seq, { kind: "wave", rings: 1 });
  }
  // silinənlər: əriyib yox olur
  if (staleEdges.length) { const t = performance.now(); staleEdges.forEach((e) => (e.lf = { t0: t, dur: 600, die: true, from: e.a })); setTimeout(() => dropEdges(staleEdges), 650); }
  if (gone.length) { res.removed = gone; live.dissolve(gone, () => { removeNodes(gone); done(); }); }
  S.stats = stats || S.stats;
  if (S.stats) for (const t of S.TY) { const em = document.querySelector(`#types .ty[data-t="${t}"] em`); if (em) em.textContent = (S.stats.by_type || {})[t] || 0; }
  if (!gone.length) done();
  function done() {
    window.dispatchEvent(new CustomEvent("vm:graph-changed", { detail: { nodes: nodes, edges: res.edges, removed: res.removed.length } }));
    if (S.sel && !S.byId.has(S.sel.id)) S.hooks.back();
    else if (S.sel && S.hooks.refreshSel) S.hooks.refreshSel();
  }
  if (opts.focusId != null) { const n = S.byId.get(opts.focusId); if (n) setTimeout(() => S.hooks.pick(n), 450); }
  return res;
}
