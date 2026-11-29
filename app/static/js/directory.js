/* In-place directory & board updates: switch sort, filters, search and pages
   without a full page reload. The server still does the filtering and sorting;
   this script fetches the same /business?… or /board?… page in the background
   and swaps in just the directory section. The address bar and Back button
   keep working, and without JavaScript the plain links still do the job. */
(function () {
  var ROOT = ".biz-dir, [data-dir-root]";
  var PATHS = { "/business": true, "/board": true, "/notices": true };
  var pending = null;

  function isDirectoryUrl(url) {
    return url.origin === location.origin && !!PATHS[url.pathname] && url.pathname === location.pathname;
  }

  function load(url, push, focusHref, scrollUp) {
    var root = document.querySelector(ROOT);
    if (!root) { location.href = url; return; }
    if (pending) pending.abort();
    var mine = pending = new AbortController();
    root.setAttribute("aria-busy", "true");
    fetch(url, { signal: mine.signal, headers: { "X-Requested-With": "fetch" } })
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.text();
      })
      .then(function (html) {
        var doc = new DOMParser().parseFromString(html, "text/html");
        var fresh = doc.querySelector(ROOT);
        if (!fresh) throw new Error("no directory in response");
        var active = document.activeElement;
        var keepId = active && active.id && root.contains(active) ? active.id : null;
        root.innerHTML = fresh.innerHTML;
        document.title = doc.title;
        if (push) history.pushState({ dir: true }, "", url);
        // Put keyboard focus back on the control that was used.
        var el = null;
        if (focusHref) {
          root.querySelectorAll("a[href]").forEach(function (a) {
            if (!el && a.getAttribute("href") === focusHref) el = a;
          });
        }
        if (!el && focusHref === "switch") el = root.querySelector(".biz-switch");
        if (!el && keepId) el = document.getElementById(keepId);
        if (el) el.focus({ preventScroll: true });
        if (scrollUp) {
          var bar = root.querySelector(".biz-toolbar") || root;
          var top = bar.getBoundingClientRect().top + window.scrollY - 12;
          if (window.scrollY > top) window.scrollTo({ top: top, behavior: "smooth" });
          // A new page of results: move focus to the first business, not the pager.
          var first = root.querySelector(".dir-link");
          if (first) first.focus({ preventScroll: true });
        }
      })
      .catch(function (err) {
        if (err.name !== "AbortError") location.href = url;  // fall back to a normal load
      })
      .finally(function () {
        if (mine !== pending) return;  // a newer request is still loading
        var r = document.querySelector(ROOT);
        if (r) r.removeAttribute("aria-busy");
      });
  }

  document.addEventListener("click", function (e) {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var a = e.target.closest && e.target.closest("a[href]");
    if (!a || !a.closest(ROOT) || a.target) return;
    var url = new URL(a.href, location.href);
    if (!isDirectoryUrl(url)) return;
    e.preventDefault();
    load(url.href, true, a.classList.contains("biz-switch") ? "switch" : a.getAttribute("href"),
         a.hasAttribute("data-dir-scroll"));
  });

  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.closest || !form.closest(ROOT)) return;
    var url = new URL(form.action, location.href);
    if (!isDirectoryUrl(url) || (form.method || "get").toLowerCase() !== "get") return;
    e.preventDefault();
    url.search = new URLSearchParams(new FormData(form)).toString();
    load(url.href, true);
  });

  window.addEventListener("popstate", function () {
    if (PATHS[location.pathname]) load(location.href, false);
  });
})();
