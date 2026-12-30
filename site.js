/* Open every external link (SEC EDGAR etc.) in a new tab, including links
   added later by page scripts. */
(function () {
  "use strict";
  function fix(root) {
    var links = (root.querySelectorAll ? root.querySelectorAll('a[href^="http"]') : []);
    for (var i = 0; i < links.length; i++) {
      links[i].target = "_blank";
      links[i].rel = "noopener";
    }
    if (root.matches && root.matches('a[href^="http"]')) { root.target = "_blank"; root.rel = "noopener"; }
  }
  fix(document);
  new MutationObserver(function (muts) {
    muts.forEach(function (m) {
      m.addedNodes.forEach(function (n) { if (n.nodeType === 1) fix(n); });
    });
  }).observe(document.documentElement, { childList: true, subtree: true });
})();

/* The top bar: tell the page how tall it is (a jump lands below it), and on a narrow window, where the tabs
   scroll sideways, bring the current tab into view. */
(function () {
  "use strict";
  var bar = document.getElementById("navbar");
  if (!bar) return;
  function fit() {
    document.documentElement.style.setProperty("--navh", bar.offsetHeight + "px");
    var nav = bar.querySelector("nav"), cur = nav && nav.querySelector("a[aria-current]");
    if (cur && nav.scrollWidth > nav.clientWidth) nav.scrollLeft = cur.offsetLeft - nav.offsetLeft - 24;
  }
  fit();
  window.addEventListener("resize", fit);
  window.addEventListener("hashchange", function () { window.setTimeout(fit, 0); });
})();

