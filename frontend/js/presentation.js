// 🖥️ Təqdimat rejimi: proyektor üçün tam ekran sfera, yan panellər gizlənir; qovşağa klik → altda yığcam lövhə.
import { S, $, esc } from "./state.js";

const BODY = document.body;
export const isPresenting = () => BODY.classList.contains("presentation-mode");

function lessonOf(n) { let p = n, k = 0; while (p && p.lvl && p.lvl !== "main" && p.parent && k++ < 6) p = S.byId.get(p.parent); return p && p.lvl === "main" ? p : null; }
const lessonTag = (m) => (m.num != null ? `#${m.num} Lesson` : (m.label || m.name).slice(0, 16));

function crossLinks(n) {
  const d = S.detail && S.detail.id === n.id ? S.detail : null;
  if (d) return d.neighbors.filter((o) => o.kind === "cross_lesson").map((o) => ({ id: o.id, name: o.name, reason: o.reason || "" }));
  return n.nb.filter((o) => o.e && o.e.kind === "cross_lesson").map((o) => ({ id: o.n.id, name: o.n.name, reason: o.e.reason || "" }));
}

/** sağ kartın yenilənməsi ilə birlikdə çağırılır (panels.render) */
export function presUpdate() {
  let box = $("#pres-card");
  const n = S.sel;
  if (!isPresenting() || !n) { if (box) box.classList.remove("show"); return; }
  if (!box) { box = document.createElement("div"); box.id = "pres-card"; document.body.appendChild(box); }
  const m = lessonOf(n), yt = (n.yt || (m && m.yt)) || "";
  const links = crossLinks(n);
  box.innerHTML = `<button class="pc-x" title="Bağla">×</button>
    <div class="pc-h"><span class="m pc-tag">${m && m !== n ? esc(lessonTag(m)) + " → " : ""}${esc(n.lvl === "main" ? "Dərs" : n.lvl === "sub" ? "Alt mövzu" : n.lvl === "branch" ? "Budaq" : n.lvl === "note" ? "Qeyd" : "Qovşaq")}</span>
      <b class="pc-t">${esc(n.name)}</b>${yt ? `<a class="pc-yt" href="${esc(yt)}" target="_blank" rel="noopener">▶ YouTube</a>` : ""}</div>
    ${links.length ? `<div class="pc-l">${links.map((l) => `<div class="pc-r" data-id="${l.id}"><span class="m pc-n">↔ ${esc(l.name)}</span>${l.reason ? `<span class="pc-w">${esc(l.reason)}</span>` : ""}</div>`).join("")}</div>`
      : `<div class="pc-none m">Digər dərslərlə əlaqə yoxdur</div>`}`;
  box.classList.add("show");
  box.querySelector(".pc-x").onclick = () => S.hooks.back();
  box.querySelectorAll(".pc-r").forEach((r) => (r.onclick = () => { const o = S.byId.get(+r.dataset.id); if (o) S.hooks.pick(o); }));
}

export function setPresentation(on) {
  if (on === isPresenting()) return;
  BODY.classList.toggle("presentation-mode", on);
  const b = $("#pres"); if (b) b.classList.toggle("on", on);
  if (on) {
    BODY.classList.remove("chat-open");
    const dock = $("#adock"); if (dock) dock.classList.remove("show");
    try { if (!document.fullscreenElement && document.documentElement.requestFullscreen) document.documentElement.requestFullscreen().catch(() => {}); } catch (_) { /* tam ekran dəstəklənmir */ }
  } else {
    try { if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(() => {}); } catch (_) { /* heç nə */ }
    const box = $("#pres-card"); if (box) box.classList.remove("show");
  }
  S._tL = null;                                   // canvas rəngləri yenidən hesablanır
  S.hooks.pres && S.hooks.pres(on);
}

S.hooks.presUpdate = presUpdate;

export function initPresentation() {
  const nav = $("#nav");
  if (nav && !$("#pres")) {
    const b = document.createElement("span"); b.id = "pres"; b.title = "Təqdimat rejimi (proyektor üçün)"; b.textContent = "🖥️ Təqdimat";
    const th = $("#theme"); nav.insertBefore(b, th || null);
  }
  $("#pres").onclick = () => setPresentation(!isPresenting());
  if (!$("#pres-exit")) {
    const x = document.createElement("button"); x.id = "pres-exit"; x.className = "m"; x.textContent = "✕ Təqdimatdan çıx (Esc)";
    x.onclick = () => setPresentation(false); document.body.appendChild(x);
  }
  // Esc: capture fazasında — əsas Esc idarəsindən (seçimi sıfırlayır) əvvəl işləyir və rejimdən çıxarır
  addEventListener("keydown", (e) => {
    if (e.key === "Escape" && isPresenting()) { e.stopImmediatePropagation(); e.preventDefault(); setPresentation(false); }
  }, true);
  document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement && isPresenting() && S._presFs) setPresentation(false); S._presFs = !!document.fullscreenElement; });
}
