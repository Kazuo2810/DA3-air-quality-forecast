(() => {
  "use strict";
  const script = document.currentScript;
  let active = false;
  let checking = false;
  let leaving = false;
  const shouldProbe = () => script.hasAttribute("data-sso-probe") && location.pathname === "/" && !location.hash &&
    !document.cookie.split(";").some(cookie => cookie.trim() === "admin_sso_probe=1");

  async function checkSession(allowProbe = false) {
    if (leaving || checking || document.hidden) return;
    checking = true;
    try {
      const result = await fetch(script.dataset.sessionUrl, {cache: "no-store", credentials: "same-origin"});
      if (result.ok) active = true;
      else if (result.status === 401) {
        if (active || script.hasAttribute("data-admin-page")) {
          leaving = true;
          if (script.hasAttribute("data-admin-page")) location.replace("/");
          else location.reload();
        } else if (allowProbe && shouldProbe()) {
          leaving = true;
          location.replace("/oauth/login?sso=1");
        }
      }
    } catch {
      // Keep the current view on a network error; the next check can retry.
    } finally {
      checking = false;
    }
  }

  void checkSession(true);
  document.addEventListener("visibilitychange", () => void checkSession(true));
  window.addEventListener("pageshow", event => {
    if (event.persisted) void checkSession(true);
  });
  setInterval(() => { if (active) void checkSession(); }, 15000);
})();
