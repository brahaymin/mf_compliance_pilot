#!/usr/bin/env python3
"""Ordinal-verified landing check for gfa_review.json against the CACHED primary doc (no EDGAR).

Reuses anchors.intended_passage and check_landing.start_driver/send_job/landing_record from the
#32 branch (read-only import; override with NAMES_SCRIPTS). A crashed driver = untested. A row that
lands in Chrome but whose intended occurrence cannot be determined (fragment matches != 1 and no
ordinal) is reported untested, not landed. Usage: gfa_review_landing.py OUT.json
"""
import gzip, json, os, sys, threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.environ.get("NAMES_SCRIPTS", "/workspace/mf_pilot_names_links/scripts"))
import anchors, check_landing as cl  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import gfa_review_rules as rules  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CACHE = Path("/workspace/mf_compliance/data/american_funds/AGTHX/485BPOS/AGTHX_485BPOS_2026-10-30_000005193126001095.htm.gz")
TMP = Path("/tmp/gfa_landing_v"); PORT = 18775


def main():
    out = Path(sys.argv[1]); TMP.mkdir(exist_ok=True)
    raw = gzip.decompress(CACHE.read_bytes()); (TMP / "doc.htm").write_bytes(raw)
    hay, blocks = anchors.visible_document(raw.decode("utf-8", "replace"))
    SimpleHTTPRequestHandler.log_message = lambda *a: None
    httpd = ThreadingHTTPServer(("127.0.0.1", PORT), partial(SimpleHTTPRequestHandler, directory=str(TMP)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    path = ROOT / "gfa_review.json"; data = json.loads(path.read_text(encoding="utf-8"))
    proc = cl.start_driver(); res = {}
    for g in data["groups"]:
        for r in g["rows"]:
            frag = r["anchor_fragment"]; n = str(r["row"])
            if not frag:
                res[n] = {"status": "pending", "note": r.get("pending_reason")}
            else:
                pf = anchors.parse_text_fragment(frag)
                it = anchors.intended_passage(hay, pf.get("start") or "", end=pf.get("end"), prefix=pf.get("prefix"),
                                              suffix=pf.get("suffix"), blocks=blocks, fragment=frag)
                try:
                    pl = cl.send_job(proc, {"id": n, "url": f"http://127.0.0.1:{PORT}/doc.htm", "fragment": frag,
                                            "start": pf.get("start") or "", "intendedOrdinal": it.get("intended_ordinal"),
                                            "intendedText": it.get("intended_text")})
                except Exception as exc:
                    pl = {"error": f"landing driver exited early: {exc}"}
                    try: proc.kill()
                    except Exception: pass
                    proc = cl.start_driver()
                rec = cl.landing_record(pl, it)
                fmc = it.get("fragment_match_count")
                spans = anchors.fragment_matches(hay, frag, blocks=blocks)
                intended = rules.locate_intended(hay, r["exact_text"], r["page"])
                if rec.get("untested"):
                    status, note = "untested", rec.get("reason")
                else:
                    status, note = rules.first_occurrence_verdict(spans, intended, rec["landed"])
                    if status == "failed": note = rec.get("reason")
                res[n] = {"status": status, "note": note, "fragment_match_count": fmc,
                          "intended_span": intended, "first_match": spans[0] if spans else None, "record": rec}
            r["landing"], r["landing_note"] = res[n]["status"], res[n]["note"]
    try: proc.stdin.write('{"cmd":"close"}\n'); proc.stdin.flush(); proc.wait(timeout=15)
    except Exception: proc.kill()
    httpd.shutdown()
    keys = ("landed", "failed", "untested", "pending")
    cnt = {k: sum(1 for v in res.values() if v["status"] == k) for k in keys}
    data["landing_summary"] = cnt
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    out.write_text(json.dumps({"doc": data["doc_url"], "cache": str(CACHE), "summary": cnt,
                               **{k + "_rows": [int(i) for i, v in res.items() if v["status"] == k] for k in keys[1:]},
                               "rows": res}, indent=1) + "\n")
    print(cnt)
    for k in keys[1:]:
        for i, v in res.items():
            if v["status"] == k: print(k, i, (v["note"] or "")[:110])


if __name__ == "__main__":
    main()
