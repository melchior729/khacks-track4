// "Connect Your AI" (/ai): copy buttons and the assistant switcher.
// Progressive enhancement: without JS every assistant's steps are shown
// stacked and the copy buttons stay hidden.
(function () {
  "use strict";

  var live = document.querySelector("[data-mcp-live]");

  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.top = "-1000px";
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    document.body.removeChild(ta);
    return ok ? Promise.resolve() : Promise.reject(new Error("copy failed"));
  }

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).catch(function () { return fallbackCopy(text); });
    }
    return fallbackCopy(text);
  }

  document.querySelectorAll("[data-copy-target]").forEach(function (btn) {
    var source = document.getElementById(btn.getAttribute("data-copy-target"));
    if (!source) return;
    var original = btn.textContent;
    var timer = null;
    btn.hidden = false;
    btn.addEventListener("click", function () {
      copyText(source.textContent.trim()).then(function () {
        btn.textContent = "Copied";
        btn.classList.add("is-copied");
        if (live) live.textContent = "Copied to clipboard.";
      }, function () {
        btn.textContent = "Selected";
        var range = document.createRange();
        range.selectNodeContents(source);
        var sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
      });
      clearTimeout(timer);
      timer = setTimeout(function () {
        btn.textContent = original;
        btn.classList.remove("is-copied");
        if (live) live.textContent = "";
      }, 2000);
    });
  });

  document.querySelectorAll("[data-mcp-tabs]").forEach(function (root) {
    var list = root.querySelector('[role="tablist"]');
    if (!list) return;
    var tabs = Array.prototype.slice.call(list.querySelectorAll('[role="tab"]'));
    var panels = tabs.map(function (tab) { return document.getElementById(tab.getAttribute("aria-controls")); });
    if (panels.some(function (p) { return !p; })) return;

    function select(index, focus) {
      tabs.forEach(function (tab, i) {
        var on = i === index;
        tab.setAttribute("aria-selected", on ? "true" : "false");
        tab.tabIndex = on ? 0 : -1;
        panels[i].hidden = !on;
      });
      if (focus) tabs[index].focus();
    }

    panels.forEach(function (panel, i) {
      panel.setAttribute("role", "tabpanel");
      panel.setAttribute("aria-labelledby", tabs[i].id);
      panel.tabIndex = 0;
    });
    tabs.forEach(function (tab, i) {
      tab.addEventListener("click", function () { select(i, false); });
      tab.addEventListener("keydown", function (e) {
        var next = null;
        if (e.key === "ArrowRight" || e.key === "ArrowDown") next = (i + 1) % tabs.length;
        else if (e.key === "ArrowLeft" || e.key === "ArrowUp") next = (i - 1 + tabs.length) % tabs.length;
        else if (e.key === "Home") next = 0;
        else if (e.key === "End") next = tabs.length - 1;
        if (next === null) return;
        e.preventDefault();
        select(next, true);
      });
    });

    root.classList.add("is-tabbed");
    list.hidden = false;
    select(0, false);
  });
})();
