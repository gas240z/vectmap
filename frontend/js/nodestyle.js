/* Стили узлов и связей карты (Canvas 2D). Один источник правды: им пользуются и карта, и node-lab.html.
   Подключается обычным <script src="js/nodestyle.js">, отдаёт window.NodeStyle (работает и при открытии файла двойным кликом).

   Роли узлов (поле "role" в domain.json):
     main     — «Основные»: крупные жёлтые диски со свечением
     small    — «Мелкие»: пустые голубые кольца
     group    — «Группы»: красно-оранжевые диски
     hub      — «Хабы»: фиолетовая точка с тонким кольцом; гигантские (giant) выбираются по числу связей
     mid      — «Средние»: зелёные диски со свечением
     concept  — «Понятия»: ромбы (цвет берётся из типа: красный или белый)
     org      — «Организации»: синие диски с лёгким свечением
     inactive — «Неактивные»: серые пустые кольца (отфильтрованные узлы)
*/
(function () {
  "use strict";
  const TAU = Math.PI * 2;
  const BG = "#050506";
  // Цвета, зависящие от темы: render.js обновляет их каждый кадр (плавный переход тёмная ↔ светлая).
  // glowK — множитель свечения (на светлом фоне свечение мягче).
  const T = { bg: BG, fg: "#fff", label: "#cfcfd4", sub: "#8a8a90", glowK: 1 };
  const MONO = "'JetBrains Mono',ui-monospace,monospace";

  // sizes = радиусы [малый, средний, крупный] при zoom ×1; glow = альфа свечения (радиус свечения ≈ 2× радиус узла)
  const ROLES = {
    main:     { kind: "disc",    color: "#f5f500", sizes: [5, 8, 12],    glow: 0.35 },
    small:    { kind: "ring",    color: "#9fd8e8", sizes: [3.5, 4.2, 5], lw: 1.5 },
    group:    { kind: "disc",    color: "#ff4b1f", sizes: [6, 8, 11],    glow: 0.18 },
    hub:      { kind: "hubdot",  color: "#a78bfa", sizes: [3, 3.5, 4] },
    giant:    { kind: "giant",   color: "#a78bfa", sizes: [16, 18, 20],  glow: 0.22 },
    mid:      { kind: "disc",    color: "#6ee7a0", sizes: [9, 12, 15],   glow: 0.3 },
    concept:  { kind: "diamond", color: "#ff3b3b", sizes: [4, 5.5, 7] },
    org:      { kind: "disc",    color: "#3b82f6", sizes: [7, 9.5, 12],  glow: 0.2 },
    lesson:   { kind: "disc",    color: "#f5f500", sizes: [11, 13, 15],  glow: 0.7 },   // Main-узел урока: ≈2.2× подузла + яркое гало
    sub:      { kind: "disc",    color: "#9fd8e8", sizes: [3.4, 4.4, 5.6], glow: 0.16 },
    inactive: { kind: "ring",    color: "#8a8a90", sizes: [3, 4, 5],     lw: 1, alpha: 0.7 },
  };
  // допустимые границы радиуса по роли — по ним карта переводит вес узла (число связей) в размер
  const RANGE = {};
  for (const k in ROLES) RANGE[k] = [ROLES[k].sizes[0], ROLES[k].sizes[2]];

  const rgbOf = (hex) => {
    const h = hex.replace("#", "");
    return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
  };

  // ---------- спрайты свечения: один offscreen-холст на цвет, дальше только drawImage ----------
  const glowCache = new Map();
  function glowSprite(color) {
    let c = glowCache.get(color);
    if (c) return c;
    const S = 128, [r, g, b] = rgbOf(color);
    c = document.createElement("canvas"); c.width = c.height = S;
    const x = c.getContext("2d"), gr = x.createRadialGradient(S / 2, S / 2, 0, S / 2, S / 2, S / 2);
    gr.addColorStop(0, `rgba(${r},${g},${b},1)`);
    gr.addColorStop(0.45, `rgba(${r},${g},${b},.38)`);
    gr.addColorStop(1, `rgba(${r},${g},${b},0)`);
    x.fillStyle = gr; x.fillRect(0, 0, S, S);
    glowCache.set(color, c);
    return c;
  }
  function drawGlow(ctx, color, x, y, r, alpha) {
    ctx.globalAlpha = alpha;
    ctx.drawImage(glowSprite(color), x - 2 * r, y - 2 * r, 4 * r, 4 * r);
  }

  // ---------- вес → радиус внутри диапазона роли ----------
  // w: 0..1 (нормированная степень узла). Много средних, мало крупных: берём корень.
  function radiusFor(role, w) {
    const [a, b] = RANGE[role] || RANGE.main;
    return a + (b - a) * Math.pow(Math.max(0, Math.min(1, w)), 0.65);
  }

  /* Рисует один узел.
     style — {kind,color,glow,lw,alpha}; o:
       alpha=1, depth=1 (1 — ближний, 0 — дальний), hover=0..1 (плавная анимация), selected=false,
       t — время в секундах (для пульсации), phase — своя фаза узла. */
  const LIGHT_LVL = {
    main:   { fill: "#D97706", line: "#78350F", halo: "rgba(217,119,6,.55)", blur: 10 },
    sub:    { fill: "#0284C7", line: "#075985", halo: "rgba(2,132,199,.40)", blur: 6 },
    branch: { fill: "#2563EB", line: "#1E3A8A", halo: "rgba(37,99,235,.40)", blur: 6 },
    note:   { fill: "#EA580C", line: "#9A3412", halo: "rgba(234,88,12,.40)", blur: 6 },
  };
  function drawNode(ctx, style, x, y, r, o) {
    o = o || {};
    const depth = o.depth == null ? 1 : o.depth, hover = o.hover || 0;
    let a = (o.alpha == null ? 1 : o.alpha) * (style.alpha == null ? 1 : style.alpha) * (0.35 + 0.65 * depth);
    r *= (0.55 + 0.45 * depth) * (1 + 0.25 * hover);
    if (a <= 0.005 || r <= 0.2) return;
    const col = style.color;
    ctx.save();
    if (o.light) {                                       // светлая тема: плотные «сочные» сферы, белая обводка, мягкая тень (без свечения и прозрачности)
      a = Math.max(o.alpha == null ? 1 : o.alpha, o.floor || 0) * (0.82 + 0.18 * depth);   // floor: дальние/неактивные узлы не тоньше ~50%
      r = Math.max(r, style.kind === "ring" ? 3.2 : 2.2);
      const k = style.kind, inact = !!o.inactive;
      // уровни урока: main — янтарь с тёмным контуром и ореолом, sub/branch — синий, note — терракотовый; остальные узлы — по своей роли
      const LV = !inact && o.lvl ? LIGHT_LVL[o.lvl] : null;
      ctx.globalAlpha = a; ctx.shadowColor = LV ? LV.halo : "rgba(15,23,42,.30)"; ctx.shadowBlur = LV ? LV.blur : 5; ctx.shadowOffsetY = LV ? 0 : 1.2;
      ctx.fillStyle = inact ? "#E2E8F0" : LV ? LV.fill : col; ctx.strokeStyle = inact ? "#94A3B8" : LV ? LV.line : "#FFFFFF"; ctx.lineWidth = inact ? 1.2 : LV ? 1.7 : 1.5;
      ctx.beginPath();
      if (k === "diamond") { ctx.moveTo(x, y - r * 1.15); ctx.lineTo(x + r * 1.15, y); ctx.lineTo(x, y + r * 1.15); ctx.lineTo(x - r * 1.15, y); ctx.closePath(); }
      else ctx.arc(x, y, r, 0, TAU);
      ctx.fill(); ctx.shadowColor = "transparent"; ctx.stroke();
      if (k === "giant") {                               // гигант: тёмная сердцевина-кольцо, чтобы хаб читался как «солнце»
        ctx.fillStyle = "#FFFFFF"; ctx.beginPath(); ctx.arc(x, y, r * 0.55, 0, TAU); ctx.fill();
        ctx.fillStyle = col; ctx.beginPath(); ctx.arc(x, y, r * 0.3, 0, TAU); ctx.fill();
      } else if (k === "hubdot") {
        ctx.globalAlpha = a * 0.7; ctx.strokeStyle = col; ctx.lineWidth = 1.2; ctx.beginPath(); ctx.arc(x, y, r + 3.5, 0, TAU); ctx.stroke(); ctx.globalAlpha = a;
      }
      if (hover > 0.01) { ctx.globalAlpha = 0.95 * hover; ctx.strokeStyle = T.fg; ctx.lineWidth = 1.2; ctx.beginPath(); ctx.arc(x, y, r + 5, 0, TAU); ctx.stroke(); }
      if (o.selected) {
        ctx.globalAlpha = 1; ctx.strokeStyle = T.fg; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(x, y, r + 5, 0, TAU); ctx.stroke();
        const p = (((o.t || 0) * 0.9) % 1 + 1) % 1; ctx.globalAlpha = 0.65 * (1 - p); ctx.lineWidth = 1.2;
        ctx.beginPath(); ctx.arc(x, y, r + 8 + p * 10, 0, TAU); ctx.stroke();
      }
      ctx.restore();
      return;
    }
    switch (style.kind) {
      case "disc":
        if (style.glow) drawGlow(ctx, col, x, y, r, a * style.glow * T.glowK);
        ctx.globalAlpha = a; ctx.fillStyle = col;
        ctx.beginPath(); ctx.arc(x, y, r, 0, TAU); ctx.fill();
        break;
      case "ring":
        ctx.globalAlpha = a; ctx.fillStyle = T.bg; ctx.strokeStyle = col; ctx.lineWidth = style.lw || 1.5;
        ctx.beginPath(); ctx.arc(x, y, r, 0, TAU); ctx.fill(); ctx.stroke();
        break;
      case "hubdot":
        ctx.globalAlpha = a; ctx.fillStyle = col; ctx.strokeStyle = col; ctx.lineWidth = 1;
        ctx.beginPath(); ctx.arc(x, y, r, 0, TAU); ctx.fill();
        ctx.globalAlpha = a * 0.6; ctx.beginPath(); ctx.arc(x, y, r + 3, 0, TAU); ctx.stroke();
        break;
      case "giant": {
        const period = 3 + ((o.phase || 0) % 1), k = 1 + 0.03 * Math.sin(((o.t || 0) * TAU) / period + (o.phase || 0) * 6.283);
        r *= k;
        if (style.glow) drawGlow(ctx, col, x, y, r, a * style.glow * T.glowK);
        ctx.globalAlpha = a * 0.85; ctx.fillStyle = col;
        ctx.beginPath(); ctx.arc(x, y, r, 0, TAU); ctx.fill();                  // внешний круг
        ctx.globalAlpha = a; ctx.fillStyle = T.bg;
        ctx.beginPath(); ctx.arc(x, y, r * 0.62, 0, TAU); ctx.fill();           // тёмное кольцо
        ctx.strokeStyle = col; ctx.lineWidth = 2.5;
        ctx.beginPath(); ctx.arc(x, y, r * 0.4, 0, TAU); ctx.fill(); ctx.stroke(); // внутренний круг, центр цвета фона
        break;
      }
      case "diamond":
        ctx.globalAlpha = a; ctx.fillStyle = col;
        ctx.beginPath(); ctx.moveTo(x, y - r); ctx.lineTo(x + r, y); ctx.lineTo(x, y + r); ctx.lineTo(x - r, y); ctx.closePath(); ctx.fill();
        break;
    }
    if (hover > 0.01) {                                  // тонкое белое кольцо при наведении
      ctx.globalAlpha = 0.9 * hover; ctx.strokeStyle = T.fg; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.arc(x, y, r + 5, 0, TAU); ctx.stroke();
    }
    if (o.selected) {                                    // постоянное кольцо + пульсирующее внешнее
      ctx.globalAlpha = 1; ctx.strokeStyle = T.fg; ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(x, y, r + 5, 0, TAU); ctx.stroke();
      const p = (((o.t || 0) * 0.9) % 1 + 1) % 1;
      ctx.globalAlpha = 0.65 * (1 - p); ctx.lineWidth = 1;
      ctx.beginPath(); ctx.arc(x, y, r + 8 + p * 10, 0, TAU); ctx.stroke();
    }
    ctx.restore();
  }

  // ---------- рёбра ----------
  // k — изгиб (доля длины, 0.12–0.25), знак задаёт сторону. Квадратичная кривая: пик отклонения = k·длина.
  function ctrl(ax, ay, bx, by, k) {
    const mx = (ax + bx) / 2, my = (ay + by) / 2;
    return [mx - (by - ay) * 2 * k, my + (bx - ax) * 2 * k];
  }
  function pointOn(e, u) {
    const [cx, cy] = ctrl(e.ax, e.ay, e.bx, e.by, e.k), v = 1 - u;
    return [v * v * e.ax + 2 * v * u * cx + u * u * e.bx, v * v * e.ay + 2 * v * u * cy + u * u * e.by];
  }
  // e.gr (0..1, необязательно) — доля уже «прорисованной» кривой от точки a: так рёбра вырастают при загрузке
  function tracePath(ctx, e) {
    const [cx, cy] = ctrl(e.ax, e.ay, e.bx, e.by, e.k), g = e.gr;
    ctx.moveTo(e.ax, e.ay);
    if (g == null || g >= 1) { ctx.quadraticCurveTo(cx, cy, e.bx, e.by); return; }
    const v = 1 - g;   // начальный кусок квадратичной кривой — снова квадратичная кривая
    ctx.quadraticCurveTo(e.ax + (cx - e.ax) * g, e.ay + (cy - e.ay) * g, v * v * e.ax + 2 * v * g * cx + g * g * e.bx, v * v * e.ay + 2 * v * g * cy + g * g * e.by);
  }
  /* Рёбра батчами: группируем по (цвет, пунктир, толщина, альфа) и рисуем одним stroke на группу.
     e: {ax,ay,bx,by,k,color,alpha=.2,width=.8,dash=false}; hub-рёбра задавайте width до 1.4. */
  function drawEdges(ctx, edges, opts) {
    const additive = !opts || opts.additive !== false, ck = (opts && opts.colorKey) || "color", mul = opts && opts.mul != null ? opts.mul : 1;
    const wmul = (opts && opts.wmul) || 1, cap = (opts && opts.cap) || 1;
    const groups = new Map();
    for (const e of edges) {
      const al = Math.min(cap, Math.round((e.alpha == null ? 0.2 : e.alpha) * mul * 40) / 40), w = Math.round((e.width || 0.8) * wmul * 4) / 4;
      if (al < 0.02) continue;
      const key = `${e[ck]}|${e.dash ? 1 : 0}|${w}|${al}`;
      let g = groups.get(key);
      if (!g) groups.set(key, (g = { color: e[ck], dash: !!e.dash, w, al, list: [] }));
      g.list.push(e);
    }
    ctx.save();
    if (additive) ctx.globalCompositeOperation = "lighter";
    for (const g of groups.values()) {
      ctx.globalAlpha = g.al; ctx.strokeStyle = g.color; ctx.lineWidth = g.w; ctx.setLineDash(g.dash ? [3, 4] : []);
      ctx.beginPath();
      for (const e of g.list) tracePath(ctx, e);
      ctx.stroke();
    }
    ctx.restore();
  }
  // Подсветка ребра при наведении: белый пунктирный путь + плашка со значением в рамке
  function drawEdgeHighlight(ctx, e, text) {
    ctx.save();
    ctx.globalAlpha = 0.95; ctx.strokeStyle = T.fg; ctx.lineWidth = 1.3; ctx.setLineDash([4, 4]);
    ctx.beginPath(); tracePath(ctx, e); ctx.stroke(); ctx.setLineDash([]);
    if (text) {
      const [mx, my] = pointOn(e, 0.5);
      ctx.font = `500 10px ${MONO}`; ctx.textBaseline = "middle"; ctx.textAlign = "center";
      const w = ctx.measureText(text).width + 14, h = 17;
      ctx.fillStyle = T.bg; ctx.fillRect(mx - w / 2, my - h / 2, w, h);
      ctx.globalAlpha = 1; ctx.setLineDash([2, 2]); ctx.lineWidth = 1; ctx.strokeStyle = T.fg; ctx.strokeRect(mx - w / 2 + 0.5, my - h / 2 + 0.5, w - 1, h - 1);
      ctx.setLineDash([]); ctx.fillStyle = T.fg; ctx.fillText(text, mx, my + 0.5);
    }
    ctx.restore();
  }
  // Светящаяся частица, бегущая по ребру. u = доля пути 0..1
  // w = {dark, light}: веса тем (0…1) — при смене темы частица плавно перетекает из свечения в чёткую точку
  function drawParticle(ctx, e, u, size, w) {
    const [x, y] = pointOn(e, u), s = size || 3.2, wd = w ? w.dark : 1, wl = w ? w.light : 0;
    ctx.save();
    if (wd > 0.02) {
      ctx.globalCompositeOperation = "lighter";
      ctx.globalAlpha = 0.9 * wd; ctx.drawImage(glowSprite(e.color), x - s * 2.2, y - s * 2.2, s * 4.4, s * 4.4);
      ctx.globalAlpha = wd; ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.arc(x, y, s * 0.28, 0, TAU); ctx.fill();
    }
    if (wl > 0.02) {
      ctx.globalCompositeOperation = "source-over";
      ctx.globalAlpha = 0.85 * wl; ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.arc(x, y, s * 0.62, 0, TAU); ctx.fill();
      ctx.globalAlpha = wl; ctx.fillStyle = e.colorL || e.color; ctx.beginPath(); ctx.arc(x, y, s * 0.4, 0, TAU); ctx.fill();
    }
    ctx.restore();
  }

  // ---------- подписи ----------
  // items: [{text, x, y, r, prio}] — рисуются по убыванию prio; подпись, пересекающая уже поставленную, скрывается.
  function drawLabels(ctx, items, opts) {
    opts = opts || {};
    ctx.save();
    ctx.font = `400 ${opts.size || 10}px ${MONO}`; ctx.textBaseline = "middle"; ctx.textAlign = "left"; ctx.fillStyle = T.label;
    const placed = [], sorted = items.slice().sort((a, b) => (b.prio || 0) - (a.prio || 0));
    let shown = 0;
    for (const it of sorted) {
      if (opts.max && shown >= opts.max) break;
      const full = it.upper === false ? String(it.text) : String(it.text).toUpperCase();
      const txt = full.length > 34 ? full.slice(0, 33) + "…" : full;   // длинные имена обрезаются с многоточием, а не на полуслове
      const off = (it.r || 0) * 0.7 + 8, w = ctx.measureText(txt).width, x = it.x + off, y = it.y + off, pad = 2;
      const sub = it.sub ? String(it.sub).toUpperCase().slice(0, 40) : "";
      const sw = sub ? ctx.measureText(sub).width * 0.9 : 0;           // вторая строка: 9px, например вид связи
      const box = [x - pad, y - 6 - pad, x + Math.max(w, sw) + pad, y + 6 + (sub ? 12 : 0) + pad];
      let hit = false;
      if (opts.avoid) for (const a of opts.avoid) if (box[0] < a[2] && box[2] > a[0] && box[1] < a[3] && box[3] > a[1]) { hit = true; break; }
      if (!hit) for (const p of placed) if (box[0] < p[2] && box[2] > p[0] && box[1] < p[3] && box[3] > p[1]) { hit = true; break; }
      if (hit) continue;
      placed.push(box); shown++;
      ctx.globalAlpha = it.alpha == null ? 1 : it.alpha;
      if (T.haloA > 0.02) { ctx.save(); ctx.lineJoin = "round"; ctx.lineWidth = 3.4; ctx.strokeStyle = `rgba(255,255,255,${T.haloA})`; ctx.strokeText(txt, x, y); ctx.restore(); }   // светлая тема: подложка под текстом
      ctx.fillText(txt, x, y);
      if (sub) { ctx.save(); ctx.font = `400 9px ${MONO}`; if (T.haloA > 0.02) { ctx.lineJoin = "round"; ctx.lineWidth = 3; ctx.strokeStyle = `rgba(255,255,255,${T.haloA})`; ctx.strokeText(sub, x, y + 12); } ctx.fillStyle = T.sub; ctx.fillText(sub, x, y + 12); ctx.restore(); }
    }
    ctx.restore();
    return shown;
  }
  // Подпись при наведении: всегда рисуется, поверх остальных
  function drawHoverLabel(ctx, text, x, y, color) {
    ctx.save(); ctx.font = `500 10px ${MONO}`; ctx.textBaseline = "middle"; ctx.fillStyle = color || T.fg; ctx.globalAlpha = 1;
    if (T.haloA > 0.02) { ctx.lineJoin = "round"; ctx.lineWidth = 3.4; ctx.strokeStyle = `rgba(255,255,255,${T.haloA})`; ctx.strokeText(String(text).toUpperCase(), x + 8, y + 8); }
    ctx.fillText(String(text).toUpperCase(), x + 8, y + 8); ctx.restore();
  }

  // Стиль узла по роли и цвету типа (цвет из domain.json имеет приоритет над цветом по умолчанию)
  // Тёмная палитра → светлая: тот же оттенок, но тёмнее и насыщеннее, чтобы читался на светлом фоне.
  function toLight(hex) {
    const [r0, g0, b0] = rgbOf(hex).map((v) => v / 255), mx = Math.max(r0, g0, b0), mn = Math.min(r0, g0, b0), l0 = (mx + mn) / 2, d = mx - mn;
    let h = 0, s = d === 0 ? 0 : d / (1 - Math.abs(2 * l0 - 1));
    if (d) h = mx === r0 ? ((g0 - b0) / d + (g0 < b0 ? 6 : 0)) * 60 : mx === g0 ? ((b0 - r0) / d + 2) * 60 : ((r0 - g0) / d + 4) * 60;
    let l = l0 > 0.5 ? 0.62 - (l0 - 0.5) * 0.55 : l0 * 0.95;
    if (h >= 50 && h <= 72 && s > 0.8) { h = 46; l = 0.42; }   // жёлтый → янтарно-золотой
    s = Math.min(0.85, s + 0.05);
    const c = (1 - Math.abs(2 * l - 1)) * s, x = c * (1 - Math.abs(((h / 60) % 2) - 1)), m = l - c / 2;
    const [r, g, b] = h < 60 ? [c, x, 0] : h < 120 ? [x, c, 0] : h < 180 ? [0, c, x] : h < 240 ? [0, x, c] : h < 300 ? [x, 0, c] : [c, 0, x];
    return "#" + [r, g, b].map((v) => Math.round((v + m) * 255).toString(16).padStart(2, "0")).join("");
  }

  function styleFor(role, color) {
    const base = ROLES[role] || ROLES.main;
    return Object.assign({}, base, color ? { color } : {});
  }

  window.NodeStyle = { T, toLight, BG, MONO, ROLES, RANGE, styleFor, radiusFor, drawNode, drawEdges, drawEdgeHighlight, drawParticle, drawLabels,
    drawHoverLabel, glowSprite, pointOn, ctrl, rgbOf };
})();
