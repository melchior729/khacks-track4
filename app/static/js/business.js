/* Business page tabs (Overview / Updates / Neighbours / About / Manage).
   Without JavaScript every section shows on one page and the tab bar is a
   set of jump links. With it, one section shows at a time; the address bar
   keeps the tab (#about), so links, Back and reloads land on the same tab. */
(function () {
  function init() {
    var bar = document.querySelector("[data-tabs]");
    var panels = Array.prototype.slice.call(document.querySelectorAll("[data-panel]"));
    if (!bar || !panels.length) return;
    var tabs = Array.prototype.slice.call(bar.querySelectorAll("[data-tab]"));
    var names = tabs.map(function (t) { return t.getAttribute("data-tab"); });

    bar.setAttribute("role", "tablist");
    tabs.forEach(function (t) {
      var name = t.getAttribute("data-tab");
      t.setAttribute("role", "tab");
      t.id = "tab-" + name;
      t.setAttribute("aria-controls", name);
    });
    panels.forEach(function (p) {
      p.setAttribute("role", "tabpanel");
      p.setAttribute("aria-labelledby", "tab-" + p.getAttribute("data-panel"));
      p.setAttribute("tabindex", "-1");
    });

    function show(name, focusPanel) {
      if (names.indexOf(name) === -1) name = "overview";
      panels.forEach(function (p) { p.hidden = p.getAttribute("data-panel") !== name; });
      tabs.forEach(function (t) {
        var on = t.getAttribute("data-tab") === name;
        t.setAttribute("aria-selected", on ? "true" : "false");
        t.setAttribute("tabindex", on ? "0" : "-1");
      });
      if (focusPanel) {
        var panel = document.getElementById(name);
        if (panel) panel.focus({ preventScroll: true });
      }
    }

    function go(name, push) {
      show(name, true);
      var hash = name === "overview" ? location.pathname + location.search : "#" + name;
      if (push) history.pushState(null, "", hash);
      else history.replaceState(null, "", hash);
      // Keep the tab bar in view without jumping to the panel's top edge.
      var top = bar.getBoundingClientRect().top + window.scrollY - 8;
      if (window.scrollY > top) window.scrollTo({ top: top });
    }

    tabs.forEach(function (t) {
      t.addEventListener("click", function (e) { e.preventDefault(); go(t.getAttribute("data-tab"), true); });
      // Arrow keys move between tabs, as screen-reader users expect.
      t.addEventListener("keydown", function (e) {
        var i = tabs.indexOf(t);
        var next = e.key === "ArrowRight" ? tabs[(i + 1) % tabs.length]
                 : e.key === "ArrowLeft" ? tabs[(i - 1 + tabs.length) % tabs.length] : null;
        if (next) { e.preventDefault(); next.focus(); go(next.getAttribute("data-tab"), true); }
      });
    });
    // "See all updates" style links elsewhere on the page.
    document.querySelectorAll("[data-tab-link]").forEach(function (a) {
      a.addEventListener("click", function (e) { e.preventDefault(); go(a.getAttribute("data-tab-link"), true); });
    });
    window.addEventListener("popstate", function () { show(location.hash.slice(1) || "overview", false); });
    show(location.hash.slice(1) || "overview", false);

    // Share: the phone's share sheet when there is one, otherwise copy the link.
    var share = document.querySelector("[data-share]");
    if (share) {
      share.closest("[data-share-item]").hidden = false;
      share.addEventListener("click", function () {
        var url = location.origin + location.pathname;
        var label = share.querySelector("[data-share-label]");
        var page = document.querySelector("[data-business-id]");
        if (window.fergieBeacon && page) {
          window.fergieBeacon({ event_type: "share", action: navigator.share ? "share_sheet" : "copy_link",
                                business_id: page.getAttribute("data-business-id"), path: location.pathname });
        }
        if (navigator.share) {
          navigator.share({ title: share.getAttribute("data-share-title"), url: url }).catch(function () {});
        } else if (navigator.clipboard) {
          navigator.clipboard.writeText(url).then(function () {
            label.textContent = "Link copied";
            setTimeout(function () { label.textContent = "Share"; }, 2000);
          });
        }
      });
    }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
