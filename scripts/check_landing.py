#!/usr/bin/env python3
"""Real headless-Chrome landing test for exact-spot links.

Opens each cached filing once and tests every displayed fragment on it.
Records scroll offset and whether Chromium applied #:~:text= to the
INTENDED passage (block or ordinal occurrence), not merely any match of
the start term. Results are written incrementally (resumable) and can be
merged into the per-anchor gate fixture.

This is the ongoing checker for PR CI, daily capture, and weekly_publish.sh.
Do not wire it into those ops scripts from this change; call it as:

  python scripts/check_landing.py --tab Names \\
    --input tests/fixtures/names_link_anchors.json \\
    --cache /var/cache/mf_landing \\
    --out tests/fixtures/names_landing.json

  python scripts/check_landing.py --tab Names \\
    --input names_policy80.json \\
    --cache /var/cache/mf_landing \\
    --out /tmp/names_landing.json

Exits non-zero if any non-labeled link does not land, or if any record is untested because of a driver or infrastructure error. A driver that fails to start, crashes, or breaks the pipe marks affected records untested, never landed or failed.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import shlex
import sqlite3
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from subprocess import PIPE, Popen
from threading import Thread

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import anchors  # noqa: E402

DB_DEFAULT = Path("/workspace/mf_compliance/data/mf_compliance.db")
MF_ROOT = Path("/workspace/mf_compliance")
CHROME_DRIVER = Path(__file__).resolve().parent / "check_landing.mjs"
DEFAULT_PORT = 18771


def load_filings(db_path: Path, accessions: list[str]) -> dict:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    out = {}
    chunk = 400
    for i in range(0, len(accessions), chunk):
        part = accessions[i : i + chunk]
        q = "SELECT accession, edgar_url, local_path FROM filings WHERE accession IN ({})".format(
            ",".join("?" * len(part))
        )
        for acc, url, path in con.execute(q, part):
            out[acc] = {"edgar_url": (url or "").strip(), "local_path": path or ""}
    con.close()
    return out


def decompress_to(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    raw = src.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    dest.write_bytes(raw)


def parse_input(path: Path, tab: str) -> list[dict]:
    """Accept an anchors fixture or a tab data JSON (e.g. names_policy80.json)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data["rows"] if isinstance(data, dict) else data
    out = []
    for rec in rows:
        if "key" in rec and isinstance(rec["key"], dict):
            key = rec["key"]
            typ = rec.get("anchor_type") or ("labeled" if not rec.get("anchor") else "unknown")
            frag = rec.get("anchor") or ""
            start = rec.get("start") or ""
            if not start and frag:
                start = anchors.parse_text_fragment(frag).get("start") or ""
            out.append({
                "key": {
                    "accession": key.get("accession"),
                    "tab": key.get("tab") or tab,
                    "data_point_id": key.get("data_point_id"),
                    "rule_type": key.get("rule_type") or "names_policy",
                },
                "anchor": frag if typ != "labeled" else None,
                "anchor_type": typ,
                "start": start,
                "end": rec.get("end"),
                "prefix": rec.get("prefix"),
                "suffix": rec.get("suffix"),
                "intended_ordinal": rec.get("intended_ordinal"),
                "intended_block_index": rec.get("intended_block_index"),
                "intended_text": rec.get("intended_text"),
                "fragment_match_count": rec.get("fragment_match_count"),
                "start_match_count": rec.get("start_match_count"),
            })
            continue
        # Tab data JSON: Names rows carry sec_filing_url with an optional fragment.
        url = rec.get("sec_filing_url") or rec.get("url") or ""
        frag = ""
        if "#:~:text=" in url:
            frag = "#" + url.split("#", 1)[1]
        labeled = (rec.get("link_note") == anchors.LABEL) or (not frag)
        acc = rec.get("accession")
        dp = rec.get("series_id") or rec.get("class_id") or rec.get("data_point_id") or ""
        rule = rec.get("rule_type") or "names_policy"
        start = ""
        if frag:
            start = anchors.parse_text_fragment(frag).get("start") or ""
        out.append({
            "key": {
                "accession": acc,
                "tab": tab,
                "data_point_id": dp,
                "rule_type": rule,
            },
            "anchor": None if labeled else frag,
            "anchor_type": "labeled" if labeled else "from_url",
            "start": start,
        })
    return out


def key_id(key: dict) -> str:
    return f"{key.get('accession')}|{key.get('tab')}|{key.get('data_point_id')}|{key.get('rule_type')}"


def _norm_passage(text: str | None) -> str:
    return anchors.norm_space(text or "").lower()


def intended_landing_ok(payload: dict, intended: dict | None) -> tuple[bool, str | None]:
    """A wrong occurrence counts as failed, even if Chrome scrolled to some match.

    `intended` comes from anchors.intended_passage (fragment-level counts and
    the target block / ordinal). Compare Chrome's selected, ::target-text /
    highlight, or scrolled-to leaf against that intended passage.
    """
    if payload.get("error") or payload.get("navError"):
        return False, None
    if not intended:
        return True, None
    intended_ord = intended.get("intended_ordinal")
    intended_text = _norm_passage(intended.get("intended_text"))
    landed_ord = payload.get("landedOrdinal")
    if landed_ord is None:
        landed_ord = payload.get("landed_ordinal")
    landed_text = _norm_passage(
        payload.get("highlightText")
        or payload.get("selectedText")
        or payload.get("landedText")
        or payload.get("highlight_text")
        or payload.get("selected_text")
        or payload.get("landed_text")
    )
    if intended_ord is not None and landed_ord is not None and int(landed_ord) != int(intended_ord):
        return False, (
            f"wrong occurrence: Chrome landed on start #{landed_ord}, "
            f"intended #{intended_ord}"
        )
    if intended_text and landed_text:
        if intended_text not in landed_text and landed_text not in intended_text:
            return False, (
                "wrong occurrence: scrolled-to text is not the intended block"
            )
    return True, None


INFRA_ERROR_MARKERS = (
    "landing driver exited early",
    "broken pipe",
    "[errno 32]",
    "errno 32",
)


def is_infra_error(payload: dict) -> bool:
    """True when the Node driver failed to start, crashed, or broke the pipe."""
    if payload.get("infra_error"):
        return True
    err = str(payload.get("error") or "").lower()
    return any(m in err for m in INFRA_ERROR_MARKERS)


def landing_record(payload: dict, intended: dict | None = None) -> dict:
    if is_infra_error(payload):
        err = payload.get("error") or "driver failed"
        rec = {
            "landed": False,
            "untested": True,
            "scroll_y": None,
            "target_y": None,
            "in_view": None,
            "scroll_height": None,
            "highlights": None,
            "ms": payload.get("ms"),
            "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "reason": f"untested: infrastructure error: {err}",
            "landed_ordinal": None,
            "landed_text": None,
            "selected_text": None,
            "highlight_text": None,
            "start_match_count": None,
        }
        if intended:
            rec["intended_ordinal"] = intended.get("intended_ordinal")
            rec["intended_block_index"] = intended.get("intended_block_index")
            rec["fragment_match_count"] = intended.get("fragment_match_count")
        return rec
    landed = bool(payload.get("landed")) and not payload.get("error") and not payload.get("navError")
    reason = None
    if payload.get("error"):
        reason = f"chrome error: {payload['error']}"
    elif payload.get("navError"):
        reason = f"navigation error: {payload['navError']}"
    elif not landed:
        reason = (
            f"did not land in headless Chrome "
            f"(scrollY={payload.get('scrollY', 0)}, "
            f"targetY={payload.get('targetY')}, inView={payload.get('inView')})"
        )
    ok, intended_reason = intended_landing_ok(payload, intended)
    if landed and not ok:
        landed = False
        reason = intended_reason or "wrong occurrence: Chrome did not land on the intended block"
    rec = {
        "landed": landed,
        "scroll_y": payload.get("scrollY"),
        "target_y": payload.get("targetY"),
        "in_view": payload.get("inView"),
        "scroll_height": payload.get("scrollHeight"),
        "highlights": payload.get("highlights"),
        "ms": payload.get("ms"),
        "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "reason": reason,
        "landed_ordinal": payload.get("landedOrdinal", payload.get("landed_ordinal")),
        "landed_text": payload.get("landedText") or payload.get("landed_text"),
        "selected_text": payload.get("selectedText") or payload.get("selected_text"),
        "highlight_text": payload.get("highlightText") or payload.get("highlight_text"),
        "start_match_count": payload.get("startMatchCount", payload.get("start_match_count")),
    }
    if intended:
        rec["intended_ordinal"] = intended.get("intended_ordinal")
        rec["intended_block_index"] = intended.get("intended_block_index")
        rec["fragment_match_count"] = intended.get("fragment_match_count")
    return rec


def start_server(directory: Path, port: int) -> ThreadingHTTPServer:
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(directory), **kwargs)

        def log_message(self, *_args, **_kwargs):
            return

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def start_driver() -> Popen:
    env = os.environ.copy()
    env.setdefault("LANDING_CHROME", "/usr/bin/google-chrome-stable")
    override = (env.get("LANDING_DRIVER") or "").strip()
    if override:
        cmd = shlex.split(override)
        cwd = None
    else:
        cmd = ["node", str(CHROME_DRIVER)]
        cwd = str(CHROME_DRIVER.parent)
    return Popen(
        cmd,
        stdin=PIPE,
        stdout=PIPE,
        stderr=PIPE,
        env=env,
        text=True,
        bufsize=1,
        cwd=cwd,
    )


def send_job(proc: Popen, job: dict) -> dict:
    proc.stdin.write(json.dumps(job) + "\n")
    proc.stdin.flush()
    line = proc.stdout.readline()
    if not line:
        err = proc.stderr.read() if proc.stderr else ""
        raise RuntimeError(f"landing driver exited early: {err[-500:]}")
    return json.loads(line)


def load_done(path: Path) -> dict:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data["rows"] if isinstance(data, dict) and "rows" in data else data
    if not isinstance(rows, list):
        return {}
    return {r["id"]: r for r in rows if r.get("id")}


def write_results(path: Path, rows: list[dict], extra: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    landed = sum(1 for r in rows if r.get("landing", {}).get("landed"))
    failed = sum(1 for r in rows if r.get("anchor_type") != "labeled" and not r.get("landing", {}).get("landed"))
    payload = {
        "tab": extra.get("tab"),
        "counts": {
            "tested": len(rows),
            "landed": landed,
            "failed": failed,
            **{k: v for k, v in extra.items() if k != "tab"},
        },
        "rows": rows,
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def merge_into_fixture(fixture_path: Path, by_id: dict) -> None:
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    if "rows" not in data or not data["rows"] or "key" not in data["rows"][0]:
        return
    for rec in data["rows"]:
        kid = key_id(rec.get("key") or {})
        if kid in by_id:
            rec["landing"] = by_id[kid].get("landing")
    fixture_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def label_failures(fixture_path: Path, names_path: Path | None, by_id: dict, fees_path: Path | None = None) -> int:
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    if "rows" not in data or not data["rows"] or "key" not in data["rows"][0]:
        return 0
    n = 0
    labeled_keys = set()
    for rec in data["rows"]:
        kid = key_id(rec.get("key") or {})
        land = (by_id.get(kid) or {}).get("landing") or rec.get("landing") or {}
        if rec.get("anchor_type") == "labeled":
            continue
        if land.get("landed") or land.get("untested"):
            continue
        reason = land.get("reason") or "did not land in headless Chrome"
        rec["anchor_type"] = "labeled"
        rec["anchor"] = None
        rec["start"] = None
        rec["end"] = None
        rec["prefix"] = None
        rec["suffix"] = None
        rec["reason"] = reason
        rec["landing"] = land
        labeled_keys.add((
            rec["key"].get("accession"),
            rec["key"].get("data_point_id"),
            rec["key"].get("rule_type"),
        ))
        n += 1
    counts = {"unique_start": 0, "range": 0, "context": 0, "labeled": 0, "affix": 0}
    for rec in data["rows"]:
        t = rec.get("anchor_type") or "labeled"
        counts[t] = counts.get(t, 0) + 1
    data.setdefault("counts", {})
    data["counts"].update({k: v for k, v in counts.items() if v or k in data["counts"]})
    data["counts"]["rows"] = len(data["rows"])
    fixture_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if names_path and names_path.is_file() and labeled_keys:
        names = json.loads(names_path.read_text(encoding="utf-8"))
        for row in names.get("rows", []):
            k = (row.get("accession"), row.get("series_id") or "", "names_policy")
            if k not in labeled_keys:
                continue
            dest = (row.get("sec_filing_url") or "").split("#", 1)[0]
            row["sec_filing_url"] = dest
            row["link_note"] = anchors.LABEL
            row["link_reason"] = "did not land in headless Chrome"
        names_path.write_text(json.dumps(names, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if fees_path and fees_path.is_file() and labeled_keys:
        fees = json.loads(fees_path.read_text(encoding="utf-8"))
        for row in fees.get("rows", []):
            series = row.get("series_id") or ""
            for side in ("new", "prior"):
                acc = row.get(f"filing_accession_{side}")
                if (acc, series, "fee_schedule") in labeled_keys:
                    dest = (row.get(f"doc_url_{side}") or "").split("#", 1)[0]
                    row[f"doc_url_{side}"] = dest
                    row[f"doc_link_note_{side}"] = anchors.LABEL
                    row[f"doc_link_reason_{side}"] = "did not land in headless Chrome"
                if (acc, series, "waiver") in labeled_keys and row.get(f"waiver_url_{side}"):
                    dest = (row.get(f"waiver_url_{side}") or "").split("#", 1)[0]
                    row[f"waiver_url_{side}"] = dest
                    row[f"waiver_link_note_{side}"] = anchors.LABEL
                    row[f"waiver_link_reason_{side}"] = "did not land in headless Chrome"
        fees_path.write_text(json.dumps(fees, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return n



def main() -> int:
    ap = argparse.ArgumentParser(
        description="Headless Chrome landing test for exact-spot links "
        "(CI, daily capture, and weekly_publish.sh)."
    )
    ap.add_argument("--tab", required=True, help="Tab name (Names, Fee Changes, ETF, Rules)")
    ap.add_argument("--input", required=True, type=Path, help="Anchors fixture or tab data JSON")
    ap.add_argument("--cache", required=True, type=Path, help="Directory for decompressed filings")
    ap.add_argument("--out", required=True, type=Path, help="Landing results JSON (resumable)")
    ap.add_argument("--db", type=Path, default=DB_DEFAULT)
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--limit", type=int, default=0, help="Max links to test this run (0 = all)")
    ap.add_argument("--merge-fixture", action="store_true", help="Write landing records into --input if it is an anchors fixture")
    ap.add_argument("--label-failures", action="store_true")
    ap.add_argument("--names-json", type=Path, default=None, help="names_policy80.json to update when labeling")
    ap.add_argument("--fees-json", type=Path, default=None, help="fee_changes.json to update when labeling")
    args = ap.parse_args()

    input_path = args.input if args.input.is_absolute() else (REPO / args.input)
    out_path = args.out if args.out.is_absolute() else (REPO / args.out)
    cache_dir = args.cache if args.cache.is_absolute() else (Path.cwd() / args.cache)
    cache_dir.mkdir(parents=True, exist_ok=True)

    rows = parse_input(input_path, args.tab)
    accessions = [r["key"]["accession"] for r in rows if r["key"].get("accession")]
    filings = load_filings(args.db, accessions)

    by_doc: dict[str, list[dict]] = defaultdict(list)
    skipped_labeled = 0
    skipped_no_file = 0
    for rec in rows:
        if rec.get("anchor_type") == "labeled" or not rec.get("anchor"):
            skipped_labeled += 1
            continue
        acc = rec["key"]["accession"]
        rel = (filings.get(acc) or {}).get("local_path") or ""
        src = (MF_ROOT / rel) if rel else None
        if src is None or not src.is_file():
            skipped_no_file += 1
            continue
        rec["_src"] = str(src)
        by_doc[acc].append(rec)

    done = load_done(out_path)
    todo_docs = []
    already = 0
    for acc, recs in by_doc.items():
        remaining = [r for r in recs if key_id(r["key"]) not in done]
        already += len(recs) - len(remaining)
        if remaining:
            todo_docs.append((acc, remaining))

    print(
        f"tab={args.tab} docs={len(by_doc)} links={sum(len(v) for v in by_doc.values())} "
        f"done={already} todo_docs={len(todo_docs)} "
        f"labeled_skip={skipped_labeled} missing_file={skipped_no_file}",
        flush=True,
    )

    httpd = start_server(cache_dir, args.port)
    proc = start_driver()
    t0 = time.time()
    tested = 0
    landed_n = 0
    failed_n = 0
    untested_n = 0
    infra_reason = None
    if proc.poll() is not None:
        err = ""
        try:
            err = proc.stderr.read() if proc.stderr else ""
        except Exception:
            err = ""
        infra_reason = f"landing driver exited early: {err[-500:]}" if err else (
            f"landing driver exited early: exit {proc.returncode}"
        )
    try:
        for di, (acc, recs) in enumerate(todo_docs):
            src = Path(recs[0]["_src"])
            dest = cache_dir / f"{acc}.htm"
            if not dest.is_file() or dest.stat().st_mtime < src.stat().st_mtime:
                decompress_to(src, dest)
            url = f"http://127.0.0.1:{args.port}/{acc}.htm"
            html = dest.read_text(encoding="utf-8", errors="replace")
            hay, blocks = anchors.visible_document(html)
            for rec in recs:
                if args.limit and tested >= args.limit:
                    break
                kid = key_id(rec["key"])
                intended = anchors.intended_passage(
                    hay,
                    rec.get("start") or "",
                    end=rec.get("end"),
                    prefix=rec.get("prefix"),
                    suffix=rec.get("suffix"),
                    blocks=blocks,
                    fragment=rec.get("anchor"),
                )
                if rec.get("intended_ordinal") is not None and intended.get("intended_ordinal") is None:
                    intended["intended_ordinal"] = rec.get("intended_ordinal")
                if rec.get("intended_text") and not intended.get("intended_text"):
                    intended["intended_text"] = rec.get("intended_text")
                if rec.get("intended_block_index") is not None and intended.get("intended_block_index") is None:
                    intended["intended_block_index"] = rec.get("intended_block_index")
                job = {"id": kid, "url": url, "fragment": rec["anchor"], "start": rec.get("start") or ""}
                if infra_reason:
                    payload = {"id": kid, "landed": False, "infra_error": True, "error": infra_reason}
                else:
                    try:
                        payload = send_job(proc, job)
                    except Exception as exc:
                        infra_reason = str(exc)
                        payload = {"id": kid, "landed": False, "infra_error": True, "error": infra_reason}
                rec_out = {
                    "id": kid,
                    "key": rec["key"],
                    "anchor_type": rec.get("anchor_type"),
                    "anchor": rec.get("anchor"),
                    "landing": landing_record(payload, intended=intended),
                }
                done[kid] = rec_out
                tested += 1
                if rec_out["landing"].get("untested"):
                    untested_n += 1
                elif rec_out["landing"]["landed"]:
                    landed_n += 1
                else:
                    failed_n += 1
                if tested % 25 == 0 or not rec_out["landing"]["landed"]:
                    elapsed = time.time() - t0
                    print(
                        f"... tested={tested} landed={landed_n} failed={failed_n} "
                        f"untested={untested_n} "
                        f"doc={di+1}/{len(todo_docs)} acc={acc} "
                        f"{elapsed:.0f}s last_y={payload.get('scrollY')} "
                        f"landed={rec_out['landing']['landed']}",
                        flush=True,
                    )
                if tested % 10 == 0:
                    write_results(out_path, list(done.values()), {
                        "tab": args.tab,
                        "runtime_seconds": round(time.time() - t0, 1),
                    })
            if args.limit and tested >= args.limit:
                break
    finally:
        try:
            if proc.stdin and proc.poll() is None:
                proc.stdin.write(json.dumps({"cmd": "close"}) + "\n")
                proc.stdin.flush()
            if proc.poll() is None:
                proc.wait(timeout=15)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream:
                    stream.close()
            except Exception:
                pass
        httpd.shutdown()

    elapsed = time.time() - t0
    write_results(out_path, list(done.values()), {
        "tab": args.tab,
        "runtime_seconds": round(elapsed, 1),
        "this_run_seconds": round(elapsed, 1),
        "this_run_tested": tested,
    })
    n_done = len(done)
    n_untested = sum(1 for r in done.values() if r["landing"].get("untested"))
    n_land = sum(1 for r in done.values() if r["landing"].get("landed") and not r["landing"].get("untested"))
    n_fail = sum(
        1
        for r in done.values()
        if not r["landing"].get("landed") and not r["landing"].get("untested")
    )
    print(
        f"DONE tab={args.tab} tested={n_done} landed={n_land} failed={n_fail} "
        f"untested={n_untested} "
        f"rate={n_land / n_done if n_done else 0:.1%} "
        f"runtime={elapsed:.1f}s out={out_path}",
        flush=True,
    )
    if args.merge_fixture:
        merge_into_fixture(input_path, done)
        print(f"merged landing records into {input_path}", flush=True)
    if args.label_failures:
        nlab = label_failures(input_path, args.names_json, done, fees_path=args.fees_json)
        print(f"labeled {nlab} links that did not land", flush=True)
    return 0 if n_fail == 0 and n_untested == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
