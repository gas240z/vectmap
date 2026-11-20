// Режим «орбита» (Kepler / Semantic Solar System): выбранный узел — «звезда» в центре, остальные — на плоских концентрических
// орбитах с наклоном. Только математика раскладки и параметры; рисование — в orbitfx.js, интерфейс настроек — в orbitstudio.js.
//
// Как это встроено в движок render.js: у узла остаются поля n.tx/ty/tz (стартовая точка орбиты), n.ring (≠0 — вращается),
// n.ow (угловая скорость, рад/с), n.tc/n.ts (cos/sin наклона оси). Узел вращается вокруг оси (0, cos t, sin t) через центр,
// поэтому стартовая точка берётся в плоскости, перпендикулярной этой оси: p0 = r·(cos φ, −sin φ·sin t, sin φ·cos t).
import { S } from "./state.js";
import { computeBranches } from "./graph.js";

export const RING_MODES = {
  hops: "Əlaqə dərinliyi (1–2–3 addım)",
  sim: "Mənaca yaxınlıq",
  types: "Qeyd növləri",
};

export const DEFAULTS = {
  preset: "cosmic",     // cosmic | blueprint | neural | gravity  (описания тем — orbitfx.js)
  ringMode: "hops",     // hops | sim | types
  radius: 1,            // масштаб радиусов орбит
  tilt: 1,              // масштаб наклонов колец
  pitch: 0,             // общий наклон всей системы, рад
  trackAlpha: 1,        // прозрачность линий орбит
  speed: 1,             // скорость вращения
  edgeW: 1,             // толщина линий связей
  curve: "bezier",      // straight | bezier | arc
  curvature: 1,         // кривизна связей
  glow: 1,              // интенсивность свечения (аналог Bloom)
  pauseOnHover: true,   // орбиты замирают, когда курсор на узле
};

const KEY = "vm-orbit";
const TAU = Math.PI * 2;

export function initOrbitState() {
  if (S.orbit) return S.orbit;
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (_) { /* повреждённое значение — берём умолчания */ }
  S.orbit = { ...DEFAULTS, ...saved };
  return S.orbit;
}
export function saveOrbitState() { try { localStorage.setItem(KEY, JSON.stringify(S.orbit)); } catch (_) { /* приватный режим */ } }

// ---------- геометрия ----------
const SPACING = 30;          // мин. расстояние между узлами на орбите, мировые единицы
const SPACING_FAR = 21;      // дальний фон плотнее
const R_FIRST = 175;         // радиус первой орбиты
const R_STEP = 27;           // шаг между орбитами одной группы
const R_GAP = 62;            // зазор между группами
const BASE_TILT = [0.42, -0.55, 0.22, -0.3, 0.5, -0.18];   // наклон оси группы, рад
const BASE_SPEED = [0.55, -0.3, 0.16, -0.09, 0.07, -0.05]; // рад/с на опорном радиусе; чётные группы идут назад

/** Орбитальная скорость по Кеплеру: ω ∝ r^(−3/2). Экспортируется для тестов. */
export const keplerOmega = (omega0, r0, r) => omega0 * Math.pow(r0 / r, 1.5);

/** Позиция на орбите: радиус r, фаза φ, наклон оси t (см. шапку файла). */
export function orbitPoint(r, phi, t) {
  return [r * Math.cos(phi), -r * Math.sin(phi) * Math.sin(t), r * Math.sin(phi) * Math.cos(t)];
}

/** Расстояния по числу связей от центра (BFS): Map(узел → шаги). Узлы вне досягаемости maxHop в карту не попадают. */
export function hopMap(c, maxHop = 3) {
  const d = new Map([[c, 0]]);
  let front = [c];
  for (let h = 1; h <= maxHop; h++) {
    const next = [];
    for (const n of front) for (const o of n.nb) if (!d.has(o.n)) { d.set(o.n, h); next.push(o.n); }
    front = next;
  }
  return d;
}

/** Делит список на группы по числу элементов-квантилям fr (сумма долей = 1). */
function split(list, fr) {
  const out = []; let i = 0;
  for (let k = 0; k < fr.length; k++) {
    const n = k === fr.length - 1 ? list.length - i : Math.round(list.length * fr[k]);
    out.push(list.slice(i, i + n)); i += n;
  }
  return out;
}

/** Группы колец для выбранного способа раскладки: [{label, nodes[]}] от ближней к дальней. */
export function ringGroups(c, mode, nodes, hops) {
  const rest = nodes.filter((n) => n !== c);
  const byDeg = (a, b) => S.TY.indexOf(a.t) - S.TY.indexOf(b.t) || b.deg - a.deg;
  if (mode === "sim") {
    // смысловая близость: найденные поиском — по сходству, остальные — по расстоянию между проекциями эмбеддингов (PCA)
    const score = (n) => {
      const h = S.hits && S.hits.get(n.id);
      if (h && h.score != null) return h.score;
      const d = Math.hypot(n.px - c.px, n.py - c.py, n.pz - c.pz);
      return 1 / (1 + d / 120);
    };
    const sorted = rest.slice().sort((a, b) => score(b) - score(a));
    const g = split(sorted, [0.08, 0.17, 0.3, 0.45]);
    return ["çox yaxın", "yaxın", "mövzuca yaxın", "daha uzaq"].map((label, i) => ({ label, nodes: g[i].sort(byDeg) }));
  }
  if (mode === "types") {
    const near = rest.filter((n) => (hops.get(n) ?? 9) <= 2), far = rest.filter((n) => (hops.get(n) ?? 9) > 2);
    const groups = S.TY.map((t) => ({ label: S.T[t].label, nodes: near.filter((n) => n.t === t).sort(byDeg) })).filter((g) => g.nodes.length);
    groups.push({ label: "qalanı", nodes: far.sort(byDeg), far: true });
    return groups;
  }
  const lv = [[], [], [], []];
  for (const n of rest) lv[Math.min(3, (hops.get(n) ?? 4) - 1)].push(n);
  return [{ label: "1 addım", nodes: lv[0].sort(byDeg) }, { label: "2 addım", nodes: lv[1].sort(byDeg) },
    { label: "3 addım", nodes: lv[2].sort(byDeg) }, { label: "daha uzaq", nodes: lv[3].sort(byDeg), far: true }];
}

/**
 * Основная раскладка. Заполняет целевые позиции узлов и S.orbRings (описание орбит для рисования).
 * opts.keepTime — не сбрасывать время вращения (при правке ползунков).
 */
export function layoutOrbit(c, opts = {}) {
  const P = initOrbitState(), N = S.N;
  const [nb, r2] = computeBranches(c);            // ring1/ring2: подсветка и масштаб камеры (fit) работают как раньше
  const hops = hopMap(c, 3);
  const groups = ringGroups(c, P.ringMode, N, hops).filter((g) => g.nodes.length);
  c.tx = c.ty = c.tz = 0; c.ring = 0;
  const rings = [];
  let base = R_FIRST * P.radius, gi = 0;
  for (const g of groups) {
    const spacing = g.far ? SPACING_FAR : SPACING, dir = BASE_SPEED[gi % BASE_SPEED.length] < 0 ? -1 : 1;
    const t0 = BASE_TILT[gi % BASE_TILT.length], r0 = base;
    let placed = 0, j = 0, lastR = base;
    while (placed < g.nodes.length) {
      const r = base + j * R_STEP * P.radius, cap = Math.max(5, Math.floor((TAU * r) / (spacing * Math.max(0.7, P.radius))));
      const batch = g.nodes.slice(placed, placed + cap), m = batch.length;
      const t = t0 * P.tilt + P.pitch + (j % 2 ? 0.05 : -0.05) * P.tilt;       // соседние орбиты чуть «веером»
      const c1 = Math.cos(t), s1 = Math.sin(t), off = j * 0.9 + gi * 0.55;
      const omega = keplerOmega(Math.abs(BASE_SPEED[gi % BASE_SPEED.length]), R_FIRST * P.radius, r) * dir;
      batch.forEach((n, i) => {
        const [x, y, z] = orbitPoint(r, off + (TAU * i) / m, t);
        n.tx = x; n.ty = y; n.tz = z; n.ring = gi + 1; n.ow = omega; n.tc = c1; n.ts = s1; n.orb = j;
      });
      rings.push({ r, tilt: t, a: g.far ? 0.12 : 0.3 - Math.min(0.12, gi * 0.04), g: gi, j, label: j === 0 ? g.label : "", far: !!g.far, m });
      placed += m; lastR = r; j++;
    }
    g.r0 = r0; g.r1 = lastR;
    base = lastR + R_GAP * P.radius; gi++;
  }
  S.orbRings = rings; S.orbGroups = groups.map((g) => ({ label: g.label, r0: g.r0, r1: g.r1, n: g.nodes.length }));
  S.orbCenter = c;
  // масштаб камеры: по ближним оболочкам (набираем группы, пока не накопится ~45 узлов); дальний фон в кадр не помещаем
  let cum = 0; S.orbFit = R_FIRST;
  for (const g of groups) { S.orbFit = Math.max(S.orbFit, g.r1); cum += g.nodes.length; if (cum >= 45 || g.far) break; }
  if (!opts.keepTime) S.orbT = 0;
  return { nb, r2, rings };
}

let relayoutTimer = 0;
/** Пересчёт на лету (ползунки, смена способа группировки): позиции плавно доезжают до новых за 0.4 с. */
export function relayoutOrbit(immediate = false) {
  if (S.mode !== "orbit" || !S.orbCenter) return;
  const run = () => {
    relayoutTimer = 0;
    for (const n of S.N) { n.fx = n.x; n.fy = n.y; n.fz = n.z; }
    layoutOrbit(S.orbCenter, { keepTime: true });
    for (const n of S.N) if (n.pin) { n.tx = n.pin[0]; n.ty = n.pin[1]; n.tz = n.pin[2]; }
    S.trans = { t0: performance.now(), dur: 400 };
  };
  if (immediate) return run();
  if (!relayoutTimer) relayoutTimer = requestAnimationFrame(run);   // много событий ползунка за кадр — один пересчёт
}

/** Скорость вращения «времени»: при наведении орбиты замирают плавно (S.orbSpeed сглаживается в render.js). */
export function orbitHoverTarget() {
  const P = S.orbit || DEFAULTS;
  if (S.hov) return P.pauseOnHover ? 0 : 0.15;
  return S.rotating || S.panning ? 0.15 : 1;
}
