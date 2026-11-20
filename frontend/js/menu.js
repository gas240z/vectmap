// Контекстное меню (ПКМ): тёмный фон, тонкая рамка, моно 10–11px, uppercase.
// Закрывается по Esc, клику вне меню, прокрутке и смене размера окна; не выходит за границы экрана.
//
// Пункт: {label, hint?, value?, on?, disabled?, action?, sub?: [пункты]} | {sep: true} | {title: "текст"}

let root = null;

export const isMenuOpen = () => !!root;

export function closeMenu() {
  if (root) { root.remove(); root = null; }
}

function build(items, isSub) {
  const box = document.createElement("div");
  box.className = isSub ? "sub" : "cm-box";
  for (const it of items) {
    if (it.sep) { const s = document.createElement("div"); s.className = "sep"; box.appendChild(s); continue; }
    if (it.title) { const t = document.createElement("div"); t.className = "ttl"; t.textContent = it.title; box.appendChild(t); continue; }
    const row = document.createElement("div");
    row.className = "mi" + (it.disabled ? " dis" : "") + (it.on ? " on" : "");
    const l = document.createElement("span"); l.textContent = it.label; row.appendChild(l);
    const right = it.sub ? "▸" : it.value != null ? it.value : it.hint || "";
    if (right) { const h = document.createElement("em"); h.textContent = right; if (it.value != null && it.on) h.className = "y"; row.appendChild(h); }
    if (it.sub) {
      const sub = build(it.sub, true); row.appendChild(sub); row.classList.add("has-sub");
      const openSub = () => {
        for (const o of row.parentNode.children) if (o !== row) o.classList.remove("open");
        row.classList.add("open");
        sub.classList.remove("left"); sub.style.top = "";
        const b = sub.getBoundingClientRect();
        if (b.right > innerWidth - 4) sub.classList.add("left");
        if (b.bottom > innerHeight - 4) sub.style.top = -(b.bottom - innerHeight + 8) + "px";
      };
      row.addEventListener("mouseenter", openSub);
      row.addEventListener("click", (e) => { e.stopPropagation(); row.classList.contains("open") ? row.classList.remove("open") : openSub(); });
    } else {
      row.addEventListener("mouseenter", () => { for (const o of row.parentNode.children) o.classList.remove("open"); });
      if (!it.disabled) row.addEventListener("click", (e) => { e.stopPropagation(); closeMenu(); if (it.action) it.action(); });
    }
    box.appendChild(row);
  }
  return box;
}

export function openMenu(x, y, items) {
  closeMenu();
  root = document.createElement("div");
  root.id = "cmenu"; root.className = "m";
  root.appendChild(build(items, false));
  root.addEventListener("contextmenu", (e) => e.preventDefault());
  root.addEventListener("pointerdown", (e) => e.stopPropagation());
  document.body.appendChild(root);
  const b = root.getBoundingClientRect();
  root.style.left = Math.max(4, Math.min(x, innerWidth - b.width - 4)) + "px";
  root.style.top = Math.max(4, Math.min(y, innerHeight - b.height - 4)) + "px";
}

// глобальные слушатели ставятся один раз
addEventListener("keydown", (e) => {
  if (root && e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); closeMenu(); }
}, true);
addEventListener("pointerdown", (e) => { if (root && !root.contains(e.target)) closeMenu(); }, true);
addEventListener("wheel", () => closeMenu(), { passive: true, capture: true });
addEventListener("resize", closeMenu);
addEventListener("blur", closeMenu);
