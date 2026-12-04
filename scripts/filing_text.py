"""Live-vs-cached filing comparison on normalized visible text (R57 pass definition).

Normalization (identical for live and cached bytes): decode UTF-8 (errors=replace) -> HTML to visible
text (script/style/head dropped; block-level tags and table cells become a space, inline tags add
nothing) -> Unicode NFKC -> collapse all whitespace to one space -> strip.
Differences are measured on sentence-level opcodes of the two normalized texts. A differing region
that lies wholly inside the first or last BOUNDARY characters of both texts is SEC header/footer
boilerplate; anything else is a REAL content change.
PASS for a document URL = HTTP 200 AND (normalized hash equal OR only boilerplate regions differ)
AND every displayed anchor start text is present in the live normalized text (case-insensitive,
whitespace-collapsed, as Chrome matches text fragments). Index URLs (-index.htm or folder) pass on a 200.
No cached copy -> hash not comparable; anchors must still be present (counted as no_cached). Fail closed.
Prints nothing about document text; results carry counts only."""
import difflib, gzip, hashlib, re, time, unicodedata, urllib.parse
from html.parser import HTMLParser
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sec_rate  # noqa: E402  SEC fair access: at most 1 request per second here (rule R59)

BOUNDARY = 3000
_BLOCK = {"p", "div", "br", "tr", "td", "th", "li", "ul", "ol", "table", "h1", "h2", "h3", "h4", "h5", "h6",
          "section", "article", "header", "footer", "pre", "hr", "dt", "dd", "blockquote", "center", "font_"}
_SKIP = {"script", "style", "head", "title"}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self.skip += 1
        if tag in _BLOCK:
            self.out.append(" ")

    def handle_endtag(self, tag):
        if tag in _SKIP and self.skip:
            self.skip -= 1
        if tag in _BLOCK:
            self.out.append(" ")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def collapse(s):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s)).strip()


def normalize(raw):
    p = _Text()
    p.feed(raw.decode("utf-8", errors="replace"))
    p.close()
    return collapse("".join(p.out))


def sha(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def anchors_from_url(url):
    """Start texts of every #:~:text= directive in a URL ([prefix-,]start[,end][,-suffix])."""
    if "#" not in url:
        return []
    out = []
    for m in re.finditer(r"text=([^&]+)", url.split("#", 1)[1]):
        parts = m.group(1).split(",")
        if parts and parts[0].endswith("-") and len(parts) > 1:
            parts = parts[1:]
        if parts:
            out.append(urllib.parse.unquote(parts[0]))
    return out


def _sentences(t):
    parts = re.split(r"(?<=[.!?;:]) ", t)
    offs, pos = [], 0
    for p in parts:
        offs.append(pos)
        pos += len(p) + 1
    return parts, offs


def diff_regions(live, cached):
    """(regions, content_regions, changed_chars) between two normalized texts."""
    if live == cached:
        return 0, 0, 0
    A, ao = _sentences(live)
    B, bo = _sentences(cached)
    regions = content = changed = 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, A, B, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        a0, a1 = (ao[i1] if i1 < len(A) else len(live)), (ao[i2] if i2 < len(A) else len(live))
        b0, b1 = (bo[j1] if j1 < len(B) else len(cached)), (bo[j2] if j2 < len(B) else len(cached))
        head = a1 <= BOUNDARY and b1 <= BOUNDARY
        tail = a0 >= len(live) - BOUNDARY and b0 >= len(cached) - BOUNDARY
        regions += 1
        changed += (a1 - a0) + (b1 - b0)
        if not (head or tail):
            content += 1
    return regions, content, changed


def evaluate(status, live, cached, anchors, is_index):
    """-> result dict; result['verdict'] in pass|pass_boilerplate|fail_http|fail_content|fail_anchor."""
    r = {"status": status, "verdict": None, "live_len": len(live) if live else 0,
         "cached_len": len(cached) if cached else None, "norm_equal": None, "regions": None,
         "content_regions": None, "changed_chars": None, "anchors": len(anchors), "anchors_missing": 0}
    if status != 200:
        r["verdict"] = "fail_http"
        return r
    if is_index:
        r["verdict"] = "pass"
        return r
    lt = normalize(live)
    cf = lt.casefold()
    r["anchors_missing"] = sum(1 for a in anchors if collapse(a).casefold() not in cf)
    verdict = "pass"
    if cached is not None:
        ct = normalize(cached)
        r["norm_equal"] = sha(lt) == sha(ct)
        if not r["norm_equal"]:
            r["regions"], r["content_regions"], r["changed_chars"] = diff_regions(lt, ct)
            verdict = "fail_content" if r["content_regions"] else "pass_boilerplate"
        else:
            r["regions"] = r["content_regions"] = r["changed_chars"] = 0
    if verdict != "fail_content" and r["anchors_missing"]:
        verdict = "fail_anchor"
    r["verdict"] = verdict
    return r


def check_docs(items, fetch, per_second=sec_rate.MAX_PER_SECOND, sleep=time.sleep, save_dir=None):
    """items: {url: {"cached": bytes|None, "anchors": [str], "index": bool}}; one GET per URL, rate limited
    (at most sec_rate.MAX_PER_SECOND; callers hold a sec_rate.SecGate for the run)."""
    sec_rate.check_rate(per_second)
    out = {}
    for i, (url, it) in enumerate(items.items()):
        if i:
            sleep(1.0 / per_second)
        try:
            status, body = fetch(url)
        except Exception as exc:  # network error = fail
            out[url] = {"status": None, "verdict": "fail_http", "error": type(exc).__name__}
            continue
        if save_dir and status == 200 and not it["index"]:
            Path(save_dir).mkdir(parents=True, exist_ok=True)
            (Path(save_dir) / (hashlib.sha256(url.encode()).hexdigest()[:16] + ".gz")).write_bytes(gzip.compress(body))
        out[url] = evaluate(status, body, it["cached"], it["anchors"], it["index"])
    return out
