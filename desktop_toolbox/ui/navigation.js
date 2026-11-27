"use strict";

(() => {
  const sidebar = document.querySelector(".sidebar");
  const menu = sidebar.querySelector(".sidebar-primary");
  const pages = document.querySelectorAll(".content > .ds-page");

  function selectPage(page) {
    for (const panel of pages) panel.hidden = panel !== page;
    for (const item of sidebar.querySelectorAll(".sidebar-item")) {
      if (item.getAttribute("aria-controls") === page.id) item.setAttribute("aria-current", "page");
      else item.removeAttribute("aria-current");
    }
  }

  for (const page of document.querySelectorAll(".content > .ds-page[data-tool-icon]")) {
    const heading = page.querySelector("h1");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "sidebar-item";
    button.setAttribute("aria-controls", page.id);
    const icon = document.createElement("span");
    icon.className = "sidebar-icon icon";
    icon.setAttribute("aria-hidden", "true");
    icon.dataset.icon = page.dataset.toolIcon;
    const label = document.createElement("span");
    label.className = "sidebar-label";
    label.textContent = heading.textContent;
    button.append(icon, label);
    menu.append(button);
  }

  sidebar.addEventListener("click", event => {
    const item = event.target.closest(".sidebar-item");
    if (!item) return;
    const page = document.getElementById(item.getAttribute("aria-controls"));
    selectPage(page);
    page.querySelector("h1").focus();
  });

  selectPage(pages[0]);
  DesktopUIKit.bindSidebar(sidebar, {
    narrowQuery: "(max-width: 620px)",
    tooltips: DesktopUIKit
  });
})();
