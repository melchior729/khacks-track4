/* portal_islands.js — Agent A's unobtrusive island script.
 *
 * Three jobs, no framework:
 *   1. Cookie-consent banner (first visit) -> POST /api/consent, stores the
 *      decision in a cb_consent cookie (6-month window, server-set) and
 *      localStorage so the banner knows to stay hidden.
 *   2. Copy-link buttons on shareable things (board posts, business pages):
 *      copies a clean absolute URL, no prompt() window, fires a share beacon.
 *   3. Contact-click beacons: clicks on tel:/website/booking links (and page
 *      views) POST /api/activity — but only when consent says yes.
 *
 * Beacons use navigator.sendBeacon when available; fetch keepalive otherwise;
 * failures are swallowed silent (analytics must never break the page).
 */
(function () {
  "use strict";

  var CONSENT_COOKIE = "cb_consent";
  var VISITOR_COOKIE = "cb_visit";
  var CONSENT_LS = "fergie.consent"; // mirror of the cookie for banner logic

  // -- tiny helpers -------------------------------------------------------

  function getCookie(name) {
    var parts = document.cookie ? document.cookie.split(";") : [];
    for (var i = 0; i < parts.length; i++) {
      var kv = parts[i].trim();
      var eq = kv.indexOf("=");
      if (eq > -1 && kv.slice(0, eq) === name) {
        return decodeURIComponent(kv.slice(eq + 1));
      }
    }
    return null;
  }

  function setCookie(name, value, days) {
    var maxAge = Math.round(days * 24 * 60 * 60);
    document.cookie =
      name + "=" + encodeURIComponent(value) +
      "; max-age=" + maxAge + "; path=/; SameSite=Lax";
  }

  function visitorId() {
    var vid = getCookie(VISITOR_COOKIE) || null;
    if (!vid) {
      try {
        vid = localStorage.getItem(VISITOR_COOKIE) || null;
      } catch (e) { /* private mode */ }
    }
    if (!vid) {
      vid = "v_" + Math.random().toString(36).slice(2) + Date.now().toString(36);
      setCookie(VISITOR_COOKIE, vid, 182);
      try {
        localStorage.setItem(VISITOR_COOKIE, vid);
      } catch (e) { /* private mode */ }
    }
    return vid;
  }

  function consentAllowed() {
    if (getCookie(CONSENT_COOKIE) === "granted") return true;
    try {
      return localStorage.getItem(CONSENT_LS) === "granted";
    } catch (e) {
      return false;
    }
  }

  // Other page scripts log through this too, so the consent gate is in one place.
  window.fergieBeacon = function (payload) { beacon("/api/activity", payload); };

  function beacon(url, payload) {
    if (!consentAllowed()) return; // consent gate: no log without a yes
    payload.visitor_id = visitorId();
    var body = JSON.stringify(payload);
    try {
      if (navigator.sendBeacon) {
        navigator.sendBeacon(url, new Blob([body], { type: "application/json" }));
        return;
      }
    } catch (e) { /* fall through to fetch */ }
    try {
      fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: body,
        keepalive: true,
      });
    } catch (e) { /* analytics must never break the page */ }
  }

  // -- 1. consent banner ---------------------------------------------------

  function buildBanner() {
    var banner = document.createElement("div");
    banner.className = "consent-banner";
    banner.setAttribute("role", "dialog");
    banner.setAttribute("aria-label", "Cookie consent");
    banner.innerHTML =
      '<p class="consent-banner__text">' +
      "We count what the town looks for (searches, page views, contact clicks) " +
      "to make this portal better and to give businesses honest group numbers. " +
      "No ads, no profiles, and <a href=\"/privacy\">what we log is written down here</a>." +
      "</p>" +
      '<p class="consent-banner__actions">' +
      '<button type="button" class="btn consent-accept">That\'s fine</button> ' +
      '<button type="button" class="btn consent-decline">No thanks</button>' +
      "</p>";
    return banner;
  }

  function showBannerIfNeeded() {
    var decided =
      getCookie(CONSENT_COOKIE) === "granted" ||
      getCookie(CONSENT_COOKIE) === "denied";
    var ls = null;
    try {
      ls = localStorage.getItem(CONSENT_LS);
    } catch (e) { /* ignore */ }
    if (decided || ls === "granted" || ls === "denied") return;

    var banner = buildBanner();
    document.body.appendChild(banner);

    function decide(accepted) {
      setCookie(CONSENT_COOKIE, accepted ? "granted" : "denied", 182); // ~6 months
      try {
        localStorage.setItem(CONSENT_LS, accepted ? "granted" : "denied");
      } catch (e) { /* ignore */ }
      banner.remove();
      // Saying yes counts the page they're on, so a first scan of a QR code
      // isn't lost to the banner. Nothing is sent before the yes.
      if (accepted) pageViewBeacon();
      // Server records the decision + sets the canonical cookie (6-month max).
      try {
        fetch("/api/consent", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ accepted: accepted, visitor_id: visitorId() }),
          keepalive: true,
        });
      } catch (e) { /* ignore */ }
    }

    banner.querySelector(".consent-accept").addEventListener("click", function () {
      decide(true);
    });
    banner.querySelector(".consent-decline").addEventListener("click", function () {
      decide(false);
    });
  }

  // -- 2. copy-link buttons -------------------------------------------------

  function absoluteUrl(path) {
    if (path && path.indexOf("http") === 0) return path;
    return window.location.origin + (path || window.location.pathname);
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text);
    }
    // Fallback for older browsers: hidden textarea + execCommand.
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand("copy");
    } catch (e) { /* ignore */ }
    ta.remove();
    return Promise.resolve();
  }

  function wireCopyButtons() {
    var buttons = document.querySelectorAll(".copy-link[data-copy]");
    Array.prototype.forEach.call(buttons, function (btn) {
      btn.addEventListener("click", function (ev) {
        ev.preventDefault();
        var url = absoluteUrl(btn.getAttribute("data-copy"));
        copyText(url).then(function () {
          var original = btn.textContent;
          btn.textContent = "Copied!";
          setTimeout(function () { btn.textContent = original; }, 1600);
        });
        var postId = btn.closest("[data-post-id]");
        beacon("/api/activity", {
          event_type: "share",
          action: "copy_link",
          path: btn.getAttribute("data-copy"),
          business_id: postId && postId.getAttribute("data-business-id") || undefined,
        });
      });
    });
  }

  // -- 3. beacons: page views + contact clicks ------------------------------

  function wireContactBeacons() {
    var links = document.querySelectorAll("a.contact-beacon");
    Array.prototype.forEach.call(links, function (link) {
      link.addEventListener("click", function () {
        beacon("/api/activity", {
          event_type: "contact_click",
          action: link.getAttribute("data-beacon") || "contact_click",
          business_id: link.getAttribute("data-business") || undefined,
          path: window.location.pathname,
        });
      });
    });
  }

  function pageViewBeacon() {
    if (window.location.pathname === "/health") return;
    var businessEl = document.querySelector("[data-business-id]");
    var ref = null;
    try {
      var q = new URLSearchParams(window.location.search).get("ref");
      if (q === "qr") ref = "qr";
    } catch (e) { /* ignore */ }
    beacon("/api/activity", {
      event_type: "page_view",
      path: window.location.pathname,
      business_id: businessEl ? businessEl.getAttribute("data-business-id") : undefined,
      referrer: ref || undefined,
    });
  }

  // -- 4. centered remove/danger confirmation dialog ------------------------

  function wireRemoveConfirm() {
    var dlg = null;
    var pendingForm = null;

    function ensureDialog() {
      if (dlg) return dlg;
      dlg = document.createElement("dialog");
      dlg.className = "confirm-dialog";
      dlg.innerHTML =
        '<h2 class="confirm-dialog__title">Are you sure?</h2>' +
        '<p class="confirm-dialog__msg"></p>' +
        '<div class="confirm-dialog__actions">' +
        '<button type="button" class="btn btn--secondary btn--small" data-confirm-no>No</button>' +
        '<button type="button" class="btn btn--danger btn--small" data-confirm-yes>Yes</button>' +
        "</div>";
      dlg.querySelector("[data-confirm-no]").addEventListener("click", function () {
        pendingForm = null;
        dlg.close();
      });
      dlg.querySelector("[data-confirm-yes]").addEventListener("click", function () {
        var f = pendingForm;
        pendingForm = null;
        dlg.close();
        // requestSubmit fires the submit event, so in-place forms stay in place
        if (f) { if (f.requestSubmit) f.requestSubmit(); else f.submit(); }
      });
      dlg.addEventListener("click", function (ev) {
        if (ev.target === dlg) {
          pendingForm = null;
          dlg.close();
        }
      });
      document.body.appendChild(dlg);
      return dlg;
    }

    document.addEventListener("click", function (ev) {
      var btn = ev.target && ev.target.closest && ev.target.closest(".admin-remove, .btn--danger, [data-confirm]");
      if (!btn || btn.closest(".confirm-dialog")) return;
      ev.preventDefault();
      var d = ensureDialog();
      d.querySelector(".confirm-dialog__msg").textContent =
        btn.getAttribute("data-confirm") || "Do you want to remove this? This action cannot be undone.";
      pendingForm = btn.closest("form");
      if (typeof d.showModal === "function") d.showModal();
    });
  }

  // -- 5. forms that update one part of the page in place ---------------------
  // <form data-swap="#id">: post it, then swap that element from the page the
  // server lands on. Without JavaScript it's a normal post and redirect.

  function wireSwapForms() {
    document.addEventListener("submit", function (ev) {
      var form = ev.target.closest && ev.target.closest("form[data-swap]");
      if (!form || !window.fetch || !window.DOMParser) return;
      ev.preventDefault();
      // data-swap can list several selectors; the first must be on both pages.
      var sels = form.getAttribute("data-swap").split(",").map(function (s) { return s.trim(); }).filter(Boolean);
      var btn = form.querySelector("button[type=submit], button:not([type])");
      if (btn) btn.disabled = true;
      fetch(form.action, { method: "POST", body: new FormData(form), credentials: "same-origin" })
        .then(function (res) { return res.text().then(function (html) { return { url: res.url, html: html }; }); })
        .then(function (r) {
          var doc = new DOMParser().parseFromString(r.html, "text/html");
          if (doc.querySelector(sels[0]) && document.querySelector(sels[0])) {
            var kept = [];
            sels.forEach(function (sel) {
              var fresh = doc.querySelector(sel);
              var old = document.querySelector(sel);
              if (!fresh || !old) return;
              if (old.scrollTop) kept.push([fresh, old.scrollTop]);
              old.replaceWith(fresh);
            });
            document.dispatchEvent(new CustomEvent("fergie:swapped", { detail: { selectors: sels } }));
            // A list that scrolls inside its own box keeps its place too. This
            // runs after listeners (like a filter) have shown or hidden rows.
            kept.forEach(function (k) { k[0].scrollTop = k[1]; });
            var freshFlash = doc.querySelector("[data-flash-bar]");
            if (freshFlash) {
              var prevFlash = document.querySelector("[data-flash-bar]");
              if (prevFlash) prevFlash.remove();
              document.body.insertBefore(freshFlash, document.body.firstChild);
              wireFlashBar(freshFlash);
            }
          } else {
            window.location.href = r.url;
          }
        })
        .catch(function () { form.submit(); });
    });
  }

  // -- 5b. report a reply in a dialog -----------------------------------------
  // <a data-report-url> opens #report-dialog. Its form is a data-swap form,
  // so the comments refresh in place. Without JavaScript the link opens the
  // report page instead.

  function wireReportDialog() {
    document.addEventListener("click", function (ev) {
      var dlg = document.getElementById("report-dialog");
      if (!dlg || typeof dlg.showModal !== "function") return;
      var link = ev.target && ev.target.closest && ev.target.closest("[data-report-url]");
      if (link) {
        ev.preventDefault();
        var form = dlg.querySelector("form");
        form.reset();
        form.action = link.getAttribute("data-report-url");
        var btn = form.querySelector("button[type=submit]");
        if (btn) btn.disabled = false;
        dlg.showModal();
        return;
      }
      if (ev.target === dlg || (ev.target.closest && ev.target.closest("[data-report-cancel]"))) {
        dlg.close();
      }
    });
    // capture phase: close the dialog before the swap handler posts the form
    document.addEventListener("submit", function (ev) {
      var dlg = ev.target.closest && ev.target.closest("#report-dialog");
      if (dlg && dlg.open) dlg.close();
    }, true);
  }

  // -- 6. top status notification bar (auto-dismiss + manual close) ----------

  function wireFlashBar(root) {
    var bar = root || document.querySelector("[data-flash-bar]");
    if (!bar) return;
    var items = bar.querySelectorAll("[data-flash-item]");
    Array.prototype.forEach.call(items, function (item) {
      if (item.hasAttribute("data-flash-wired")) return;
      item.setAttribute("data-flash-wired", "1");

      var cat = item.getAttribute("data-category") || "info";
      var duration = (cat === "error" || cat === "warn" || cat === "warning") ? 6500 : 4200;
      item.style.setProperty("--flash-ms", duration + "ms");
      item.setAttribute("data-flash-timed", "1");

      var remaining = duration;
      var startedAt = Date.now();
      var timer = null;
      var dismissed = false;

      function dismiss() {
        if (dismissed) return;
        dismissed = true;
        clearTimeout(timer);
        item.classList.add("is-leaving");
        setTimeout(function () {
          item.remove();
          if (bar.parentNode && !bar.querySelector("[data-flash-item]")) {
            bar.remove();
          }
        }, 250);
      }

      function startTimer() {
        if (dismissed) return;
        startedAt = Date.now();
        clearTimeout(timer);
        timer = setTimeout(dismiss, remaining);
      }

      function pauseTimer() {
        if (dismissed) return;
        clearTimeout(timer);
        remaining = Math.max(400, remaining - (Date.now() - startedAt));
      }

      var closeBtn = item.querySelector("[data-flash-close]");
      if (closeBtn) closeBtn.addEventListener("click", dismiss);
      item.addEventListener("mouseenter", pauseTimer);
      item.addEventListener("mouseleave", startTimer);
      item.addEventListener("focusin", pauseTimer);
      item.addEventListener("focusout", startTimer);
      startTimer();
    });
  }

  // -- boot ------------------------------------------------------------------

  function boot() {
    showBannerIfNeeded();
    wireCopyButtons();
    wireContactBeacons();
    pageViewBeacon();
    wireRemoveConfirm();
    wireSwapForms();
    wireReportDialog();
    wireFlashBar();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
