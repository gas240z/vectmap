// 3D-отрисовка сферы на canvas, камера и ввод.
//
// Камера (orbit): yaw/pitch вокруг центра сферы + масштаб k + сдвиг (pwx, pwy).
//   ОБЗОР  (k < ZOOM_PAN_MIN):  ЛКМ-drag только вращает; сдвиг принудительно 0; колесо зумит к центру.
//   ВНУТРИ (k ≥ ZOOM_PAN_MIN):  ЛКМ-drag двигает камеру (pan), Shift+ЛКМ вращает; колесо зумит к курсору.
// ПКМ: клик — контекстное меню (узел / пустое место), ПКМ+тянуть — лассо.
// Touch: 1 палец как ЛКМ, 2 пальца — зум, долгое нажатие — меню.
import { S, $, visible, tv } from "./state.js";
import { fit } from "./graph.js";
import { introFrame, drawIntroFx, finishIntro } from "./intro.js";
import { drawBackdrop, drawCore, drawHaze, drawSparks, drawTrail, drawOrbitRings } from "./fx.js";
import { orbitFx } from "./orbitfx.js";
import { agentFx } from "./agentfx.js";
import { consTick, consArcs, consBadges } from "./constellation.js";
import { initOrbitState } from "./orbit.js";
import { motionFactor } from "./motion.js";
import { live } from "./liveanim.js";
import { apply as astApply, glow as astGlow } from "./asteroid.js";

const D = 1500;                 // расстояние до камеры (сила перспективы)
const ROT_SPEED = 0.006;        // радиан на пиксель
const AUTO_SPEED = 0.0014;      // медленное самовращение, рад/кадр
const NODE_SCALE = 1.25;        // радиусы из nodestyle.js заданы для zoom ×1; у нас «×1» ≈ 0.8, поэтому слегка увеличиваем
const NS = () => window.NodeStyle;
const RM = matchMedia("(prefers-reduced-motion: reduce)").matches;   // без декоративного движения

// ---- пороги управления ----
// Радиус гиганта-хаба на экране = r·k·NODE_SCALE ≈ 19·k·1.25 ≈ 24·k. При k = 1.7 это ≈ 40 px.
export const ZOOM_PAN_MIN = 1.7;
const HYST = 0.1;               // гистерезис ±10%: pan включается при k ≥ 1.87, выключается при k < 1.53
const K_MIN = 0.15, K_MAX = 6;
export const REST_PITCH = 0.2;   // «наклон оси» планеты: сфера в покое чуть наклонена
const PITCH_MAX = (85 * Math.PI) / 180;
const ROT_DECAY = 0.94, PAN_DECAY = 0.92;   // затухание инерции за кадр (при 60 FPS)
const CLICK_PX = 4, CLICK_PX_TOUCH = 8;
const LONG_PRESS_MS = 500;
const GATHER = 0.16;            // насколько соседи выбранного узла стягиваются к нему (было 0.25)
const GATHER_SPEED = 3.2;       // скорость стягивания, 1/с (было 4.5): движение мягче

export function resize() {
  S.dpr = devicePixelRatio || 1; S.W = innerWidth; S.H = innerHeight;
  S.cv.width = S.W * S.dpr; S.cv.height = S.H * S.dpr;
  S.cv.style.width = S.W + "px"; S.cv.style.height = S.H + "px";
}

// ---------- матрицы и easing ----------
const mul = (A, B) => [
  A[0] * B[0] + A[1] * B[3] + A[2] * B[6], A[0] * B[1] + A[1] * B[4] + A[2] * B[7], A[0] * B[2] + A[1] * B[5] + A[2] * B[8],
  A[3] * B[0] + A[4] * B[3] + A[5] * B[6], A[3] * B[1] + A[4] * B[4] + A[5] * B[7], A[3] * B[2] + A[4] * B[5] + A[5] * B[8],
  A[6] * B[0] + A[7] * B[3] + A[8] * B[6], A[6] * B[1] + A[7] * B[4] + A[8] * B[7], A[6] * B[2] + A[7] * B[5] + A[8] * B[8],
];
const rotY = (a) => { const c = Math.cos(a), s = Math.sin(a); return [c, 0, s, 0, 1, 0, -s, 0, c]; };
const rotX = (b) => { const c = Math.cos(b), s = Math.sin(b); return [1, 0, 0, 0, c, s, 0, -s, c]; };
const easeInOutCubic = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
const easeOutCubic = (t) => 1 - Math.pow(1 - t, 3);
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

// ---------- тема: цвета canvas между тёмной (L=0) и светлой (L=1) ----------
const TH_DARK = { bg: [5, 5, 6], fg: [255, 255, 255], label: [207, 207, 212], sub: [138, 138, 144], acc: [245, 245, 0] };
const TH_LIGHT = { bg: [238, 242, 246], fg: [15, 23, 42], label: [15, 23, 42], sub: [71, 85, 105], acc: [180, 83, 9] };   // чистый светлый фон, графит, янтарный акцент
const mixRgb = (a, b, t) => `rgb(${Math.round(a[0] + (b[0] - a[0]) * t)},${Math.round(a[1] + (b[1] - a[1]) * t)},${Math.round(a[2] + (b[2] - a[2]) * t)})`;
function applyTheme(ns, L) {
  if (S._tL === L) return;
  S._tL = L;
  const T = ns.T;
  for (const k of ["bg", "fg", "label", "sub"]) T[k] = mixRgb(TH_DARK[k], TH_LIGHT[k], L);
  T.glowK = 1 - 0.5 * L;
  T.haloA = 0.88 * L;                                                   // светлая тема: светлая подложка под подписями на холсте
  S.acc = mixRgb(TH_DARK.acc, TH_LIGHT.acc, L);
}
const wrapPi = (a) => { a = (a + Math.PI) % (2 * Math.PI); if (a < 0) a += 2 * Math.PI; return a - Math.PI; };

// ---------- камера: команды ----------
function cancelTweens() { S.rot.tw = null; S.cam.tw = null; S.cam.ret = null; }
const panLimit = () => S.cloudR;

// Повернуть сферу так, чтобы узел оказался спереди (в центре экрана): R = rotX(pitch)·rotY(yaw).
function frontAngles(v) {
  const [x, y, z] = v, rho = Math.hypot(x, z);
  return { yaw: Math.atan2(-x, z), pitch: clamp(Math.atan2(-y, rho), -PITCH_MAX, PITCH_MAX) };
}

export function focusNode(n) {
  if (!n) return;
  const now = performance.now(), c = S.cam, r = S.rot;
  S.lastTouch = now;
  if (c.panMode) {
    // внутри сферы: плавный пролёт камеры, чтобы узел оказался в центре экрана
    const R = S.R, x = n.tx, y = n.ty, z = n.tz;
    const rx = R[0] * x + R[1] * y + R[2] * z, ry = R[3] * x + R[4] * y + R[5] * z, rz = R[6] * x + R[7] * y + R[8] * z;
    const p = D / Math.max(300, D - rz);
    let tx = -rx * p, ty = -ry * p; const L = panLimit(), m = Math.hypot(tx, ty);
    if (m > L) { tx *= L / m; ty *= L / m; }
    c.ret = null; c.vx = c.vy = 0;
    c.tw = { t0: now, dur: 900, fx: c.pwx, fy: c.pwy, tx, ty };
  } else {
    // обзор: поворот сферы, узел выходит вперёд (если узел в центре — орбита, поворачивать нечего)
    if (Math.hypot(n.tx, n.ty, n.tz) < 5) return;
    const a = frontAngles([n.tx, n.ty, n.tz]);
    r.vyaw = r.vpitch = 0;
    r.tw = { t0: now, dur: 900, fy: r.yaw, fp: r.pitch, ty: r.yaw + wrapPi(a.yaw - r.yaw), tp: a.pitch };
  }
}

// Сброс вида: плавный возврат поворота, сдвига и зума в исходное положение.
export function resetView() {
  const now = performance.now(), r = S.rot, c = S.cam;
  S.lastTouch = now; r.vyaw = r.vpitch = 0; c.vx = c.vy = 0;
  r.tw = { t0: now, dur: 900, fy: r.yaw, fp: r.pitch, ty: Math.round(r.yaw / (2 * Math.PI)) * 2 * Math.PI, tp: REST_PITCH };
  c.ret = null; c.tw = { t0: now, dur: 900, fx: c.pwx, fy: c.pwy, tx: 0, ty: 0 };
  fit();   // выставляет целевой масштаб (cam.tk)
}

export function zoomBy(f) {
  S.cam.fx = S.cam.fy = 0;
  S.cam.tk = clamp(S.cam.tk * f, K_MIN, K_MAX);
}

// ---------- Viewport Offset ----------
// Правая панель (ИИ-чат или широкая карточка) закрывает часть холста: центр проекции смещается влево на половину её ширины,
// и созвездие веток оказывается по центру видимой области. На узких экранах (панель во всю ширину) смещение не применяется.
S.vpx = 0;
function viewportOffset() {
  let w = 0;
  if (document.body.classList.contains("presentation-mode")) return 0;   // təqdimat: sfera 100% ekranda, mərkəz sürüşmür
  const dock = document.getElementById("adock");
  if (dock && dock.classList.contains("show")) w = dock.offsetWidth;
  else if (S.sel || S.cons) {
    const r = document.getElementById("right");
    if (r && !document.body.classList.contains("cr") && !document.body.classList.contains("zen")) w = r.offsetWidth;
  }
  return S.W - w < 420 ? 0 : -Math.round(w / 2);
}

// ---------- проекция ----------
function project(n) {
  const R = S.R, c = S.cam, k = c.k * (c.ik ?? 1), ox = S.W / 2 + (S.vpx || 0) + c.pwx * k, oy = S.H / 2 + c.pwy * k;
  const ie = n.ie ?? 1;                              // анимация загрузки: узел «вылетает» из центра (0 → 1, с перелётом)
  const x = (R[0] * n.x + R[1] * n.y + R[2] * n.z) * ie;
  const y = (R[3] * n.x + R[4] * n.y + R[5] * n.z) * ie;
  const z = (R[6] * n.x + R[7] * n.y + R[8] * n.z) * ie;   // z > 0 — к зрителю
  const p = D / Math.max(300, D - z);
  n.sx = ox + x * k * p; n.sy = oy + y * k * p; n.sz = z; n.sr = n.r * k * NODE_SCALE * (n.is ?? 1);   // размер — без перспективы: дальние уменьшает depth fade
  n.sd = Math.max(0, Math.min(1, (z + 520) / 1040));   // 0 — дальняя сторона, 1 — ближняя
}

// проекция произвольной точки мира (для глобуса и линий орбит): [sx, sy, z]
function projPt(x, y, z) {
  const R = S.R, c = S.cam, k = c.k * (c.ik ?? 1);
  const X = R[0] * x + R[1] * y + R[2] * z, Y = R[3] * x + R[4] * y + R[5] * z, Z = R[6] * x + R[7] * y + R[8] * z;
  const p = D / Math.max(300, D - Z);
  return [S.W / 2 + (S.vpx || 0) + c.pwx * k + X * k * p, S.H / 2 + c.pwy * k + Y * k * p, Z];
}

// ---------- hit-testing: пространственная сетка (пересобирается каждый кадр) ----------
const CELL = 48;
let grid = new Map();
const gkey = (cx, cy) => (cx + 2048) * 8192 + (cy + 2048);
function buildGrid() {
  grid = new Map();
  const W = S.W, H = S.H;
  for (const n of S.N) {
    if (!visible(n) || (n.ia ?? 1) < 0.5) continue;
    const rr = Math.max(8, n.sr + 4);
    if (n.sx + rr < 0 || n.sx - rr > W || n.sy + rr < 0 || n.sy - rr > H) continue;
    const x0 = Math.floor(Math.max(0, n.sx - rr) / CELL), x1 = Math.floor(Math.min(W, n.sx + rr) / CELL);
    const y0 = Math.floor(Math.max(0, n.sy - rr) / CELL), y1 = Math.floor(Math.min(H, n.sy + rr) / CELL);
    for (let cx = x0; cx <= x1; cx++) for (let cy = y0; cy <= y1; cy++) {
      const k = gkey(cx, cy); let a = grid.get(k); if (!a) grid.set(k, (a = []));
      a.push(n);
    }
  }
}
function near(x, y) {
  const cell = grid.get(gkey(Math.floor(x / CELL), Math.floor(y / CELL)));
  if (!cell) return null;
  // побеждает узел, в центр которого попали точнее (расстояние относительно его радиуса); при равенстве — ближний к зрителю.
  // Раньше выигрывал любой ближний узел в радиусе 8 px, и клик по центру крупного узла открывал мелкого соседа.
  let best = null, bs = 1e9, bz = -1e9;
  for (const n of cell) {
    const rr = Math.max(8, n.sr + 4), d = Math.hypot(n.sx - x, n.sy - y);
    if (d >= rr) continue;
    const sc = d / rr;
    if (sc < bs - 0.15 || (Math.abs(sc - bs) <= 0.15 && n.sz > bz)) { bs = sc; bz = n.sz; best = n; }
  }
  return best;
}

function nearEdge(x, y) {
  const ns = NS();
  let best = null, bd = 6;
  for (const e of S.E) {
    if (e.alpha < 0.05) continue;
    if (Math.min(e.ax, e.bx) - 8 > x || Math.max(e.ax, e.bx) + 8 < x || Math.min(e.ay, e.by) - 8 > y || Math.max(e.ay, e.by) + 8 < y) continue;
    for (let u = 0.15; u < 1; u += 0.14) {
      const [px, py] = ns.pointOn(e, u), d = Math.hypot(px - x, py - y);
      if (d < bd) { bd = d; best = e; }
    }
  }
  return best;
}

function inPolygon(x, y, pts) {
  let inside = false;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    const [xi, yi] = pts[i], [xj, yj] = pts[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

const lvl = () => (S.cam.k < 0.9 ? "01 — Sistem" : S.cam.k < 1.8 ? "02 — Klaster" : "03 — Detal");

// ---------- индикация режима камеры ----------
const HELP = {
  overview: "Sol klik — sferanı fırlat · təkər — yaxınlaşdır",
  inside: "Sol klik — hərəkət et · Shift+sol klik — fırlat · təkər — miqyas",
};
function flash(el) { el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash"); }
function updateModeUI() {
  const inside = S.cam.panMode;
  const cm = $("#cm"), h1 = $("#h1");
  if (cm) { cm.textContent = inside ? "DAXİLDƏ · PAN" : "İCMAL"; cm.classList.toggle("in", inside); flash(cm); }
  if (h1) { h1.textContent = inside ? HELP.inside : HELP.overview; flash(h1); }
  if (S.cv && !S.rotating && !S.panning) S.cv.style.cursor = "grab";
}

// ---------- ввод ----------
export function initInput() {
  const cv = S.cv;
  const touches = new Map();      // активные касания
  let drag = null;                // {kind: 'rot'|'pan'|'rmb', id, x, y, sx, sy, far, touch, lastT, longDone}
  let pinch = null, pressTimer = 0;
  updateModeUI();

  cv.addEventListener("contextmenu", (e) => e.preventDefault());

  const dist = () => { const [a, b] = [...touches.values()]; return Math.hypot(a.x - b.x, a.y - b.y); };
  const mid = () => { const [a, b] = [...touches.values()]; return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }; };

  function endDragState() { S.rotating = false; S.panning = false; S.lassoPts = null; }

  function openMenuAt(x, y) {
    const n = near(x, y);
    S.hooks.menu(n ? "node" : "view", x, y, n);
  }

  cv.addEventListener("pointerdown", (e) => {
    const now = performance.now(); S.lastTouch = now;
    const touch = e.pointerType === "touch";
    if (touch) {
      touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
      cv.setPointerCapture(e.pointerId);
      if (touches.size === 2) {                 // два пальца — зум щипком
        clearTimeout(pressTimer); drag = null; endDragState();
        pinch = { d: dist() }; cancelTweens(); e.preventDefault(); return;
      }
      if (touches.size > 2) return;
    } else if (e.button !== 0 && e.button !== 2) return;
    e.preventDefault();
    const rmb = !touch && e.button === 2;
    if (S.intro) finishIntro();                  // клик по карте пропускает анимацию загрузки
    const kind = rmb ? "rmb" : e.shiftKey || !S.cam.panMode ? "rot" : "pan";
    drag = { kind, id: e.pointerId, x: e.clientX, y: e.clientY, sx: e.clientX, sy: e.clientY, far: false, touch, lastT: now, longDone: false };
    if (!touch) cv.setPointerCapture(e.pointerId);
    cancelTweens(); S.rot.vyaw = S.rot.vpitch = 0; S.cam.vx = S.cam.vy = 0;
    $("#tip").style.display = "none";
    if (touch) {
      clearTimeout(pressTimer);
      pressTimer = setTimeout(() => {           // долгое нажатие — аналог ПКМ-клика
        if (drag && !drag.far && drag.touch) { drag.longDone = true; if (navigator.vibrate) try { navigator.vibrate(15); } catch (_) {} openMenuAt(drag.sx, drag.sy); }
      }, LONG_PRESS_MS);
    }
  });

  cv.addEventListener("pointermove", (e) => {
    const now = performance.now(); S.lastTouch = now;
    if (touches.has(e.pointerId)) touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pinch && touches.size >= 2) {
      const d = dist(), f = d / (pinch.d || d); pinch.d = d;
      const m = mid();
      S.cam.fx = S.cam.panMode ? m.x - S.W / 2 - (S.vpx || 0) : 0; S.cam.fy = S.cam.panMode ? m.y - S.H / 2 : 0;
      S.cam.tk = clamp(S.cam.tk * f, K_MIN, K_MAX);
      return;
    }
    if (drag && drag.id === e.pointerId) {
      if (drag.longDone) return;
      if (!drag.far) {
        const thr = drag.touch ? CLICK_PX_TOUCH : CLICK_PX;
        if (Math.hypot(e.clientX - drag.sx, e.clientY - drag.sy) <= thr) return;
        drag.far = true; clearTimeout(pressTimer);
        drag.x = drag.sx; drag.y = drag.sy;      // с этого момента применяем накопленное смещение
        if (drag.kind === "rot") { S.rotating = true; cv.style.cursor = "grabbing"; }
        else if (drag.kind === "pan") { S.panning = true; cv.style.cursor = "all-scroll"; }
        else { S.lassoPts = [[drag.sx, drag.sy]]; S.hov = null; cv.style.cursor = "crosshair"; }
      }
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y, dtm = Math.max(4, now - drag.lastT);
      drag.x = e.clientX; drag.y = e.clientY; drag.lastT = now;
      if (drag.kind === "rot") {
        const r = S.rot, ay = dx * ROT_SPEED, ap = dy * ROT_SPEED;
        r.yaw += ay; r.pitch = clamp(r.pitch + ap, -PITCH_MAX, PITCH_MAX);
        r.vyaw = r.vyaw * 0.4 + ((ay * 16.7) / dtm) * 0.6;      // скорость (рад/кадр) для инерции
        r.vpitch = r.vpitch * 0.4 + ((ap * 16.7) / dtm) * 0.6;
      } else if (drag.kind === "pan") {
        const c = S.cam, L = panLimit();
        let ddx = dx / c.k, ddy = dy / c.k;
        const rr = Math.hypot(c.pwx, c.pwy);
        if (rr > L && (c.pwx * ddx + c.pwy * ddy) > 0) {         // у границы — сопротивление, без резкого стопа
          const m = 1 / (1 + (rr - L) / (0.08 * L)); ddx *= m; ddy *= m;
        }
        c.pwx += ddx; c.pwy += ddy;
        const q = Math.hypot(c.pwx, c.pwy), cap = L * 1.25;
        if (q > cap) { c.pwx *= cap / q; c.pwy *= cap / q; }
        c.vx = c.vx * 0.4 + ((ddx * 16.7) / dtm) * 0.6; c.vy = c.vy * 0.4 + ((ddy * 16.7) / dtm) * 0.6;
      } else {
        S.lassoPts.push([e.clientX, e.clientY]);
      }
      return;
    }
    if (e.pointerType === "touch") return;
    S.hov = near(e.clientX, e.clientY);
    S.hoverEdge = S.hov ? null : nearEdge(e.clientX, e.clientY);
    cv.style.cursor = S.hov || S.hoverEdge ? "pointer" : "grab";
    const t = $("#tip");
    if (S.hov) {
      const h = S.hov, hit = S.hits && S.hits.get(h.id);
      t.style.display = "block"; t.style.left = e.clientX + 14 + "px"; t.style.top = e.clientY + 14 + "px";
      t.innerHTML = `<b></b><div class="m"></div>`;
      t.firstChild.textContent = h.name;
      const sub = t.lastChild; sub.className = "m tc"; sub.style.cssText = tv(S.T[h.t].color);
      sub.textContent = `${S.T[h.t].label} · ${h.deg} əlaqə` + (hit && hit.score != null ? ` · ${(hit.score * 100).toFixed(0)}%` : "");
    } else t.style.display = "none";
  });

  const end = (e, cancelled) => {
    const now = performance.now(); S.lastTouch = now;
    touches.delete(e.pointerId);
    if (pinch) { if (touches.size < 2) pinch = null; return; }
    if (!drag || drag.id !== e.pointerId) return;
    clearTimeout(pressTimer);
    const d = drag; drag = null;
    const wasRot = S.rotating, wasPan = S.panning;
    cv.style.cursor = "grab";
    if (d.longDone || cancelled) { endDragState(); return; }
    if (d.kind === "rmb") {
      const pts = S.lassoPts; endDragState();
      if (!d.far) { openMenuAt(e.clientX, e.clientY); return; }          // ПКМ-клик → меню
      if (!pts || pts.length < 3) return;                                // ПКМ+тянуть → лассо
      const picked = S.N.filter((n) => visible(n) && (!S.hl || S.hl.has(n.t)) && inPolygon(n.sx, n.sy, pts));
      if (picked.length) { S.hooks.lasso(picked); S.hooks.menu("group", e.clientX, e.clientY, picked); }
      else if (S.lasso) S.hooks.clearLasso();
      return;
    }
    endDragState();
    if (!d.far) {                                                        // короткий клик
      const n = near(e.clientX, e.clientY);
      if (n) S.hooks.pick(n); else S.hooks.emptyClick();
      return;
    }
    // отпускание после drag: если рука «замерла», инерции нет
    if (now - d.lastT > 90) { S.rot.vyaw = S.rot.vpitch = 0; S.cam.vx = S.cam.vy = 0; }
    if (!wasRot) { S.rot.vyaw = S.rot.vpitch = 0; }
    if (!wasPan) { S.cam.vx = S.cam.vy = 0; }
  };
  cv.addEventListener("pointerup", (e) => end(e, false));
  cv.addEventListener("pointercancel", (e) => end(e, true));

  // колесо: ОБЗОР — к центру сферы; ВНУТРИ — к точке под курсором
  cv.addEventListener("wheel", (e) => {
    e.preventDefault(); S.lastTouch = performance.now();
    const c = S.cam;
    c.tw = null; c.ret = c.panMode ? null : c.ret;
    c.fx = c.panMode ? e.clientX - S.W / 2 - (S.vpx || 0) : 0; c.fy = c.panMode ? e.clientY - S.H / 2 : 0;
    const f = Math.exp(-clamp(e.deltaY, -150, 150) * 0.0012);
    c.tk = clamp(c.tk * f, K_MIN, K_MAX);
  }, { passive: false });

  addEventListener("resize", () => { resize(); fit(); });
}

// ---------- камера: покадровое обновление ----------
function updateCamera(dt, now) {
  const c = S.cam, r = S.rot, f60 = dt * 60;

  // масштаб (сглаживание) и привязка зума к курсору внутри сферы
  const k0 = c.k;
  c.k += (c.tk - c.k) * Math.min(1, 0.12 * f60);
  if (Math.abs(c.tk - c.k) < 1e-4) c.k = c.tk;
  const k1 = c.k;

  // режим камеры с гистерезисом ±10% вокруг ZOOM_PAN_MIN
  if (!c.panMode && k1 >= ZOOM_PAN_MIN * (1 + HYST)) { c.panMode = true; c.ret = null; updateModeUI(); }
  else if (c.panMode && k1 < ZOOM_PAN_MIN * (1 - HYST)) {
    c.panMode = false; c.tw = null; c.vx = c.vy = 0;
    c.ret = { t0: now, x: c.pwx, y: c.pwy };               // плавный возврат к центру: 0.6 с, easeOutCubic
    updateModeUI();
  }
  if (c.panMode && k1 !== k0) { const g = 1 / k1 - 1 / k0; c.pwx += c.fx * g; c.pwy += c.fy * g; }

  // сдвиг камеры
  if (c.tw) {
    const t = Math.min(1, (now - c.tw.t0) / c.tw.dur), e = easeInOutCubic(t);
    c.pwx = c.tw.fx + (c.tw.tx - c.tw.fx) * e; c.pwy = c.tw.fy + (c.tw.ty - c.tw.fy) * e;
    if (t >= 1) c.tw = null;
  } else if (!c.panMode) {
    if (!c.ret && (c.pwx !== 0 || c.pwy !== 0)) c.ret = { t0: now, x: c.pwx, y: c.pwy };
    if (c.ret) {
      const t = Math.min(1, (now - c.ret.t0) / 600), e = easeOutCubic(t);
      c.pwx = c.ret.x * (1 - e); c.pwy = c.ret.y * (1 - e);
      if (t >= 1) { c.ret = null; c.pwx = c.pwy = 0; }
    }
    c.vx = c.vy = 0;
  } else if (!S.panning) {
    c.pwx += c.vx * f60; c.pwy += c.vy * f60;
    const dec = Math.pow(PAN_DECAY, f60); c.vx *= dec; c.vy *= dec;
    if (Math.abs(c.vx) < 1e-3) c.vx = 0; if (Math.abs(c.vy) < 1e-3) c.vy = 0;
    const L = panLimit(), rr = Math.hypot(c.pwx, c.pwy);
    if (rr > L) {                                           // мягкая граница: пружина возвращает к радиусу облака
      const pull = (rr - L) * Math.min(1, 0.18 * f60);
      c.pwx -= (c.pwx / rr) * pull; c.pwy -= (c.pwy / rr) * pull;
      c.vx *= 0.6; c.vy *= 0.6;
    }
  }

  // вращение: твин (клик/сброс) → инерция → авто-дрейф
  if (r.tw) {
    const t = Math.min(1, (now - r.tw.t0) / r.tw.dur), e = easeInOutCubic(t);
    r.yaw = r.tw.fy + (r.tw.ty - r.tw.fy) * e; r.pitch = r.tw.fp + (r.tw.tp - r.tw.fp) * e;
    r.vyaw = r.vpitch = 0;
    if (t >= 1) r.tw = null;
  } else if (!S.rotating) {
    r.yaw += r.vyaw * f60; r.pitch = clamp(r.pitch + r.vpitch * f60, -PITCH_MAX, PITCH_MAX);
    if (Math.abs(r.pitch) >= PITCH_MAX) r.vpitch = 0;
    const dec = Math.pow(ROT_DECAY, f60); r.vyaw *= dec; r.vpitch *= dec;
    if (Math.abs(r.vyaw) < 1e-5) r.vyaw = 0; if (Math.abs(r.vpitch) < 1e-5) r.vpitch = 0;
  }
  // авто-вращение: пауза при взаимодействии, затем плавное возобновление
  // как планета: вращение не обрывается на наведении — плавно замедляется до 25%, а после касаний возобновляется через 2 с
  const want = S.auto && !S.rotating && !S.panning && !c.panMode && !r.tw && !S.sel && !S.lassoPts && !S.lasso &&
    !r.vyaw && !r.vpitch && now - S.lastTouch > 2000 && !document.getElementById("cmenu");
  S.autoGain += ((want ? (S.hov ? 0.25 : 1) : 0) - S.autoGain) * Math.min(1, (want ? 0.03 : 0.2) * f60);
  if (S.autoGain > 0.001 && !r.tw) r.yaw += AUTO_SPEED * S.autoGain * f60;

  S.R = mul(rotX(r.pitch), rotY(r.yaw));
}

// прямоугольники боковых панелей (кэш, обновляется раз в 500 мс): подписи узлов под ними не рисуются
let _pr = null, _prT = 0;
function panelRects() {
  const now = performance.now();
  if (_pr && now - _prT < 500) return _pr;
  _prT = now; _pr = [];
  for (const id of ["right", "left"]) {
    const el = document.getElementById(id);
    if (!el || el.classList.contains("pre") || !el.firstElementChild) continue;
    const b = el.getBoundingClientRect(), c = el.lastElementChild.getBoundingClientRect();
    if (b.width && b.height) _pr.push([b.left - 6, b.top - 6, b.right + 6, Math.min(b.bottom, c.bottom) + 6]);
  }
  return _pr;
}

// ---------- кадр ----------
export function draw() {
  const { N, E, cam, W, H, dpr, ctx } = S;
  const mf = motionFactor();   // ümumi hərəkət şkalası (js/motion.js): 0 = dayandırılıb
  S.tm += 0.012 * mf;
  const tm = S.tm, now = performance.now();
  const ns = NS(), dt = Math.min(0.05, (now - (S._last || now)) / 1000); S._last = now;
  S.tAnim = (S.tAnim ?? now / 1000) + dt * mf; const t = S.tAnim;

  S.vpx += (viewportOffset() - (S.vpx || 0)) * Math.min(1, dt * 6);   // оптический центр уходит в свободную от панелей область

  // переход между раскладками: интерполяция позиций по времени, easeInOutCubic (см. setMode в graph.js)
  // орбита: «планеты» вращаются вокруг выбранного узла (скорость затихает при наведении и вращении сферы)
  const orbit = S.mode === "orbit" && !RM;
  S.orbSpeed += ((orbit ? orbitFx.speedTarget() : S.hov || S.rotating || S.panning ? 0.15 : 1) - S.orbSpeed) * Math.min(1, dt * 6);
  if (orbit) S.orbT += dt * S.orbSpeed * initOrbitState().speed * mf;
  const T = S.trans, e = T ? easeInOutCubic(clamp((now - T.t0) / T.dur, 0, 1)) : 1;
  // выбранный узел слегка стягивает к себе соседей: GATHER — доля пути (0.16 ≈ «чуть-чуть»).
  // Смещение сглаживается на каждом узле отдельно (n.gx/gy/gz), поэтому при переключении выбора старые соседи
  // плавно возвращаются на место, а общие соседи плавно перетекают к новому узлу — без рывков.
  const selG = S.sel && S.mode !== "orbit" && S.ring1 && S.ring1.size <= 60 ? S.sel : null, gk = Math.min(1, dt * GATHER_SPEED);
  const calm = orbit || S.mode === "orbit";
  for (const n of N) {
    let x = n.tx, y = n.ty, z = n.tz;
    if (orbit && n.ring && !n.pin) {              // вращение вокруг оси кольца: Rx(t)·Ry(a)·Rx(−t)
      const a = n.ow * S.orbT, c = Math.cos(a), s = Math.sin(a), tc = n.tc, ts = n.ts;
      const y1 = y * tc + z * ts, z1 = -y * ts + z * tc, x2 = c * x + s * z1, z2 = -s * x + c * z1;
      x = x2; y = y1 * tc - z2 * ts; z = y1 * ts + z2 * tc;
    }
    const want = !calm && selG && S.ring1.has(n) && !n.pin;
    const ox = want ? (selG.tx - x) * GATHER : 0, oy = want ? (selG.ty - y) * GATHER : 0, oz = want ? (selG.tz - z) * GATHER : 0;
    n.gx = (n.gx || 0) + (ox - (n.gx || 0)) * gk; n.gy = (n.gy || 0) + (oy - (n.gy || 0)) * gk; n.gz = (n.gz || 0) + (oz - (n.gz || 0)) * gk;
    if (calm || (!want && Math.abs(n.gx) + Math.abs(n.gy) + Math.abs(n.gz) < 0.05)) n.gx = n.gy = n.gz = 0;
    x += n.gx; y += n.gy; z += n.gz;              // ветвления раскрываются на месте: связи выбранного узла мягко стягиваются к нему
    if (T) { n.x = n.fx + (x - n.fx) * e; n.y = n.fy + (y - n.fy) * e; n.z = n.fz + (z - n.fz) * e; }
    else { n.x = x; n.y = y; n.z = z; }
  }
  if (T && now - T.t0 >= T.dur) S.trans = null;
  live.tick(now);                                 // canlı animasiyalar: yaranma / silinmə (mövqe, ölçü, şəffaflıq)
  if (S.intro) introFrame(now);
  updateCamera(dt, now);

  // тема: L плавно 0 ↔ 1 (те же 700 мс и кривая, что у CSS-переходов)
  const th = S.theme;
  if (th.t0) {
    const u = clamp((now - th.t0) / th.dur, 0, 1);
    th.L = th.from + (th.to - th.from) * easeInOutCubic(u);
    if (u >= 1) { th.L = th.to; th.t0 = 0; }
  }
  const L = th.L, wd = 1 - L, wl = L;
  const PM = document.body.classList.contains("presentation-mode");
  applyTheme(ns, L);

  for (const n of N) project(n);
  astApply(N, now);                               // asteroid uçuşu: dalğa keçən qovşaqlar ləpə + işıq impulsu alır
  buildGrid();

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H);

  // фокус: наведение/выбор; иначе — «показать связи» из меню
  // выбранный узел удерживает фокус (наведение на другие узлы его ветвления не сбивает)
  const cons = consTick(dt);                                  // созвездие смысловых веток (клик по узлу / ответ чата)
  let f = S.sel || S.hov, sel2 = S.sel ? S.ring2 : null;   // sel2 — второй уровень ветвлений
  let centers = null, fs = null;
  if (cons) { f = cons.center; sel2 = null; centers = new Set(); fs = cons.set; }
  else if (f && f.lvl === "main") {
    // Main-узел: подсвечены все векторы к подузлам, внутренние связи подузлов и меж-урочные связи
    const subs = f.nb.filter((o) => o.n.lvl && o.n.lvl !== "main" && o.n.parent === f.id).map((o) => o.n);
    centers = new Set([f, ...subs]); fs = new Set(centers);
    for (const s of subs) for (const o of s.nb) fs.add(o.n);
    for (const o of f.nb) fs.add(o.n);
  }
  else if (f) { centers = new Set([f]); fs = new Set([f, ...f.nb.map((o) => o.n)]); }
  else if (S.relFocus) { centers = S.relFocus.c; fs = S.relFocus.all; }
  const ok = (n) => (!S.hl || S.hl.has(n.t)) && (!S.hlTag || n.lens === S.hlTag) && (!S.hits || S.hits.has(n.id) || (S.lasso && S.lasso.has(n)));

  // фон и «богатый» вид network: туманности, звёзды, глобус с атмосферой, свечение хабов
  drawBackdrop(ctx, W, H, S.rot, t, S.mode === "orbit", L);
  const kk = cam.k * (cam.ik ?? 1), rich = S.mode === "network" && !S.sel && !cons;
  if (rich || S.mode === "flow" || S.mode === "clusters") {
    const fade = clamp(1 - (cam.k - 1.0) / 1.3, 0, 1) * (S.intro ? clamp((S.intro.el - 900) / 900, 0, 1) : 1);   // при приближении «изнутри» ядро гаснет
    drawCore(ctx, S.cloudR, kk, W / 2 + (S.vpx || 0) + cam.pwx * kk, H / 2 + cam.pwy * kk, fade, L);
    drawHaze(ctx, N, S.giants, kk, t, visible, L);
  }
  if (S.mode === "orbit") orbitFx.scene(ctx, projPt, S.trans && S.trans.dur > 600 ? clamp(((now - S.trans.t0) / S.trans.dur - 0.35) / 0.65, 0, 1) : 1, L, t);
  else orbitFx.restore(E);
  if (S.intro) {                                  // «зародыш», кольца и каркас сферы
    const k = cam.k * (cam.ik ?? 1);
    drawIntroFx(ctx, W / 2 + (S.vpx || 0) + cam.pwx * k, H / 2 + cam.pwy * k, k, S.cloudR, S.intro.el, S.rot.yaw, L);
  }
  // рёбра: батчами по (цвет, пунктир, толщина, альфа), аддитивное смешивание
  const vis = [];
  for (const e of E) {
    const a = e.a, b = e.b;
    if (!visible(a) || !visible(b) ||
        (a.sx < -50 && b.sx < -50) || (a.sx > W + 50 && b.sx > W + 50) || (a.sy < -50 && b.sy < -50) || (a.sy > H + 50 && b.sy > H + 50)) { e.alpha = 0; continue; }
    let al = ok(a) && ok(b) ? e.base : 0.025, lw = e.w0, hiL = e.kind === "cross_lesson";
    if (centers) {
      const on = centers.has(a) || centers.has(b);
      if (on) hiL = true;
      al = on ? (e.kind === "cross_lesson" ? 0.95 : 0.9) : e.base * (cons ? 0.15 - 0.1 * cons.k : 0.15); if (on) lw = Math.max(lw, 1.2);   // остальное до ~15%
      // второй уровень: рёбра соседей к их соседям — тонко и тускло, чтобы было видно, куда ветвится дальше
      if (!on && sel2 && ((fs.has(a) && sel2.has(b)) || (fs.has(b) && sel2.has(a)))) { al = 0.3; lw = 0.7; }
    }
    if (S.pathEdges && S.pathEdges.has(e.key)) { al = 0.95; lw = 1.8; hiL = true; }
    al *= 0.55 + 0.45 * ((a.sd + b.sd) / 2);
    if (PM && e.kind === "cross_lesson") { al = Math.min(1, al * 1.6 + 0.18); lw = Math.max(lw, 1.5); }   // təqdimat: dərslərarası əlaqələr parlaq
    if (al < 0.03 && !S.intro) { e.alpha = 0; continue; }   // почти невидимое не рисуем (заметно экономит заливку)
    if (S.intro) {                                // рёбра прорастают от хаба: e.gr — доля пути, растёт от конца, ближайшего к хабу
      if (!(e.gr > 0)) { e.alpha = 0; continue; }
      al *= 0.35 + 0.65 * e.gr;
    }
    if (S.intro && e.flip) { e.ax = b.sx; e.ay = b.sy; e.bx = a.sx; e.by = a.sy; }
    else { e.ax = a.sx; e.ay = a.sy; e.bx = b.sx; e.by = b.sy; }
    e.alpha = al; e.width = lw; e.hiL = hiL && al >= 0.5;
    if (e.lf && !live.edge(e, now)) { e.alpha = 0; continue; }   // kənarın böyüməsi / sönməsi
    if (S.mode === "orbit" && !S.intro) orbitFx.edge(e);   // форма/толщина связей по теме орбиты
    vis.push(e);
  }
  // тёмная тема: аддитивные цвета; светлая: обычное смешивание, цвета темнее, альфа ×1.5. При смене темы — перекрёстное растворение
  if (wd > 0.02) ns.drawEdges(ctx, vis, { mul: wd });
  if (wl > 0.02) {                                // светлая тема: обычные связи — графит ≈0.32, подсвеченные и меж-урочные — насыщенные 0.85–0.95
    const hiE = [], loE = [];
    for (const e of vis) { e.colorG = "#1E293B"; e.colorH = e.kind === "cross_lesson" ? "#D97706" : "#2563EB"; (e.hiL ? hiE : loE).push(e); }
    ns.drawEdges(ctx, loE, { additive: false, colorKey: "colorG", mul: wl * 3.75, wmul: 1 + 0.45 * wl, cap: 0.32 * wl });
    const keepH = hiE.map((e) => e.alpha); hiE.forEach((e) => { e.alpha = Math.max(0.85, Math.min(0.95, e.alpha)); });
    ns.drawEdges(ctx, hiE, { additive: false, colorKey: "colorH", mul: wl, wmul: 1 + 0.3 * wl, cap: 0.95 });
    hiE.forEach((e, i) => { e.alpha = keepH[i]; });
  }
  if (rich && !centers && !S.intro && wd > 0.02) {   // широкий слабый проход по рёбрам гигантов: веера «светятся» (только в тёмной теме)
    const hubs = vis.filter((e) => e.hub), keep = hubs.map((e) => [e.alpha, e.width]);
    hubs.forEach((e) => { e.alpha *= 0.2; e.width = 3.4; });
    ns.drawEdges(ctx, hubs, { mul: wd });
    hubs.forEach((e, i) => { e.alpha = keep[i][0]; e.width = keep[i][1]; });
  }
  // бегущие частицы: по части рёбер (до 120) или по связям фокуса
  let np = 0;
  for (const e of (S.intro ? [] : vis)) {
    if (np >= 120) break;
    const on = centers ? centers.has(e.a) || centers.has(e.b) : e.part && e.alpha >= e.base * 0.8 && e.alpha > 0.1;
    if (on) {
      const u = (t * (centers ? 0.3 : e.sp) + e.ph) % 1;
      if (!RM) drawTrail(ctx, ns.pointOn, e, u, 2.6, wd);
      ns.drawParticle(ctx, e, u, 2.6, { dark: wd, light: wl }); np++;
    }
  }
  if (S.mode === "orbit" && !RM && !S.intro) orbitFx.pulses(ctx, vis, t, L);   // Neural Pulse: импульсы по связям
  if (S.hoverEdge && !S.hov && !S.rotating && S.hoverEdge.alpha > 0) {
    const e = S.hoverEdge, w = (S.K[e.kind] || {}).weight;
    ns.drawEdgeHighlight(ctx, e, `${e.lab}${e.reason ? " — " + e.reason.slice(0, 120) : w != null ? " · " + Math.round(w * 100) + "%" : ""}`);
  }

  if (cons) consArcs(ctx, cons, t, L);                        // энергетические дуги — под узлами
  // узлы: от дальних к ближним
  const order = N.slice().sort((p, q) => p.sz - q.sz);
  if (S.mode === "orbit" && !S.intro) orbitFx.nodeGlow(ctx, order, ok, L);   // свечение узлов (эмуляция Bloom)
  for (const n of order) {
    if (!visible(n) || n.sx < -40 || n.sx > W + 40 || n.sy < -40 || n.sy > H + 40) continue;
    const hit = S.hits && S.hits.get(n.id), active = ok(n);
    const breathe = rich && !RM && n.role !== "giant" ? 1 + 0.025 * Math.sin(t * 1.4 + n.phase * 6.283) : 1;   // лёгкое «дыхание»
    const r = (hit && hit.score != null ? n.sr * (1 + Math.min(1, hit.score) * 0.9) : n.sr) * breathe;
    const px = n.sx + (S.mode === "network" ? Math.sin(tm + n.i) * 0.6 : 0);
    const py = n.sy + (S.mode === "network" ? Math.cos(tm * 0.9 + n.i) * 0.6 : 0);
    n.hv = (n.hv || 0) + ((n === S.hov ? 1 : 0) - (n.hv || 0)) * Math.min(1, dt / 0.15);   // hover: +25% за 150 мс
    const dim = (fs && !fs.has(n) ? (cons ? 1 - 0.85 * cons.k : sel2 && sel2.has(n) ? 0.5 : S.mode === "orbit" ? 0.3 : 0.12) : 1) * (n.ia ?? 1);   // в орбите дальние оболочки видны
    // не прошедшие фильтр/поиск — серые пустые кольца («неактивные»), прошедшие — по своей роли
    const rr = active ? r : Math.min(r, 4.5), o = { lvl: n.lvl, alpha: dim, depth: n.sd, hover: n.hv, selected: n === S.sel, t, phase: n.phase };
    // при смене темы узел рисуется дважды: тёмным и светлым стилем с весами (1−L) и L
    if (wd > 0.02) { o.alpha = dim * wd; ns.drawNode(ctx, active ? n.style : S.inactiveStyle, px, py, rr, o); }
    if (wl > 0.02) { o.alpha = dim * wl; o.light = true; o.inactive = !active; o.floor = (cons ? 0.5 - 0.38 * cons.k : 0.5) * wl * (n.ia ?? 1); ns.drawNode(ctx, active ? n.styleL : S.inactiveStyleL, px, py, rr, o); o.light = false; o.inactive = false; o.floor = 0; }
    if (n.lvl === "main" && active) {                      // яркое гало и номер урока на главном узле
      const hr = rr * (2.3 + 0.25 * Math.sin(t * 1.6 + n.phase * 6.283));
      const g = ctx.createRadialGradient(px, py, rr * 0.6, px, py, hr);
      const mentor = n.ltype === "Mentor";
      const hc = mentor ? (wl > 0.5 ? "124,58,237" : "192,132,252") : wl > 0.5 ? "217,119,6" : "245,245,0";   // Main: жёлтый/янтарь, Mentor: фиолетовый
      g.addColorStop(0, `rgba(${hc},${wl > 0.5 ? 0.3 : 0.38})`); g.addColorStop(1, `rgba(${hc},0)`);
      ctx.globalAlpha = dim * (n.sd * 0.6 + 0.4); ctx.fillStyle = g; ctx.beginPath(); ctx.arc(px, py, hr, 0, 6.283); ctx.fill();
      if (n.num != null && rr > 6) {
        ctx.globalAlpha = Math.min(1, dim); ctx.fillStyle = "#050506"; ctx.font = `600 ${Math.max(9, Math.round(rr * 0.95))}px 'JetBrains Mono',monospace`;
        ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText("#" + n.num, px, py + 0.5 - (rr > 11 ? rr * 0.16 : 0));
        if (rr > 11) { ctx.font = `700 ${Math.max(7, Math.round(rr * 0.32))}px 'JetBrains Mono',monospace`; ctx.fillText(mentor ? "MENTOR" : "MAIN", px, py + rr * 0.5); }
        ctx.textAlign = "start"; ctx.textBaseline = "alphabetic";
      }
      ctx.globalAlpha = 1;
    }
    if (S.lasso && S.lasso.has(n)) { ctx.globalAlpha = 0.95; ctx.strokeStyle = S.acc; ctx.lineWidth = 1.2; ctx.beginPath(); ctx.arc(px, py, r + 6, 0, 6.283); ctx.stroke(); }
    if (n.lvl === "note") {                                 // müəllim qeydi: narıncı fırlanan kvadrat çərçivə
      ctx.save(); ctx.translate(px, py); ctx.rotate(Math.PI / 4); ctx.globalAlpha = 0.85 * dim; ctx.strokeStyle = "#ff9f43"; ctx.lineWidth = 1.3;
      const q = rr * 1.5 + 2; ctx.strokeRect(-q, -q, q * 2, q * 2); ctx.restore();
    }
    if (n.pin) {                                            // маркер «закреплён»: жёлтый ромб справа-сверху
      const mx = px + rr * 0.75 + 3, my = py - rr * 0.75 - 3;
      ctx.globalAlpha = 0.95 * dim; ctx.fillStyle = S.acc;
      ctx.beginPath(); ctx.moveTo(mx, my - 3.2); ctx.lineTo(mx + 3.2, my); ctx.lineTo(mx, my + 3.2); ctx.lineTo(mx - 3.2, my); ctx.closePath(); ctx.fill();
    }
  }

  astGlow(ctx, order);
  live.draw(ctx, now, { ns, drawTrail, vis, wd, L, wl });   // halqalar, işıq dalğası, kənar impulsları
  if (rich && !RM && !S.intro) drawSparks(ctx, N, t, visible, L);

  if (agentFx.active) agentFx.draw(ctx, projPt, t, L);   // сонар, маршрут агента, призрачный узел, зелёные/красные узлы
  // подписи: моно 10px, смещение вправо-вниз, пересекающиеся с более важными скрываются
  const keyDeg = S.rank.length ? S.rank[Math.min(14, S.rank.length - 1)].deg : 0;
  const items = [], rel = new Map();
  if (S.sel && S.sel.nb.length <= 40) for (const o of S.sel.nb) rel.set(o.n, o.lab);   // подпись связи под именем соседа
  for (const n of order) {
    if (!visible(n) || (S.intro && S.intro.el < 2800)) continue;
    const key = S.names === "all" || (S.names === "key" && n.deg >= keyDeg) || n === f ||
      (S.sel && (n === S.sel || (fs && fs.has(n)))) || (cons && cons.set.has(n)) || (S.hits && S.hits.has(n.id)) || n.role === "giant" || n.lvl === "main";
    if (!key || (fs && !fs.has(n) && n !== f)) continue;
    if (S.sel && S.sel.nb.length > 40 && n !== S.sel && n !== f && n.sd < 0.45) continue;   // у крупных хабов дальнюю половину кольца не подписываем
    if (n.sx < -20 || n.sx > W + 20 || n.sy < -20 || n.sy > H + 20) continue;
    items.push({ text: n.lvl === "main" ? (n.label || n.name) : n.name, sub: rel.get(n) || (n.lvl === "main" ? (n.ltype || "Main") : undefined), x: n.sx, y: n.sy, r: n.sr, alpha: (ok(n) ? 1 : 0.2) * (0.45 + 0.55 * n.sd),
      prio: (n === f ? 1e6 : 0) + (n === S.sel ? 1e5 : 0) + (S.hits && S.hits.has(n.id) ? 1e4 : 0) + (n.role === "giant" ? 5e3 : 0) + (n.lvl === "main" ? 8e3 : 0) + n.deg });
  }
  ns.drawLabels(ctx, items, { max: PM ? 220 : 150, size: PM ? 13 : 10, avoid: PM ? [] : panelRects() });   // подписи не залезают под текст боковых панелей
  if (cons) consBadges(ctx, cons, L);                                // бейджи типа связи на дугах

  // контур лассо
  if (S.lassoPts && S.lassoPts.length > 1) {
    ctx.globalAlpha = 1; ctx.beginPath(); ctx.moveTo(...S.lassoPts[0]);
    for (const p of S.lassoPts) ctx.lineTo(p[0], p[1]);
    ctx.closePath(); ctx.fillStyle = S.acc; ctx.globalAlpha = 0.08; ctx.fill(); ctx.globalAlpha = 1;
    ctx.setLineDash([5, 4]); ctx.strokeStyle = S.acc; ctx.lineWidth = 1; ctx.stroke(); ctx.setLineDash([]);
  }
  ctx.globalAlpha = 1;

  const yaw = (wrapPi(S.rot.yaw) * 180) / Math.PI, pitch = (S.rot.pitch * 180) / Math.PI;
  $("#zl").textContent = "Miqyas " + lvl() + " · ×" + cam.k.toFixed(2);
  $("#xy").textContent = `Dönmə · yaw ${yaw.toFixed(0)}° · pitch ${pitch.toFixed(0)}°` + (cam.panMode ? ` · sürüşmə ${(cam.pwx * -1).toFixed(0)}, ${(cam.pwy * -1).toFixed(0)}` : "");
  requestAnimationFrame(draw);
}
