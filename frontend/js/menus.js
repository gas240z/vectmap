// Содержимое контекстных меню: узел, пустое место (вид), выделенная группа (лассо).
import { S, $ } from "./state.js";
import { setMode, MODES } from "./graph.js";
import { resetView } from "./render.js";
import { openMenu } from "./menu.js";
import { toggleTheme } from "./theme.js";

const pl = (n, a, b, c) => { const m = n % 100, d = n % 10; return m > 10 && m < 15 ? c : d === 1 ? a : d > 1 && d < 5 ? b : c; };

// ----- действия -----
function setRel(nodes) {
  if (S.sel) S.hooks.back();                              // «связи» без карточки: снимаем выбор, показываем окружение
  const c = new Set(nodes), all = new Set(nodes);
  for (const n of nodes) for (const o of n.nb) all.add(o.n);
  S.relFocus = { c, all };
}
function isolate(nodes, withNeighbors) {
  const set = new Set(nodes);
  if (withNeighbors) for (const n of nodes) for (const o of n.nb) set.add(o.n);
  S.iso = set; S.relFocus = null;
}
function hide(nodes) {
  for (const n of nodes) { S.hidden.add(n); if (S.hov === n) S.hov = null; if (S.sel === n) S.hooks.back(); }
  if (S.lasso) S.hooks.clearLasso();
  $("#tip").style.display = "none";
}
function pin(nodes, on) {
  for (const n of nodes) n.pin = on ? [n.tx, n.ty, n.tz] : null;
  if (!on) setMode(S.mode, true);                          // открепённые возвращаются на место раскладки режима
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); return; } catch (_) { /* fallback ниже */ }
  try {
    const ta = document.createElement("textarea"); ta.value = text; ta.style.cssText = "position:fixed;opacity:0";
    document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove();
  } catch (_) { /* буфер недоступен */ }
}

// ----- меню -----
const nodeMenu = (n) => [
  { title: n.name },
  { label: "Kartı aç", action: () => S.hooks.pick(n) },
  { label: "Əlaqələri göstər", hint: n.deg + "", action: () => setRel([n]) },
  { label: "İzolyasiya et", hint: "qovşaq və qonşular", action: () => isolate([n], true) },
  { label: n.pin ? "Sabitləməni burax" : "Sabitlə", action: () => pin([n], !n.pin) },
  { label: "Qovşağı gizlət", action: () => hide([n]) },
  { label: "Əlaqəli qeyd əlavə et", action: () => { S.addLink = n; S.hooks.setView("add"); } },
  { label: "Qeydi sil…", action: () => S.hooks.removeEntity(n) },
  { sep: true },
  { label: "ID-ni kopyala", hint: "#" + n.id, action: () => copy(String(n.id)) },
];

const groupMenu = (nodes) => {
  const allPinned = nodes.every((n) => n.pin);
  return [
    { title: `Qrup · ${nodes.length} qovşaq` },
    { label: "Qrupu izolyasiya et", action: () => isolate(nodes, false) },
    { label: allPinned ? "Hamısının sabitini burax" : "Hamısını sabitlə", action: () => pin(nodes, !allPinned) },
    { label: "Qrupu gizlət", action: () => hide(nodes) },
    { label: "Qrupun əlaqələrini göstər", action: () => setRel(nodes) },
  ];
};

const viewMenu = () => {
  const nh = S.hidden.size, names = S.names !== "off";
  return [
    { label: "Görünüşü sıfırla", hint: "R", action: resetView },
    { label: "Gizlənənlərin hamısını göstər", hint: nh ? nh + "" : "", disabled: !nh && !S.iso, action: () => { S.hidden.clear(); S.iso = null; } },
    ...(S.iso ? [{ label: "İzolyasiyanı ləğv et", hint: S.iso.size + "", action: () => { S.iso = null; } }] : []),
    ...(S.relFocus ? [{ label: "Əlaqə işıqlandırmasını sıfırla", action: () => { S.relFocus = null; } }] : []),
    { label: "Adlar", value: names ? "AÇIQ" : "BAĞLI", on: names, action: () => S.hooks.setNames(names ? "off" : "key") },
    { label: "Avto-fırlanma", value: S.auto ? "AÇIQ" : "BAĞLI", on: S.auto, action: () => S.hooks.setAuto(!S.auto) },
    { label: "Mövzu", value: S.theme.mode === "light" ? "İŞIQLI" : "QARANLIQ", action: toggleTheme },
    { label: "Rejim", sub: MODES.map((m) => ({ label: m, value: m === S.mode ? "●" : "", on: m === S.mode, action: () => setMode(m) })) },
  ];
};

// kind: "node" | "view" | "group"; payload: узел или массив узлов
export function openContextMenu(kind, x, y, payload) {
  openMenu(x, y, kind === "node" ? nodeMenu(payload) : kind === "group" ? groupMenu(payload) : viewMenu());
}
