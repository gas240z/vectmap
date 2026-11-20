// Созвездие смысловых веток (Semantic 8-Branch Fan-Out) на Canvas 2D.
// Клик по любому узлу и ответ ИИ-чата раскрывают вокруг центрального узла 7–8 веток: фундамент, методы, инструменты, применение,
// математика, конспекты, история, семантический мост. Остальная карта приглушается до 15%, к узлам веток тянутся изогнутые
// энергетические дуги, а на каждой дуге — читаемый бейдж с русской подписью связи («требует →», «формула →», «по смыслу 92%»).
// В режиме чата ветки раскрываются по очереди (Шаг 1 → Шаг 2 → …), в том же порядке, что пункты разбора в сообщении.
// Рисует render.js: consArcs() — под узлами, consBadges() — поверх подписей. Состояние — S.cons.
import { S, esc, tv } from "./state.js";
import { focusNode } from "./render.js";

const TAU = Math.PI * 2;
const DIM = 0.15;                                   // во сколько раз остаётся виден фон
const lerp = (a, b, t) => a + (b - a) * t;
const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

S.cons = S.cons || null;

/** Открыть созвездие. fan — ответ /semantic-fanout ({node, branches}) или компактная версия из SSE ({center, branches}). */
export function openFan(fan, opts = {}) {
  const cid = fan.center ? fan.center.id : fan.node.id, center = S.byId.get(cid);
  if (!center) return null;
  const list = [], set = new Set([center]);
  for (const b of fan.branches || []) {
    const items = [];
    for (const it of b.items || []) { const node = S.byId.get(it.id); if (node && node !== center) { items.push({ ...it, node }); set.add(node); } }
    if (items.length) list.push({ ...b, items });
  }
  const prev = S.cons;
  S.cons = { fan, center, list, set, t0: performance.now(), k: prev && prev.center === center ? prev.k : 0, kt: 1, source: opts.source || "click",
    seq: !!opts.seq, hov: null, hovNode: null, hovT: 0, chain: opts.chain || [], geo: [] };
  if (!prev || prev.center !== center) frameSet(S.cons);
  return S.cons;
}

/** Плавно закрыть (фон возвращается к 100%). Камеру, увеличенную при раскрытии, возвращаем только для режима чата. */
export function closeFan(source) {
  const c = S.cons; if (!c || (source && c.source !== source)) return;
  c.kt = 0;
  if (c.source === "chat" && S._kBefore != null && !S.cam.panMode) { S.cam.fx = S.cam.fy = 0; S.cam.tk = S._kBefore; S._kBefore = null; }
}

export function hoverBranch(key, nodeId = null) {
  const c = S.cons; if (!c) return;
  if (c.hov !== key || c.hovNode !== nodeId) { c.hov = key || null; c.hovNode = nodeId; c.hovT = performance.now(); }
}

// камера: приблизить так, чтобы ветки читались (та же идея, что у frameBranches в main.js; дальние узлы-мосты в расчёт не берём)
function frameSet(c) {
  focusNode(c.center);
  if (S.cam.panMode) return;
  const d = [...c.set].filter((n) => n !== c.center).map((n) => Math.hypot(n.tx - c.center.tx, n.ty - c.center.ty, n.tz - c.center.tz) * 0.75).sort((a, b) => a - b);
  if (!d.length) return;
  const k = Math.min(1.8, 320 / Math.max(120, d[Math.floor(d.length * 0.7)]));
  if (k > S.cam.tk) { if (S._kBefore == null) S._kBefore = S.cam.tk; S.cam.fx = S.cam.fy = 0; S.cam.tk = k; }
}

/** Вызывается раз в кадр из render.js: сглаживает приглушение фона; возвращает действующее созвездие или null. */
export function consTick(dt) {
  const c = S.cons; if (!c) return null;
  c.k += (c.kt - c.k) * Math.min(1, dt * 7);
  if (c.kt === 0 && c.k < 0.02) { S.cons = null; return null; }
  if (c.source === "click" && S.mode === "orbit") return null;           // у орбиты своя визуализация связей
  return c;
}

// ---------------------------------------------------------------------------------------------- геометрия дуг
const ok = (n) => n && !S.hidden.has(n) && n.sx > -80 && n.sx < S.W + 80 && n.sy > -80 && n.sy < S.H + 80;

function arc(a, b, bend) {
  const mx = (a.sx + b.sx) / 2, my = (a.sy + b.sy) / 2, dx = b.sx - a.sx, dy = b.sy - a.sy, len = Math.hypot(dx, dy) || 1;
  return { x0: a.sx, y0: a.sy, x1: b.sx, y1: b.sy, cx: mx - (dy / len) * len * bend, cy: my + (dx / len) * len * bend, len };
}
const at = (p, u) => {
  const v = 1 - u;
  return [v * v * p.x0 + 2 * v * u * p.cx + u * u * p.x1, v * v * p.y0 + 2 * v * u * p.cy + u * u * p.y1];
};
const tan = (p, u) => [2 * (1 - u) * (p.cx - p.x0) + 2 * u * (p.x1 - p.cx), 2 * (1 - u) * (p.cy - p.y0) + 2 * u * (p.y1 - p.cy)];

function stroke(ctx, p, u1, w, col, a) {
  const N = Math.max(8, Math.min(40, (p.len / 14) | 0));
  ctx.globalAlpha = a; ctx.strokeStyle = col; ctx.lineWidth = w; ctx.beginPath();
  for (let i = 0; i <= N; i++) { const [x, y] = at(p, (u1 * i) / N); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); }
  ctx.stroke();
}

function hexA(hex, a) { const [r, g, b] = window.NodeStyle.rgbOf(hex); return `rgba(${r},${g},${b},${a})`; }

/** Дуги, свечение, «кометы» и номера шагов. Вызывается ПОД слоем узлов. */
export function consArcs(ctx, c, t, L) {
  const now = performance.now(), age = (now - c.t0) / 1000, dark = L < 0.5, geo = [];
  const op = c.k;                                                          // общий коэффициент появления
  ctx.save(); ctx.lineCap = "round"; ctx.lineJoin = "round";
  ctx.globalCompositeOperation = dark ? "lighter" : "source-over";
  const hovOn = c.hov && now - c.hovT < 60000;
  c.list.forEach((b, bi) => {
    const col = dark ? b.c : b.cl, start = c.seq ? 0.45 + bi * 0.62 : bi * 0.07, dur = c.seq ? 0.62 : 0.55;
    const grow = ease(clamp((age - start) / dur, 0, 1)), hot = hovOn && c.hov === b.key, mute = hovOn && !hot;
    const pulse = hot ? 0.5 + 0.5 * Math.sin((now - c.hovT) / 130) : 0;
    let prim = null;
    b.items.forEach((it, ii) => {
      const from = ii === 0 ? c.center : prim, to = it.node;
      if (!ok(from) || !ok(to) || grow <= 0) return;
      const sub = ii > 0, sgn = bi % 2 ? 1 : -1, p = arc(from, to, (sub ? 0.22 : 0.17) * sgn);
      const g = sub ? clamp((grow - 0.55) / 0.45, 0, 1) : clamp(grow / 0.9, 0, 1);
      if (g <= 0) return;
      const depth = 0.55 + 0.45 * ((from.sd + to.sd) / 2);
      const base = (sub ? 0.5 : 0.95) * op * depth * (mute ? 0.3 : 1) * (dark ? 1 : 1.15);
      const w = (sub ? 1.2 : 2.2) * (hot ? 1.7 : 1);
      stroke(ctx, p, g, w * 4.2, col, base * (dark ? 0.1 : 0.06) + (hot ? 0.07 : 0));             // мягкое свечение
      stroke(ctx, p, g, w * 1.9, col, base * (dark ? 0.28 : 0.18));
      stroke(ctx, p, g, w, col, Math.min(1, base * (dark ? 0.95 : 0.9)));                           // ядро дуги
      // «энергия»: головка растущей дуги и бегущая комета по готовой
      const sprite = window.NodeStyle.glowSprite(col);
      if (g < 1) { const [hx, hy] = at(p, g); ctx.globalAlpha = 0.95 * op; ctx.drawImage(sprite, hx - 16, hy - 16, 32, 32); }
      else if (!sub || hot) {
        const sp = hot ? 0.55 : 0.22, u = (t * sp + bi * 0.131 + ii * 0.3) % 1, [hx, hy] = at(p, u);
        ctx.globalAlpha = (hot ? 0.95 : 0.65) * op * (mute ? 0.3 : 1); ctx.drawImage(sprite, hx - (hot ? 15 : 11), hy - (hot ? 15 : 11), hot ? 30 : 22, hot ? 30 : 22);
      }
      geo.push({ b, it, p, g, col, sub, hot, mute, bi, ii, grow });
      if (ii === 0) prim = to;
    });
    // вспышка у главного узла в момент «шага»
    const first = b.items[0] && b.items[0].node;
    if (first && ok(first) && grow > 0.85) {
      const since = age - (start + dur * 0.9);
      if (since >= 0 && since < 1.1) {
        const u = since / 1.1, sp = window.NodeStyle.glowSprite(col);
        ctx.globalAlpha = (1 - u) * 0.9 * op; ctx.strokeStyle = col; ctx.lineWidth = 2 - u;
        ctx.beginPath(); ctx.arc(first.sx, first.sy, first.sr + 5 + u * 30, 0, TAU); ctx.stroke();
        ctx.globalAlpha = (1 - u) * 0.6 * op; ctx.drawImage(sp, first.sx - 26, first.sy - 26, 52, 52);
      }
      if (hot) {                                                                   // наведение на строку чата: узел ветки пульсирует
        const r = first.sr + 6 + pulse * 7;
        ctx.globalAlpha = (0.55 + 0.4 * pulse) * op; ctx.strokeStyle = col; ctx.lineWidth = 2.2;
        ctx.beginPath(); ctx.arc(first.sx, first.sy, r, 0, TAU); ctx.stroke();
        ctx.globalAlpha = 0.55 * op; ctx.drawImage(window.NodeStyle.glowSprite(col), first.sx - r * 2.2, first.sy - r * 2.2, r * 4.4, r * 4.4);
        for (const it of b.items.slice(1)) if (ok(it.node)) { ctx.globalAlpha = 0.5 * op; ctx.beginPath(); ctx.arc(it.node.sx, it.node.sy, it.node.sr + 5 + pulse * 3, 0, TAU); ctx.stroke(); }
      }
    }
  });
  // конкретный узел под курсором в списке чата
  if (c.hovNode) {
    const n = S.byId.get(c.hovNode);
    if (ok(n)) { const pp = 0.5 + 0.5 * Math.sin((now - c.hovT) / 120); ctx.globalAlpha = 0.9 * op; ctx.strokeStyle = dark ? "#fff" : "#0f172a"; ctx.lineWidth = 1.8; ctx.beginPath(); ctx.arc(n.sx, n.sy, n.sr + 6 + pp * 5, 0, TAU); ctx.stroke(); }
  }
  // центр: двойное пульсирующее кольцо
  const cn = c.center;
  if (ok(cn)) {
    const pc = dark ? "#fde68a" : "#b45309", p1 = (t * 0.5) % 1;
    ctx.globalAlpha = 0.35 * op * (1 - p1); ctx.strokeStyle = pc; ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.arc(cn.sx, cn.sy, cn.sr + 6 + p1 * 34, 0, TAU); ctx.stroke();
    ctx.globalAlpha = 0.9 * op; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(cn.sx, cn.sy, cn.sr + 5, 0, TAU); ctx.stroke();
    ctx.globalAlpha = 0.5 * op; ctx.drawImage(window.NodeStyle.glowSprite(pc), cn.sx - 36, cn.sy - 36, 72, 72);
  }
  // номера шагов у главных узлов веток
  ctx.globalCompositeOperation = "source-over"; ctx.font = `700 9px ${window.NodeStyle.MONO}`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
  for (const g of geo) {
    if (g.sub || g.g < 1) continue;
    const n = g.it.node, x = n.sx - n.sr - 10, y = n.sy - n.sr - 10, since = age - ((c.seq ? 0.45 + g.bi * 0.62 : g.bi * 0.07) + 0.5);
    ctx.globalAlpha = op * (g.mute ? 0.4 : 1);
    ctx.fillStyle = g.col; ctx.beginPath(); ctx.arc(x, y, g.hot ? 9 : 7.5, 0, TAU); ctx.fill();
    ctx.strokeStyle = dark ? "rgba(0,0,0,.55)" : "#fff"; ctx.lineWidth = 1.2; ctx.stroke();
    ctx.fillStyle = dark ? "#10131a" : "#fff"; ctx.fillText(String(g.b.n), x, y + 0.5);
    if (c.seq && since > -0.1 && since < 1.5) {                                      // «Шаг N» всплывает рядом с узлом и гаснет
      const a = since < 0.2 ? since / 0.2 : since > 1.1 ? (1.5 - since) / 0.4 : 1;
      ctx.font = `700 10px ${window.NodeStyle.MONO}`; ctx.textAlign = "right";
      ctx.globalAlpha = op * clamp(a, 0, 1); ctx.fillStyle = g.col; ctx.fillText(`Addım ${g.b.n}`, x - 12, y);
      ctx.font = `700 9px ${window.NodeStyle.MONO}`; ctx.textAlign = "center";
    }
  }
  ctx.restore(); ctx.globalAlpha = 1; ctx.textAlign = "start"; ctx.textBaseline = "alphabetic";
  c.geo = geo;
}

/** Бейджи с подписью связи на дугах. Вызывается ПОВЕРХ подписей узлов. */
export function consBadges(ctx, c, L) {
  const dark = L < 0.5, placed = [], MONO = window.NodeStyle.MONO;
  ctx.save(); ctx.globalCompositeOperation = "source-over"; ctx.textBaseline = "middle"; ctx.textAlign = "center";
  const order = [...c.geo].sort((a, b) => (a.sub - b.sub) || (b.hot - a.hot));   // главные ветки размещаются первыми
  for (const g of order) {
    if (g.g < 0.97 || !g.it.label) continue;
    const text = g.it.label, fs = g.sub ? 9 : 10.5;
    ctx.font = `600 ${fs}px ${MONO}`;
    const w = ctx.measureText(text).width + 12, h = fs + 8;
    let pos = null;
    for (const u of g.sub ? [0.5, 0.4, 0.6] : [0.5, 0.42, 0.58, 0.34, 0.66, 0.26, 0.74]) {
      const [x, y] = at(g.p, u), r = [x - w / 2, y - h / 2, x + w / 2, y + h / 2];
      if (!placed.some((q) => r[0] < q[2] && r[2] > q[0] && r[1] < q[3] && r[3] > q[1])) { pos = { x, y, r }; break; }
    }
    if (!pos) { if (g.sub) continue; const [x, y] = at(g.p, 0.5); pos = { x, y, r: [x - w / 2, y - h / 2, x + w / 2, y + h / 2] }; }
    placed.push(pos.r);
    const a = c.k * (g.mute ? 0.35 : g.sub ? 0.82 : 1), col = g.col, x = pos.x, y = pos.y, rr = h / 2;
    ctx.globalAlpha = a;
    ctx.beginPath(); ctx.roundRect(x - w / 2, y - h / 2, w, h, rr);
    if (!dark) { ctx.shadowColor = "rgba(15,23,42,.22)"; ctx.shadowBlur = 6; ctx.shadowOffsetY = 1; }
    ctx.fillStyle = dark ? "rgba(9,11,19,.88)" : "rgba(255,255,255,.96)"; ctx.fill();
    ctx.shadowColor = "transparent"; ctx.shadowBlur = 0; ctx.shadowOffsetY = 0;
    ctx.lineWidth = g.hot ? 1.8 : 1.2; ctx.strokeStyle = col; ctx.stroke();
    ctx.fillStyle = dark ? hexA(col, 1) : col; ctx.fillText(text, x, y + 0.5);
  }
  ctx.restore(); ctx.globalAlpha = 1; ctx.textAlign = "start"; ctx.textBaseline = "alphabetic";
}

// ---------------------------------------------------------------------------------------------- HTML «Карта связей»
const hasNode = (id) => S.byId.has(id);

/** Компактная схема 8 веток: строка = ветка. Наведение на строку подсвечивает ветку на 3D-графе (см. initHover). */
export function fanMapHtml(fan, { title = "Cavabın əlaqə xəritəsi", open = true } = {}) {
  const center = fan.center || fan.node;
  const rows = (fan.branches || []).filter((b) => (b.items || []).length).map((b) => {
    const items = b.items.map((it) => {
      const on = hasNode(it.id), pct = it.pct != null && it.src !== "direct" && !/%/.test(it.label) ? ` <i class="fp">${it.pct}%</i>` : "";
      return `<span class="fi2">${on ? `<button class="nchip tc" data-nid="${it.id}" style="${tv(S.T[it.type]?.color || '#999')}">${esc(it.name)}</button>` : `<span>${esc(it.name)}</span>`}<em class="fl"${it.ev ? ` title="${esc(it.ev)}"` : ""}>${esc(it.label)}</em>${pct}</span>`;
    }).join("");
    return `<div class="fb" data-fb="${esc(b.key)}" style="--bc:${b.c};--bcl:${b.cl}"><span class="fn">${b.n}</span><span class="ft">${b.icon || ""} ${esc(b.title)}</span><span class="fc">${items}</span></div>`;
  }).join("");
  return `<details class="fmap"${open ? " open" : ""}><summary><span class="m dim">${esc(title)}</span> <b>${esc(center.name)}</b></summary><div class="fbs">${rows}</div></details>`;
}

let wired = false;
/** Один раз: наведение на строку карты (в чате или справа) подсвечивает ветку на холсте. */
export function initHover() {
  if (wired) return; wired = true;
  document.addEventListener("mouseover", (e) => {
    const row = e.target.closest && e.target.closest("[data-fb]");
    if (!row) { if (S.cons && S.cons.hov) hoverBranch(null); return; }
    const chip = e.target.closest("[data-nid]");
    hoverBranch(row.dataset.fb, chip ? +chip.dataset.nid : null);
  });
  document.addEventListener("mouseleave", () => hoverBranch(null));
}
initHover();
