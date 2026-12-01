#!/usr/bin/env python3
"""Re-pin chosen GFA review rows under the first-occurrence rule; writes gfa_review_overrides.json.
Usage: gfa_review_repin.py ROW [ROW...]   (prints only short outcomes)"""
import gzip, json, sys, threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
sys.dont_write_bytecode = True
import gfa_review_landing as L
anchors, cl, rules, Path = L.anchors, L.cl, L.rules, L.Path


def main():
    ROOT = L.ROOT; T = Path("/tmp/gfa_repin"); T.mkdir(exist_ok=True)
    raw = gzip.decompress(L.CACHE.read_bytes()); (T / "doc.htm").write_bytes(raw)
    hay, blocks = anchors.visible_document(raw.decode("utf-8", "replace"))
    SimpleHTTPRequestHandler.log_message = lambda *a: None
    httpd = ThreadingHTTPServer(("127.0.0.1", 18776), partial(SimpleHTTPRequestHandler, directory=str(T)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    data = json.loads((ROOT / "gfa_review.json").read_text(encoding="utf-8"))
    rows = {r["row"]: r for g in data["groups"] for r in g["rows"]}
    ovp = ROOT / "gfa_review_overrides.json"; ov = json.loads(ovp.read_text())
    proc = cl.start_driver()

    def verify(r, frag, intended):
        pf = anchors.parse_text_fragment(frag)
        it = anchors.intended_passage(hay, pf.get("start") or "", end=pf.get("end"), prefix=pf.get("prefix"),
                                      suffix=pf.get("suffix"), blocks=blocks, fragment=frag)
        pl = cl.send_job(proc, {"id": str(r["row"]), "url": "http://127.0.0.1:18776/doc.htm", "fragment": frag,
                                "start": pf.get("start") or "", "intendedOrdinal": it.get("intended_ordinal"),
                                "intendedText": it.get("intended_text")})
        rec = cl.landing_record(pl, it)
        spans = anchors.fragment_matches(hay, frag, blocks=blocks)
        return rules.first_occurrence_verdict(spans, intended, rec["landed"], own_start=True)

    for n in map(int, sys.argv[1:]):
        r = rows[n]; text = r["exact_text"].lstrip("\u00b7 ").rstrip(";").strip()
        intended = rules.locate_intended(hay, text, r["page"])
        cands = [("existing", r.get("tsv_anchor_fragment") or r["anchor_fragment"])]
        if intended:
            res = anchors.unique_start_or_range(hay, text, intended, len(rules.occurrences(hay, text)), blocks)
            if res.get("anchor"): cands.append(("library", res["anchor"]))
        done = False
        for name, frag in cands:
            st, why = verify(r, frag, intended)
            print(n, name, st, (why or "")[:100], frag[:150], flush=True)
            if st == "landed":
                ov[str(n)] = {"anchor_fragment": frag, "note": f"re-pinned ({name}) under the first-occurrence rule"}; done = True; break
        if not done:
            ov[str(n)] = {"pending_reason": "No anchor passes the first-occurrence check at its own passage; link stays pending.",
                          "tsv_anchor_fragment": ov.get(str(n), {}).get("tsv_anchor_fragment", "")}
        print(n, "->", "re-pinned" if done else "pending", flush=True)
    ovp.write_text(json.dumps(ov, indent=1) + "\n")
    proc.stdin.write('{"cmd":"close"}\n'); proc.stdin.flush(); httpd.shutdown()


main()
