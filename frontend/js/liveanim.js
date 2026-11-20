// Canlı animasiyalar (yaranma, redaktə, əlaqə, silinmə): səhifəni yeniləmədən, Canvas 2D üzərində.
// render.js hər kadrda live.tick() (mövqelər), live.edge() (hər kənar) və live.draw() (halqalar, impulslar) çağırır.
import { S } from "./state.js";

const RM = matchMedia("(prefers-reduced-motion: reduce)").matches;
const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));
// yay (spring) əyrisi: sürətli qalxır, bir az aşır və yerinə oturur
export const spring = (u) => (u >= 1 ? 1 : u <= 0 ? 0 : 1 - Math.exp(-6.5 * u) * Math.cos(10.5 * u));
const ease = (u) => 1 - Math.pow(1 - clamp(u), 3);

const st = (S.live = S.live || { spawn: new Map(), dying: new Map(), flashes: [], pending: 0 });
const dur = (ms) => (RM ? 1 : ms);

/** Yeni qovşaqlar valideynin yerindən yay effekti ilə çıxır; valideynlə əlaqə kənarı 0→100% böyüyür və parlaq impuls keçir. */
export function spawn(nodes, { delay = 0, step = 90 } = {}) {
  const now = performance.now();
  nodes.forEach((n, i) => {
    const par = n.parent && S.byId.get(n.parent) ? S.byId.get(n.parent) : (n.nb[0] && n.nb[0].n) || null;
    const t0 = now + delay + i * step;
    st.spawn.set(n, { t0, dur: dur(900), par });
    n.is = 0; n.ia = 0;
    n.ie = 1;
    flash([n], { delay: delay + i * step + 520, rings: 2, color: n.style && n.style.color, kind: "sonar" });
    for (const o of n.nb) {                       // kənarlar: valideynin tərəfindən böyüyür
      const e = o.e;
      const from = par && (e.a === par || e.b === par) ? par : e.a === n ? e.b : e.a;
      e.lf = { t0, dur: dur(750), from, pulseT0: t0 + dur(650), pulseDur: dur(1100), loops: e.kind === "cross_lesson" ? 3 : 1 };
    }
  });
}

/** Yeni əlaqə (kənar): 0→100% böyüyür + parlaq impuls. */
export function growEdges(edges, { delay = 0, from = null } = {}) {
  const now = performance.now();
  edges.forEach((e, i) => {
    const t0 = now + delay + i * 120;
    e.lf = { t0, dur: dur(800), from: from || e.a, pulseT0: t0 + dur(700), pulseDur: dur(1200), loops: e.kind === "cross_lesson" ? 3 : 1 };
  });
}

/** İşıq dalğası: redaktə olunan qovşaq və uşaqları ardıcıl parlayır. */
export function flash(nodes, { delay = 0, rings = 1, color = null, kind = "wave", dur: d = 1000 } = {}) {
  const now = performance.now();
  nodes.forEach((n, i) => st.flashes.push({ n, t0: now + delay + i * 110, dur: dur(d), rings, color, kind }));
}

/** Silinmə: kiçilir, sönür; sonra qonşular yumşaq yerini dəyişir. cb — animasiya bitəndə çağırılır. */
export function dissolve(nodes, cb) {
  const now = performance.now(), set = new Set(nodes);
  nodes.forEach((n) => { st.dying.set(n, { t0: now, dur: dur(750) }); flash([n], { kind: "implode", dur: 700 }); });
  for (const e of S.E) if (set.has(e.a) || set.has(e.b)) e.lf = { t0: now, dur: dur(600), die: true, from: set.has(e.a) ? e.b : e.a };
  setTimeout(() => cb && cb(), dur(820));
}

/** Silinmiş qovşaqların animasiya vəziyyətini təmizləyir. */
export function forget(nodes) {
  const set = new Set(nodes);
  for (const n of nodes) { st.dying.delete(n); st.spawn.delete(n); }
  st.flashes = st.flashes.filter((f) => !set.has(f.n));
}

export const busy = () => st.spawn.size > 0 || st.dying.size > 0 || st.flashes.length > 0;

/** Mövqelər və ölçü/şəffaflıq vurğuları — layout hesablandıqdan sonra, project()-dən əvvəl. */
export function tick(now) {
  for (const [n, s] of st.spawn) {
    const u = (now - s.t0) / s.dur;
    if (u < 0) { n.is = 0; n.ia = 0; if (s.par) { n.x = s.par.x; n.y = s.par.y; n.z = s.par.z; } continue; }
    if (u >= 1) { n.is = 1; n.ia = 1; st.spawn.delete(n); continue; }
    const k = spring(u);
    if (s.par) { n.x = s.par.x + (n.x - s.par.x) * k; n.y = s.par.y + (n.y - s.par.y) * k; n.z = s.par.z + (n.z - s.par.z) * k; }
    n.is = clamp(k, 0, 1.25); n.ia = clamp(u * 3.5);
  }
  for (const [n, s] of st.dying) {
    const u = clamp((now - s.t0) / s.dur);
    n.is = Math.pow(1 - u, 2); n.ia = 1 - ease(u);
  }
}

/** Kənar animasiyası: böyümə, parıltı, sönmə. false qaytarsa kənar çəkilmir. */
export function edge(e, now) {
  const f = e.lf; if (!f) return true;
  const u = (now - f.t0) / f.dur;
  if (u < 0) { e.alpha = 0; return false; }
  const grow = f.die ? 1 - ease(u) : ease(u);
  if (u >= 1 && !f.die && now > f.pulseT0 + f.pulseDur * f.loops) { e.lf = null; return true; }
  if (f.die && u >= 1) return false;
  if (grow < 1 || f.die) {
    // valideynin (f.from) tərəfi sabit, uzaq ucu hərəkət edir
    if (e.a === f.from) { e.bx = e.ax + (e.bx - e.ax) * grow; e.by = e.ay + (e.by - e.ay) * grow; }
    else { e.ax = e.bx + (e.ax - e.bx) * grow; e.ay = e.by + (e.ay - e.by) * grow; }
  }
  if (f.die) e.alpha *= 1 - ease(u);
  else { const glow = clamp(1 - (now - f.t0) / (f.dur * 2.4)); e.alpha = Math.max(e.alpha, 0.35 + 0.6 * glow); e.width = Math.max(e.width, 1.1 + 1.2 * glow); }
  return true;
}

/** Halqalar, işıq dalğası və kənar boyunca parlaq impulslar. */
export function draw(ctx, now, { ns, drawTrail, vis, wd, wl, L }) {
  // kənar impulsları
  for (const e of vis) {
    const f = e.lf; if (!f || f.die) continue;
    const pu = (now - f.pulseT0) / f.pulseDur;
    if (pu < 0 || pu >= f.loops) continue;
    let u = pu % 1; if (f.from === e.b) u = 1 - u;
    drawTrail(ctx, ns.pointOn, e, u, 4.6, wd);
    ns.drawParticle(ctx, e, u, 6.2, { dark: wd, light: wl });
  }
  // halqalar / dalğa
  const keep = [];
  for (const f of st.flashes) {
    const u = (now - f.t0) / f.dur;
    if (u < 0) { keep.push(f); continue; }
    if (u >= 1) continue;
    keep.push(f);
    const n = f.n; if (!n || n.sx == null) continue;
    const base = Math.max(6, n.sr || 6), col = f.color || (n.style && n.style.color) || S.acc || "#f5f500";
    ctx.save(); ctx.lineWidth = 1.6; ctx.strokeStyle = col; ctx.fillStyle = col;
    if (f.kind === "implode") {                       // dağılan: halqa içə doğru yığılır
      ctx.globalAlpha = 0.7 * (1 - u); ctx.beginPath(); ctx.arc(n.sx, n.sy, base * (3 - 2.4 * ease(u)), 0, 6.283); ctx.stroke();
    } else {
      const R = f.rings || 1;
      for (let r = 0; r < R; r++) {
        const v = clamp(u * (1 + 0.35 * (R - 1)) - r * 0.28);
        if (v <= 0 || v >= 1) continue;
        ctx.globalAlpha = 0.85 * (1 - v); ctx.lineWidth = 2.2 * (1 - v) + 0.6;
        ctx.beginPath(); ctx.arc(n.sx, n.sy, base * (1.2 + 4.8 * ease(v)), 0, 6.283); ctx.stroke();
      }
      if (f.kind === "wave" || f.kind === "sonar") {  // yumşaq parıltı
        const g = ctx.createRadialGradient(n.sx, n.sy, 0, n.sx, n.sy, base * 3.4);
        g.addColorStop(0, col); g.addColorStop(1, "rgba(0,0,0,0)");
        ctx.globalAlpha = 0.38 * (1 - u) * (1 - u); ctx.fillStyle = g; ctx.beginPath(); ctx.arc(n.sx, n.sy, base * 3.4, 0, 6.283); ctx.fill();
      }
    }
    ctx.restore();
  }
  st.flashes = keep;
}

export const live = { forget, spawn, growEdges, flash, dissolve, tick, edge, draw, busy, spring };
