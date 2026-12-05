(() => {
  "use strict";
  const storageKey = "admin-appearance";
  const root = document.documentElement;
  const systemDark = matchMedia("(prefers-color-scheme: dark)");
  let choice;
  try { choice = localStorage.getItem(storageKey); } catch {}
  if (choice !== "light" && choice !== "dark") choice = undefined;

  function applyTheme() {
    const theme = choice || (systemDark.matches ? "dark" : "light");
    root.dataset.adminTheme = theme;
    document.querySelectorAll("[data-set-admin-theme]").forEach(button => {
      button.setAttribute("aria-pressed", String(button.dataset.setAdminTheme === theme));
    });
  }

  // Set colors before stylesheets are loaded, then bind controls after parsing.
  applyTheme();
  systemDark.addEventListener("change", applyTheme);

  window.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-set-admin-theme]").forEach(button => {
      button.addEventListener("click", () => {
        choice = button.dataset.setAdminTheme;
        try { localStorage.setItem(storageKey, choice); } catch {}
        applyTheme();
      });
    });
    applyTheme();

    const nav = document.querySelector(".admin-nav");
    const links = [...nav.querySelectorAll("a")];
    function updateNavigation() {
      const section = links.find(link => link.hash === location.hash) || links[0];
      links.forEach(link => {
        if (link === section) link.setAttribute("aria-current", "location");
        else link.removeAttribute("aria-current");
      });
    }
    window.addEventListener("hashchange", updateNavigation);
    updateNavigation();

    window.addEventListener("admin:accounts", ({detail}) => {
      const summary = document.querySelector(".admin-metrics");
      for (const [key, value] of Object.entries(detail)) {
        summary.querySelector("[data-metric=" + key + "]").textContent =
          new Intl.NumberFormat("vi-VN").format(value);
      }
      summary.hidden = false;
    });
  });
})();
