"use strict";
/* Bottom bar: line icons, and the user chooses which buttons show and in what order. */
(() => {
  const svg = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  Object.assign(ICONS, {
    check: svg('<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>'),
    data: svg('<path d="M5 20V11M12 20V4M19 20v-6"/>'),
    report: svg('<path d="M5 21V4h13l-3 4.5L18 13H5"/>'),
    tools: svg('<path d="M4 8h16v11H4zM9 8V5h6v3M4 13h16"/>'),
    settings: svg('<path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="2.5"/><circle cx="15" cy="17" r="2.5"/>'),
    posts: svg('<path d="M4 5h16v11H9l-5 4z"/>'),
  });
  Object.assign(T.bn, { sNav: "নিচের বার সাজান", sInfo: "তথ্য ও নীতিমালা" });
  Object.assign(T.en, { sNav: "Arrange bottom bar", sInfo: "Info and policies" });
  const FIXED = ["check", "settings"]; // always shown, so nobody gets locked out
  const nav = { order: ["check", "data", "posts", "report", "tools", "settings"], hidden: [] };
  try {
    const saved = JSON.parse(localStorage.getItem("ts-nav") || "{}");
    if (Array.isArray(saved.order)) nav.order = [...saved.order.filter((k) => VIEWS[k]), ...nav.order.filter((k) => !saved.order.includes(k))];
    if (Array.isArray(saved.hidden)) nav.hidden = saved.hidden.filter((k) => !FIXED.includes(k));
  } catch (e) { /* keep defaults */ }
  const save = () => { try { localStorage.setItem("ts-nav", JSON.stringify(nav)); } catch (e) { /* not important */ } };

  function arrange() {
    const buttons = [...document.querySelectorAll(".vtab[aria-pressed]")];
    if (!buttons.length) return;
    const bar = buttons[0].parentElement;
    const byName = {};
    Object.keys(VIEWS).forEach((k) => { byName[k] = buttons.find((b) => b.textContent.trim() === T[lang]["v_" + k]); });
    nav.order.forEach((k) => { const b = byName[k]; if (b) { bar.appendChild(b); b.hidden = nav.hidden.includes(k); } });
    document.getElementById("navList").innerHTML = nav.order.map((k, i) => `<div class="navrow" data-k="${k}">
      <input type="checkbox" aria-label="${T[lang]["v_" + k]}" ${nav.hidden.includes(k) ? "" : "checked"} ${FIXED.includes(k) ? "disabled" : ""}>
      <span>${T[lang]["v_" + k]}</span><button type="button" aria-label="up" ${i ? "" : "disabled"}>↑</button></div>`).join("");
  }
  document.getElementById("navList").addEventListener("click", (e) => {
    const row = e.target.closest(".navrow");
    if (!row) return;
    const k = row.dataset.k, i = nav.order.indexOf(k);
    if (e.target.matches("button") && i > 0) nav.order.splice(i - 1, 2, k, nav.order[i - 1]);
    else if (e.target.matches("input")) nav.hidden = e.target.checked ? nav.hidden.filter((x) => x !== k) : [...nav.hidden, k];
    else return;
    save(); renderViewTabs();
  });
  /* Own icons: put icons/check.png, data.png, posts.png, report.png, tools.png or settings.png
     in the repo. A missing file keeps the built-in icon. */
  Object.keys(VIEWS).forEach((k) => {
    const img = new Image();
    img.onload = () => { ICONS[k] = `<img src="icons/${k}.png" alt="" width="22" height="22" style="object-fit:contain">`; renderViewTabs(); };
    img.src = `icons/${k}.png`;
  });
  const render = renderViewTabs;
  renderViewTabs = () => { render(); arrange(); };
  renderViewTabs();
})();
