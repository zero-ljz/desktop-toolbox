import { inBrowser } from "./runtime.js";

const sidebar = document.querySelector(".sidebar");
const menu = sidebar.querySelector(".sidebar-primary");
const pages = [...document.querySelectorAll(".content > .ds-page")]
  .filter(page => !(inBrowser && page.hasAttribute("data-desktop-only")));
const pagesById = new Map(pages.map(page => [page.id, page]));

function selectPage(page) {
  for (const panel of pages) panel.hidden = panel !== page;
  for (const item of sidebar.querySelectorAll(".sidebar-item")) {
    if (item.getAttribute("aria-controls") === page.id) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
}

for (const page of pages.filter(page => page.hasAttribute("data-tool-icon"))) {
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
  label.textContent = page.querySelector("h1").textContent;
  button.append(icon, label);
  menu.append(button);
}

sidebar.addEventListener("click", event => {
  const item = event.target.closest(".sidebar-item");
  const page = pagesById.get(item?.getAttribute("aria-controls"));
  if (!page) return;
  selectPage(page);
  page.querySelector("h1").focus();
});

selectPage(pages[0]);
const navigation = DesktopUIKit.bindSidebar(sidebar, {
  narrowQuery: "(max-width: 620px)",
  tooltips: DesktopUIKit
});

export function setNavigationMode(mode) {
  navigation.setMode(mode);
}
