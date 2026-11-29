/* Ask Fergie chat (/ask). Sends each question to /api/ask with the last few
   turns so follow-ups ("is it open?") make sense, and shows the answer in
   place. The conversation is kept only in this browser (localStorage): the
   server answers and forgets. The server escapes answers and only keeps links
   to pages on this site, so their HTML is safe to insert. Without JavaScript
   the box is a plain /search and the examples are plain links. */
(function () {
  var root = document.querySelector("[data-chat]");
  if (!root) return;
  var KEY = "fergie.ask.v1";
  var MAX_SAVED = 40;
  var log = root.querySelector("[data-chat-log]");
  var empty = root.querySelector("[data-chat-empty]");
  var form = root.querySelector("[data-chat-form]");
  var box = form.querySelector("textarea");
  var send = form.querySelector("button");
  var newChat = root.querySelector("[data-chat-new]");
  var messages = load();
  var busy = false;

  function load() {
    try { return JSON.parse(localStorage.getItem(KEY)) || []; } catch (e) { return []; }
  }

  function save() {
    try { localStorage.setItem(KEY, JSON.stringify(messages.slice(-MAX_SAVED))); } catch (e) { /* private mode */ }
  }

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
    empty.hidden = messages.length > 0;
    newChat.hidden = messages.length === 0;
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

  function ask(question) {
    question = (question || "").trim();
    if (!question || busy) return;
    busy = true;
    send.disabled = true;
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

    fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: question, history: turns }),
    })
      .then(function (r) { return r.json(); })
      .then(function (res) {
        if (!res.ok) throw new Error(res.error || "Something went wrong.");
        answer.innerHTML = res.data.answer_html;
        messages.push({ role: "assistant", text: res.data.answer || "", html: res.data.answer_html });
        save();
      })
      .catch(function (err) {
        answer.textContent = "";
        answer.appendChild(el("p", "chat__error",
          err && err.message && err.message !== "Failed to fetch" ? err.message : "Couldn't reach Fergie right now. Try again."));
        messages.pop();  // don't keep a question that got no answer
        save();
      })
      .then(function () {
        busy = false;
        send.disabled = false;
        refresh();
        scrollDown();
        box.focus();
      });
  }

  // Restore the saved conversation.
  messages.forEach(function (m) {
    if (m.role === "user") addUser(m.text);
    else addAnswer(m.html);
  });
  refresh();
  if (messages.length) scrollDown();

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
  root.querySelectorAll("[data-chat-ask]").forEach(function (link) {
    link.addEventListener("click", function (e) {
      e.preventDefault();
      ask(link.getAttribute("data-chat-ask"));
    });
  });
  // Search Manually carries the last question over to the plain search.
  var manual = document.querySelector("[data-chat-manual]");
  function syncManual() {
    if (!manual) return;
    var last = messages.filter(function (m) { return m.role === "user"; }).pop();
    manual.href = "/search" + (last ? "?q=" + encodeURIComponent(last.text) : "");
  }
  syncManual();

  // Arriving from the home page search (/ask?q=...): ask it straight away,
  // then drop it from the address so a reload doesn't ask again.
  var incoming = new URLSearchParams(window.location.search).get("q");
  if (incoming && incoming.trim()) {
    if (window.history.replaceState) window.history.replaceState(null, "", window.location.pathname);
    // A question from the home page starts a fresh chat.
    messages = [];
    save();
    log.querySelectorAll(".chat__msg").forEach(function (n) { n.remove(); });
    refresh();
    ask(incoming.trim());
  }

  newChat.addEventListener("click", function () {
    messages = [];
    save();
    log.querySelectorAll(".chat__msg").forEach(function (n) { n.remove(); });
    refresh();
    box.focus();
  });
})();
