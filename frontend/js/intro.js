// Анимация загрузки (~3.5 с): как «создаётся» векторная сфера.
//   0–300 мс      чёрный экран
//   300 мс →      логотип и мелкие подписи проявляются со сдвигом и blur→sharp
//   200–1500 мс   в центре вспыхивает «зародыш», от него расходятся кольца, проступает каркас сферы
//   650–3000 мс   узлы вырастают из центра и разлетаются по местам (пружина, случайные задержки, хабы раньше)
//   1300–3300 мс  рёбра «прорастают» от хабов наружу (по числу шагов от хаба)
//   1700–2600 мс  панели слева/справа выезжают (fade + slide), счётчики набегают от нуля
// prefers-reduced-motion: без анимации, всё сразу в конечном виде. Любой клик по карте пропускает анимацию.
import { S, $ } from "./state.js";

const DUR = 3600;
const NODE_MS = 1100, EDGE_MS = 900;
const easeOutCubic = (t) => 1 - Math.pow(1 - t, 3);
// затухающая пружина: u = 0..1 → 0..1 с небольшим «перелётом» (~18%)
const spring = (u) => (u >= 1 ? 1 : 1 - Math.exp(-5.5 * u) * Math.cos(9.5 * u));
const clamp01 = (v) => Math.max(0, Math.min(1, v));

let timers = [];

const REVEAL = ["#logo", "#nav", "#search", "#hud", "#left", "#right", "#zoom", "#coord", "#pills"];

function show(sel) { const el = document.querySelector(sel); if (el) el.classList.remove("pre"); }
export function revealAll() {
  timers.forEach(clearTimeout); timers = [];
  document.querySelectorAll(".pre").forEach((el) => el.classList.remove("pre"));
}

// числа в правой панели набегают от нуля
function countUp() {
  const items = [];
  document.querySelectorAll("#right .st b").forEach((b) => items.push({ node: b.firstChild, to: parseInt(b.textContent, 10) }));
  const big = document.querySelector("#right .big");
  if (big && big.firstChild && big.firstChild.nodeType === 3) items.push({ node: big.firstChild, to: parseInt(big.firstChild.textContent, 10) });
  const list = items.filter((i) => i.node && Number.isFinite(i.to));
  if (!list.length) return;
  const t0 = performance.now();
  const step = () => {
    const u = clamp01((performance.now() - t0) / 1300), e = easeOutCubic(u);
    for (const i of list) i.node.textContent = String(Math.round(i.to * e));
    if (u < 1) requestAnimationFrame(step);
  };
  step();
}

export function startIntro() {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches || !S.N.length) { revealAll(); return false; }

  // шаги от ближайшего гиганта: от хабов рёбра прорастают наружу
  const hop = new Map(), queue = [];
  const roots = S.giants.length ? S.giants : [S.hub];
  for (const g of roots) { hop.set(g, 0); queue.push(g); }
  for (let i = 0; i < queue.length; i++) {
    const n = queue[i];
    for (const o of n.nb) if (!hop.has(o.n)) { hop.set(o.n, hop.get(n) + 1); queue.push(o.n); }
  }
  for (const n of S.N) {
    n.hop = hop.has(n) ? hop.get(n) : 5;
    n.dl = n.role === "giant" ? 650 + Math.random() * 150 : 800 + Math.pow(Math.random(), 0.9) * 1150;   // случайная задержка (stagger)
    n.ie = 0; n.is = 0; n.ia = 0;
  }
  for (const e of S.E) {
    e.k0 = e.k;
    e.flip = e.a.hop > e.b.hop;                     // растёт от конца, ближайшего к хабу
    e.k = e.flip ? -e.k0 : e.k0;                    // при смене направления кривая остаётся той же
    e.gs = 1300 + Math.min(4, Math.min(e.a.hop, e.b.hop)) * 220 + Math.random() * 350;
    e.gr = 0;
  }
  const now = performance.now();
  S.intro = { t0: now, el: 0 };
  S.cam.ik = 0.62;                                  // камера «отъезжает» и мягко приближается
  S.rot.yaw = -1.5; S.rot.pitch = 0.35;             // сфера в начале слегка довёрнута и плавно встаёт на место
  S.rot.tw = { t0: now, dur: DUR, fy: -1.5, fp: 0.35, ty: 0, tp: 0.2 };

  const at = (ms, fn) => timers.push(setTimeout(fn, ms));
  at(300, () => show("#logo"));
  at(520, () => show("#nav"));
  at(640, () => show("#search"));
  at(900, () => show("#hud"));
  at(1700, () => show("#left"));
  at(1900, () => { show("#right"); countUp(); });
  at(2200, () => { show("#zoom"); show("#coord"); });
  at(2400, () => show("#pills"));
  at(DUR + 600, revealAll);                         // страховка
  return true;
}

// мгновенный переход в конечное состояние
export function finishIntro() {
  if (!S.intro) return;
  for (const n of S.N) { n.ie = 1; n.is = 1; n.ia = 1; }
  for (const e of S.E) { e.gr = undefined; e.k = e.k0; }
  S.cam.ik = 1; S.intro = null;
  revealAll();
}

// покадровое обновление: прогресс узлов и рёбер
export function introFrame(now) {
  const I = S.intro; if (!I) return;
  const el = (I.el = now - I.t0);
  for (const n of S.N) {
    const u = (el - n.dl) / NODE_MS;
    if (u <= 0) { n.ie = 0; n.is = 0; n.ia = 0; continue; }
    n.ie = spring(Math.min(1, u)); n.is = easeOutCubic(Math.min(1, u * 1.7)); n.ia = Math.min(1, u * 3);
  }
  for (const e of S.E) { const u = (el - e.gs) / EDGE_MS; e.gr = u <= 0 ? 0 : u >= 1 ? 1 : easeOutCubic(u); }
  S.cam.ik = 0.62 + 0.38 * easeOutCubic(clamp01(el / 3200));
  if (el >= DUR + 100) finishIntro();
}

// «зародыш» в центре, кольца-волны и тонкий каркас сферы: рисуется под рёбрами и узлами
export function drawIntroFx(ctx, ox, oy, k, R, el, yaw, L = 0) {
  const light = L > 0.5, Y = light ? "190,140,0" : "245,245,0", P = light ? "110,80,220" : "167,139,250", Wh = light ? "40,40,70" : "255,255,255", F = light ? "92,80,180" : "190,190,255", gk = light ? 0.8 : 1;
  ctx.save(); ctx.globalCompositeOperation = light ? "source-over" : "lighter";
  const seed = clamp01((el - 200) / 500), fade = 1 - clamp01((el - 1700) / 900);
  if (seed > 0 && fade > 0) {
    const r = (10 + 26 * easeOutCubic(seed)) * 2.2, g = ctx.createRadialGradient(ox, oy, 0, ox, oy, r);
    g.addColorStop(0, `rgba(${Y},${0.9 * fade * gk})`); g.addColorStop(0.25, `rgba(${Y},${0.35 * fade * gk})`); g.addColorStop(1, `rgba(${Y},0)`);
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(ox, oy, r, 0, 6.2832); ctx.fill();
  }
  const Rk = R * k;
  for (const [t0, col] of [[650, Y], [1000, P], [1350, Wh]]) {
    const u = (el - t0) / 1500; if (u <= 0 || u >= 1) continue;
    ctx.strokeStyle = `rgba(${col},${0.38 * (1 - u)})`; ctx.lineWidth = 1.2;
    ctx.beginPath(); ctx.arc(ox, oy, Rk * 1.05 * easeOutCubic(u), 0, 6.2832); ctx.stroke();
  }
  // каркас: проступает вместе с разлётом узлов и гаснет к концу
  const w = clamp01((el - 900) / 700) * (1 - clamp01((el - 2700) / 800));
  if (w > 0) {
    ctx.strokeStyle = `rgba(${F},${0.16 * w * (light ? 1.5 : 1)})`; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(ox, oy, Rk, 0, 6.2832); ctx.stroke();
    ctx.beginPath(); ctx.ellipse(ox, oy, Rk, Rk * 0.28, 0, 0, 6.2832); ctx.stroke();
    for (const ph of [0, 1.0472, 2.0944]) {          // три меридиана, вращаются с сферой
      const rx = Math.abs(Math.cos(yaw + ph)) * Rk;
      ctx.beginPath(); ctx.ellipse(ox, oy, Math.max(1, rx), Rk, 0, 0, 6.2832); ctx.stroke();
    }
  }
  ctx.restore();
}

export { REVEAL };
