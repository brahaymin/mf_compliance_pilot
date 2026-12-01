"""Synthetic fixtures for the live gate's pass definition (R57): normalized text + anchors, fail closed."""
import filing_text as FT

BODY = "<html><body>" + "".join(f"<p>Sentence number {i} about fees and expenses. Second part {i}.</p>" for i in range(400)) + "</body></html>"
ANCH = ["Sentence number 200 about fees"]


def _ev(live, cached, anchors=ANCH, status=200, index=False):
    return FT.evaluate(status, live.encode(), None if cached is None else cached.encode(), anchors, index)


def test_whitespace_and_markup_only_difference_passes():
    live = BODY.replace("</p><p>", "</p>\n\n   <p>").replace("fees and", "fees&nbsp;and").replace("<p>", "<p><span>", 3).replace("</p>", "</span></p>", 3)
    r = _ev(live, BODY)
    assert r["verdict"] == "pass" and r["norm_equal"] is True


def test_real_content_change_fails():
    live = BODY.replace("Sentence number 100 about fees and expenses.", "Sentence number 100 about waivers and caps.")
    r = _ev(live, BODY, anchors=[])
    assert r["verdict"] == "fail_content" and r["content_regions"] >= 1 and r["norm_equal"] is False


def test_boilerplate_only_difference_in_header_passes_but_is_reported():
    live = "<html><body><p>SEC injected banner text</p>" + BODY.split("<body>")[1]
    r = _ev(live, BODY)
    assert r["verdict"] == "pass_boilerplate" and r["regions"] >= 1 and r["content_regions"] == 0


def test_missing_anchor_start_fails_even_when_text_equal():
    r = _ev(BODY, BODY, anchors=ANCH + ["text that is not in the filing"])
    assert r["verdict"] == "fail_anchor" and r["anchors_missing"] == 1


def test_non_200_fails_and_index_passes_on_200():
    assert _ev("", BODY, status=404)["verdict"] == "fail_http"
    assert _ev("<html>dir listing</html>", None, anchors=[], index=True)["verdict"] == "pass"


def test_no_cached_copy_still_requires_anchors():
    assert _ev(BODY, None)["verdict"] == "pass"
    assert _ev(BODY, None, anchors=["absent text"])["verdict"] == "fail_anchor"


def test_anchor_parsing_handles_prefix_suffix_range_and_encoding():
    u = "https://x/y.htm#:~:text=pre%20fix-,Start%20text,end%20text,-suf&text=Second%2C%20one"
    assert FT.anchors_from_url(u) == ["Start text", "Second, one"]
    assert FT.anchors_from_url("https://x/y.htm") == []


def test_check_docs_fetches_each_url_once_and_fails_closed_on_error():
    calls = []

    def fetch(u):
        calls.append(u)
        if u.endswith("bad.htm"):
            raise OSError("boom")
        return 200, BODY.encode()
    items = {"https://x/a.htm": {"cached": BODY.encode(), "anchors": ANCH, "index": False},
             "https://x/bad.htm": {"cached": None, "anchors": [], "index": False}}
    res = FT.check_docs(items, fetch, per_second=1000, sleep=lambda s: None)
    assert calls == list(items) and res["https://x/a.htm"]["verdict"] == "pass" and res["https://x/bad.htm"]["verdict"] == "fail_http"
