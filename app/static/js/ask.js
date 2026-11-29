/* Ask Fergie chat (/ask). Sends each question to /api/ask with the last few
   turns so follow-ups ("is it open?") make sense, and shows the answer in
   place. Verified business owners also get a Public / My Business toggle
   backed by a separate read-only owner slice (aggregated traffic + board
   mentions). Conversations stay in localStorage on this browser only. */
(function () {
  var root = document.querySelector("[data-chat]");
  if (!root) return;
  var PUBLIC_KEY = "fergie.ask.v1";
  var MAX_SAVED = 40;
  var log = root.querySelector("[data-chat-log]");
  var empty = root.querySelector("[data-chat-empty]");
  var introEl = root.querySelector("[data-chat-intro]");
  var suggestEl = root.querySelector("[data-chat-suggest]");
  var form = root.querySelector("[data-chat-form]");
  var box = form.querySelector("textarea");
  var send = form.querySelector("button");
  var newChat = root.querySelector("[data-chat-new]");
  var finePublic = root.querySelector("[data-chat-fine-public]");
  var fineOwner = root.querySelector("[data-chat-fine-owner]");
  var dashLink = root.querySelector("[data-owner-dash-link]");
  var modeButtons = root.querySelectorAll("[data-mode-btn]");
  var bizSelect = root.querySelector("[data-owner-select]");

  var ownerConfig = null;
  var cfgEl = document.getElementById("chat-owner-config");
  if (cfgEl) {
    try { ownerConfig = JSON.parse(cfgEl.textContent || "{}"); } catch (e) { ownerConfig = null; }
  }

  var mode = root.getAttribute("data-owner-mode") === "1" && ownerConfig ? "owner" : "public";
  var businessId = root.getAttribute("data-owner-biz") || (ownerConfig && ownerConfig.businesses && ownerConfig.businesses[0] ? ownerConfig.businesses[0].id : "");
  var busy = false;
  var reqSeq = 0;

  function activeBusiness() {
    if (!ownerConfig || !ownerConfig.businesses) return null;
    for (var i = 0; i < ownerConfig.businesses.length; i++) {
      if (ownerConfig.businesses[i].id === businessId) return ownerConfig.businesses[i];
    }
    return ownerConfig.businesses[0] || null;
  }

  function storageKey() {
    if (mode === "owner" && businessId) return "fergie.ask.owner." + businessId + ".v1";
    return PUBLIC_KEY;
  }

  function load() {
    try { return JSON.parse(localStorage.getItem(storageKey())) || []; } catch (e) { return []; }
  }

  function save() {
    try { localStorage.setItem(storageKey(), JSON.stringify(messages.slice(-MAX_SAVED))); } catch (e) { /* private mode */ }
  }

  var messages = load();

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  }

  function addUser(text) {
    var row = el("div", "chat__msg chat__msg--user");
    row.appendChild(el("div", "chat__bubble", text));
    log.appendChild(row);
  }

  function addAnswer(html) {
    var row = el("div", "chat__msg chat__answer");
    if (html) row.innerHTML = html;
    log.appendChild(row);
    return row;
  }

  function refresh() {
    empty.hidden = messages.length > 0 || !!log.querySelector(".chat__msg");
  }

  function renderMessages() {
    log.querySelectorAll(".chat__msg").forEach(function (n) { n.remove(); });
    messages.forEach(function (m) {
      if (m.role === "user") addUser(m.text);
      else addAnswer(m.html);
    });
    refresh();
  }

  function bindSuggestionLinks() {
    root.querySelectorAll("[data-chat-ask]").forEach(function (link) {
      link.addEventListener("click", function (e) {
        e.preventDefault();
        ask(link.getAttribute("data-chat-ask"));
      });
    });
  }

  function syncModeUI() {
    var biz = activeBusiness();
    var isOwner = mode === "owner" && !!biz;
    Array.prototype.forEach.call(modeButtons, function (btn) {
      var target = btn.getAttribute("data-mode-btn");
      btn.setAttribute("aria-pressed", (target === (isOwner ? "owner" : "public")) ? "true" : "false");
    });
    if (bizSelect) {
      bizSelect.hidden = !isOwner;
      if (biz) bizSelect.value = biz.id;
    }
    if (finePublic) finePublic.hidden = isOwner;
    if (fineOwner) fineOwner.hidden = !isOwner;
    if (dashLink && biz) dashLink.href = "/dashboard/owner/" + encodeURIComponent(biz.id);

    if (introEl && ownerConfig) {
      if (isOwner) {
        introEl.textContent = "";
        introEl.appendChild(document.createTextNode("Ask about "));
        var strong = document.createElement("strong");
        strong.textContent = biz.name;
        introEl.appendChild(strong);
        introEl.appendChild(document.createTextNode(
          biz.plus
            ? "'s traffic, search terms, popular times, or what neighbours are saying on the community board."
            : "'s views, leads, listing, or what neighbours are saying on the community board."
        ));
      } else {
        introEl.textContent =
          "Ask about businesses, opening hours, events, road closures or the community board. Answers come only from Fergie's own listings, with links to each. No account needed, and your chat stays on this device.";
      }
    }

    if (suggestEl && ownerConfig) {
      var list = isOwner ? biz.suggestions : ownerConfig.publicSuggestions;
      suggestEl.textContent = "";
      (list || []).forEach(function (q) {
        var li = document.createElement("li");
        var a = document.createElement("a");
        a.href = "/search?q=" + encodeURIComponent(q);
        a.setAttribute("data-chat-ask", q);
        a.textContent = q;
        li.appendChild(a);
        suggestEl.appendChild(li);
      });
      bindSuggestionLinks();
    }

    box.placeholder = isOwner ? ("Ask about " + biz.name + "…") : "Ask about Fergie…";
  }

  function syncUrl() {
    if (!window.history.replaceState) return;
    var url = window.location.pathname;
    if (mode === "owner" && businessId) {
      url += "?mode=owner&business=" + encodeURIComponent(businessId);
    }
    window.history.replaceState(null, "", url);
  }

  function switchMode(nextMode, nextBiz) {
    reqSeq += 1;
    busy = false;
    send.disabled = false;
    mode = (nextMode === "owner" && ownerConfig) ? "owner" : "public";
    if (nextBiz) businessId = nextBiz;
    messages = load();
    syncModeUI();
    renderMessages();
    syncManual();
    syncUrl();
    if (messages.length) scrollDown();
  }

  function scrollDown() {
    form.scrollIntoView({ block: "end", behavior: "smooth" });
  }

  function grow() {
    box.style.height = "auto";
    box.style.height = Math.min(box.scrollHeight + 2, 216) + "px";
  }

  function history() {
    // Plain-text turns for the model; answers from plain search have no text.
    return messages
      .filter(function (m) { return m.text; })
      .slice(-6)
      .map(function (m) { return { role: m.role, content: m.text }; });
  }

  // Search Manually carries the last question over to the plain search.
  var manual = document.querySelector("[data-chat-manual]");
  function syncManual() {
    if (!manual) return;
    var last = messages.filter(function (m) { return m.role === "user"; }).pop();
    manual.href = "/search" + (last ? "?q=" + encodeURIComponent(last.text) : "");
  }

  function ask(question) {
    question = (question || "").trim();
    if (!question || busy) return;
    busy = true;
    send.disabled = true;
    var seq = ++reqSeq;
    var turns = history();
    messages.push({ role: "user", text: question });
    syncManual();
    addUser(question);
    refresh();
    var answer = addAnswer();
    answer.appendChild(el("p", "chat__wait", "Looking it up"));
    box.value = "";
    grow();
    scrollDown();

    var payload = { question: question, history: turns };
    if (mode === "owner" && businessId) {
      payload.mode = "owner";
      payload.business_id = businessId;
    }

    fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
      .then(function (r) { return r.json(); })
      .then(function (res) {
        if (seq !== reqSeq) return;
        if (!res.ok) throw new Error(res.error || "Something went wrong.");
        answer.innerHTML = res.data.answer_html;
        messages.push({ role: "assistant", text: res.data.answer || "", html: res.data.answer_html });
        save();
      })
      .catch(function (err) {
        if (seq !== reqSeq) return;
        answer.textContent = "";
        answer.appendChild(el("p", "chat__error",
          err && err.message && err.message !== "Failed to fetch" ? err.message : "Couldn't reach Fergie right now. Try again."));
        messages.pop();  // don't keep a question that got no answer
        save();
      })
      .then(function () {
        if (seq !== reqSeq) return;
        busy = false;
        send.disabled = false;
        refresh();
        scrollDown();
        box.focus();
      });
  }

  // Initial render.
  renderMessages();
  bindSuggestionLinks();
  syncManual();
  if (messages.length) scrollDown();

  Array.prototype.forEach.call(modeButtons, function (btn) {
    btn.addEventListener("click", function () {
      switchMode(btn.getAttribute("data-mode-btn"), businessId);
    });
  });
  if (bizSelect) {
    bizSelect.addEventListener("change", function () {
      switchMode("owner", bizSelect.value);
    });
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    ask(box.value);
  });
  box.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      ask(box.value);
    }
  });
  box.addEventListener("input", grow);

  // Arriving from the home page or owner dashboard (/ask?q=... or /ask?mode=owner&business=...&q=...):
  // ask it straight away, then drop q from the address so a reload doesn't ask again.
  var incoming = new URLSearchParams(window.location.search).get("q");
  if (incoming && incoming.trim()) {
    syncUrl();
    messages = [];
    save();
    renderMessages();
    ask(incoming.trim());
  }

  newChat.addEventListener("click", function () {
    reqSeq += 1;
    busy = false;
    send.disabled = false;
    messages = [];
    save();
    renderMessages();
    syncManual();
    box.focus();
  });
})();
