/* Owner dashboard: switch tabs and date ranges in place.
 *   - Tabs are real links (?tab=...), so they work without JS. With JS they
 *     switch instantly and keep the address in step.
 *   - Range links and the Custom form fetch the page for the new dates and
 *     swap #od in, keeping the open tab.
 * Listeners sit on the document, so they keep working after a swap. */
(function () {
  "use strict";

  function root() { return document.getElementById("od"); }

  function setUrl(url) {
    if (window.history && history.replaceState) history.replaceState(null, "", url);
  }

  function selectTab(key, focus) {
    var od = root();
    if (!od) return;
    od.setAttribute("data-tab", key);
    od.querySelectorAll("[data-od-tab]").forEach(function (t) {
      var on = t.getAttribute("data-od-tab") === key;
      t.setAttribute("aria-selected", on ? "true" : "false");
      t.tabIndex = on ? 0 : -1;
      if (on && focus) t.focus();
      var panel = document.getElementById(t.getAttribute("aria-controls"));
      if (panel) panel.hidden = !on;
      if (on) setUrl(t.href);
    });
  }

  function withTab(url) {
    var od = root();
    var u = new URL(url, window.location.href);
    if (od) u.searchParams.set("tab", od.getAttribute("data-tab") || "overview");
    return u.toString();
  }

  function load(url) {
    var od = root();
    if (!od || !window.fetch || !window.DOMParser) { window.location.href = url; return; }
    od.setAttribute("aria-busy", "true");
    fetch(url, { credentials: "same-origin" })
      .then(function (res) { return res.text().then(function (html) { return { ok: res.ok, url: res.url, html: html }; }); })
      .then(function (r) {
        var fresh = r.ok && new DOMParser().parseFromString(r.html, "text/html").getElementById("od");
        if (!fresh) { window.location.href = url; return; }
        od.replaceWith(fresh);
        setUrl(r.url);
      })
      .catch(function () { window.location.href = url; });
  }

  document.addEventListener("click", function (ev) {
    if (ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    var tab = ev.target.closest && ev.target.closest("[data-od-tab]");
    if (tab) { ev.preventDefault(); selectTab(tab.getAttribute("data-od-tab")); return; }
    var nav = ev.target.closest && ev.target.closest("a[data-od-nav]");
    if (nav) { ev.preventDefault(); load(withTab(nav.href)); }
  });

  document.addEventListener("submit", function (ev) {
    var form = ev.target.closest && ev.target.closest("form[data-od-nav]");
    if (!form) return;
    ev.preventDefault();
    var u = new URL(form.action, window.location.href);
    new FormData(form).forEach(function (v, k) { u.searchParams.set(k, v); });
    load(withTab(u.toString()));
  });

  // Arrow keys move between tabs (the WAI-ARIA tabs pattern).
  document.addEventListener("keydown", function (ev) {
    var tab = ev.target.closest && ev.target.closest("[data-od-tab]");
    if (!tab) return;
    var all = Array.prototype.slice.call(root().querySelectorAll("[data-od-tab]"));
    var i = all.indexOf(tab);
    var next = ev.key === "ArrowRight" ? all[(i + 1) % all.length]
      : ev.key === "ArrowLeft" ? all[(i - 1 + all.length) % all.length]
      : ev.key === "Home" ? all[0] : ev.key === "End" ? all[all.length - 1] : null;
    if (next) { ev.preventDefault(); selectTab(next.getAttribute("data-od-tab"), true); }
  });

  // Close the Custom dates box on Escape or a click elsewhere.
  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "Escape") return;
    var open = document.querySelector(".od-custom[open]");
    if (open) { open.removeAttribute("open"); open.querySelector("summary").focus(); }
  });
  document.addEventListener("click", function (ev) {
    var open = document.querySelector(".od-custom[open]");
    if (open && !open.contains(ev.target)) open.removeAttribute("open");
  });
})();
