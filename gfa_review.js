(function () {
  "use strict";
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function slug(s) { return "g-" + s.toLowerCase().replace(/[^a-z0-9]+/g, "-"); }
  function field(label, value) {
    var d = el("div");
    d.appendChild(el("dt", null, label));
    var dd = el("dd", value ? null : "none", value || "—");
    d.appendChild(dd);
    return d;
  }
  function tierTable(cls, tiers) {
    var t = el("table", "gfa-tier");
    t.appendChild(el("caption", null, "Class " + cls + " sales charge by purchase amount (percent, as filed; page " + tiers[0].page + ")"));
    var h = el("tr");
    ["Row", "Purchase amount", "% of offering price", "% of net amount invested", "Dealer commission %", "Exact-spot anchor"].forEach(function (c) { h.appendChild(el("th", null, c)); });
    t.appendChild(h);
    tiers.forEach(function (r) {
      var tr = el("tr");
      [r.row, r.range, r.offering, r.net, r.dealer, r.anchor_fragment].forEach(function (v, i) {
        var td = el("td", null, String(v));
        if (i === 5) td.style.fontFamily = "var(--mono)", td.style.fontSize = "0.76rem", td.style.overflowWrap = "anywhere";
        tr.appendChild(td);
      });
      t.appendChild(tr);
    });
    return t;
  }
  function render(d) {
    var meta = document.getElementById("gfa-meta");
    function m(k, v, href) {
      var dt = el("dt", null, k), dd = el("dd");
      if (href) { var a = el("a", null, v); a.href = href; a.target = "_blank"; a.rel = "noopener"; dd.appendChild(a); } else dd.textContent = v;
      meta.appendChild(dt); meta.appendChild(dd);
    }
    m("Fund", d.fund + " (" + d.series_id + ")");
    m("Accession", d.accession);
    m("Filed", d.filing_date);
    m("EDGAR index", d.index_url, d.index_url);
    m("Rows", String(d.row_count));
    document.getElementById("review-banner").textContent = d.banner;

    var toc = document.getElementById("gfa-toc");
    [["Breakpoint tier table", "gfa-tiers"]].concat(d.groups.map(function (g) { return [g.issue + " (" + g.rows.length + ")", slug(g.issue)]; }), [["Open questions", "gfa-questions"]]).forEach(function (p) {
      var a = el("a", null, p[0]); a.href = "#" + p[1]; toc.appendChild(a);
    });

    var ts = document.getElementById("gfa-tiers");
    ts.className = "gfa-sec";
    ts.appendChild(el("h2", null, "Breakpoint tier table"));
    ts.appendChild(el("p", "gfa-note", "Built from the breakpoint_tier rows below. Values are as filed; the Class A and 529-A tables repeat the same ranges."));
    var by = {};
    d.tiers.forEach(function (t) { (by[t.classes] = by[t.classes] || []).push(t); });
    Object.keys(by).forEach(function (k) { ts.appendChild(tierTable(k, by[k])); });

    var rs = document.getElementById("gfa-rows");
    d.groups.forEach(function (g) {
      var s = el("section", "gfa-sec"); s.id = slug(g.issue);
      s.appendChild(el("h2", null, g.issue + " (" + g.rows.length + " rows)"));
      if (g.cite) s.appendChild(el("p", "gfa-cite", "Regulator cite: " + g.cite));
      g.rows.forEach(function (r) {
        var c = el("article", "gfa-row"); c.setAttribute("data-row", r.row);
        var h = el("h3"); h.appendChild(el("span", "pg", "Page " + r.page)); h.appendChild(document.createTextNode(" · row " + r.row));
        c.appendChild(h);
        var dl = el("dl", "gfa-fields");
        dl.appendChild(field("Page", String(r.page)));
        dl.appendChild(field("Rule type", r.rule_type));
        dl.appendChild(field("Classes", r.classes));
        dl.appendChild(field("Charge type", r.charge_type));
        var pt = field("Plan types", r.plan_types); pt.style.gridColumn = "1 / -1"; dl.appendChild(pt);
        c.appendChild(dl);
        c.appendChild(el("p", "gfa-summary", r.summary));
        c.appendChild(el("blockquote", "gfa-text", r.exact_text));
        var lp = el("p", "gfa-link");
        if (r.pending_reason) {
          lp.appendChild(el("span", "gfa-flag", "Exact-spot link pending")); lp.appendChild(document.createTextNode(" " + r.pending_reason + " "));
          var pa = el("a", null, "Open filing (no highlight)"); pa.href = d.doc_url; pa.target = "_blank"; pa.rel = "noopener"; lp.appendChild(pa);
        } else if (r.anchor_fragment) {
          var a = el("a", null, "Open filing at this spot"); a.href = d.doc_url + r.anchor_fragment; a.target = "_blank"; a.rel = "noopener";
          lp.appendChild(a); lp.appendChild(document.createTextNode(" "));
          lp.appendChild(el("code", null, d.doc_url + r.anchor_fragment));
          if (r.landing !== "landed") { lp.appendChild(document.createTextNode(" ")); lp.appendChild(el("span", "gfa-flag", "Not verified: " + (r.landing || "untested") + (r.landing_note ? " (" + r.landing_note + ")" : ""))); }
        } else lp.textContent = "Exact-spot link: missing";
        c.appendChild(lp);
        s.appendChild(c);
      });
      rs.appendChild(s);
    });

    var q = document.getElementById("gfa-questions");
    q.className = "gfa-sec gfa-q";
    q.appendChild(el("h2", null, "Open questions"));
    d.open_questions.forEach(function (sec) {
      q.appendChild(el("h3", null, sec.title + " (" + sec.items.length + ")"));
      var ul = el("ul");
      sec.items.forEach(function (i) { ul.appendChild(el("li", null, i)); });
      q.appendChild(ul);
    });
    var st = document.getElementById("status");
    var L = d.landing_summary || {};
    var bad = (L.failed || 0) + (L.untested || 0) + (L.pending || 0);
    st.textContent = d.row_count + " rows. Ordinal-verified headless-Chrome landing check on the cached filing: " + (L.landed || 0) + " verified landed, " + (L.failed || 0) + " failed, " + (L.untested || 0) + " untested, " + (L.pending || 0) + " link pending." + (bad ? " Rows marked \"Not verified\" or \"pending\" are not confirmed to highlight the intended passage." : "");
    st.className = bad ? "notice warn" : "notice info";
  }
  fetch("gfa_review.json", { cache: "no-store" }).then(function (r) { return r.json(); }).then(render).catch(function (e) {
    var st = document.getElementById("status"); st.textContent = "Could not load gfa_review.json: " + e; st.className = "notice error";
  });
})();
