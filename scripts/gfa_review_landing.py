#!/usr/bin/env python3
"""Landing check for gfa_review.json anchors against the CACHED primary doc (no EDGAR).

Uses scripts/check_landing.mjs (pinned puppeteer-core). A crashed or hung driver = untested.
Usage: gfa_review_landing.py OUT.json   (updates gfa_review.json rows in place)
"""
import gzip, json, subprocess, sys, threading, queue
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
CACHE = Path("/workspace/mf_compliance/data/american_funds/AGTHX/485BPOS/AGTHX_485BPOS_2026-10-30_000005193126001095.htm.gz")
TMP = Path("/tmp/gfa_landing"); PORT = 18772


def start_term(frag):
    d = frag.split("text=", 1)[1]
    parts = [unquote(x) for x in d.split(",")]
    parts = [x for x in parts if not x.endswith("-") and not x.startswith("-")] or parts
    return parts[0]


class Driver:
    def __init__(self):
        self.p = subprocess.Popen(["node", str(ROOT / "scripts/check_landing.mjs")], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, bufsize=1)
        self.q = queue.Queue(); threading.Thread(target=self._rd, daemon=True).start()

    def _rd(self):
        for line in self.p.stdout: self.q.put(line)
        self.q.put(None)

    def job(self, j, timeout=90):
        self.p.stdin.write(json.dumps(j) + "\n"); self.p.stdin.flush()
        line = self.q.get(timeout=timeout)
        if line is None: raise RuntimeError("driver exited")
        return json.loads(line)

    def close(self):
        try: self.p.stdin.write('{"cmd":"close"}\n'); self.p.stdin.flush(); self.p.wait(timeout=15)
        except Exception: self.p.kill()


def main():
    out = Path(sys.argv[1]); TMP.mkdir(exist_ok=True)
    (TMP / "doc.htm").write_bytes(gzip.decompress(CACHE.read_bytes()))
    httpd = ThreadingHTTPServer(("127.0.0.1", PORT), partial(SimpleHTTPRequestHandler, directory=str(TMP)))
    SimpleHTTPRequestHandler.log_message = lambda *a: None
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    path = ROOT / "gfa_review.json"; data = json.loads(path.read_text(encoding="utf-8"))
    drv = Driver(); res = {}
    for g in data["groups"]:
        for r in g["rows"]:
            j = {"id": str(r["row"]), "url": f"http://127.0.0.1:{PORT}/doc.htm", "fragment": r["anchor_fragment"],
                 "start": start_term(r["anchor_fragment"])}
            try:
                pl = drv.job(j)
                ok = bool(pl.get("landed")) and not pl.get("error") and not pl.get("navError")
                status = "landed" if ok else "failed"
                note = None if ok else (pl.get("error") or pl.get("navError") or f"scrollY={pl.get('scrollY')} targetY={pl.get('targetY')} inView={pl.get('inView')}")
            except Exception as exc:
                pl, status, note = {}, "untested", f"driver: {exc}"
                drv.close(); drv = Driver()
            res[r["row"]] = {"status": status, "note": note, "payload": pl}
            r["landing"], r["landing_note"] = status, note
    drv.close(); httpd.shutdown()
    cnt = {k: sum(1 for v in res.values() if v["status"] == k) for k in ("landed", "failed", "untested")}
    data["landing_summary"] = cnt
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    out.write_text(json.dumps({"doc": data["doc_url"], "cache": str(CACHE), "summary": cnt,
                               "failed_rows": [k for k, v in res.items() if v["status"] == "failed"],
                               "untested_rows": [k for k, v in res.items() if v["status"] == "untested"],
                               "rows": res}, indent=1) + "\n")
    print(cnt, [k for k, v in res.items() if v["status"] != "landed"])


main()
