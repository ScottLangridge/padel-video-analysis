// Tab bar with an overflow menu. Every tab is a button in one row; when the row is too narrow
// the tabs that do not fit (from the end) move into a "More" menu, and the More button shows the
// active tab's title when that tab is one of them. Groups (`groupStarts`) get a small gap.
//
//   const tabs = createTabs(navEl, views, { onSelect(id), groupStarts: Set<id> });
//   tabs.select(id)     mark a tab active (the view host calls it: ui/viewhost.js show)
import { h } from "./dom.js";

export function createTabs(nav, views, { onSelect, groupStarts = new Set() }) {
  let active = null;
  const buttons = views.map((v) => h(groupStarts.has(v.id) ? "button.tab.group-start" : "button.tab", {
    role: "tab", type: "button", dataset: { id: v.id }, "aria-controls": `pane-${v.id}`,
    on: { click: () => onSelect(v.id) },
  }, v.title));
  const moreLabel = h("span", "More");
  const more = h("button.tab.tab-more", { type: "button", "aria-haspopup": "menu", "aria-expanded": "false", hidden: true },
    moreLabel, h("span.tab-more-caret", { "aria-hidden": "true" }, " ▾"));
  const menu = h("div.tab-menu", { role: "menu", hidden: true });
  nav.append(...buttons, more);
  document.body.append(menu);

  const overflowed = () => buttons.filter((b) => b.hidden);
  function close() { menu.hidden = true; more.setAttribute("aria-expanded", "false"); }
  function open() {
    menu.replaceChildren(...overflowed().map((b) => {
      return h("button.tab-menu-item", { type: "button", role: "menuitem", dataset: { id: b.dataset.id },
        "aria-current": b.dataset.id === active ? "page" : null,
        on: { click: () => { close(); onSelect(b.dataset.id); } } }, b.textContent);
    }));
    const r = more.getBoundingClientRect();
    menu.style.top = `${Math.round(r.bottom + 2)}px`;
    menu.style.right = `${Math.max(8, Math.round(document.documentElement.clientWidth - r.right))}px`;
    menu.hidden = false;
    more.setAttribute("aria-expanded", "true");
    menu.querySelector("button")?.focus();
  }
  more.addEventListener("click", (e) => { e.stopPropagation(); if (menu.hidden) open(); else close(); });
  document.addEventListener("click", (e) => { if (!menu.hidden && !menu.contains(e.target)) close(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !menu.hidden) { close(); more.focus(); e.stopPropagation(); } }, true);

  function syncMore() {
    const hiddenActive = overflowed().find((b) => b.dataset.id === active);
    moreLabel.textContent = hiddenActive ? hiddenActive.textContent : "More";
    more.setAttribute("aria-selected", String(!!hiddenActive));
  }

  // Fit: show everything; while the row overflows, move the last visible tab into the menu.
  function layout() {
    for (const b of buttons) b.hidden = false;
    more.hidden = true;
    if (nav.scrollWidth <= nav.clientWidth + 1) { syncMore(); return; }
    more.hidden = false;
    syncMore();
    // The More button's label (the active tab's title when it is hidden) changes its width, so
    // re-measure after each move.
    for (let i = buttons.length - 1; i > 0 && nav.scrollWidth > nav.clientWidth + 1; i--) { buttons[i].hidden = true; syncMore(); }
  }

  let lastW = -1;
  const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => {
    if (nav.clientWidth === lastW) return;
    lastW = nav.clientWidth; close(); layout();
  }) : null;
  ro?.observe(nav);                        // its first call lays the tabs out (no forced layout now)
  if (!ro) layout();
  document.fonts?.ready?.then(layout);     // tab widths change when the UI font arrives

  return {
    select(id) {
      active = id;
      for (const b of buttons) b.setAttribute("aria-selected", String(b.dataset.id === id));
      if (!more.hidden) layout();
    },
    layout,
  };
}
