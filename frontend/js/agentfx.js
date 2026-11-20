// Live Agent Graph FX на Canvas 2D: «сонар» над просматриваемыми узлами, пульсирующая линия маршрута,
// пролёт камеры к найденному, «призрачный» узел (ждёт Approve/Edit/Reject), зелёные/красные узлы после экзамена.
// Состояние — S.agentFx; события приходят из agentclient (см. hud.js). Рисует render.js через agentFx.draw().
import { S } from "./state.js";
import { focusNode } from "./render.js";

const TAU = Math.PI * 2;
const SONAR_MS = 1900;

const fx = (S.agentFx = S.agentFx || { sonars: [], route: null, ghost: null, marks: new Map(), flash: new Map() });

const byId = (id) => S.byId.get(id);
const rgb = (hex, a) => { const [r, g, b] = window.NodeStyle.rgbOf(hex); return `rgba(${r},${g},${b},${a})`; };
const COL = { sonar: "#7dd3fc", route: "#fbbf24", ghost: "#c4b5fd", good: "#34d399", bad: "#f87171" };

export const agentFx = {
  /** Волна над узлами: ids просматриваются агентом (retrieve/traverse). Запускает ряд колец с небольшой задержкой по узлам. */
  sonar(ids) {
    const nodes = (ids || []).map(byId).filter(Boolean).slice(0, 60);
    if (nodes.length) fx.sonars.push({ nodes, t0: performance.now() });
    if (fx.sonars.length > 6) fx.sonars.shift();
  },
  /** Маршрут рассуждения: ids по порядку, линия пульсирует от начала к концу. Живёт, пока не вызван clearRoute(). */
  route(ids, edges) {
    const nodes = (ids || []).map(byId).filter(Boolean);
    fx.route = nodes.length ? { nodes, edges: edges || [], t0: performance.now() } : null;
  },
  clearRoute() { fx.route = null; },
  /** «Призрачный» узел: ids — существующие узлы, с которыми он будет связан (определяют место на сцене). */
  ghost(info) { fx.ghost = info ? { ...info, t0: performance.now() } : null; },
  /** Результат экзамена: ok — выученные узлы (зелёные), bad — на повтор (красные). Накапливается в сессии. */
  marks(ok, bad) {
    for (const id of ok || []) fx.marks.set(id, "good");
    for (const id of bad || []) fx.marks.set(id, "bad");
  },
  loadMastery(map) {       // {id: score 0..10}: ≥7 — зелёный, ≤4 — красный, между — без отметки
    fx.marks.clear();
    for (const [id, s] of Object.entries(map || {})) { const n = +s; if (n >= 7) fx.marks.set(+id, "good"); else if (n <= 4) fx.marks.set(+id, "bad"); }
  },
  clearMarks() { fx.marks.clear(); },
  /** Камера летит к узлам: фокус на «псевдо-узле» в центре масс найденного, режим при необходимости меняется отдельно. */
  flyTo(ids) {
    const nodes = (ids || []).map(byId).filter(Boolean);
    if (!nodes.length) return;
    const live = S.mode === "orbit";
    let x = 0, y = 0, z = 0;
    for (const n of nodes) { x += live ? n.x : n.tx; y += live ? n.y : n.ty; z += live ? n.z : n.tz; }
    focusNode({ tx: x / nodes.length, ty: y / nodes.length, tz: z / nodes.length });
    for (const n of nodes) fx.flash.set(n, performance.now());
  },
  get active() { return !!(fx.sonars.length || fx.route || fx.ghost || fx.marks.size || fx.flash.size); },
  draw,
};

function ghostWorldPos() {
  const g = fx.ghost; if (!g) return null;
  const near = (g.near || []).map(byId).filter(Boolean);
  let x = 0, y = 0, z = 0;
  if (near.length) { for (const n of near) { x += n.x; y += n.y; z += n.z; } x /= near.length; y /= near.length; z /= near.length; }
  else if (S.sel) { x = S.sel.x; y = S.sel.y; z = S.sel.z; }
  const k = 1 / Math.max(1, S.cam.k);
  return [x + 46 * k * 1.6, y - 42 * k * 1.6, z];                    // чуть в стороне от узлов, к которым будет привязан
}

function draw(ctx, proj, t, L) {
  const now = performance.now(), dark = L < 0.5;
  ctx.save();
  if (dark) ctx.globalCompositeOperation = "lighter";

  // --- экзамен: кольца и свечение по узлам ---
  if (fx.marks.size) {
    for (const [id, kind] of fx.marks) {
      const n = byId(id); if (!n || S.hidden.has(n) || n.sx < -30 || n.sx > S.W + 30 || n.sy < -30 || n.sy > S.H + 30) continue;
      const c = kind === "good" ? COL.good : COL.bad, pulse = 0.5 + 0.5 * Math.sin(t * 2.2 + n.i), r = n.sr + 6 + pulse * 2;
      ctx.globalAlpha = (0.35 + 0.35 * pulse) * (0.4 + 0.6 * n.sd);
      ctx.drawImage(window.NodeStyle.glowSprite(c), n.sx - r * 2.4, n.sy - r * 2.4, r * 4.8, r * 4.8);
      ctx.globalAlpha = 0.95 * (0.5 + 0.5 * n.sd); ctx.strokeStyle = c; ctx.lineWidth = 1.6;
      ctx.beginPath(); ctx.arc(n.sx, n.sy, n.sr + 4, 0, TAU); ctx.stroke();
    }
  }

  // --- вспышка при прилёте камеры ---
  for (const [n, t0] of fx.flash) {
    const u = (now - t0) / 1400;
    if (u >= 1) { fx.flash.delete(n); continue; }
    ctx.globalAlpha = (1 - u) * 0.8; ctx.strokeStyle = COL.sonar; ctx.lineWidth = 1.4;
    ctx.beginPath(); ctx.arc(n.sx, n.sy, n.sr + 6 + u * 26, 0, TAU); ctx.stroke();
  }

  // --- сонар ---
  fx.sonars = fx.sonars.filter((s) => now - s.t0 < SONAR_MS + 700);
  for (const s of fx.sonars) {
    s.nodes.forEach((n, i) => {
      const u = (now - s.t0 - Math.min(700, i * 28)) / SONAR_MS;
      if (u <= 0 || u >= 1 || S.hidden.has(n) || n.sx < -60 || n.sx > S.W + 60 || n.sy < -60 || n.sy > S.H + 60) return;
      for (let w = 0; w < 2; w++) {                                    // две волны со сдвигом фаз
        const v = (u + w * 0.22) % 1, r = n.sr + 4 + v * 34;
        ctx.globalAlpha = (1 - v) * (1 - v) * 0.85 * (0.45 + 0.55 * n.sd); ctx.strokeStyle = COL.sonar; ctx.lineWidth = 1.5 - v;
        ctx.beginPath(); ctx.arc(n.sx, n.sy, r, 0, TAU); ctx.stroke();
      }
    });
  }

  // --- маршрут ---
  if (fx.route && fx.route.nodes.length) drawRoute(ctx, t, now, dark);

  // --- призрачный узел ---
  if (fx.ghost) drawGhost(ctx, proj, t, now, L);
  ctx.restore();
  ctx.globalAlpha = 1;
}

function drawRoute(ctx, t, now, dark) {
  const r = fx.route, pts = r.nodes.filter((n) => !S.hidden.has(n));
  if (pts.length < 1) return;
  const el = (now - r.t0) / 1000;
  // линия растёт от первого узла: за 0.35 с на звено; потом бежит импульс
  const grow = Math.min(pts.length - 1, el / 0.35);
  const path = [[pts[0].sx, pts[0].sy]];
  for (let i = 1; i <= Math.ceil(grow); i++) {
    const a = pts[i - 1], b = pts[i], f = Math.min(1, grow - (i - 1));
    path.push([a.sx + (b.sx - a.sx) * f, a.sy + (b.sy - a.sy) * f]);
  }
  if (path.length > 1) {
    ctx.setLineDash([]); ctx.lineJoin = "round"; ctx.lineCap = "round";
    for (const [w, a] of [[7, 0.1], [3.4, 0.22], [1.6, dark ? 0.9 : 1]]) {          // «неон»: три прохода разной толщины
      ctx.globalAlpha = a * (0.78 + 0.22 * Math.sin(t * 4)); ctx.strokeStyle = COL.route; ctx.lineWidth = w;
      ctx.beginPath(); path.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]))); ctx.stroke();
    }
    // бегущий импульс по уже проложенной части
    const seg = []; let tot = 0;
    for (let i = 1; i < path.length; i++) { const d = Math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]); seg.push(d); tot += d; }
    if (tot > 1 && grow >= pts.length - 1) {
      let at = ((t * 0.35) % 1) * tot, i = 0;
      while (i < seg.length - 1 && at > seg[i]) { at -= seg[i]; i++; }
      const f = seg[i] ? at / seg[i] : 0, x = path[i][0] + (path[i + 1][0] - path[i][0]) * f, y = path[i][1] + (path[i + 1][1] - path[i][1]) * f;
      ctx.globalAlpha = 0.95; ctx.drawImage(window.NodeStyle.glowSprite("#fff4c2"), x - 14, y - 14, 28, 28);
    }
  }
  // номера шагов у узлов маршрута
  ctx.globalCompositeOperation = "source-over"; ctx.font = `600 9px ${window.NodeStyle.MONO}`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
  pts.forEach((n, i) => {
    if (i > grow + 0.2) return;
    const x = n.sx - n.sr - 9, y = n.sy - n.sr - 9;
    ctx.globalAlpha = 0.95; ctx.fillStyle = COL.route; ctx.beginPath(); ctx.arc(x, y, 7, 0, TAU); ctx.fill();
    ctx.fillStyle = "#1a1405"; ctx.fillText(String(i + 1), x, y + 0.5);
  });
  ctx.globalCompositeOperation = dark ? "lighter" : "source-over"; ctx.textAlign = "start"; ctx.textBaseline = "alphabetic";
}

function drawGhost(ctx, proj, t, now, L) {
  const g = fx.ghost, w = ghostWorldPos(); if (!w) return;
  const [x, y] = proj(w[0], w[1], w[2]), appear = Math.min(1, (now - g.t0) / 500), p = 0.5 + 0.5 * Math.sin(t * 2.4), r = 13 * appear;
  const k = window.NodeStyle;
  // пунктирные «будущие» связи к узлам, с которыми он соединится
  ctx.globalAlpha = 0.45 * appear; ctx.strokeStyle = COL.ghost; ctx.lineWidth = 1; ctx.setLineDash([4, 5]); ctx.lineDashOffset = -t * 18;
  for (const id of g.near || []) { const n = byId(id); if (!n) continue; ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(n.sx, n.sy); ctx.stroke(); }
  ctx.setLineDash([]);
  ctx.globalAlpha = (0.35 + 0.25 * p) * appear; ctx.drawImage(k.glowSprite(COL.ghost), x - r * 2.8, y - r * 2.8, r * 5.6, r * 5.6);
  ctx.globalAlpha = (0.55 + 0.35 * p) * appear; ctx.strokeStyle = COL.ghost; ctx.lineWidth = 1.4; ctx.setLineDash([3, 3]); ctx.lineDashOffset = t * 10;
  ctx.beginPath(); ctx.arc(x, y, r, 0, TAU); ctx.stroke(); ctx.setLineDash([]);
  ctx.globalCompositeOperation = "source-over"; ctx.globalAlpha = 0.9 * appear; ctx.fillStyle = L < 0.5 ? "#e9e3ff" : "#4c3a9a";
  ctx.font = `10px ${k.MONO}`; ctx.fillText((g.label || "yeni qeyd") + " · qərar gözləyir", x + r + 8, y + 3);
}
