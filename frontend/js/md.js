// Лёгкий Markdown для чата: заголовки, списки, таблицы, цитаты, блоки кода с подсветкой, **жирный**, *курсив*, `код`, ссылки,
// формулы $…$ / $$…$$ (без внешних библиотек — работает офлайн) и кликабельные чипы узлов графа [🎯 Название].
// Всё экранируется до разметки, поэтому текст модели не может внедрить HTML.
import { S, esc, tv } from "./state.js";

// ---------- формулы: LaTeX-подмножество → юникод + sup/sub ----------
const GREEK = { alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ε", varepsilon: "ε", zeta: "ζ", eta: "η", theta: "θ", lambda: "λ", mu: "μ", nu: "ν", pi: "π", rho: "ρ",
  sigma: "σ", tau: "τ", phi: "φ", varphi: "φ", chi: "χ", psi: "ψ", omega: "ω", Gamma: "Γ", Delta: "Δ", Theta: "Θ", Lambda: "Λ", Pi: "Π", Sigma: "Σ", Phi: "Φ", Psi: "Ψ", Omega: "Ω",
  nabla: "∇", partial: "∂", sum: "∑", prod: "∏", int: "∫", infty: "∞", cdot: "·", times: "×", pm: "±", leq: "≤", geq: "≥", neq: "≠", approx: "≈", to: "→", rightarrow: "→",
  leftarrow: "←", in: "∈", forall: "∀", exists: "∃", sqrt: "√", log: "log", exp: "exp", max: "max", min: "min", argmax: "argmax", argmin: "argmin", top: "ᵀ", ldots: "…", cdots: "⋯" };
function texToHtml(t) {
  let s = t;
  for (let i = 0; i < 3; i++) s = s.replace(/\\frac\{([^{}]*)\}\{([^{}]*)\}/g, "($1)⁄($2)").replace(/\\sqrt\{([^{}]*)\}/g, "√($1)");
  s = s.replace(/\\(?:text|mathrm|mathbf|operatorname)\{([^{}]*)\}/g, "$1").replace(/\\([A-Za-z]+)/g, (m, w) => GREEK[w] || w).replace(/[{}]/g, (c) => c === "{" ? "\u0001" : "\u0002");
  // ^{…} _{…} и ^x _x — через временные скобки \u0001…\u0002
  s = s.replace(/\^\u0001([^\u0001\u0002]*)\u0002/g, "<sup>$1</sup>").replace(/_\u0001([^\u0001\u0002]*)\u0002/g, "<sub>$1</sub>")
       .replace(/\^([A-Za-z0-9+\-])/g, "<sup>$1</sup>").replace(/_([A-Za-z0-9])/g, "<sub>$1</sub>").replace(/[\u0001\u0002]/g, "");
  return s;
}

// ---------- подсветка кода (js / python / sql / json — по общему набору токенов) ----------
const KW = new Set(("def class return if elif else for while in not and or is None True False import from as with try except finally raise lambda yield async await pass break continue " +
  "const let var function new this typeof null true false undefined export default select from where join on group by order limit insert into values update delete create table").split(" "));
function highlight(code) {
  const re = /(#[^\n]*|\/\/[^\n]*|--[^\n]*)|("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][A-Za-z0-9_]*)/g;
  let out = "", last = 0, m;
  while ((m = re.exec(code))) {
    out += esc(code.slice(last, m.index)); last = re.lastIndex;
    if (m[1]) out += `<span class="tk-c">${esc(m[1])}</span>`;
    else if (m[2]) out += `<span class="tk-s">${esc(m[2])}</span>`;
    else if (m[3]) out += `<span class="tk-n">${m[3]}</span>`;
    else out += KW.has(m[4]) || KW.has(m[4].toLowerCase()) ? `<span class="tk-k">${m[4]}</span>` : m[4];
  }
  return out + esc(code.slice(last));
}

// ---------- чипы узлов ----------
let idx = null;
function nameIndex() {
  if (idx && idx.n === S.N.length) return idx;
  const map = new Map(), names = [];
  for (const n of S.N) {
    const k = n.name.trim().toLowerCase();
    if (k.length < 3 || map.has(k)) continue;
    map.set(k, n); names.push(esc(n.name.trim()).replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  }
  names.sort((a, b) => b.length - a.length);
  // допускаем падежное окончание до 2 букв для длинных названий («Трансформеры», «LangGraph'ом»)
  const re = names.length ? new RegExp(`(?<![\\p{L}\\p{N}_])(?:${names.join("|")})(?:\\p{L}{0,2})(?![\\p{L}\\p{N}_])`, "giu") : null;
  idx = { n: S.N.length, map, re };
  return idx;
}
function nodeFor(text) {
  const { map } = nameIndex(), t = text.toLowerCase().replace(/&amp;/g, "&");
  if (map.has(t)) return map.get(t);
  for (let cut = 1; cut <= 2; cut++) { const n = map.get(t.slice(0, -cut)); if (n) return n; }
  return null;
}
export function chipHtml(n, label) {
  return `<button class="nchip tc" data-nid="${n.id}" style="${tv(S.T[n.t].color)}" title="Xəritədə göstər · ${esc(S.T[n.t].label)}">🎯 ${label == null ? esc(n.name) : label}</button>`;
}
function chipify(html, seen) {
  const { re } = nameIndex(); if (!re) return html;
  let inA = 0;
  return html.split(/(<[^>]*>)/).map((seg, i) => {
    if (i % 2) { if (/^<(a|button|code|pre)\b/.test(seg)) inA++; else if (/^<\/(a|button|code|pre)>/.test(seg)) inA--; return seg; }
    if (inA > 0) return seg;
    return seg.replace(re, (m) => {
      const n = nodeFor(m); if (!n || seen.has(n.id)) return m;
      seen.add(n.id); return chipHtml(n, m);
    });
  }).join("");
}

// ---------- инлайн ----------
function inline(raw, seen, chips) {
  const hold = [];
  const keep = (h) => `\u0000${hold.push(h) - 1}\u0000`;
  let s = esc(raw);
  s = s.replace(/`([^`\n]+)`/g, (_, c) => keep(`<code>${c}</code>`));
  s = s.replace(/\$\$([^$]+)\$\$/g, (_, f) => keep(`<span class="math block">${texToHtml(f)}</span>`));
  s = s.replace(/\$(?!\s)([^$\n]+?)(?<!\s)\$/g, (_, f) => keep(`<span class="math">${texToHtml(f)}</span>`));
  s = s.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>").replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,;:!?]|$)/g, "$1<em>$2</em>").replace(/(^|[\s(])_([^_\n]+)_(?=[\s).,;:!?]|$)/g, "$1<em>$2</em>")
       .replace(/~~([^~\n]+)~~/g, "<del>$1</del>");
  s = s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, t, u) => `<a href="${u}" target="_blank" rel="noopener noreferrer">${t}</a>`);
  s = s.replace(/\[🎯\s*([^\]\n]+)\]/g, "$1");           // явные теги вида [🎯 Имя] превращаются в обычное имя, а затем — в чип
  if (chips) s = chipify(s, seen);
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => hold[+i]);
}

/** Markdown → безопасный HTML. opts.chips — превращать названия узлов в кликабельные чипы (по одному на узел в сообщении). */
export function renderMd(src, opts = {}) {
  const chips = opts.chips !== false, seen = new Set(), L = String(src || "").replace(/\r/g, "").split("\n"), out = [];
  let i = 0;
  while (i < L.length) {
    const line = L[i];
    const fence = line.match(/^\s*```(\w*)\s*$/);
    if (fence) {                                                   // блок кода (допускаем незакрытый — идёт стриминг)
      const buf = []; i++;
      while (i < L.length && !/^\s*```\s*$/.test(L[i])) buf.push(L[i++]);
      i++;
      out.push(`<pre class="code"><span class="lang">${esc(fence[1] || "kod")}</span><code>${highlight(buf.join("\n"))}</code></pre>`);
      continue;
    }
    if (/^\s*\$\$\s*$/.test(line)) {                               // многострочная формула
      const buf = []; i++;
      while (i < L.length && !/^\s*\$\$\s*$/.test(L[i])) buf.push(L[i++]);
      i++; out.push(`<div class="math block">${texToHtml(esc(buf.join(" ")))}</div>`); continue;
    }
    const h = line.match(/^(#{1,4})\s+(.+)$/);
    if (h) { out.push(`<h${h[1].length + 2}>${inline(h[2], seen, chips)}</h${h[1].length + 2}>`); i++; continue; }
    if (/^\s*([-*•])\s+/.test(line) || /^\s*\d+[.)]\s+/.test(line)) {
      const ord = /^\s*\d+[.)]\s+/.test(line), items = [];
      while (i < L.length && (ord ? /^\s*\d+[.)]\s+/.test(L[i]) : /^\s*([-*•])\s+/.test(L[i]))) items.push(L[i++].replace(ord ? /^\s*\d+[.)]\s+/ : /^\s*([-*•])\s+/, ""));
      out.push(`<${ord ? "ol" : "ul"}>${items.map((t) => `<li>${inline(t, seen, chips)}</li>`).join("")}</${ord ? "ol" : "ul"}>`); continue;
    }
    if (/^\s*>\s?/.test(line)) {
      const buf = []; while (i < L.length && /^\s*>\s?/.test(L[i])) buf.push(L[i++].replace(/^\s*>\s?/, ""));
      out.push(`<blockquote>${inline(buf.join(" "), seen, chips)}</blockquote>`); continue;
    }
    if (/^\s*\|.+\|\s*$/.test(line) && i + 1 < L.length && /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(L[i + 1])) {   // таблица
      const row = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      const head = row(line); i += 2; const rows = [];
      while (i < L.length && /^\s*\|.+\|\s*$/.test(L[i])) rows.push(row(L[i++]));
      out.push(`<div class="tbl"><table><thead><tr>${head.map((c) => `<th>${inline(c, seen, chips)}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${inline(c, seen, chips)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
      continue;
    }
    if (/^\s*(---|\*\*\*)\s*$/.test(line)) { out.push("<hr>"); i++; continue; }
    if (!line.trim()) { i++; continue; }
    const buf = [];                                                // абзац: подряд идущие строки
    while (i < L.length && L[i].trim() && !/^\s*(```|#{1,4}\s|[-*•]\s|\d+[.)]\s|>|\|)/.test(L[i])) buf.push(L[i++]);
    if (!buf.length) { buf.push(L[i++]); }
    out.push(`<p>${buf.map((t) => inline(t, seen, chips)).join("<br>")}</p>`);
  }
  return out.join("");
}
