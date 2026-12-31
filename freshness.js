// How current the page on screen is. The API works it out (contract "freshness": one entry per tab of the menu,
// with the date that tab's data runs through); this script only writes that date in the top bar of every page,
// and keeps the answer for a page that wants to list every tab (Coverage). It dates nothing itself.
(function () {
  "use strict";
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  function day(d) {
    var p = String(d || "").split("-");
    return p.length === 3 ? MONTHS[+p[1] - 1] + " " + (+p[2]) + ", " + p[0] : "";
  }
  // The tab on screen is the one the menu marks; its address is the `page` the answer gives for that tab.
  function draw(answer) {
    var spot = document.getElementById("fresh");
    var marked = document.querySelector('#navbar nav a[aria-current="page"]');
    if (!spot || !marked) return;
    var page = marked.getAttribute("href"), text = "", basis = "";
    answer.tabs.forEach(function (t) {
      if (t.page === page && t.data_through) { text = "Data through " + day(t.data_through); basis = t.basis; }
      // One date per tab (CEO, 31 Dec: "I don't think there should be two dates"). For a tab whose new filings are
      // read on a schedule the API also says how far that reading ran (checked_through); that is the date shown,
      // because the newest filings may print nothing for the tab and then no passage carries their date.
      if (t.page === page && t.checked_through) {
        text = "Data through " + day(t.checked_through);
        basis = "Every new filing of the fund families on this tab through that day has been read.";
      }
    });
    spot.textContent = text;
    spot.title = basis;
  }
  var asked = window.LOADMAP.ask("freshness");
  window.MF_FRESH = { answer: asked, day: day };
  asked.then(function (answer) {
    draw(answer);
    // A page with several tabs (the waivers page) moves the menu's mark when the tab changes.
    window.addEventListener("hashchange", function () { window.setTimeout(function () { draw(answer); }, 0); });
  }).catch(function () { /* the page works without the line */ });
})();
