// Тёмная / светлая тема с плавным переходом.
// CSS: data-theme на <html> + переменные @property (app.css) анимируются сами за 0.7 с.
// Canvas: S.theme.L (0…1) анимируется в render.js теми же 700 мс и easeInOutCubic (как cubic-bezier(.65,0,.35,1)).
import { S, $ } from "./state.js";
import { createRun, isBusy } from "./asteroid.js";

const KEY = "vm-theme";
const RM = matchMedia("(prefers-reduced-motion: reduce)").matches;

function label() { const b = $("#theme"); if (b) b.textContent = S.theme.mode === "light" ? "◐ İşıqlı" : "◐ Qaranlıq"; }

export function setTheme(mode, animate = true) {
  const th = S.theme, to = mode === "light" ? 1 : 0;
  th.mode = mode;
  document.documentElement.dataset.theme = mode;
  const meta = document.querySelector('meta[name="theme-color"]'); if (meta) meta.content = mode === "light" ? "#F8FAFC" : "#050506";
  try { localStorage.setItem(KEY, mode); } catch (_) { /* хранилище недоступно — тема просто не запомнится */ }
  if (animate && !RM) { th.from = th.L; th.to = to; th.t0 = performance.now(); }
  else { th.L = th.from = th.to = to; th.t0 = 0; }
  label();
}

export function toggleTheme() {
  if (isBusy()) return;                                   // yalnız ikiqat klikdan qoruma (650 ms)
  const mode = S.theme.mode === "light" ? "dark" : "light";
  if (RM) return setTheme(mode, false);
  const b = $("#theme"), r = b ? b.getBoundingClientRect() : { left: innerWidth - 60, top: 20, width: 0, height: 0 };
  // asteroid ayrıca canvas-da uçur; mövzu ortadan keçəndə (~280 ms) dalğanın kölgəsində dəyişir — əsas render bloklanmır
  createRun(mode, r.left + r.width / 2, r.top + r.height / 2, () => setTheme(mode, true)).start();
}

// при старте: тема уже выставлена ранним скриптом в <head> (без вспышки); здесь только синхронизируем состояние
export function initTheme() {
  const cur = document.documentElement.dataset.theme === "light" ? "light" : "dark";
  setTheme(cur, false);
  const b = $("#theme"); if (b) b.onclick = toggleTheme;
}
