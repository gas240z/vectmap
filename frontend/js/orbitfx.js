// Визуальные темы режима «орбита» + хуки для render.js. Canvas 2D: «Bloom» эмулируется аддитивными спрайтами свечения.
// Все функции безопасны вне режима orbit (ничего не делают). Параметры — в S.orbit (см. orbit.js), панель — orbitstudio.js.
import { S } from "./state.js";
import { initOrbitState, orbitHoverTarget } from "./orbit.js";

const TAU = Math.PI * 2;
const NS = () => window.NodeStyle;
const mix = (a, b, u) => [a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u];
const rgba = (c, a) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${Math.max(0, Math.min(1, a))})`;

/** Характер темы: цвета линий, свечение, фон/сетка, пульсы. */
export const THEMES = {
  cosmic: {
    label: "Cosmic Glow", blurb: "Parlayan nüvə, yumşaq orbitlər, ulduzlu fon",
    ring: [190, 190, 255], ringL: [90, 82, 185], dash: [3, 6], ringW: 0.9, edgeW: 1, edgeA: 1, glow: 1, core: 1, pulses: false, bg: null, grid: null,
  },
  blueprint: {
    label: "Architectural Blueprint", blurb: "Cizgi: nazik xətlər, şəbəkə, radius yazıları",
    ring: [120, 205, 255], ringL: [30, 90, 160], dash: [], ringW: 0.7, edgeW: 0.6, edgeA: 0.85, glow: 0.15, core: 0.25, pulses: false,
    bg: [6, 22, 44], bgL: [226, 238, 250], grid: "flat",
  },
  neural: {
    label: "Neural Pulse", blurb: "İmpulslar əlaqələr boyunca qaçır, güclü parıltı",
    ring: [255, 120, 205], ringL: [170, 40, 120], dash: [2, 7], ringW: 0.8, edgeW: 1.25, edgeA: 1.3, glow: 1.6, core: 1.5, pulses: true, bg: null, grid: null,
  },
  gravity: {
    label: "Gravity Wells", blurb: "Əyilmiş şəbəkə: nüvə və növ klasterləri — «çuxurlar»",
    ring: [255, 190, 110], ringL: [160, 90, 20], dash: [], ringW: 0.8, edgeW: 0.9, edgeA: 0.9, glow: 0.8, core: 1.2, pulses: false,
    bg: [10, 7, 14], bgL: [244, 238, 230], grid: "wells",
  },
};

/** Пресеты = тема + значения ползунков (после выбора их можно править вручную). */
export const PRESETS = {
  cosmic: { radius: 1, tilt: 1, pitch: 0, trackAlpha: 1, speed: 1, edgeW: 1, curve: "bezier", curvature: 1, glow: 1 },
  blueprint: { radius: 1.05, tilt: 0.35, pitch: 0.5, trackAlpha: 1.3, speed: 0.45, edgeW: 0.8, curve: "straight", curvature: 1, glow: 0.3 },
  neural: { radius: 1, tilt: 1.2, pitch: 0.1, trackAlpha: 0.8, speed: 1.3, edgeW: 1.2, curve: "bezier", curvature: 1.7, glow: 1.7 },
  gravity: { radius: 1, tilt: 0.6, pitch: 0.28, trackAlpha: 0.7, speed: 0.8, edgeW: 1, curve: "arc", curvature: 1.2, glow: 0.9 },
};

// связи, у которых «знание течёт» от dst к src (X prerequisite Y: сначала Y; builds_on/uses/part_of — основа у dst)
const REVERSED = new Set(["prerequisite", "builds_on", "uses", "part_of", "requires", "depends_on"]);

const theme = () => THEMES[(S.orbit && S.orbit.preset) || "cosmic"] || THEMES.cosmic;
const K = () => S.cam.k * (S.cam.ik ?? 1);
let core = [0, 0];              // экранная позиция «звезды» (обновляется в scene)
let curveRestored = true;

function colorOf(n) {
  const t = n && S.T[n.t];
  return (n && n.style && n.style.color) || (t && t.color) || "#ffd27a";
}

// ---------- сцена: фон, сетка, орбиты, ядро ----------
function scene(ctx, proj, alpha, L, t) {
  const P = initOrbitState(), th = theme(), rings = S.orbRings;
  if (!rings || alpha <= 0.01) return;
  const W = S.W, H = S.H, k = K();
  core = proj(0, 0, 0);
  const outer = rings.reduce((m, o) => Math.max(m, o.r), 200);

  // 1) фон темы: полупрозрачная заливка поверх стандартного звёздного фона
  if (th.bg) {
    const c = mix(th.bg, th.bgL || th.bg, L);
    ctx.save(); ctx.globalAlpha = (th.grid === "flat" ? 0.82 : 0.6) * alpha; ctx.fillStyle = rgba(c, 1); ctx.fillRect(0, 0, W, H); ctx.restore();
  }
  // 2) сетка
  if (th.grid) drawGrid(ctx, proj, th, outer * 1.18, L, alpha, t);

  // 3) линии орбит
  const hov = S.hov && S.hov.ring ? S.hov : null, rc = mix(th.ring, th.ringL, L);
  ctx.save(); ctx.setLineDash(th.dash); ctx.lineWidth = th.ringW;
  for (const o of rings) {
    const c = Math.cos(o.tilt), s = Math.sin(o.tilt), boost = hov && o.g === hov.ring - 1 && o.j === hov.orb ? 3.2 : 1;
    ctx.strokeStyle = rgba(rc, Math.min(0.95, o.a * P.trackAlpha * alpha * boost * (1 + 2.2 * L)));
    ctx.lineWidth = th.ringW * (boost > 1 ? 1.6 : 1);
    ctx.beginPath();
    const seg = o.r > 400 ? 120 : 84;
    for (let i = 0; i <= seg; i++) {
      const a = (i / seg) * TAU, ca = Math.cos(a) * o.r, sa = Math.sin(a) * o.r, p = proj(ca, -sa * s, sa * c);
      i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]);
    }
    ctx.stroke();
  }
  ctx.restore();

  // 4) чертёжные подписи радиусов и групп
  if (th.grid === "flat") {
    ctx.save(); ctx.font = `9px ${NS() ? NS().MONO : "monospace"}`; ctx.fillStyle = rgba(rc, 0.75 * alpha); ctx.textBaseline = "bottom";
    for (const o of rings) {
      if (!o.label) continue;
      const c = Math.cos(o.tilt), s = Math.sin(o.tilt), p = proj(o.r, 0, 0), q = proj(o.r * 0.7071, -o.r * 0.7071 * s, o.r * 0.7071 * c);
      ctx.strokeStyle = rgba(rc, 0.5 * alpha); ctx.setLineDash([]); ctx.lineWidth = 0.6;
      ctx.beginPath(); ctx.moveTo(core[0], core[1]); ctx.lineTo(p[0], p[1]); ctx.stroke();
      ctx.fillText(`${o.label} · R${Math.round(o.r)}`, q[0] + 6, q[1] - 3);
    }
    ctx.restore();
  }

  // 5) ядро: свечение вокруг выбранного узла
  if (S.orbCenter && th.core > 0.05) {
    const col = colorOf(S.orbCenter), ns = NS(), pulse = 1 + 0.08 * Math.sin(t * 1.6), R = 34 * k * th.core * P.glow * pulse;
    ctx.save();
    ctx.globalCompositeOperation = L < 0.5 ? "lighter" : "source-over";
    ctx.globalAlpha = (0.55 - 0.3 * L) * alpha * Math.min(1.4, 0.4 + P.glow);
    ctx.drawImage(ns.glowSprite(col), core[0] - R * 2.2, core[1] - R * 2.2, R * 4.4, R * 4.4);
    ctx.globalAlpha = 0.28 * alpha * P.glow * (1 - L);
    ctx.drawImage(ns.glowSprite("#ffffff"), core[0] - R * 0.7, core[1] - R * 0.7, R * 1.4, R * 1.4);
    ctx.restore();
  }
}

function drawGrid(ctx, proj, th, E, L, alpha, t) {
  const c = mix(th.ring, th.ringL, L), N = th.grid === "wells" ? 24 : 16, step = (2 * E) / N, seg = th.grid === "wells" ? 28 : 1;
  const wells = th.grid === "wells" ? collectWells(E) : null;
  const yAt = (x, z) => {
    if (!wells) return E * -0.02;
    let y = 0;
    for (const w of wells) { const dx = x - w.x, dz = z - w.z; y += w.a / (1 + (dx * dx + dz * dz) / (w.s * w.s)); }
    return y + E * 0.02;                                   // «яма» уходит вниз (y вниз на экране — плюс)
  };
  ctx.save(); ctx.lineWidth = th.grid === "flat" ? 0.6 : 0.8; ctx.strokeStyle = rgba(c, (th.grid === "flat" ? 0.2 : 0.17) * alpha * (1 + 1.6 * L));
  for (let dir = 0; dir < 2; dir++) {
    for (let i = 0; i <= N; i++) {
      const f = -E + i * step;
      ctx.beginPath();
      for (let j = 0; j <= seg; j++) {
        const g = -E + (j / seg) * 2 * E, x = dir ? g : f, z = dir ? f : g, p = proj(x, yAt(x, z), z);
        j ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]);
      }
      ctx.stroke();
    }
  }
  ctx.restore();
}

// «ямы»: ядро (самая глубокая) + центры типов по текущим живым позициям узлов орбиты
function collectWells(E) {
  const acc = new Map();
  for (const n of S.N) {
    if (!n.ring) continue;
    let a = acc.get(n.t); if (!a) acc.set(n.t, (a = { x: 0, z: 0, n: 0 }));
    a.x += n.x; a.z += n.z; a.n++;
  }
  const out = [{ x: 0, z: 0, a: E * 0.5, s: E * 0.2 }];
  for (const a of acc.values()) if (a.n >= 3) out.push({ x: a.x / a.n, z: a.z / a.n, a: Math.min(E * 0.16, 7 + a.n * 1.6), s: E * 0.11 });
  return out;
}

// ---------- связи ----------
// Форма связи в орбите: прямая / Безье / дуга «от центра». Кривизну пишем в e.k (его читает NodeStyle.ctrl), исходное — в e.k0.
function edge(e) {
  const P = initOrbitState(), th = theme();
  if (e.k0 === undefined) e.k0 = e.k;
  curveRestored = false;
  if (P.curve === "straight") e.k = 0;
  else if (P.curve === "arc") {
    const mx = (e.ax + e.bx) / 2, my = (e.ay + e.by) / 2, nx = -(e.by - e.ay), ny = e.bx - e.ax;
    const outward = nx * (mx - core[0]) + ny * (my - core[1]) >= 0 ? 1 : -1;       // дуга выгибается от ядра (как траектория кометы)
    e.k = outward * 0.2 * P.curvature;
  } else e.k = e.k0 * P.curvature;
  e.width = (e.width || 0.8) * P.edgeW * th.edgeW;
  e.alpha *= th.edgeA * (e.a === S.orbCenter || e.b === S.orbCenter ? 1 : 0.55);   // связи центра выделяются, остальные — фон
}
/** При выходе из орбиты возвращаем исходный изгиб связей (вызывать, когда режим не orbit). */
function restore(E) {
  if (curveRestored) return;
  for (const e of E) if (e.k0 !== undefined) e.k = e.k0;
  curveRestored = true;
}

// ---------- свечение узлов («bloom») ----------
function nodeGlow(ctx, order, ok, L) {
  const P = initOrbitState(), th = theme(), g = P.glow * th.glow;
  if (g < 0.05 || L > 0.6) return;
  const ns = NS(), a0 = 0.2 * g * (1 - L);
  ctx.save(); ctx.globalCompositeOperation = "lighter";
  let drawn = 0;
  for (const n of order) {
    if (drawn > 700) break;
    if (!n.ring && n !== S.sel) continue;
    if (n.sx < -40 || n.sx > S.W + 40 || n.sy < -40 || n.sy > S.H + 40 || !ok(n) || S.hidden.has(n)) continue;
    const near = S.ring1 && S.ring1.has(n), hot = n === S.hov || n === S.sel;
    const r = n.sr * (hot ? 4.2 : near ? 3.1 : 2.4), a = Math.min(0.8, a0 * (hot ? 2.2 : near ? 1.3 : 0.7) * (0.35 + 0.65 * n.sd));
    ctx.globalAlpha = a; ctx.drawImage(ns.glowSprite(colorOf(n)), n.sx - r, n.sy - r, r * 2, r * 2); drawn++;
  }
  ctx.restore();
}

// ---------- импульсы по связям (Neural Pulse) ----------
function pulses(ctx, edges, t, L) {
  const th = theme();
  if (!th.pulses || L > 0.6) return;
  const ns = NS(), sel = S.sel;
  let c = 0;
  ctx.save(); ctx.globalCompositeOperation = "lighter";
  for (const e of edges) {
    if (c >= 150) break;
    const focus = sel && (e.a === sel || e.b === sel);
    if (!focus && !(e.alpha > 0.22)) continue;
    const rev = REVERSED.has(e.kind), base = (t * (focus ? 0.42 : 0.28) + (e.ph || 0)) % 1, spr = ns.glowSprite(e.color || "#fff");
    for (let i = 0; i < 4; i++) {
      const u0 = base - i * 0.03; if (u0 < 0) continue;
      const [x, y] = ns.pointOn(e, rev ? 1 - u0 : u0), s = (focus ? 7 : 5) * (1 - i * 0.2);
      ctx.globalAlpha = (focus ? 0.95 : 0.6) * (1 - i * 0.25); ctx.drawImage(spr, x - s, y - s, s * 2, s * 2);
    }
    c++;
  }
  ctx.restore();
}

function setPreset(name) {
  const P = initOrbitState(), p = PRESETS[name];
  if (!p) return;
  Object.assign(P, p, { preset: name });
}

export const orbitFx = {
  scene, edge, restore, nodeGlow, pulses, setPreset,
  speedTarget: orbitHoverTarget,
  get theme() { return theme(); },
};
