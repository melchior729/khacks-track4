/* Ask Fergie on the home page: send the question to /api/ask and show the
   answer in place. Follow-up questions carry the last few turns so "is it
   open?" knows what "it" is. The server escapes the answer and only keeps
   links to pages on this site, so its HTML is safe to insert. Without
   JavaScript the form is a plain /search and the examples are plain links. */
(function () {
  var form = document.querySelector("[data-ask]");
  if (!form) return;
  var input = form.querySelector("input");
  var button = form.querySelector("button");
  var thread = document.querySelector(".ask__thread");
  var history = [];
  var busy = false;

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  }

  function resetButton() {
    var old = thread.querySelector(".ask__reset");
    if (old) old.remove();
    if (!history.length) return;
    var reset = el("button", "ask__reset", "Start Over");
    reset.type = "button";
    reset.addEventListener("click", function () {
      history = [];
      thread.textContent = "";
      input.value = "";
      input.focus();
    });
    thread.appendChild(reset);
  }

  function ask(question) {
    question = (question || "").trim();
    if (!question || busy) return;
    busy = true;
    button.disabled = true;

    var turn = el("div", "ask__turn");
    turn.appendChild(el("p", "ask__q", question));
    var answer = el("div", "ask__a");
    answer.appendChild(el("p", "ask__wait", "Looking it up…"));
    turn.appendChild(answer);
    var reset = thread.querySelector(".ask__reset");
    thread.insertBefore(turn, reset);
    turn.scrollIntoView({ block: "nearest", behavior: "smooth" });

    fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: question, history: history }),
    })
      .then(function (r) { return r.json(); })
      .then(function (res) {
        if (!res.ok) throw new Error(res.error || "Something went wrong.");
        answer.innerHTML = res.data.answer_html;
        history.push({ role: "user", content: question });
        if (res.data.answer) history.push({ role: "assistant", content: res.data.answer });
        history = history.slice(-6);
        input.value = "";
      })
      .catch(function (err) {
        answer.textContent = "";
        answer.appendChild(el("p", "ask__error",
          err && err.message && err.message !== "Failed to fetch" ? err.message : "Couldn't reach the town right now. Try again."));
      })
      .then(function () {
        busy = false;
        button.disabled = false;
        resetButton();
      });
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    ask(input.value);
  });

  document.querySelectorAll("[data-ask-example]").forEach(function (link) {
    link.addEventListener("click", function (e) {
      e.preventDefault();
      input.value = link.getAttribute("data-ask-example");
      ask(input.value);
    });
  });
})();
