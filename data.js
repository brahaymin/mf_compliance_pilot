// Where every page gets its data: the database, through the API. No page reads a data file of its own.
// MF_DATA.url("fee_changes") is the address of the data set of that name (https://.../api/site-data/fee_changes).
(function () {
  "use strict";
  var base = "https://mf-api-ochre.vercel.app";
  // A page opened on this computer for testing may point at another copy of the API with ?api=...
  if (/^(localhost|127\.0\.0\.1)$/.test(location.hostname)) {
    var other = new URLSearchParams(location.search).get("api");
    if (other) base = other.replace(/\/$/, "");
  }
  function url(name) { return base + "/api/site-data/" + encodeURIComponent(name); }

  function once(name, what) {
    return fetch(url(name)).then(function (res) {
      if (!res.ok) throw new Error("Could not load " + what + " (" + res.status + ")");
      return res.json();
    });
  }

  // MF_DATA.get("fee_changes", "fee changes") gives the data set; one more try after a short wait if the first fails.
  function get(name, what) {
    what = what || name;
    return once(name, what).catch(function () {
      return new Promise(function (resolve) { setTimeout(resolve, 1500); }).then(function () { return once(name, what); });
    });
  }

  window.MF_DATA = { api: base, url: url, get: get };
})();
