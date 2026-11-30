(function () {
  "use strict";

  var ASSET_VERSION = (document.documentElement.getAttribute("data-asset-version") || "1").replace(/[^\w.-]/g, "");
  var STRUCTURED_URL = "structured_rules_sample.json?v=" + ASSET_VERSION;
  var ISSUE_MAP_URL = "issue_map.json?v=" + ASSET_VERSION;
  var LEGACY_URL = "sample_rules.json?v=" + ASSET_VERSION;
  var SEC_URL_RE = /^https:\/\/(?:www\.)?sec\.gov\//i;

  var CATEGORY_LABELS = {
    sales_charge_waiver: "Sales charge waiver",
    roa: "ROA",
    loi: "LOI",
    breakpoint_schedule: "Breakpoint schedule",
    waiver_limitation: "Waiver limitation",
  };

  var WAIVER_TYPE_LABELS = {
    front_end: "Front-end",
    cdsc: "CDSC",
    intermediary_front_end: "Intermediary front-end",
    intermediary_cdsc: "Intermediary CDSC",
    intermediary_discount: "Intermediary discount",
  };

  var state = {
    mode: "structured", // structured | legacy
    structured: { rules: [], meta: null, filings: {}, chains: {} },
    legacy: { rules: [], meta: null, loaded: false, loading: false, error: null },
    query: "",
    category: "",
    status: "current",
    fundFamily: "",
    waiverType: "",
    intermediary: "",
    issueId: "",
    issues: [],
    matchIndex: {},
    openTimelines: false,
  };

  var els = {
    status: document.getElementById("status"),
    metaBar: document.getElementById("metaBar"),
    results: document.getElementById("results"),
    count: document.getElementById("resultCount"),
    search: document.getElementById("searchInput"),
    clear: document.getElementById("clearBtn"),
    form: document.getElementById("searchForm"),
    snapshot: document.getElementById("snapshotInfo"),
    structuredFilters: document.getElementById("structuredFilters"),
    categoryChips: document.getElementById("categoryChips"),
    fundFamilyFilter: document.getElementById("fundFamilyFilter"),
    statusFilter: document.getElementById("statusFilter"),
    waiverTypeFilter: document.getElementById("waiverTypeFilter"),
    intermediaryFilter: document.getElementById("intermediaryFilter"),
    tabStructured: document.getElementById("tabStructured"),
    tabLegacy: document.getElementById("tabLegacy"),
    issuePills: document.getElementById("issuePills"),
    issueSelect: document.getElementById("issueSelect"),
    issueBlurb: document.getElementById("issueBlurb"),
    issueSources: document.getElementById("issueSources"),
    issueContext: document.getElementById("issueContext"),
  };

  function setStatus(kind, message) {
    if (!els.status) return;
    els.status.className = "notice " + kind;
    els.status.textContent = message;
    els.status.hidden = !message;
  }

  function text(node, value) {
    node.textContent = value == null ? "" : String(value);
  }

  function familySlug(name) {
    return String(name || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  }

  function safeSecUrl(url) {
    if (!url || typeof url !== "string") return null;
    var trimmed = url.trim();
    if (!SEC_URL_RE.test(trimmed)) return null;
    try {
      var u = new URL(trimmed);
      if (u.protocol !== "https:") return null;
      if (u.hostname !== "www.sec.gov" && u.hostname !== "sec.gov") return null;
      return u.toString();
    } catch (e) {
      return null;
    }
  }

  function normalize(s) {
    return String(s || "")
      .toLowerCase()
      .replace(/\s+/g, " ")
      .trim();
  }

  function escapeRegExp(s) {
    return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function appendHighlighted(container, value, q) {
    var raw = value == null ? "" : String(value);
    if (!q) {
      container.appendChild(document.createTextNode(raw));
      return;
    }
    var re;
    try {
      re = new RegExp(escapeRegExp(q), "ig");
    } catch (e) {
      container.appendChild(document.createTextNode(raw));
      return;
    }
    var last = 0;
    var match;
    while ((match = re.exec(raw)) !== null) {
      if (match.index > last) {
        container.appendChild(document.createTextNode(raw.slice(last, match.index)));
      }
      var mark = document.createElement("mark");
      mark.className = "mark";
      mark.textContent = match[0];
      container.appendChild(mark);
      last = match.index + match[0].length;
      if (match[0].length === 0) re.lastIndex += 1;
    }
    if (last < raw.length) {
      container.appendChild(document.createTextNode(raw.slice(last)));
    }
  }

  function categoryLabel(cat) {
    return CATEGORY_LABELS[cat] || cat || "Rule";
  }

  function waiverLabel(wt) {
    return WAIVER_TYPE_LABELS[wt] || wt || "";
  }

  function companyUrl(id) {
    if (!id || !/^[A-Z0-9]{6,10}$/i.test(String(id))) return null;
    return "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=" + encodeURIComponent(id) + "&owner=include&count=40";
  }

  function ruleIssueText(r) {
    return [r.description, r.condition_text, r.source_snippet, r.intermediary].map(function (x) { return x || ""; }).join(" ");
  }

  function matchesClause(rule, clause) {
    if (clause.categories && clause.categories.indexOf(rule.category) === -1) return false;
    if (clause.waiver_types && clause.waiver_types.indexOf(rule.waiver_type) === -1) return false;
    if (clause.require_intermediary && !String(rule.intermediary || "").trim()) return false;
    if (clause.text_regex && !new RegExp(clause.text_regex, "i").test(ruleIssueText(rule))) return false;
    return true;
  }

  function matchesIssue(rule, issue) {
    var clauses = (issue && issue.match) || [];
    for (var i = 0; i < clauses.length; i++) {
      if (matchesClause(rule, clauses[i])) return true;
    }
    return false;
  }

  function currentIssue() {
    for (var i = 0; i < state.issues.length; i++) {
      if (state.issues[i].id === state.issueId) return state.issues[i];
    }
    return null;
  }

  function buildMatchIndex() {
    state.matchIndex = {};
    state.issues.forEach(function (issue) {
      state.matchIndex[issue.id] = state.structured.rules.filter(function (r) { return matchesIssue(r, issue); });
    });
  }

  function allFamilies() {
    var seen = {};
    var out = [];
    state.structured.rules.forEach(function (r) {
      var f = r.fund_family;
      if (f && !seen[f]) {
        seen[f] = true;
        out.push(f);
      }
    });
    out.sort();
    return out;
  }

  function coverageGapFamilies(issue) {
    if (!issue || issue.tier !== "P1") return [];
    if (state.status !== "current") return [];
    if (normalize(state.query)) return [];
    if (state.mode !== "structured") return [];
    var families = state.fundFamily ? [state.fundFamily] : allFamilies();
    var matched = state.matchIndex[issue.id] || [];
    return families.filter(function (fam) {
      return !matched.some(function (r) { return r.status === "current" && r.fund_family === fam; });
    });
  }

  function renderIssuePicker() {
    if (!els.issuePills && !els.issueSelect) return;
    var issue = currentIssue();
    if (els.issuePills) {
      els.issuePills.innerHTML = "";
      var allBtn = document.createElement("button");
      allBtn.type = "button";
      allBtn.className = "issue-pill";
      allBtn.setAttribute("role", "option");
      allBtn.setAttribute("aria-selected", state.issueId ? "false" : "true");
      text(allBtn, "All issues");
      allBtn.addEventListener("click", function () { selectIssue(""); });
      els.issuePills.appendChild(allBtn);
      state.issues.forEach(function (item) {
        var pill = document.createElement("button");
        pill.type = "button";
        pill.className = "issue-pill";
        pill.setAttribute("role", "option");
        pill.setAttribute("aria-selected", item.id === state.issueId ? "true" : "false");
        var tier = document.createElement("span");
        tier.className = "tier";
        text(tier, item.tier);
        pill.appendChild(tier);
        pill.appendChild(document.createTextNode(item.title));
        pill.addEventListener("click", function () { selectIssue(item.id); });
        els.issuePills.appendChild(pill);
      });
    }
    if (els.issueSelect) {
      els.issueSelect.innerHTML = "";
      var optAll = document.createElement("option");
      optAll.value = "";
      text(optAll, "All issues");
      els.issueSelect.appendChild(optAll);
      state.issues.forEach(function (item) {
        var opt = document.createElement("option");
        opt.value = item.id;
        text(opt, item.tier + " — " + item.title);
        els.issueSelect.appendChild(opt);
      });
      els.issueSelect.value = state.issueId;
    }
    if (els.issueBlurb) text(els.issueBlurb, issue ? issue.blurb : "");
    if (els.issueSources) {
      els.issueSources.innerHTML = "";
      if (issue && issue.sources) {
        issue.sources.forEach(function (src) {
          if (!src.url || !/^https:\/\//.test(src.url)) return;
          var a = document.createElement("a");
          a.href = src.url;
          a.rel = "noopener noreferrer";
          a.target = "_blank";
          text(a, src.label || src.url);
          els.issueSources.appendChild(a);
        });
      }
    }
    if (els.issueContext) els.issueContext.hidden = !issue;
  }

  function selectIssue(id) {
    state.issueId = id || "";
    renderIssuePicker();
    render();
  }

  function idLink(value, label) {
    var wrap = document.createElement("div");
    var dt = document.createElement("dt");
    text(dt, label);
    var dd = document.createElement("dd");
    var href = companyUrl(value);
    if (href) {
      var a = document.createElement("a");
      a.href = href;
      a.rel = "noopener noreferrer";
      a.target = "_blank";
      text(a, value);
      dd.appendChild(a);
    } else {
      text(dd, value || "—");
    }
    wrap.appendChild(dt);
    wrap.appendChild(dd);
    return wrap;
  }

  function renderIdList(values, label, limit) {
    var frag = document.createDocumentFragment();
    var list = values || [];
    var shown = list.slice(0, limit || 4);
    shown.forEach(function (v) { frag.appendChild(idLink(v, label)); });
    if (list.length > shown.length) {
      var more = document.createElement("div");
      var dt = document.createElement("dt");
      text(dt, "");
      var dd = document.createElement("dd");
      dd.className = "more-ids";
      text(dd, "+" + (list.length - shown.length) + " more " + label.toLowerCase() + (list.length - shown.length === 1 ? "" : "s"));
      more.appendChild(dt);
      more.appendChild(dd);
      frag.appendChild(more);
    }
    if (!list.length) {
      frag.appendChild(idLink("", label));
    }
    return frag;
  }

  function renderGap(family, issue) {
    var card = document.createElement("article");
    card.className = "card gap-card";
    var badge = document.createElement("div");
    badge.className = "gap-badge";
    text(badge, "Coverage gap");
    card.appendChild(badge);
    var h = document.createElement("h2");
    h.className = "card-title";
    text(h, family);
    card.appendChild(h);
    var p = document.createElement("p");
    p.className = "desc";
    text(p, "No current rules in this sample map to “" + issue.title + "” for this family. That is a coverage gap for a first-priority issue.");
    card.appendChild(p);
    return card;
  }

  function matchesStructured(rule, q) {
    if (!q) return true;
    var hay = [
      rule.fund_family,
      rule.description,
      rule.condition_text,
      rule.source_snippet,
      rule.form_type,
      rule.accession,
      rule.source,
      rule.waiver_type,
      rule.intermediary,
      rule.notes,
      rule.amendment_note,
      rule.status,
      categoryLabel(rule.category),
      (rule.tickers || []).join(" "),
      (rule.ciks || []).join(" "),
      (rule.series_ids || []).join(" "),
      (rule.class_ids || []).join(" "),
    ]
      .map(normalize)
      .join("\n");
    return hay.indexOf(q) !== -1;
  }

  function matchesLegacy(rule, q) {
    if (!q) return true;
    var hay = [
      rule.ticker,
      rule.family,
      rule.fund_name,
      rule.description,
      rule.source_snippet,
      rule.form_type,
      rule.accession,
    ]
      .map(normalize)
      .join("\n");
    return hay.indexOf(q) !== -1;
  }

  function filteredStructured() {
    var q = normalize(state.query);
    return state.structured.rules.filter(function (rule) {
      if (state.status && rule.status !== state.status) return false;
      if (state.category && rule.category !== state.category) return false;
      if (state.fundFamily && (rule.fund_family || "") !== state.fundFamily) return false;
      if (state.waiverType && (rule.waiver_type || "") !== state.waiverType) return false;
      if (state.intermediary && (rule.intermediary || "") !== state.intermediary) return false;
      if (state.issueId) {
        var issueRules = state.matchIndex[state.issueId];
        if (issueRules) {
          if (issueRules.indexOf(rule) === -1) return false;
        } else if (!matchesIssue(rule, currentIssue())) {
          return false;
        }
      }
      return matchesStructured(rule, q);
    });
  }

  function filteredLegacy() {
    var q = normalize(state.query);
    return state.legacy.rules.filter(function (rule) {
      return matchesLegacy(rule, q);
    });
  }

  function renderMeta() {
    if (!els.metaBar) return;
    els.metaBar.innerHTML = "";
    var meta = state.mode === "structured" ? state.structured.meta : state.legacy.meta;
    var rules = state.mode === "structured" ? state.structured.rules : state.legacy.rules;
    if (!meta) return;
    var bits;
    if (state.mode === "structured") {
      bits = [
        ["Entries", String(meta.sample_entry_count || rules.length)],
        ["Current", String((meta.status_counts && meta.status_counts.current) || 0)],
        ["Historical", String((meta.status_counts && meta.status_counts.historical) || 0)],
        ["Tickers", String(meta.distinct_tickers_in_sample || "—")],
        ["Filings", String(meta.distinct_accessions_in_sample || "—")],
        ["Families", (meta.fund_families_in_sample || ["Guggenheim"]).join(", ")],
        ["Snapshot", meta.snapshot_date_america_chicago || "—"],
      ];
    } else {
      bits = [
        ["Sample rules", String(meta.sample_count || rules.length)],
        ["Tickers", String(meta.distinct_tickers_in_sample || "—")],
        ["Funds", String(meta.distinct_fund_names_in_sample || "—")],
        ["Snapshot", meta.snapshot_date_america_chicago || "—"],
      ];
    }
    bits.forEach(function (pair) {
      var span = document.createElement("span");
      var strong = document.createElement("strong");
      text(strong, pair[0] + ": ");
      span.appendChild(strong);
      span.appendChild(document.createTextNode(pair[1]));
      els.metaBar.appendChild(span);
    });
    if (els.snapshot) {
      var note =
        (meta.coverage_note || "") +
        " " +
        (meta.fund_family_coverage || meta.family_note || "") +
        " " +
        (meta.selection_note || "");
      text(els.snapshot, note.trim());
    }
  }

  function fillFilterOptions() {
    var waiverTypes = {};
    var intermediaries = {};
    var families = {};
    state.structured.rules.forEach(function (r) {
      if (r.waiver_type) waiverTypes[r.waiver_type] = true;
      if (r.intermediary) intermediaries[r.intermediary] = true;
      if (r.fund_family) {
        families[r.fund_family] = (families[r.fund_family] || 0) + 1;
      }
    });
    if (els.fundFamilyFilter) {
      var currentFamily = els.fundFamilyFilter.value;
      els.fundFamilyFilter.innerHTML = "";
      var optAllFamilies = document.createElement("option");
      optAllFamilies.value = "";
      text(optAllFamilies, "All families");
      els.fundFamilyFilter.appendChild(optAllFamilies);
      Object.keys(families)
        .sort(function (a, b) {
          return a.localeCompare(b);
        })
        .forEach(function (name) {
          var opt = document.createElement("option");
          opt.value = name;
          text(opt, name + " (" + families[name] + ")");
          els.fundFamilyFilter.appendChild(opt);
        });
      els.fundFamilyFilter.value = currentFamily;
      // If previous selection vanished, clear state
      if (currentFamily && els.fundFamilyFilter.value !== currentFamily) {
        state.fundFamily = "";
        els.fundFamilyFilter.value = "";
      }
    }
    if (els.waiverTypeFilter) {
      var current = els.waiverTypeFilter.value;
      els.waiverTypeFilter.innerHTML = "";
      var optAll = document.createElement("option");
      optAll.value = "";
      text(optAll, "All waiver types");
      els.waiverTypeFilter.appendChild(optAll);
      Object.keys(waiverTypes)
        .sort()
        .forEach(function (wt) {
          var opt = document.createElement("option");
          opt.value = wt;
          text(opt, waiverLabel(wt));
          els.waiverTypeFilter.appendChild(opt);
        });
      els.waiverTypeFilter.value = current;
    }
    if (els.intermediaryFilter) {
      var curI = els.intermediaryFilter.value;
      els.intermediaryFilter.innerHTML = "";
      var allI = document.createElement("option");
      allI.value = "";
      text(allI, "All intermediaries");
      els.intermediaryFilter.appendChild(allI);
      Object.keys(intermediaries)
        .sort(function (a, b) {
          return a.localeCompare(b);
        })
        .forEach(function (name) {
          var opt = document.createElement("option");
          opt.value = name;
          text(opt, name);
          els.intermediaryFilter.appendChild(opt);
        });
      els.intermediaryFilter.value = curI;
    }
    if (els.categoryChips) {
      els.categoryChips.innerHTML = "";
      var cats = [""].concat(
        Object.keys(CATEGORY_LABELS).filter(function (c) {
          return state.structured.rules.some(function (r) {
            return r.category === c;
          });
        })
      );
      cats.forEach(function (cat) {
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "chip-btn";
        btn.setAttribute("aria-pressed", state.category === cat ? "true" : "false");
        text(btn, cat ? categoryLabel(cat) : "All categories");
        btn.addEventListener("click", function () {
          state.category = cat;
          Array.prototype.forEach.call(els.categoryChips.querySelectorAll(".chip-btn"), function (b) {
            b.setAttribute("aria-pressed", "false");
          });
          btn.setAttribute("aria-pressed", "true");
          render();
        });
        els.categoryChips.appendChild(btn);
      });
    }
  }

  function renderTier(tiers) {
    if (!tiers || !tiers.length) return null;
    var wrap = document.createElement("div");
    wrap.className = "tier-wrap";
    var table = document.createElement("table");
    table.className = "tier-table";
    table.setAttribute("aria-label", "Breakpoint tiers");
    var thead = document.createElement("thead");
    var hr = document.createElement("tr");
    ["Amount", "Offering price", "Net amount invested", "Dealer allowance"].forEach(function (h) {
      var th = document.createElement("th");
      text(th, h);
      hr.appendChild(th);
    });
    thead.appendChild(hr);
    table.appendChild(thead);
    var tbody = document.createElement("tbody");
    tiers.forEach(function (t) {
      var tr = document.createElement("tr");
      [t.amount, t.pct_offering_price, t.pct_net_amount_invested, t.dealer_allowance].forEach(function (v) {
        var td = document.createElement("td");
        text(td, v || "—");
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    return wrap;
  }

  function filingInfo(accession) {
    var f = state.structured.filings[accession];
    return f || null;
  }

  function secLink(url, label) {
    var href = safeSecUrl(url);
    if (!href) return document.createTextNode(label);
    var a = document.createElement("a");
    a.href = href;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    text(a, label);
    return a;
  }

  function refLine(prefix, ref) {
    // ref: {accession, form_type, filing_date}
    var p = document.createElement("p");
    var k = document.createElement("span");
    k.className = "chain-key";
    text(k, prefix + " ");
    p.appendChild(k);
    var f = filingInfo(ref.accession);
    var label = (ref.form_type || "") + " filed " + (ref.filing_date || "?");
    p.appendChild(secLink(f && f.edgar_url, label));
    p.appendChild(document.createTextNode(" (" + ref.accession + ")"));
    return p;
  }

  function renderChain(rule) {
    var box = document.createElement("div");
    box.className = "chain";
    box.setAttribute("aria-label", "Version history");
    var eff = document.createElement("p");
    var k = document.createElement("span");
    k.className = "chain-key";
    text(k, "Effective: ");
    eff.appendChild(k);
    eff.appendChild(
      document.createTextNode(
        (rule.effective_from || rule.filing_date || "unknown") +
          " → " +
          (rule.effective_to ? rule.effective_to : rule.status === "current" ? "present" : "unknown")
      )
    );
    box.appendChild(eff);
    if (rule.days_since_prior != null && rule.prior_filing_date) {
      var d = document.createElement("p");
      text(
        d,
        rule.days_since_prior + " days after prior filing (" + rule.prior_filing_date + ") of this rule"
      );
      box.appendChild(d);
    }
    if (rule.superseded_by) box.appendChild(refLine("Superseded by", rule.superseded_by));
    if (rule.amended_by) box.appendChild(refLine("Amended by", rule.amended_by));
    if (rule.amendment_note) {
      var n = document.createElement("p");
      text(n, rule.amendment_note);
      box.appendChild(n);
    }
    if (rule.chain_varies_by_ticker) {
      var v = document.createElement("p");
      text(v, "Version details shown for " + (rule.chain_shown_for || "first ticker") + "; other tickers may differ.");
      box.appendChild(v);
    }
    var chain = state.structured.chains[rule.chain_id];
    if (chain && chain.length > 1) {
      var det = document.createElement("details");
      if (state.openTimelines) det.setAttribute("open", "");
      var sum = document.createElement("summary");
      text(sum, "Version timeline (" + chain.length + " filings)");
      det.appendChild(sum);
      var ol = document.createElement("ol");
      ol.className = "timeline";
      // Chronological order (oldest first). Export usually pre-sorts; sort defensively.
      var sorted = chain.slice().sort(function (a, b) {
        var fa = filingInfo(a[0]) || {};
        var fb = filingInfo(b[0]) || {};
        var da = fa.filing_date || "";
        var db = fb.filing_date || "";
        if (da !== db) return da < db ? -1 : 1;
        return String(a[0]).localeCompare(String(b[0]));
      });
      sorted.forEach(function (item) {
        var acc = item[0];
        var st = item[1];
        var f = filingInfo(acc);
        var li = document.createElement("li");
        if (st === "current") li.className = "v-current";
        if (acc === rule.accession) li.className = (li.className ? li.className + " " : "") + "this-version";
        if (f && f.filing_date) {
          li.appendChild(secLink(f.edgar_url, f.filing_date + " · " + (f.form_type || "filing") + " · " + acc));
        } else {
          li.appendChild(document.createTextNode("Filing details not in sample (" + acc + ")"));
        }
        li.appendChild(
          document.createTextNode(
            " — " + (st === "current" ? "Current" : "Historical") + (acc === rule.accession ? " (this version)" : "")
          )
        );
        ol.appendChild(li);
      });
      det.appendChild(ol);
      box.appendChild(det);
    }
    return box;
  }

  function renderStructuredCard(rule, q) {
    var card = document.createElement("article");
    card.className = "card " + (rule.status === "historical" ? "is-historical" : "is-current");
    card.setAttribute(
      "aria-label",
      (rule.status === "historical" ? "Historical " : "Current ") + categoryLabel(rule.category) + " rule"
    );

    var top = document.createElement("div");
    top.className = "card-top";

    var isHist = rule.status === "historical";
    var badgeRow = document.createElement("div");
    badgeRow.className = "status-row";
    var st = document.createElement("span");
    st.className = "status-badge " + (isHist ? "status-badge--historical" : "status-badge--current");
    st.setAttribute("role", "img");
    st.setAttribute(
      "aria-label",
      isHist ? "Historical rule: superseded or no longer in the latest filing" : "Current rule: language in effect"
    );
    var icon = document.createElement("span");
    icon.className = "status-icon";
    icon.setAttribute("aria-hidden", "true");
    text(icon, isHist ? "\u21BA" : "\u2713");
    st.appendChild(icon);
    var lbl = document.createElement("span");
    lbl.setAttribute("aria-hidden", "true");
    text(lbl, isHist ? "HISTORICAL" : "CURRENT");
    st.appendChild(lbl);
    badgeRow.appendChild(st);
    if (rule.filing_date) {
      var since = document.createElement("span");
      since.className = "status-since";
      text(
        since,
        isHist
          ? "Language from " + (rule.form_type || "filing") + " filed " + rule.filing_date +
              (rule.effective_to ? ", replaced " + rule.effective_to : "")
          : "In effect since " + (rule.form_type || "filing") + " filed " + rule.filing_date
      );
      badgeRow.appendChild(since);
    }
    card.appendChild(badgeRow);
    if (rule.is_stale) {
      var stale = document.createElement("span");
      stale.className = "chip stale";
      stale.title = "Current rule whose source filing is more than 16 months old";
      text(stale, "Possibly stale (>16 months)");
      top.appendChild(stale);
    }

    var cat = document.createElement("span");
    cat.className = "chip cat-" + (rule.category || "");
    text(cat, categoryLabel(rule.category));
    top.appendChild(cat);

    if (rule.waiver_type) {
      var wt = document.createElement("span");
      wt.className = "chip";
      text(wt, waiverLabel(rule.waiver_type));
      top.appendChild(wt);
    }
    if (rule.form_type) {
      var form = document.createElement("span");
      form.className = "chip";
      text(form, rule.form_type);
      top.appendChild(form);
    }
    if (rule.filing_date) {
      var date = document.createElement("span");
      date.className = "chip";
      text(date, "Filed " + rule.filing_date);
      top.appendChild(date);
    }
    if (rule.source) {
      var src = document.createElement("span");
      src.className = "chip";
      text(src, rule.source);
      top.appendChild(src);
    }
    if (rule.fund_family) {
      var fam = document.createElement("a");
      fam.className = "chip";
      fam.href = "family-contacts.html#" + familySlug(rule.fund_family);
      fam.title = "Family contacts for " + rule.fund_family;
      text(fam, rule.fund_family);
      top.appendChild(fam);
    }
    card.appendChild(top);

    if (rule.tickers && rule.tickers.length) {
      var tickers = document.createElement("div");
      tickers.className = "tickers";
      text(tickers, rule.tickers.join(", "));
      card.appendChild(tickers);
    }

    var title = document.createElement("h2");
    title.className = "card-title";
    appendHighlighted(title, rule.description || categoryLabel(rule.category), q);
    card.appendChild(title);

    var ids = document.createElement("dl");
    ids.className = "ids";
    ids.appendChild(renderIdList(rule.ciks, "CIK", 3));
    ids.appendChild(renderIdList(rule.series_ids, "Series ID", 3));
    ids.appendChild(renderIdList(rule.class_ids, "Class ID", 3));
    card.appendChild(ids);

    if (rule.intermediary) {
      var inter = document.createElement("p");
      inter.className = "desc";
      var strong = document.createElement("strong");
      text(strong, "Intermediary: ");
      inter.appendChild(strong);
      appendHighlighted(inter, rule.intermediary, q);
      card.appendChild(inter);
    }

    if (rule.condition_text) {
      var condLabel = document.createElement("p");
      condLabel.className = "desc";
      text(condLabel, "Condition");
      card.appendChild(condLabel);
      var cond = document.createElement("p");
      cond.className = "condition";
      appendHighlighted(cond, rule.condition_text, q);
      card.appendChild(cond);
    }

    var tiers = renderTier(rule.breakpoint_tiers);
    if (tiers) card.appendChild(tiers);

    if (rule.source_snippet) {
      var snip = document.createElement("blockquote");
      snip.className = "snippet";
      appendHighlighted(snip, rule.source_snippet, q);
      card.appendChild(snip);
    }

    card.appendChild(renderChain(rule));

    var foot = document.createElement("div");
    foot.className = "card-foot";
    if (rule.accession) {
      var acc = document.createElement("span");
      var accHref = safeSecUrl(rule.edgar_url);
      acc.appendChild(document.createTextNode((rule.form_type || "Filing") + " · accession "));
      if (accHref) {
        var accLink = document.createElement("a");
        accLink.href = accHref;
        accLink.target = "_blank";
        accLink.rel = "noopener noreferrer";
        text(accLink, rule.accession);
        acc.appendChild(accLink);
      } else {
        acc.appendChild(document.createTextNode(rule.accession));
      }
      foot.appendChild(acc);
    }
    var href = safeSecUrl(rule.edgar_url);
    if (href) {
      var link = document.createElement("a");
      link.href = href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      text(link, "View EDGAR document");
      foot.appendChild(link);
    }
    if (rule.link_note && String(rule.link_note).trim()) {
      var note = document.createElement("p");
      note.className = "link-note";
      text(note, rule.link_note);
      foot.appendChild(note);
    }
    card.appendChild(foot);
    var issue = currentIssue();
    if (issue && issue.sources && issue.sources.length) {
      var srcLine = document.createElement("p");
      srcLine.className = "issue-source-line";
      srcLine.appendChild(document.createTextNode("Issue source: "));
      issue.sources.slice(0, 2).forEach(function (src, i) {
        if (i) srcLine.appendChild(document.createTextNode(" · "));
        if (src.url && /^https:\/\//.test(src.url)) {
          var sa = document.createElement("a");
          sa.href = src.url;
          sa.rel = "noopener noreferrer";
          sa.target = "_blank";
          text(sa, src.label || src.url);
          srcLine.appendChild(sa);
        } else {
          srcLine.appendChild(document.createTextNode(src.label || ""));
        }
      });
      card.appendChild(srcLine);
    }
    return card;
  }

  function renderLegacyCard(rule, q) {
    var card = document.createElement("article");
    card.className = "card";
    card.setAttribute("aria-label", (rule.ticker || "Rule") + " waiver excerpt");

    var top = document.createElement("div");
    top.className = "card-top";
    var ticker = document.createElement("span");
    ticker.className = "ticker";
    text(ticker, rule.ticker || "—");
    top.appendChild(ticker);
    if (rule.form_type) {
      var form = document.createElement("span");
      form.className = "chip";
      text(form, rule.form_type);
      top.appendChild(form);
    }
    if (rule.filing_date) {
      var date = document.createElement("span");
      date.className = "chip";
      text(date, rule.filing_date);
      top.appendChild(date);
    }
    card.appendChild(top);

    var name = document.createElement("h2");
    name.className = "fund-name";
    appendHighlighted(name, rule.fund_name || "Fund name unavailable", q);
    card.appendChild(name);

    var desc = document.createElement("p");
    desc.className = "desc";
    appendHighlighted(desc, rule.description || "Waiver language", q);
    card.appendChild(desc);

    var snip = document.createElement("blockquote");
    snip.className = "snippet";
    appendHighlighted(snip, rule.source_snippet || "", q);
    card.appendChild(snip);

    var foot = document.createElement("div");
    foot.className = "card-foot";
    if (rule.accession) {
      var acc = document.createElement("span");
      text(acc, "Accession " + rule.accession);
      foot.appendChild(acc);
    }
    var href = safeSecUrl(rule.edgar_url);
    if (href) {
      var link = document.createElement("a");
      link.href = href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      text(link, "View SEC filing");
      foot.appendChild(link);
    }
    card.appendChild(foot);
    return card;
  }

  function render() {
    var q = normalize(state.query);
    var matched =
      state.mode === "structured" ? filteredStructured() : filteredLegacy();
    var total =
      state.mode === "structured"
        ? state.structured.rules.length
        : state.legacy.rules.length;
    var issue = state.mode === "structured" ? currentIssue() : null;
    var gaps = issue ? coverageGapFamilies(issue) : [];
    var countLabel = matched.length + " of " + total + " sample " + (state.mode === "structured" ? "entries" : "rules");
    if (issue) countLabel += " · " + issue.tier + " · " + issue.title;
    if (gaps.length) countLabel += " · " + gaps.length + " coverage gap" + (gaps.length === 1 ? "" : "s");
    text(els.count, countLabel);
    els.results.innerHTML = "";

    if (gaps.length) {
      var sum = document.createElement("p");
      sum.className = "notice error coverage-summary";
      text(sum, gaps.length + " coverage gap" + (gaps.length === 1 ? "" : "s") + " for this first-priority issue (no current rules in the sample).");
      els.results.appendChild(sum);
      gaps.forEach(function (fam) {
        els.results.appendChild(renderGap(fam, issue));
      });
    } else if (issue && issue.tier === "P1" && state.status === "current" && !q) {
      var ok = document.createElement("p");
      ok.className = "notice info coverage-summary";
      text(ok, "Every family in this view has at least one current rule for this first-priority issue.");
      els.results.appendChild(ok);
    }

    if (!matched.length) {
      if (!gaps.length) {
        var empty = document.createElement("div");
        empty.className = "empty panel";
        text(
          empty,
          q || state.category || state.fundFamily || state.waiverType || state.intermediary || state.status || state.issueId
            ? "No rules matched the current search/filters. Try another ticker, category, issue, or keyword."
            : "No rules available in this sample."
        );
        els.results.appendChild(empty);
      }
      return;
    }

    var frag = document.createDocumentFragment();
    matched.forEach(function (rule) {
      frag.appendChild(
        state.mode === "structured" ? renderStructuredCard(rule, q) : renderLegacyCard(rule, q)
      );
    });
    els.results.appendChild(frag);
  }

  function setMode(mode) {
    state.mode = mode;
    if (els.tabStructured) els.tabStructured.setAttribute("aria-selected", mode === "structured" ? "true" : "false");
    if (els.tabLegacy) els.tabLegacy.setAttribute("aria-selected", mode === "legacy" ? "true" : "false");
    if (els.structuredFilters) els.structuredFilters.hidden = mode !== "structured";
    if (mode === "legacy") {
      ensureLegacyLoaded().then(function () {
        renderMeta();
        render();
      });
    } else {
      setStatus(
        "warn",
        "Pilot demo only — static structured sample (Guggenheim tickers). Showing Current rules by default; switch Status to see Historical versions. Automated extraction is unreviewed; not legal advice."
      );
      renderMeta();
      render();
    }
  }

  function ensureLegacyLoaded() {
    if (state.legacy.loaded) {
      setStatus(
        "warn",
        "Legacy regex snippets sample — broader families, less structured. Automated and unreviewed; not legal advice."
      );
      return Promise.resolve();
    }
    if (state.legacy.loading) return state.legacy.loading;
    setStatus("info", "Loading legacy sample…");
    state.legacy.loading = fetch(LEGACY_URL, { cache: "no-store" })
      .then(function (res) {
        if (!res.ok) throw new Error("Could not load " + LEGACY_URL);
        return res.json();
      })
      .then(function (data) {
        if (!data || !Array.isArray(data.rules)) throw new Error("Legacy sample invalid");
        state.legacy.meta = data.meta || {};
        state.legacy.rules = data.rules || [];
        state.legacy.loaded = true;
        setStatus(
          "warn",
          "Legacy regex snippets sample — broader families, less structured. Automated and unreviewed; not legal advice."
        );
      })
      .catch(function (err) {
        state.legacy.error = String(err && err.message ? err.message : err);
        setStatus("error", "Failed to load legacy sample_rules.json.");
        console.error(err);
      })
      .finally(function () {
        state.legacy.loading = null;
      });
    return state.legacy.loading;
  }

  function onSearchSubmit(event) {
    if (event) event.preventDefault();
    state.query = els.search.value || "";
    render();
  }

  function onClear() {
    els.search.value = "";
    state.query = "";
    state.category = "";
    state.status = "current";
    if (els.statusFilter) els.statusFilter.value = "current";
    state.fundFamily = "";
    state.waiverType = "";
    state.intermediary = "";
    state.issueId = "";
    if (els.fundFamilyFilter) els.fundFamilyFilter.value = "";
    if (els.waiverTypeFilter) els.waiverTypeFilter.value = "";
    if (els.intermediaryFilter) els.intermediaryFilter.value = "";
    fillFilterOptions();
    renderIssuePicker();
    els.search.focus();
    render();
  }

  function init() {
    if (els.form) els.form.addEventListener("submit", onSearchSubmit);
    if (els.clear) els.clear.addEventListener("click", onClear);
    if (els.search) {
      var timer = null;
      els.search.addEventListener("input", function () {
        window.clearTimeout(timer);
        timer = window.setTimeout(function () {
          state.query = els.search.value || "";
          render();
        }, 120);
      });
    }
    if (els.fundFamilyFilter) {
      els.fundFamilyFilter.addEventListener("change", function () {
        state.fundFamily = els.fundFamilyFilter.value || "";
        render();
      });
    }
    try {
      var params = new URLSearchParams(window.location.search);
      var qs = params.get("status");
      if (qs === "current" || qs === "historical" || qs === "all") state.status = qs === "all" ? "" : qs;
      var qIssue = params.get("issue");
      if (qIssue && qIssue !== "all") state.issueId = qIssue;
      var qFam = params.get("family");
      if (qFam) state.fundFamily = qFam;
      var qText = params.get("q");
      if (qText && els.search) {
        state.query = qText;
        els.search.value = qText;
      }
      var qCat = params.get("category");
      if (qCat) state.category = qCat;
      var qWaiver = params.get("waiver");
      if (qWaiver) state.waiverType = qWaiver;
      var qInter = params.get("intermediary");
      if (qInter) state.intermediary = qInter;
      if (params.get("timeline") === "open") state.openTimelines = true;
    } catch (e) { /* ignore */ }
    if (els.statusFilter) {
      els.statusFilter.value = state.status;
      els.statusFilter.addEventListener("change", function () {
        state.status = els.statusFilter.value || "";
        render();
      });
    }
    if (els.issueSelect) {
      els.issueSelect.addEventListener("change", function () {
        selectIssue(els.issueSelect.value || "");
      });
    }
    if (els.waiverTypeFilter) {
      els.waiverTypeFilter.addEventListener("change", function () {
        state.waiverType = els.waiverTypeFilter.value || "";
        render();
      });
    }
    if (els.intermediaryFilter) {
      els.intermediaryFilter.addEventListener("change", function () {
        state.intermediary = els.intermediaryFilter.value || "";
        render();
      });
    }
    if (els.tabStructured) els.tabStructured.addEventListener("click", function () { setMode("structured"); });
    if (els.tabLegacy) els.tabLegacy.addEventListener("click", function () { setMode("legacy"); });

    setStatus("info", "Loading structured sample…");
    Promise.all([
      fetch(STRUCTURED_URL, { cache: "no-store" }).then(function (res) {
        if (!res.ok) throw new Error("Could not load " + STRUCTURED_URL + " (" + res.status + ").");
        return res.json();
      }),
      fetch(ISSUE_MAP_URL, { cache: "no-store" }).then(function (res) {
        if (!res.ok) throw new Error("Could not load " + ISSUE_MAP_URL + " (" + res.status + ").");
        return res.json();
      }).catch(function (err) {
        console.warn(err);
        return null;
      }),
    ])
      .then(function (pair) {
        var data = pair[0];
        var map = pair[1];
        if (!data || !Array.isArray(data.rules)) throw new Error("Structured sample missing rules array.");
        if (data.meta && data.meta.schema && data.meta.schema !== "structured_rules_v2") {
          console.warn("Unexpected schema", data.meta.schema);
        }
        state.structured.meta = data.meta || {};
        state.structured.rules = data.rules || [];
        state.structured.filings = data.filings && typeof data.filings === "object" ? data.filings : {};
        state.structured.chains = data.chains && typeof data.chains === "object" ? data.chains : {};
        if (map && Array.isArray(map.issues)) {
          var tierRank = { P1: 1, P2: 2, P3: 3 };
          state.issues = map.issues.slice().sort(function (a, b) {
            return (tierRank[a.tier] || 9) - (tierRank[b.tier] || 9) || (a.sort_order || 0) - (b.sort_order || 0);
          });
        }
        if (state.issueId && !state.issues.some(function (issue) { return issue.id === state.issueId; })) {
          state.issueId = "";
        }
        buildMatchIndex();
        fillFilterOptions();
        if (els.fundFamilyFilter && state.fundFamily) els.fundFamilyFilter.value = state.fundFamily;
        if (els.fundFamilyFilter && state.fundFamily && els.fundFamilyFilter.value !== state.fundFamily) {
          state.fundFamily = "";
          els.fundFamilyFilter.value = "";
        }
        if (els.waiverTypeFilter && state.waiverType) els.waiverTypeFilter.value = state.waiverType;
        if (els.intermediaryFilter && state.intermediary) els.intermediaryFilter.value = state.intermediary;
        renderIssuePicker();
        setMode("structured");
      })
      .catch(function (err) {
        setStatus(
          "error",
          "Failed to load the structured sample JSON. Serve the docs/ folder over HTTP (GitHub Pages or a local static server)."
        );
        text(els.count, "0 entries loaded");
        console.error(err);
      });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
