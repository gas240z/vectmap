// «Asteroid uçuşu»: mövzu dəyişəndə sağ-yuxarıdakı düymədən sol-aşağı küncə uçan meteor / günəş kometası.
// Əsas axını bloklamır: ayrıca yüngül üst-ekran canvas (#asteroid-fx-canvas) — nüvə, plazma quyruğu, 50 qığılcım və parlaq diaqonal dalğa.
// Mövzu (data-theme + qrafın yenidən çəkilməsi) asteroid ekranın ortasından keçəndə (~280 ms) dalğanın kölgəsində dəyişir.
// Sfera qovşaqları dalğa keçəndə işıq impulsu və cazibə ləpəsi alır. startViewTransition / clip-path istifadə olunmur (əsas thread donmasın).
import { S } from "./state.js";

export const DURATION = 650;            // ms
const LOCK = 650;                       // yalnız ikiqat klikdan qoruma
const SWITCH_AT = 280 / 650;            // mövzu dəyişmə anı
const rnd = (a, b) => a + Math.random() * (b - a);
const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));
const mix = (a, b, t) => a + (b - a) * t;
// yüngül sürətlənmə: p = 0.35t + 0.65t² (cubic-bezier-ə yaxın)
const move = (t) => 0.35 * t + 0.65 * t * t;

let busy = false;
export const isBusy = () => busy;

/** to: "dark" | "light"; (x0,y0) — düymənin mərkəzi; onSwitch — mövzunu dəyişən funksiya. */
export function createRun(to, x0, y0, onSwitch) {
  const light = to === "light";
  const W = innerWidth, H = innerHeight, dpr = Math.min(2, devicePixelRatio || 1);
  const cv = document.createElement("canvas");
  cv.id = "asteroid-fx-canvas"; cv.width = W * dpr; cv.height = H * dpr;
  document.body.appendChild(cv);
  const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0);
  const x1 = -60, y1 = H + 60;                       // sol-aşağı kündən bir az kənar
  const dx = x1 - x0, dy = y1 - y0, len = Math.hypot(dx, dy), d = [dx / len, dy / len], n = [-d[1], d[0]];
  const diag = Math.hypot(W, H) * 1.4;
  const sparks = [];
  let t0 = 0, raf = 0, last = 0, done = false, switched = false;

  const A = (t) => { const p = move(t); return [x0 + dx * p, y0 + dy * p]; };

  function emit(ax, ay, k) {
    for (let i = 0; i < k; i++) {
      const sp = rnd(30, 150), ang = rnd(-0.9, 0.9), bx = -d[0], by = -d[1];
      const vx = (bx * Math.cos(ang) - by * Math.sin(ang)) * sp + rnd(-20, 20), vy = (bx * Math.sin(ang) + by * Math.cos(ang)) * sp + rnd(-20, 20);
      sparks.push({ x: ax + rnd(-5, 5), y: ay + rnd(-5, 5), vx, vy, life: 0, max: rnd(0.35, 0.7), r: rnd(0.8, 2.4), h: Math.random() });
    }
    if (sparks.length > 50) sparks.splice(0, sparks.length - 50);
  }

  const pal = light
    ? { core: ["#ffffff", "#fff3b0", "#f5b301", "#4f46e5"], halo: "rgba(79,70,229,", tail: ["rgba(255,255,255,.95)", "rgba(250,204,21,.55)", "rgba(79,70,229,.0)"], spark: ["#f5b301", "#4f46e5", "#ffffff"] }
    : { core: ["#ffffff", "#ffd37a", "#a855f7", "#22d3ee"], halo: "rgba(168,85,247,", tail: ["rgba(255,196,110,.95)", "rgba(168,85,247,.55)", "rgba(34,211,238,0)"], spark: ["#ffd37a", "#a855f7", "#22d3ee", "#ffffff"] };

  function frame(now) {
    if (done) return;
    const t = clamp((now - t0) / DURATION), dt = Math.min(0.05, (now - last) / 1000 || 0.016); last = now;
    const p = move(t), [ax, ay] = A(t);
    if (!switched && t >= SWITCH_AT) { switched = true; onSwitch && onSwitch(); }
    S.ast = { x: ax, y: ay, t, light };
    emit(ax, ay, 4 + ((Math.random() * 2) | 0));
    g.clearRect(0, 0, W, H);
    // diaqonal işıq dalğası: aparıcı hissə asteroidlə gedir, intensivlik ortada (mövzu dəyişərkən) ən yüksəkdir
    const fl = Math.sin(Math.PI * clamp(t * 1.05)) ** 1.4;
    const wg = g.createLinearGradient(ax + d[0] * 90, ay + d[1] * 90, ax - d[0] * 520, ay - d[1] * 520);
    const wc = light ? "255,255,255" : "190,150,255";
    wg.addColorStop(0, `rgba(${wc},0)`); wg.addColorStop(0.12, `rgba(${wc},${0.8 * fl})`); wg.addColorStop(0.45, `rgba(${light ? "255,236,170" : "120,90,255"},${0.35 * fl})`); wg.addColorStop(1, `rgba(${wc},0)`);
    g.globalCompositeOperation = "source-over"; g.fillStyle = wg; g.fillRect(0, 0, W, H);
    g.globalCompositeOperation = light ? "source-over" : "lighter";
    // plazma / işıq quyruğu: ucu itiləşən qradiyentli üçbucaq
    const tl = 360 + 160 * p, tw = 26;
    const tx = ax - d[0] * tl, ty = ay - d[1] * tl;
    const gr = g.createLinearGradient(ax, ay, tx, ty);
    gr.addColorStop(0, pal.tail[0]); gr.addColorStop(0.35, pal.tail[1]); gr.addColorStop(1, pal.tail[2]);
    g.fillStyle = gr; g.beginPath();
    g.moveTo(ax + n[0] * tw, ay + n[1] * tw); g.quadraticCurveTo(ax - d[0] * tl * 0.5 + n[0] * tw * 0.7, ay - d[1] * tl * 0.5 + n[1] * tw * 0.7, tx, ty);
    g.quadraticCurveTo(ax - d[0] * tl * 0.5 - n[0] * tw * 0.7, ay - d[1] * tl * 0.5 - n[1] * tw * 0.7, ax - n[0] * tw, ay - n[1] * tw); g.closePath(); g.fill();
    // qığılcımlar
    for (let i = sparks.length - 1; i >= 0; i--) {
      const s = sparks[i]; s.life += dt;
      if (s.life >= s.max) { sparks.splice(i, 1); continue; }
      s.x += s.vx * dt; s.y += s.vy * dt; s.vx *= 0.97; s.vy *= 0.97;
      const u = 1 - s.life / s.max;
      g.globalAlpha = u * 0.9; g.fillStyle = pal.spark[(s.h * pal.spark.length) | 0];
      g.beginPath(); g.arc(s.x, s.y, s.r * (0.5 + u), 0, 6.283); g.fill();
    }
    g.globalAlpha = 1;
    // halo + nüvə
    const hr = 70 + 14 * Math.sin(now * 0.03);
    const hg = g.createRadialGradient(ax, ay, 0, ax, ay, hr);
    hg.addColorStop(0, pal.halo + (light ? "0.55)" : "0.7)")); hg.addColorStop(1, pal.halo + "0)");
    g.fillStyle = hg; g.beginPath(); g.arc(ax, ay, hr, 0, 6.283); g.fill();
    const cg = g.createRadialGradient(ax, ay, 0, ax, ay, 22);
    pal.core.forEach((c, i) => cg.addColorStop(i / (pal.core.length - 1), c));
    g.globalCompositeOperation = "source-over"; g.fillStyle = cg; g.beginPath(); g.arc(ax, ay, 20, 0, 6.283); g.fill();
    if (light) {                                      // gün işığı: kometanın ətrafında #F8FAFC parıltı
      g.globalCompositeOperation = "source-over";
      const lg = g.createRadialGradient(ax, ay, 10, ax, ay, 260); lg.addColorStop(0, "rgba(248,250,252,.55)"); lg.addColorStop(1, "rgba(248,250,252,0)");
      g.fillStyle = lg; g.beginPath(); g.arc(ax, ay, 260, 0, 6.283); g.fill();
    }
    if (t < 1) raf = requestAnimationFrame(frame); else stop();
  }

  function start() { t0 = last = performance.now(); raf = requestAnimationFrame(frame); }
  function stop() {
    if (done) return; done = true; cancelAnimationFrame(raf);
    S.ast = null; cv.remove();
  }
  busy = true; setTimeout(() => { busy = false; stop(); }, LOCK);
  return { start, stop };
}

/** Qovşaq reaksiyası: dalğa keçəndə cazibə ləpəsi (mövqe) və işıq impulsu (n.ast). project()-dən sonra çağırılır. */
export function apply(N, t) {
  const a = S.ast;
  if (!a) { if (S._astOn) { for (const n of N) n.ast = 0; S._astOn = false; } return; }
  S._astOn = true;
  const fade = Math.min(1, a.t * 8, (1 - a.t) * 6 + 0.2), R = 150, tt = t / 1000;
  for (const n of N) {
    const ex = n.sx - a.x, ey = n.sy - a.y, dd = Math.hypot(ex, ey) || 1;
    const s = Math.exp(-(((dd - R) / 95) ** 2)) * fade + Math.exp(-((dd / 60) ** 2)) * fade;
    n.ast = s > 0.03 ? s : 0;
    if (n.ast) { const w = 7 * s * Math.sin(dd * 0.09 - tt * 18); n.sx += (ex / dd) * w; n.sy += (ey / dd) * w; n.sr *= 1 + 0.45 * s; }
  }
}

/** Qovşaqlara işıq impulsu: yumşaq radial parıltı. */
export function glow(ctx, order) {
  const a = S.ast; if (!a) return;
  ctx.save(); ctx.globalCompositeOperation = a.light ? "source-over" : "lighter";
  for (const n of order) {
    if (!n.ast) continue;
    const r = Math.max(6, n.sr) * (1.8 + 1.6 * n.ast) + 4;
    const g = ctx.createRadialGradient(n.sx, n.sy, 0, n.sx, n.sy, r), c = a.light ? "79,70,229" : "190,160,255";
    g.addColorStop(0, `rgba(${c},${0.26 * n.ast})`); g.addColorStop(1, `rgba(${c},0)`);
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(n.sx, n.sy, r, 0, 6.283); ctx.fill();
  }
  ctx.restore();
}
