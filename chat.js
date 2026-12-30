/* Chat assistant on every page: an "Ask" button that opens a panel. Answers come from /api/chat, which
   searches the same data as the Search page and cites the filings. Nothing is stored on the
   server; the conversation lives in this tab only.

   The chat is switched off for now (CEO, 30 Dec 2026): IN_THE_WORKS below. The button and the panel still show,
   the panel says "In the works!", nothing can be typed or sent, and the page never calls /api/chat (which is
   switched off on the server too). To switch it back on: IN_THE_WORKS = false here and MF_CHAT_ENABLED=1 on the server. */
(function () {
  "use strict";
  if (window.__mfChat) return;
  window.__mfChat = true;
  var VERSION = "20261230-works";
  var IN_THE_WORKS = true;
  var css = document.createElement("link");
  css.rel = "stylesheet";
  css.href = "chat.css?v=" + VERSION;
  document.head.appendChild(css);

  var history = [];
  var busy = false;

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  // Safe link: only SEC and this site.
  function safeUrl(u) {
    try {
      var url = new URL(u, window.location.href);
      if (url.protocol === "https:" && (/(^|\.)sec\.gov$/.test(url.hostname) || url.origin === window.location.origin)) return url.href;
    } catch (e) { /* not a URL */ }
    return null;
  }

  // Inline text with [label](url) links and **bold**, built without innerHTML.
  function inline(parent, text) {
    var re = /\[([^\]]+)\]\(([^)\s]+)\)|\*\*([^*]+)\*\*/g, last = 0, m;
    while ((m = re.exec(text))) {
      parent.appendChild(document.createTextNode(text.slice(last, m.index)));
      if (m[3]) {
        parent.appendChild(el("strong", null, m[3]));
      } else {
        var href = safeUrl(m[2]);
        if (href) {
          var a = el("a", null, m[1]);
          a.href = href; a.target = "_blank"; a.rel = "noopener";
          parent.appendChild(a);
        } else {
          parent.appendChild(document.createTextNode(m[1]));
        }
      }
      last = m.index + m[0].length;
    }
    parent.appendChild(document.createTextNode(text.slice(last)));
  }

  function render(text) {
    var box = document.createDocumentFragment(), list = null;
    text.split(/\n/).forEach(function (line) {
      var b = line.match(/^\s*[-*•]\s+(.*)$/);
      if (b) {
        if (!list) { list = el("ul"); box.appendChild(list); }
        var li = el("li"); inline(li, b[1]); list.appendChild(li);
        return;
      }
      list = null;
      var q = line.match(/^\s*>\s?(.*)$/);
      if (q) { var bq = el("blockquote"); inline(bq, q[1]); box.appendChild(bq); return; }
      var t = line.replace(/^#+\s*/, "").trim();
      if (t) { var p = el("p"); inline(p, t); box.appendChild(p); }
    });
    return box;
  }

  var fab = el("button", "chat-fab");
  fab.type = "button";
  fab.setAttribute("aria-label", "Ask a question about fund filings");
  fab.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>';
  fab.appendChild(document.createTextNode("Ask"));

  var panel = el("section", "chat-panel");
  panel.hidden = true;
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", "Ask about fund filings");
  var head = el("div", "chat-head");
  var mark = el("span", "site-mark", "MF");
  mark.setAttribute("aria-hidden", "true");
  var title = el("div");
  title.appendChild(el("strong", null, "Ask the filings"));
  title.appendChild(el("small", null, "Answers from public SEC filings, with links"));
  var close = el("button", "chat-close", "×");
  close.type = "button";
  close.setAttribute("aria-label", "Close");
  head.appendChild(mark); head.appendChild(title); head.appendChild(close);
  var log = el("div", "chat-log");
  log.setAttribute("aria-live", "polite");
  var form = el("form", "chat-form");
  form.setAttribute("role", "search");
  var input = el("textarea");
  input.rows = 1;
  input.maxLength = 2000;
  input.placeholder = "e.g. Which funds offer rights of accumulation?";
  input.setAttribute("aria-label", "Your question");
  var send = el("button", null, "Send");
  send.type = "submit";
  form.appendChild(input); form.appendChild(send);
  var fine = el("p", "chat-fine", "Pilot assistant. Not legal or investment advice. Check every answer against the linked SEC filing.");
  panel.appendChild(head); panel.appendChild(log); panel.appendChild(form); panel.appendChild(fine);

  function add(cls, node) {
    var m = el("div", "chat-msg " + cls);
    if (typeof node === "string") m.textContent = node; else m.appendChild(node);
    log.appendChild(m);
    log.scrollTop = log.scrollHeight;
    return m;
  }

  function inTheWorks() {
    var box = el("div", "chat-works");
    box.appendChild(el("strong", null, "In the works!"));
    var p = el("p", null, "The chat is switched off for now. In the meantime, ");
    var a = el("a", null, "Loadmap"); a.href = "waivers.html";
    var b = el("a", null, "Search"); b.href = "library.html";
    p.appendChild(a); p.appendChild(document.createTextNode(" and ")); p.appendChild(b);
    p.appendChild(document.createTextNode(" find the same filings, word for word."));
    box.appendChild(p);
    log.appendChild(box);
    input.disabled = true; send.disabled = true;
    input.placeholder = "In the works!";
  }

  function welcome() {
    if (IN_THE_WORKS) { inTheWorks(); return; }
    add("bot", render("Hi. I answer questions about mutual fund rules using the filings on this site, and I link every filing I use. Try one of these:"));
    var s = el("div", "chat-suggest");
    ["What is the Names Rule 80% policy of AGTHX?", "Which funds waive sales charges for retirement plans?",
     "Which funds are liquidating?", "How long is a letter of intent period at Growth Fund of America?"].forEach(function (q) {
      var b = el("button", null, q);
      b.type = "button";
      b.addEventListener("click", function () { ask(q); });
      s.appendChild(b);
    });
    log.appendChild(s);
  }

  function ask(q) {
    q = (q || "").trim();
    if (!q || busy || IN_THE_WORKS) return;
    busy = true; send.disabled = true;
    add("user", q);
    history.push({ role: "user", content: q });
    var wait = el("span", "chat-typing");
    wait.appendChild(el("span")); wait.appendChild(el("span")); wait.appendChild(el("span"));
    var pending = add("bot", wait);
    fetch("api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ messages: history.slice(-12) }) })
      .then(function (r) { return r.json().then(function (b) { return { ok: r.ok, body: b }; }); })
      .then(function (r) {
        pending.remove();
        if (!r.ok) throw new Error(r.body && r.body.error || "error");
        var m = add("bot", render(r.body.answer || ""));
        history.push({ role: "assistant", content: r.body.answer || "" });
        if (r.body.sources && r.body.sources.length) {
          var src = el("div", "chat-sources", "Filings used:");
          r.body.sources.slice(0, 8).forEach(function (s) {
            var href = safeUrl(s.url);
            if (!href) return;
            var a = el("a", null, (s.title || "Filing") + " · " + (s.form || "") + " " + (s.filing_date || ""));
            a.href = href; a.target = "_blank"; a.rel = "noopener";
            src.appendChild(a);
          });
          m.appendChild(src);
        }
      })
      .catch(function (e) {
        if (pending.parentNode) pending.remove();
        history.pop();
        add("note", e.message === "error" ? "Something went wrong. Please try again." : e.message);
      })
      .then(function () { busy = false; send.disabled = false; input.focus(); });
  }

  fab.addEventListener("click", function () {
    panel.hidden = false; fab.hidden = true;
    if (!log.childNodes.length) welcome();
    if (IN_THE_WORKS) close.focus(); else input.focus();
  });
  close.addEventListener("click", function () { panel.hidden = true; fab.hidden = false; fab.focus(); });
  form.addEventListener("submit", function (e) { e.preventDefault(); var q = input.value; input.value = ""; ask(q); });
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit ? form.requestSubmit() : form.dispatchEvent(new Event("submit")); }
  });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !panel.hidden) close.click(); });

  // Switched off: the button shows, the panel says "In the works!", and the service is never called.
  if (IN_THE_WORKS) {
    document.body.appendChild(fab);
    document.body.appendChild(panel);
    return;
  }
  // Show the button only when the service answers that it is set up (API key present on the server).
  fetch("api/chat", { headers: { Accept: "application/json" } })
    .then(function (r) { return r.ok ? r.json() : { ready: false }; })
    .then(function (b) {
      if (!b || !b.ready) return;
      document.body.appendChild(fab);
      document.body.appendChild(panel);
    })
    .catch(function () { /* no chat service: no button */ });
})();
