// Декоративные слои «богатого» вида карты. Всё рисуется на том же canvas, дёшево и без новых зависимостей:
//   фон (звёздная пыль с параллаксом), мягкое ядро сферы (без кругов и линий),
//   мягкое свечение хабов и плотных кластеров, мерцающие искры, шлейфы частиц, линии орбит.
const TAU = Math.PI * 2;
const clamp01 = (v) => Math.max(0, Math.min(1, v));

// ---------- спрайты свечения (один на цвет) ----------
const sprites = new Map();
function glow(color) {
  let c = sprites.get(color);
  if (c) return c;
  c = document.createElement("canvas"); c.width = c.height = 128;
  const g = c.getContext("2d"), grd = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  grd.addColorStop(0, color); grd.addColorStop(0.35, color + "55"); grd.addColorStop(1, color + "00");
  g.fillStyle = grd; g.fillRect(0, 0, 128, 128);
  sprites.set(color, c); return c;
}

// ---------- звёздная пыль ----------
let stars = null, sparks = null;
function initStars() {
  stars = [];
  let s = 12345; const rnd = () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296);   // детерминированный генератор
  for (let i = 0; i < 260; i++) stars.push({ x: rnd(), y: rnd(), z: 0.15 + rnd() * 0.85, r: 0.5 + rnd() * 1.1, ph: rnd() * TAU, sp: 0.4 + rnd() * 1.6, warm: rnd() < 0.15 });
}

/* Фон: глубокий градиент + три медленно дрейфующие туманности + звёзды с параллаксом от поворота сферы.
   rot — {yaw, pitch}; t — секунды; calm — true, когда нужен спокойный фон (орбита). */
export function drawBackdrop(ctx, W, H, rot, t, calm, L = 0) {
  if (!stars) initStars();
  // градиент, туманности и виньетка сделаны на CSS (#neb, #vig в index.html) — для canvas это бесплатно
  const k = calm ? 0.55 : 1;
  // тёмная тема: светящиеся звёзды; светлая: тонкая «пыль» (тёмно-сиреневые точки без свечения)
  for (const [light, w] of [[false, 1 - L], [true, L]]) {
    if (w < 0.02) continue;
    ctx.save(); ctx.globalCompositeOperation = light ? "source-over" : "lighter";
    for (const s of stars) {
      const px = (((s.x * W - rot.yaw * 90 * s.z + t * 2 * s.z) % W) + W) % W, py = (((s.y * H + rot.pitch * 60 * s.z) % H) + H) % H;
      const a = (0.16 + 0.34 * s.z) * (0.65 + 0.35 * Math.sin(t * s.sp + s.ph)) * k * w * (light ? 0.7 : 1);
      ctx.globalAlpha = a; ctx.fillStyle = light ? (s.warm ? "#b88a1c" : "#6a63a8") : (s.warm ? "#ffe9b0" : "#cfd6ff");
      ctx.fillRect(px, py, s.r * s.z + 0.4, s.r * s.z + 0.4);
    }
    ctx.restore();
  }
}

/* Ядро: очень мягкое объёмное свечение в центре сферы. Градиент затухает до нуля без видимого края — никаких кругов и линий.
   Rg — радиус сферы в мировых единицах; k — масштаб; (ox, oy) — центр на экране; L — тема (0 тёмная … 1 светлая). */
export function drawCore(ctx, Rg, k, ox, oy, alpha, L = 0) {
  if (alpha <= 0.01) return;
  const r = Rg * k * 1.1;
  for (const [light, w] of [[false, 1 - L], [true, L]]) {
    if (w < 0.02) continue;
    const c = light ? "110,86,220" : "130,104,240", a = alpha * w * (light ? 0.8 : 1);
    ctx.save(); ctx.globalCompositeOperation = light ? "source-over" : "lighter";
    const g = ctx.createRadialGradient(ox, oy, 0, ox, oy, r);
    g.addColorStop(0, `rgba(${c},${0.13 * a})`); g.addColorStop(0.35, `rgba(${c},${0.08 * a})`);
    g.addColorStop(0.7, `rgba(${c},${0.025 * a})`); g.addColorStop(1, `rgba(${c},0)`);
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(ox, oy, r, 0, TAU); ctx.fill();
    ctx.restore();
  }
}

/* Мягкое свечение: большие ореолы у гигантов и лёгкая подсветка плотных/важных узлов цветом их типа. */
export function drawHaze(ctx, nodes, giants, k, t, visible, L = 0) {
  for (const [light, w] of [[false, 1 - L], [true, L]]) {
    if (w < 0.02) continue;
    ctx.save(); ctx.globalCompositeOperation = light ? "source-over" : "lighter";
    for (const g of giants) {
      if (!visible(g)) continue;
      const pulse = 1 + 0.06 * Math.sin(t * 0.8 + g.phase * 6.28), r = 230 * k * (0.7 + 0.3 * g.sd) * pulse;
      ctx.globalAlpha = (light ? 0.13 : 0.2) * (0.4 + 0.6 * g.sd) * (g.ia ?? 1) * w;
      ctx.drawImage(glow(light ? "#8b6cf0" : "#a78bfa"), g.sx - r, g.sy - r, r * 2, r * 2);
    }
    for (const n of nodes) {
      if (!n.haze || !visible(n) || (n.ia ?? 1) < 0.5) continue;
      const r = n.sr * 4.2 * (0.6 + 0.4 * n.sd);
      ctx.globalAlpha = (light ? 0.07 : 0.085) * (0.3 + 0.7 * n.sd) * (n.ia ?? 1) * w;
      ctx.drawImage(glow(light ? n.styleL.color : n.style.color), n.sx - r, n.sy - r, r * 2, r * 2);
    }
    ctx.restore();
  }
}

// после перезагрузки графа искры надо выбрать заново (старые ссылаются на удалённые объекты узлов)
export function resetSparks() { sparks = null; }

/* Мерцающие искры на части узлов: четырёхлучевая звёздочка, вспыхивает и гаснет. */
export function drawSparks(ctx, nodes, t, visible, L = 0) {
  const w = 1 - L; if (w < 0.03) return;      // в светлой теме искр нет
  if (!sparks) {
    const pool = nodes.filter((n) => n.role !== "small" && n.role !== "hub");
    sparks = [];
    let s = 777; const rnd = () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296);
    for (let i = 0; i < Math.min(42, pool.length); i++) sparks.push({ n: pool[Math.floor(rnd() * pool.length)], ph: rnd() * TAU, sp: 0.5 + rnd() * 1.1 });
  }
  ctx.save(); ctx.globalCompositeOperation = "lighter"; ctx.lineCap = "round";
  for (const s of sparks) {
    const n = s.n; if (!visible(n) || (n.ia ?? 1) < 0.9) continue;
    const v = Math.pow(Math.max(0, Math.sin(t * s.sp + s.ph)), 6); if (v < 0.04) continue;
    const len = (3 + 7 * v) * (0.6 + 0.4 * n.sd) + n.sr * 0.6, a = 0.75 * v * (0.35 + 0.65 * n.sd) * w;
    ctx.globalAlpha = a; ctx.strokeStyle = "#fff"; ctx.lineWidth = 0.9;
    ctx.beginPath(); ctx.moveTo(n.sx - len, n.sy); ctx.lineTo(n.sx + len, n.sy); ctx.moveTo(n.sx, n.sy - len); ctx.lineTo(n.sx, n.sy + len); ctx.stroke();
  }
  ctx.restore();
}

/* Шлейф за частицей на ребре: три затухающих «призрака» позади головы. */
export function drawTrail(ctx, pointOn, e, u, size, w = 1) {
  if (w < 0.03) return;
  ctx.save(); ctx.globalCompositeOperation = "lighter";
  const sp = glow(e.color);
  for (let i = 1; i <= 3; i++) {
    const uu = u - i * 0.02; if (uu < 0) break;
    const [x, y] = pointOn(e, uu), s = size * (1 - i * 0.18);
    ctx.globalAlpha = (0.42 / i) * w; ctx.drawImage(sp, x - s * 1.8, y - s * 1.8, s * 3.6, s * 3.6);
  }
  ctx.restore();
}

/* Линии орбит вокруг выбранного узла: круг в плоскости вращения кольца (тонкий пунктир). */
export function drawOrbitRings(ctx, proj, rings, alpha, L = 0) {
  if (!rings || alpha <= 0.01) return;
  ctx.save(); ctx.setLineDash([3, 6]); ctx.lineWidth = 0.9;
  for (const o of rings) {
    const c = Math.cos(o.tilt), s = Math.sin(o.tilt), pts = [];
    for (let i = 0; i <= 72; i++) { const a = (i / 72) * TAU, ca = Math.cos(a) * o.r, sa = Math.sin(a) * o.r; pts.push(proj(ca, -sa * s, sa * c)); }
    ctx.strokeStyle = `rgba(${Math.round(190 - 100 * L)},${Math.round(190 - 108 * L)},${Math.round(255 - 70 * L)},${o.a * alpha * (1 + 0.8 * L)})`; ctx.beginPath();
    pts.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
    ctx.stroke();
  }
  ctx.restore();
}
