// Ümumi hərəkət idarəsi: bütün orbitlərin / animasiyaların sürət şkalası (0…3×) və ayrıca «Dayandır» düyməsi.
// Dəyər S.motion-da saxlanır; render.js hər kadrda motionFactor()-u animasiya saatına vurur (kamera / siçan idarəsinə toxunmur).
import { S, $ } from "./state.js";

const KEY = "vm-motion";
S.motion = { speed: 1, paused: false };
try { Object.assign(S.motion, JSON.parse(localStorage.getItem(KEY) || "{}")); } catch (_) { /* private mode */ }
S.motion.speed = Math.min(3, Math.max(0, +S.motion.speed || 0)); S.motion.paused = !!S.motion.paused;

export const motionFactor = () => (S.motion.paused ? 0 : S.motion.speed);
const save = () => { try { localStorage.setItem(KEY, JSON.stringify(S.motion)); } catch (_) { /* ignore */ } };

export function initMotion() {
  if ($("#motion")) return;
  const m = document.createElement("div");
  m.id = "motion";
  m.innerHTML = `<button id="mo-btn" title="Bütün hərəkəti dayandır / davam etdir"></button>
    <div class="mo-c"><div class="mo-h"><span>Hərəkət sürəti</span><output id="mo-o"></output></div>
    <input id="mo-r" type="range" min="0" max="3" step="0.05" title="Orbitlərin və animasiyaların sürəti"></div>`;
  document.body.appendChild(m);
  const btn = $("#mo-btn"), rng = $("#mo-r"), out = $("#mo-o");
  const sync = () => {
    btn.textContent = S.motion.paused ? "▶" : "⏸"; btn.classList.toggle("on", S.motion.paused);
    rng.value = S.motion.speed; out.textContent = S.motion.paused ? "dayanıb" : "×" + S.motion.speed.toFixed(2);
    m.classList.toggle("paused", S.motion.paused);
  };
  btn.onclick = () => { S.motion.paused = !S.motion.paused; save(); sync(); };
  rng.oninput = () => { S.motion.speed = +rng.value; if (S.motion.paused && S.motion.speed > 0) S.motion.paused = false; save(); sync(); };
  sync();
  const z = $("#zoom");
  if (z) { const f = () => m.classList.toggle("pre", z.classList.contains("pre")); f(); new MutationObserver(f).observe(z, { attributes: true, attributeFilter: ["class"] }); }
}
