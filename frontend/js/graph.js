// Построение 3D-графа из /api/graph, силовая раскладка и режимы расположения на сфере.
import { S, $, lightOf } from "./state.js";
import { layoutOrbit } from "./orbit.js";

let seed = 7;
const rnd = () => {
  seed |= 0; seed = (seed + 0x6d2b79f5) | 0;
  let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
};

// i-я из n равномерно распределённых точек на единичной сфере (спираль Фибоначчи)
const fib = (i, n) => {
  const y = 1 - (2 * (i + 0.5)) / n, r = Math.sqrt(Math.max(0, 1 - y * y)), a = i * 2.399963;
  return [Math.cos(a) * r, y, Math.sin(a) * r];
};

export function buildGraph(data) {
  seed = 7;
  S.N = []; S.E = []; S.byId = new Map(); S.byT = {};
  S.TY.forEach((t) => (S.byT[t] = []));
  for (const d of data.nodes) {
    if (!S.T[d.type]) continue;
    const n = {
      i: S.N.length, id: d.id, t: d.type, name: d.name, deg: d.deg, lens: d.lens || null,
      lvl: d.lvl || null, parent: d.parent || null, month: d.month || null, ltype: d.ltype || null, num: d.num ?? null, label: d.label || d.name, lkey: d.lkey || null, yt: d.yt || null, theme: d.theme || null,
      px: d.px || 0, py: d.py || 0, pz: d.pz || 0,
      x: (rnd() - 0.5) * 600, y: (rnd() - 0.5) * 600, z: (rnd() - 0.5) * 600,
      vx: 0, vy: 0, vz: 0, tx: 0, ty: 0, tz: 0, nb: [],
      sx: 0, sy: 0, sr: 0, sz: 0, sd: 1,
    };
    n.r = 4;
    S.N.push(n); S.byId.set(n.id, n); S.byT[n.t].push(n);
  }
  for (const d of data.edges) {
    const a = S.byId.get(d.a), b = S.byId.get(d.b);
    if (!a || !b) continue;
    const e = {
      a, b, kind: d.kind, lab: d.label, rlab: d.rlabel, reason: d.reason || "",
      col: (S.K[d.kind] || {}).color || "#888", k: (rnd() - 0.5) * 0.5,
      key: d.a < d.b ? `${d.a}-${d.b}` : `${d.b}-${d.a}`,
    };
    S.E.push(e);
    a.nb.push({ n: b, e, lab: e.lab });
    b.nb.push({ n: a, e, lab: e.rlab });
  }
  S.maxDeg = Math.max(1, ...S.N.map((n) => n.deg));
  S.hub = S.N.reduce((a, b) => (b.deg > (a?.deg ?? -1) ? b : a), null);
  S.rank = [...S.N].sort((a, b) => b.deg - a.deg);
  applyVisuals();
  forceLayout();
}

// ---------- визуальные роли узлов и свойства рёбер (стили — в js/nodestyle.js) ----------
function applyVisuals() {
  const NS = window.NodeStyle, { N, E } = S;
  // гигантские хабы: 2–4 узла с наибольшим числом связей (не зависят от типа)
  S.giants = S.rank.filter((n) => !n.lvl).filter((n) => n.deg >= Math.max(30, 0.4 * S.maxDeg)).slice(0, 4);
  const giant = new Set(S.giants);
  const range = {};                                           // разброс степеней внутри роли → радиус
  for (const n of N) {
    n.role = giant.has(n) && !n.lvl ? "giant" : (S.T[n.t].role || "main");
    n.phase = rnd();
    if (n.role === "giant") continue;
    const r = (range[n.role] ||= [1e9, -1e9]);
    r[0] = Math.min(r[0], n.deg); r[1] = Math.max(r[1], n.deg);
  }
  for (const n of N) {
    n.style = NS.styleFor(n.role, n.role === "giant" ? null : n.lvl === "main" && n.ltype === "Mentor" ? "#c084fc" : S.T[n.t].color);   // Mentor dərsləri bənövşəyi, Main — sarı
    n.styleL = NS.styleFor(n.role, lightOf(n.style.color));          // светлая тема: тот же оттенок, но темнее
    n.haze = n.lvl === "main" || (n.role !== "small" && n.role !== "hub" && n.role !== "concept" && n.deg >= 7);   // мягкое свечение у заметных узлов
    const rg = range[n.role], w = n.role === "giant" ? 0.5 + 0.5 * (n.deg / S.maxDeg) : rg ? (n.deg - rg[0]) / Math.max(1, rg[1] - rg[0]) : 0;
    n.r = NS.radiusFor(n.role, n.lvl === "main" ? 1 : w);   // диапазоны радиусов — в ROLES (nodestyle.js)
  }
  S.inactiveStyle = NS.styleFor("inactive");
  S.inactiveStyleL = NS.styleFor("inactive", lightOf(S.inactiveStyle.color));
  for (const e of E) {
    const ga = giant.has(e.a), gb = giant.has(e.b), hubEnd = ga ? e.a : gb ? e.b : e.a.role === "hub" ? e.a : e.b.role === "hub" ? e.b : null;
    e.sgn = rnd() < 0.5 ? -1 : 1;
    e.k = (0.12 + rnd() * 0.13) * e.sgn;                      // изгиб 12–25% длины
    e.base = 0.12 + rnd() * 0.23;                             // базовая альфа .12–.35
    e.w0 = 0.5 + rnd() * 0.5;                                 // толщина .5–1 px
    e.dash = rnd() < 0.25;                                    // ~25% пунктир [3,4]
    e.color = e.col; e.hub = !!(ga || gb);                       // e.hub: рёбра гигантов получают дополнительное свечение
    if (hubEnd) {                                             // рёбра хабов наследуют цвет хаба
      e.color = (ga || gb ? NS.ROLES.giant : hubEnd.style).color;
      e.w0 = ga || gb ? 0.9 + rnd() * 0.5 : 0.8 + rnd() * 0.4; // до 1.4 px
      if (ga || gb) { e.k = (rnd() - 0.5) * 0.16; e.dash = rnd() < 0.12; e.base = 0.16 + rnd() * 0.16; }   // веер: лёгкое искривление
    }
    if (e.kind === "contains") { e.dash = false; e.base = 0.34; e.w0 = 0.9; e.k = 0.04 * e.sgn; }          // главный → подноды: чёткие «лучи»
    else if (e.kind === "cross_lesson") { e.dash = true; e.base = 0.3; e.w0 = 0.9; }                       // связи между уроками: пунктир другого цвета
    else if (e.kind === "next_lesson") { e.dash = false; e.base = 0.4; e.w0 = 1.3; }
    else if (e.kind === "sub_link") { e.dash = false; e.base = 0.26; e.w0 = 0.8; }
    e.colorL = lightOf(e.color);
    e.part = e.kind === "contains" || e.kind === "next_lesson" || rnd() < 0.1; e.sp = 0.08 + rnd() * 0.12; e.ph = rnd();   // бегущие частицы по части рёбер
    e.ax = e.ay = e.bx = e.by = 0; e.alpha = e.base; e.width = e.w0;
  }
}

// Раскладка «веерами»: у каждого узла есть родитель — ближайший по важности более «старший» сосед. Гиганты (корни) стоят на сфере
// в стороне от центра, дети рассаживаются вокруг родителя оболочкой (3D-веер), потом короткая релаксация
// разводит перекрытия и слегка стягивает узлы с несколькими хабами.
function forceLayout() {
  const { N, E, giants } = S;
  if (!N.length) return;
  const R0 = 430, rank = new Map(S.rank.map((n, i) => [n, i]));   // rank: меньше — важнее (ровная сортировка по степени)
  const nbrs = new Map(N.map((n) => [n, n.nb.map((o) => o.n)]));
  const parent = new Map(), kids = new Map(N.map((n) => [n, []]));
  for (const n of N) {
    let best = null;
    if ((n.lvl === "sub" || n.lvl === "branch" || n.lvl === "note") && n.parent && S.byId.has(n.parent)) { const p = S.byId.get(n.parent); parent.set(n, p); kids.get(p).push(n); continue; }
    if (n.lvl === "main") continue;   // dərs qovşaqları heç vaxt bir-birinin «uşağı» olmur: hamısı ayrıca kök kimi geniş məsafə ilə yerləşir
    // родитель — ближайший «старший» сосед (с наименьшей степенью среди более важных): заметка садится у своей темы, тема — у хаба
    for (const m of nbrs.get(n)) if (rank.get(m) < rank.get(n) && (!best || rank.get(m) > rank.get(best))) best = m;
    if (best) { parent.set(n, best); kids.get(best).push(n); }
  }
  const roots = S.rank.filter((n) => !parent.has(n));
  const gset = new Set([...giants, ...N.filter((n) => n.lvl === "main")]), placed = new Map();
  const frac = (x) => x - Math.floor(x);
  // 1) корни: гиганты на сфере радиуса 0.68R, остальные корни (мелкие кластеры, изолированные) — ближе к краю
  const gr = roots.filter((n) => gset.has(n)), other = roots.filter((n) => !gset.has(n));
  const MAIN_GAP = 340;   // əsas qovşaqlar arası minimal məsafə (qonşu «budaq» halqalarının qarışmaması üçün)
  const rMain = gr.length > 1 ? Math.max(0.68 * R0, Math.sqrt((gr.length * MAIN_GAP * MAIN_GAP) / (4 * Math.PI))) : 0;
  gr.forEach((n, i) => { const d = fib(i, Math.max(2, gr.length)), r = rMain; placed.set(n, [d[0] * r, d[1] * r, d[2] * r]); });
  other.forEach((n, i) => { const d = fib(i + 0.5, Math.max(1, other.length)), r = 0.78 * R0; placed.set(n, [d[0] * r, d[1] * r, d[2] * r]); });
  // 2) дети — по убыванию степени, чтобы родитель уже стоял; оболочка радиусом от размера веера
  const order = S.rank.filter((n) => parent.has(n));
  const done = new Set();
  const place = (par) => {
    const list = kids.get(par).slice().sort((a, b) => rank.get(a) - rank.get(b)), m = list.length;
    if (!m) return;
    const base = placed.get(par), big = gset.has(par);
    const rmin = big ? 52 : 20 + Math.min(14, par.deg), rmax = big ? 70 + 21 * Math.cbrt(m) : 30 + 12 * Math.cbrt(m);
    const th = rnd() * 6.283, ph = rnd() * 3.1416, c1 = Math.cos(th), s1 = Math.sin(th), c2 = Math.cos(ph), s2 = Math.sin(ph);
    const perm = Array.from({ length: m }, (_, i) => i);     // перемешиваем: иначе самые важные дети сядут «шапкой» у одного полюса
    for (let i = m - 1; i > 0; i--) { const k = (rnd() * (i + 1)) | 0; [perm[i], perm[k]] = [perm[k], perm[i]]; }
    list.forEach((n, j) => {
      const d = fib(perm[j], Math.max(3, m)), r = rmin + (rmax - rmin) * Math.cbrt(frac(j * 0.6180339887 + 0.13));
      // случайный поворот веера (вокруг Y, затем X), чтобы веера разных хабов не повторяли друг друга
      const x1 = d[0] * c1 + d[2] * s1, z1 = -d[0] * s1 + d[2] * c1, y2 = d[1] * c2 - z1 * s2, z2 = d[1] * s2 + z1 * c2;
      placed.set(n, [base[0] + x1 * r, base[1] + y2 * r, base[2] + z2 * r]);
    });
  };
  // yuxarıdan aşağıya: valideyn (dərs → alt mövzu → budaq) uşaqlardan əvvəl yerləşdirilir
  const walk = (par) => { place(par); for (const k of kids.get(par)) if (kids.get(k).length && !done.has(k)) { done.add(k); walk(k); } };
  for (const g of roots) walk(g);
  for (const n of order) if (!done.has(n) && placed.has(n)) { done.add(n); walk(n); }
  const init = new Map();
  for (const n of N) {
    const p = placed.get(n) || [0, 0, 0];
    n.x = p[0]; n.y = p[1]; n.z = p[2]; init.set(n, p);
  }
  // 3) релаксация: развести перекрытия, удерживать веер, чуть стянуть связи между разными хабами (гиганты неподвижны)
  const iters = N.length > 900 ? 40 : 90;
  const extra = E.filter((e) => parent.get(e.a) !== e.b && parent.get(e.b) !== e.a);
  for (let it = 0; it < iters; it++) {
    for (const e of extra) {
      const dx = e.b.x - e.a.x, dy = e.b.y - e.a.y, dz = e.b.z - e.a.z, d = Math.hypot(dx, dy, dz) + 0.01;
      if (d < 200) continue;
      const f = Math.min(0.35, (d - 200) * 0.0006);   // очень слабо: связи между веерами не должны стягивать их в центр
      if (!gset.has(e.a)) { e.a.x += (dx / d) * f; e.a.y += (dy / d) * f; e.a.z += (dz / d) * f; }
      if (!gset.has(e.b)) { e.b.x -= (dx / d) * f; e.b.y -= (dy / d) * f; e.b.z -= (dz / d) * f; }
    }
    for (let i = 0; i < N.length; i++) {
      const a = N[i];
      for (let j = i + 1; j < N.length; j++) {
        const b = N[j], dx = a.x - b.x, dy = a.y - b.y, dz = a.z - b.z;
        const min = (a.r + b.r) * 1.05 + 5;
        if (Math.abs(dx) > min || Math.abs(dy) > min || Math.abs(dz) > min) continue;
        const d = Math.hypot(dx, dy, dz) + 0.001;
        if (d >= min) continue;
        const push = (min - d) * 0.35 / d, ga = gset.has(a), gb = gset.has(b);
        if (!ga) { a.x += dx * push * (gb ? 2 : 1); a.y += dy * push * (gb ? 2 : 1); a.z += dz * push * (gb ? 2 : 1); }
        if (!gb) { b.x -= dx * push * (ga ? 2 : 1); b.y -= dy * push * (ga ? 2 : 1); b.z -= dz * push * (ga ? 2 : 1); }
      }
    }
    for (const n of N) {
      if (gset.has(n)) continue;
      const p = init.get(n);
      n.x += (p[0] - n.x) * 0.05; n.y += (p[1] - n.y) * 0.05; n.z += (p[2] - n.z) * 0.05;
    }
  }
  // 4) вписываем в сферу радиуса R0 равномерным масштабом (форма веера сохраняется)
  const Rmax = Math.max(1, ...N.map((n) => Math.hypot(n.x, n.y, n.z)));
  const sc = Rmax < R0 ? R0 / Rmax : 1;   // yalnız böyütmək: kiçiltmək qovşaqlar arası məsafəni yenidən sıxardı (kamera özü uyğunlaşır)
  for (const n of N) {
    n.nx = n.x * sc; n.ny = n.y * sc; n.nz = n.z * sc;
    n.x = n.nx; n.y = n.ny; n.z = n.nz;
  }
}

export function fit(keepZoom) {
  const { N, W, H, cam } = S;
  if (!N.length) return;
  const radii = N.map((n) => Math.hypot(n.tx, n.ty, n.tz)).sort((a, b) => a - b);
  S.cloudR = Math.max(60, radii[radii.length - 1]);   // радиус облака: границы сдвига камеры
  // орбита выбранного узла: масштаб по внешнему кольцу его ветвлений (дальняя «пыль» не в счёт)
  let orbitR = 0;
  if (S.mode === "orbit" && S.orbFit) orbitR = S.orbFit;   // js/orbit.js: радиус ближних оболочек
  if (keepZoom) return;
  cam.fx = cam.fy = 0;
  // в режиме orbit внешняя оболочка не должна «съедать» масштаб: берём 90-й процентиль радиуса
  let R = Math.max(1, orbitR || (S.mode === "orbit" ? radii[Math.floor(radii.length * 0.9)] : radii[radii.length - 1]));
  const sw = Math.max(300, W - (W > 900 ? 660 : 40)), sh = Math.max(200, H - 170);
  cam.tk = Math.max(0.2, Math.min(Math.min(sw, sh) / (2 * (R + 40)), 2.2));
}

export const MODES = ["network", "orbit", "clusters", "flow", "holdings", "vectors"];

export const TRANS_MS = 1400;   // переход между раскладками, easeInOutCubic
// ветвления узла: связи (ring1) и связи его связей (ring2). Через гигантов не раскрываем: иначе второй уровень — вся карта
export function computeBranches(c) {
  const nb = new Set(c.nb.map((o) => o.n)); nb.delete(c);
  const r2 = new Set();
  for (const a of nb) if (a.deg <= 40) for (const o of a.nb) if (o.n !== c && !nb.has(o.n)) r2.add(o.n);
  S.ring1 = nb; S.ring2 = r2;
  return [nb, r2];
}

export function setMode(m, keepZoom) {
  S.mode = m;
  const { N, TY, byT } = S;
  if (!N.length) return;
  for (const n of N) { n.fx = n.x; n.fy = n.y; n.fz = n.z; n.ring = 0; }   // старт интерполяции — текущие позиции (даже если прошлый переход не закончен)
  S.ring1 = S.ring2 = null; S.orbRings = null;
  const c = S.sel || S.hub;
  if (m === "network") N.forEach((n) => { n.tx = n.nx; n.ty = n.ny; n.tz = n.nz; });
  else if (m === "orbit") {
    layoutOrbit(c);   // кеплеровские орбиты вокруг выбранного узла: см. js/orbit.js
  } else if (m === "clusters") {
    TY.forEach((t, ti) => {
      const c0 = fib(ti, TY.length);
      [...byT[t]].sort((x, y) => y.deg - x.deg).forEach((n, j) => {
        const d = fib(j, Math.max(8, byT[t].length)), r = 26 * Math.cbrt(j + 1) * 0.9;
        n.tx = c0[0] * 520 + d[0] * r; n.ty = c0[1] * 520 + d[1] * r; n.tz = c0[2] * 520 + d[2] * r;
      });
    });
  } else if (m === "flow") {
    TY.forEach((t, ci) => {
      const L = [...byT[t]].sort((x, y) => y.deg - x.deg), two = L.length > 40;
      const rows = two ? Math.ceil(L.length / 2) : L.length, sp = Math.min(16, 700 / Math.max(1, rows));
      L.forEach((n, j) => {
        const col = two ? j % 2 : 0, row = two ? j >> 1 : j;
        n.tx = (ci - (TY.length - 1) / 2) * 220 + col * 14; n.ty = (row - rows / 2) * sp; n.tz = Math.sin(ci * 1.3) * 140;
      });
    });
  } else if (m === "holdings") {
    const L = [...N].sort((a, b) => TY.indexOf(a.t) - TY.indexOf(b.t) || b.deg - a.deg);
    const s = Math.ceil(Math.cbrt(L.length)), step = 62;
    L.forEach((n, j) => {
      n.tx = ((j % s) - (s - 1) / 2) * step; n.ty = (((j / s) | 0) % s - (s - 1) / 2) * step; n.tz = (((j / (s * s)) | 0) - (s - 1) / 2) * step;
    });
  } else if (m === "vectors") {
    // Реальная «векторная» раскладка: проекция эмбеддингов (PCA) с сервера — близкие по смыслу рядом.
    N.forEach((n) => { n.tx = n.px; n.ty = n.py; n.tz = n.pz; });
  }
  // закреплённые узлы остаются на своих местах при любой смене режима
  for (const n of N) if (n.pin) { n.tx = n.pin[0]; n.ty = n.pin[1]; n.tz = n.pin[2]; }
  if (m !== "orbit" && S.sel) computeBranches(S.sel);   // выбранный узел раскрывает ветвления в текущей раскладке
  document.querySelectorAll("#pills button").forEach((b) => b.classList.toggle("on", b.dataset.m === m));
  $("#md").textContent = m + " · " + (S.sel ? S.sel.name : "icmal");
  $("#back").style.display = S.sel || m !== "network" ? "inline-block" : "none";
  fit(keepZoom);
  // плавный переход: позиции интерполируются по времени (в render.js)
  S.trans = { t0: performance.now(), dur: matchMedia("(prefers-reduced-motion: reduce)").matches ? 1 : TRANS_MS };
}
