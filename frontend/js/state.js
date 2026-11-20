// Общее состояние карты. Модули читают и меняют один объект S.
export const $ = (s) => document.querySelector(s);
export const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// Müəllim rejimi (defolt) / tələbə rejimi: ?mode=student və ya window.VECTMAP_READONLY = true
export const READONLY = !!(window.VECTMAP_READONLY || new URLSearchParams(location.search).get("mode") === "student");
if (READONLY) document.documentElement.classList.add("student");

export const IDENTITY = [1, 0, 0, 0, 1, 0, 0, 0, 1];

export const S = {
  meta: null, stats: null,
  T: {}, K: {}, TY: [],            // типы и виды связей из /api/meta
  N: [], E: [], byId: new Map(), byT: {},
  hub: null, rank: [], maxDeg: 1, giants: [], inactiveStyle: null,
  hoverEdge: null,                 // ребро под курсором (подсветка + плашка)
  // Камера. Вращение — yaw/pitch вокруг центра сферы (pitch ±85°), R — матрица, считается каждый кадр.
  // Сдвиг (pwx, pwy) измеряется в «мировых» единицах: на экране это pw·k пикселей.
  // В режиме ОБЗОР сдвиг принудительно равен 0, он разрешён только при k ≥ ZOOM_PAN_MIN (panMode).
  cam: { k: 0.6, tk: 0.6, pwx: 0, pwy: 0, vx: 0, vy: 0, fx: 0, fy: 0, panMode: false, ret: null, tw: null },
  rot: { yaw: 0, pitch: 0, vyaw: 0, vpitch: 0, tw: null },
  R: [...IDENTITY], autoGain: 0, cloudR: 430,
  auto: true, lastTouch: 0, rotating: false, panning: false,
  W: 0, H: 0, dpr: 1, ctx: null, cv: null, tm: 0,
  mode: "network", sel: null, hov: null, hl: null, names: "off",
  smode: "semantic",               // semantic | assoc
  query: "", results: [], hits: null, pathEdges: null,
  lasso: null, lassoPts: null, sim: null,   // выделенная группа, контур лассо, «похожее»
  orbT: 0, orbSpeed: 1, orbRings: null,   // орбита: время вращения «планет», его скорость, линии орбит
  trans: null,                     // {t0, dur}: идёт плавный переход между раскладками
  ring1: null, ring2: null,        // орбита: связи выбранного узла и связи его связей
  course: { month: null, ltype: null, level: "all" },   // фильтры левой панели (Notion)
  hidden: new Set(),               // скрытые узлы (меню ПКМ)
  iso: null,                       // изолированная группа: видны только её узлы
  relFocus: null,                  // {c: Set центров, all: центры + соседи} — «показать связи» без карточки
  detail: null,
  view: null,                      // правая панель без выбора: null (обзор) | "index" | "about" | "add"
  theme: { mode: "dark", L: 0, from: 0, to: 0, t0: 0, dur: 700 },   // L: 0 — тёмная … 1 — светлая (плавно)
  hooks: {
    pick() {}, back() {}, lasso() {}, clearLasso() {}, clearSearch() {},
    menu() {}, closeMenu() {}, emptyClick() {},
  },
};

// узел виден: не скрыт и входит в изолированную группу (если она задана)
export const visible = (n) => !S.hidden.has(n) && (!S.iso || S.iso.has(n)) && courseOk(n);

// фильтр курса: месяц / тип урока / только главные темы
export function courseOk(n) {
  const c = S.course;
  if (!c) return true;
  if (c.level === "main" && n.lvl && n.lvl !== "main") return false;
  if (c.month && n.month && n.month !== c.month) return false;
  if (c.ltype && n.ltype && n.ltype !== c.ltype) return false;
  return true;
}

// светлый вариант цвета (кэш) и CSS-переменные для цветов типов: см. .tc/.tbg/.tbd в app.css
const _lc = new Map();
// «Dəyişənlər» == «deyisenler»: та же нормализация, что на бэкенде (textutil.fold), 1 символ → 1 символ, поэтому индексы совпадают
const _AZF = { "ə": "e", "Ə": "e", "ı": "i", "İ": "i", "I": "i", "ö": "o", "Ö": "o", "ü": "u", "Ü": "u", "ğ": "g", "Ğ": "g", "ş": "s", "Ş": "s", "ç": "c", "Ç": "c", "ё": "е", "Ё": "е" };
export const fold = (s) => String(s || "").replace(/[əƏıİIöÖüÜğĞşŞçÇёЁ]/g, (c) => _AZF[c]).toLowerCase();
/** выделяет совпавшую часть названия: <b>Pyt</b>hon-a Giriş (без учёта регистра и диакритики) */
export function hl(text, q) {
  const t = String(text || ""), f = fold(t), qs = fold(q).split(/\s+/).filter((x) => x.length >= 2);
  if (!qs.length || f.length !== t.length) return esc(t);
  const mark = new Array(t.length).fill(false);
  for (const w of qs) { let i = f.indexOf(w); while (i >= 0) { for (let k = i; k < i + w.length; k++) mark[k] = true; i = f.indexOf(w, i + w.length); } }
  let out = "", open = false;
  for (let i = 0; i < t.length; i++) {
    if (mark[i] && !open) { out += "<b>"; open = true; } else if (!mark[i] && open) { out += "</b>"; open = false; }
    out += esc(t[i]);
  }
  return out + (open ? "</b>" : "");
}
export const lightOf = (c) => { let v = _lc.get(c); if (!v) _lc.set(c, (v = window.NodeStyle.toLight(c))); return v; };
export const tv = (c) => `--td:${c};--tl:${lightOf(c)}`;

// «Mövzu» qrupları: ayın daxilindəki dərslərdən alınır (əsas qovşaqların theme sahəsi)
export const NO_THEME = "Mövzusuz";
export function monthThemes(month) {
  const m = new Map();
  for (const n of S.N) if (n.lvl === "main" && (!month || n.month === month)) { const t = n.theme || ""; if (t) m.set(t, (m.get(t) || 0) + 1); }
  return [...m.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([t]) => t);
}
