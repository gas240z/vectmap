// Orbit Visual Studio: сворачиваемая стеклянная панель настройки орбиты в реальном времени. Видна только в режиме «orbit».
// Ползунки геометрии (радиус, наклон, группировка) пересчитывают раскладку с плавным доездом; остальные читаются render.js на каждом кадре.
import { S, $, esc } from "./state.js";
import { initOrbitState, saveOrbitState, relayoutOrbit, RING_MODES, DEFAULTS } from "./orbit.js";
import { THEMES, PRESETS, orbitFx } from "./orbitfx.js";

// [ключ, подпись, min, max, step, нужен ли пересчёт раскладки, формат значения]
const SLIDERS = [
  ["radius", "Radius", 0.6, 1.9, 0.01, true, (v) => "×" + v.toFixed(2)],
  ["tilt", "Maililik", 0, 2, 0.01, true, (v) => "×" + v.toFixed(2)],
  ["pitch", "Sistemin meyli", -1, 1, 0.01, true, (v) => Math.round((v * 180) / Math.PI) + "°"],
  ["trackAlpha", "Orbitlərin şəffaflığı", 0, 2.5, 0.01, false, (v) => Math.round(v * 100) + "%"],
  ["speed", "Sürət", 0, 3, 0.01, false, (v) => "×" + v.toFixed(2)],
  ["edgeW", "Əlaqələrin qalınlığı", 0.2, 3, 0.01, false, (v) => "×" + v.toFixed(2)],
  ["curvature", "Əlaqələrin əyriliyi", 0, 3, 0.01, false, (v) => "×" + v.toFixed(2)],
  ["glow", "Parıltı", 0, 3, 0.01, false, (v) => Math.round(v * 100) + "%"],
];
const CURVES = { straight: "Düz", bezier: "Bezye", arc: "Orbital qövslər" };

let root = null, collapsed = false;

function build() {
  const P = initOrbitState();
  root = document.createElement("div");
  root.id = "vstudio"; root.className = "glass";
  root.innerHTML = `
    <div class="gh m" data-fold><span>🎨 Orbit görünüşü</span><span class="chev">▾</span></div>
    <div class="gb">
      <div class="vs-presets">${Object.entries(THEMES).map(([k, t]) => `<button data-p="${k}" title="${esc(t.blurb)}">${esc(t.label)}</button>`).join("")}</div>
      <div class="vs-blurb dim" id="vs-blurb"></div>
      <div class="vs-lab m dim">Halqalar üzrə</div>
      <div class="vs-seg" data-seg="ringMode">${Object.entries(RING_MODES).map(([k, l]) => `<button data-v="${k}">${esc(l)}</button>`).join("")}</div>
      ${SLIDERS.map(([k, l, a, b, s]) => `<label class="vs-row"><span>${esc(l)}</span><output data-o="${k}"></output><input type="range" data-k="${k}" min="${a}" max="${b}" step="${s}"></label>`).join("")}
      <div class="vs-lab m dim">Əlaqələrin forması</div>
      <div class="vs-seg" data-seg="curve">${Object.entries(CURVES).map(([k, l]) => `<button data-v="${k}">${esc(l)}</button>`).join("")}</div>
      <label class="vs-chk"><input type="checkbox" data-chk="pauseOnHover"> Qovşağın üstünə gələndə dayan</label>
      <div class="vs-foot"><button data-reset>Sıfırla</button></div>
    </div>`;
  document.body.appendChild(root);

  root.querySelector("[data-fold]").onclick = () => { collapsed = !collapsed; root.classList.toggle("fold", collapsed); };
  root.querySelector(".vs-presets").onclick = (e) => {
    const p = e.target.closest("[data-p]"); if (!p) return;
    orbitFx.setPreset(p.dataset.p); sync(); saveOrbitState(); relayoutOrbit(true);
  };
  root.querySelectorAll("[data-seg]").forEach((seg) => (seg.onclick = (e) => {
    const b = e.target.closest("[data-v]"); if (!b) return;
    const key = seg.dataset.seg; P[key] = b.dataset.v; sync(); saveOrbitState();
    if (key === "ringMode") relayoutOrbit(true);
  }));
  root.querySelectorAll("input[type=range]").forEach((inp) => (inp.oninput = () => {
    const spec = SLIDERS.find((s) => s[0] === inp.dataset.k); P[spec[0]] = +inp.value;
    root.querySelector(`[data-o="${spec[0]}"]`).textContent = spec[6](P[spec[0]]);
    saveOrbitState(); if (spec[5]) relayoutOrbit();
  }));
  root.querySelector("[data-chk]").onchange = (e) => { P.pauseOnHover = e.target.checked; saveOrbitState(); };
  root.querySelector("[data-reset]").onclick = () => { Object.assign(P, DEFAULTS, PRESETS.cosmic); sync(); saveOrbitState(); relayoutOrbit(true); };
  sync();
}

function sync() {
  const P = initOrbitState();
  root.querySelectorAll("[data-p]").forEach((b) => b.classList.toggle("on", b.dataset.p === P.preset));
  $("#vs-blurb").textContent = (THEMES[P.preset] || THEMES.cosmic).blurb;
  root.querySelectorAll("[data-seg]").forEach((seg) => seg.querySelectorAll("[data-v]").forEach((b) => b.classList.toggle("on", b.dataset.v === P[seg.dataset.seg])));
  for (const [k, , , , , , f] of SLIDERS) {
    root.querySelector(`[data-k="${k}"]`).value = P[k];
    root.querySelector(`[data-o="${k}"]`).textContent = f(P[k]);
  }
  root.querySelector("[data-chk]").checked = !!P.pauseOnHover;
}

let hidden = false, prevMode = null;
function visibility() {
  if (!root) return;
  if (S.mode === "orbit" && prevMode !== "orbit") hidden = false;      // при входе в орбиту пульт показывается сам
  prevMode = S.mode;
  root.classList.toggle("show", S.mode === "orbit" && !hidden);
}
/** Кнопка «🎨 Вид орбит»: показать/спрятать пульт (в режиме orbit). */
export function toggleStudio(on) { hidden = !on; if (root) root.classList.toggle("show", S.mode === "orbit" && !hidden); }

export function initOrbitStudio() {
  if (root) return;
  initOrbitState(); build(); visibility();
  // setMode пишет «<режим> · <узел>» в #md — следим за ним, чтобы показывать панель только в орбите
  const md = $("#md");
  if (md) new MutationObserver(visibility).observe(md, { childList: true, characterData: true, subtree: true });
}
