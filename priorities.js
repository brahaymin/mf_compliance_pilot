(function () {
  "use strict";

  const state = { tier: "all", ready: "all", groups: [] };

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.entries(attrs).forEach(([k, v]) => {
        if (v == null || v === false) return;
        if (k === "class") node.className = v;
        else if (k === "html") node.innerHTML = v;
        else if (k === "text") node.textContent = v;
        else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
        else node.setAttribute(k, v === true ? "" : v);
      });
    }
    (children || []).forEach((c) => { if (c) node.appendChild(c); });
    return node;
  }

  function ideaVisible(idea) {
    if (state.tier !== "all" && idea.tier !== state.tier) return false;
    if (state.ready === "ready" && !idea.ready) return false;
    if (state.ready === "awaiting" && idea.ready) return false;
    return true;
  }

  function sourceBlock(idea) {
    const wrap = el("dd");
    if (idea.sources && idea.sources.length) {
      const ul = el("ul", { class: "source-list" });
      idea.sources.forEach((s) => {
        ul.appendChild(el("li", {}, [
          el("a", { href: s.url, target: "_blank", rel: "noopener noreferrer", text: s.label }),
        ]));
      });
      wrap.appendChild(ul);
    }
    if (idea.source_note) wrap.appendChild(el("p", { class: "source-note", text: idea.source_note }));
    if (!idea.sources?.length && !idea.source_note) {
      wrap.appendChild(el("p", { class: "source-note", text: "No direct source URL in the approved priorities document." }));
    }
    return wrap;
  }

  function renderIdea(idea) {
    const card = el("article", {
      class: "card idea-card " + (idea.ready ? "ready" : "awaiting"),
      id: idea.id,
    }, [
      el("div", { class: "card-top" }, [
        el("span", { class: "chip " + (idea.tier === "P1" ? "tier-p1" : idea.tier === "P2" ? "tier-p2" : "tier-p3"), text: idea.tier }),
        el("span", { class: "chip " + (idea.ready ? "ready-yes" : "ready-no"), text: idea.readiness }),
        el("span", { class: "chip", text: idea.id }),
      ]),
      el("h3", { text: idea.title }),
      el("dl", { class: "dl" }, [
        el("dt", { text: "The issue" }),
        el("dd", { text: idea.issue }),
        el("dt", { text: "Why it matters" }),
        el("dd", { text: idea.why }),
        el("dt", { text: "Source" }),
        sourceBlock(idea),
        el("dt", { text: "How the database helps" }),
        el("dd", { text: idea.db }),
      ]),
    ]);
    if (idea.needs) {
      card.querySelector("dl").appendChild(el("dt", { text: "Waiting on" }));
      card.querySelector("dl").appendChild(el("dd", { text: idea.needs }));
    }
    return card;
  }

  function renderList() {
    const root = document.getElementById("priorityList");
    const counts = document.getElementById("priorityCounts");
    root.innerHTML = "";
    let shown = 0;
    let ready = 0;
    let awaiting = 0;
    state.groups.forEach((group) => {
      const ideas = group.ideas.filter(ideaVisible);
      if (!ideas.length) return;
      shown += ideas.length;
      ideas.forEach((i) => { if (i.ready) ready += 1; else awaiting += 1; });
      const section = el("section", { class: "issue-group", "aria-labelledby": "g-" + group.id }, [
        el("h2", { id: "g-" + group.id, text: group.title }),
        el("p", { class: "issue-blurb", text: group.blurb }),
        el("div", { class: "idea-grid" }, ideas.map(renderIdea)),
      ]);
      root.appendChild(section);
    });
    if (!shown) {
      root.appendChild(el("p", { class: "empty", text: "No priorities match this filter." }));
    }
    counts.textContent = "Showing " + shown + " of 39 ideas (" + ready + " ready now, " + awaiting + " awaiting data).";
  }

  function setFilter(kind, value) {
    state[kind] = value;
    document.querySelectorAll("#filterBar [data-kind='" + kind + "']").forEach((btn) => {
      btn.setAttribute("aria-pressed", btn.getAttribute("data-value") === value ? "true" : "false");
    });
    renderList();
  }

  function renderFilters() {
    const bar = document.getElementById("filterBar");
    const groups = [
      { kind: "tier", options: [["all", "All tiers"], ["P1", "First priority"], ["P2", "Second priority"], ["P3", "Later"]] },
      { kind: "ready", options: [["all", "All readiness"], ["ready", "Ready now"], ["awaiting", "Awaiting data"]] },
    ];
    groups.forEach((g, idx) => {
      if (idx) bar.appendChild(el("span", { class: "sr-only", text: "and" }));
      g.options.forEach(([value, label]) => {
        const pressed = state[g.kind] === value;
        bar.appendChild(el("button", {
          type: "button",
          class: "chip-btn",
          "data-kind": g.kind,
          "data-value": value,
          "aria-pressed": pressed ? "true" : "false",
          text: label,
          onclick: () => setFilter(g.kind, value),
        }));
      });
    });
  }

  // The list comes from the database through the API (data.js); the page keeps no data file.
  window.MF_DATA.get("priorities_ideas", "the priorities list").then((ideas) => {
    state.groups = ideas.groups || [];
    renderFilters();
    renderList();
  }).catch(() => {
    const counts = document.getElementById("priorityCounts");
    if (counts) counts.textContent = "Could not load the priorities list. Try again in a moment.";
  });
})();
