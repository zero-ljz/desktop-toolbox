"use strict";

(() => {
  const sidebar = document.querySelector(".sidebar");
  const menu = sidebar.querySelector(".sidebar-primary");
  const pages = document.querySelectorAll(".content > .ds-page");

  function selectPage(page) {
    for (const panel of pages) panel.hidden = panel !== page;
    for (const item of menu.children) {
      if (item.getAttribute("aria-controls") === page.id) item.setAttribute("aria-current", "page");
      else item.removeAttribute("aria-current");
    }
  }

  for (const page of pages) {
    const heading = page.querySelector("h1");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "sidebar-item";
    button.setAttribute("aria-controls", page.id);
    const icon = document.createElement("span");
    icon.className = "sidebar-icon icon";
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = page.dataset.toolIcon;
    const label = document.createElement("span");
    label.className = "sidebar-label";
    label.textContent = heading.textContent;
    button.append(icon, label);
    button.addEventListener("click", () => {
      selectPage(page);
      heading.focus();
    });
    menu.append(button);
  }

  selectPage(pages[0]);
  DesktopUIKit.bindSidebar(sidebar, { tooltips: DesktopUIKit });
})();
