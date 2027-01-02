"""The text matcher keeps one document's searches while links are made for it (scripts/anchors.py,
fragment_matches). Found 2 Jan 2027: a 20 MB filing took hours in the fee links because every question about
it searched the whole document again. Keeping the searches must never change an answer, so these tests ask the
matcher and the plain search the same questions and want the same answers, every time.
"""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import anchors as A  # noqa: E402


def plain(text, start, end=None, prefix=None, suffix=None, blocks=None):
    """The rule with nothing kept: every term looked up afresh, the end term searched from each start."""
    folded, hits = text.lower(), []
    for s, e in A.word_bounded_finds(folded, start):
        if not A.term_in_one_block(blocks, s, e):
            continue
        if prefix:
            if not A._immediate_prefix_ok(folded, s, prefix):
                continue
            pre, i = A.norm_space(prefix).lower(), s
            while i > 0 and folded[i - 1].isspace():
                i -= 1
            if not A.term_in_one_block(blocks, i - len(pre), i) or not A.term_in_one_block(blocks, i - len(pre), e):
                continue

        def suffix_follows(at):
            if not suffix:
                return True
            if not A._immediate_suffix_ok(folded, at, suffix):
                return False
            suf, i = A.norm_space(suffix).lower(), at
            while i < len(folded) and folded[i].isspace():
                i += 1
            return A.term_in_one_block(blocks, i, i + len(suf))

        end_at = e
        if end:
            found = None
            for es, ee in A.word_bounded_finds(folded[e:], end):
                if A.term_in_one_block(blocks, e + es, e + ee) and suffix_follows(e + ee):
                    found = e + ee
                    break
            if found is None:
                continue
            end_at = found
        elif not suffix_follows(end_at):
            continue
        hits.append((s, end_at))
    return hits


WORDS = ["fee", "fees", "0.06", "0.5", "1", "(2)", "total", "Total", "other", "expenses", "%", "a", "ab", "b",
         "net", "-0.27", "É", "x1", "$", "none", "1.00%", "A"]
GAPS = [" ", " ", " ", "  ", "\n", "", "", "\xa0", ", ", ". "]


def made_up(rng):
    text = "".join(rng.choice(WORDS) + rng.choice(GAPS) for _ in range(rng.randint(3, 40)))
    blocks = None
    if rng.random() < 0.5:
        cuts = sorted(rng.sample(range(len(text) + 1), min(len(text) + 1, rng.randint(1, 6))))
        edges = [0] + cuts + [len(text)]
        blocks = [(a, b) for a, b in zip(edges, edges[1:]) if a < b]
        if rng.random() < 0.3 and len(blocks) > 1:
            blocks.pop(rng.randrange(len(blocks)))              # a stretch of text that is in no block

    def term():
        r = rng.random()
        if r < 0.05:
            return rng.choice(["", " ", "  "])
        if r < 0.6:
            a = rng.randrange(len(text))
            return text[a:min(len(text), a + rng.randint(1, 12))]
        return " ".join(rng.choice(WORDS) for _ in range(rng.randint(1, 3)))

    asks = [(term(), term() if rng.random() < 0.7 else None, term() if rng.random() < 0.4 else None,
             term() if rng.random() < 0.5 else None) for _ in range(40)]
    return text, blocks, asks


def test_the_same_answers_as_the_plain_search_on_thousands_of_made_up_questions():
    rng, asked, matched = random.Random(20270102), 0, 0
    for _ in range(150):
        text, blocks, asks = made_up(rng)
        for start, end, prefix, suffix in asks:
            want = plain(text, start, end, prefix, suffix, blocks)
            assert A.fragment_matches(text, start, end=end, prefix=prefix, suffix=suffix, blocks=blocks) == want, \
                (text, start, end, prefix, suffix, blocks)
            asked, matched = asked + 1, matched + bool(want)
    assert asked == 6000 and matched > 100                      # the questions do find things


def test_an_end_term_printed_straight_after_the_start():
    # The plain search looks for the end term in the text after the start, where the first character has nothing
    # before it. The matcher searches the whole document once instead; these are the cases around that seam.
    for text, start, end in [("fees 0.5 and fees 0.5", "fee", "s 0.5"), ("net1 2 net 1 2", "net", "1 2"),
                             ("a%b c a% b c", "a%", "b c"), ("fee(2)(2) fee (2)", "fee", "(2)"),
                             ("0.5%% net 0.5% net", "0.5%", "% net"), ("total total total", "total", "total")]:
        assert A.fragment_matches(text, start, end=end) == plain(text, start, end), (text, start, end)
        whole = [(0, len(text))]
        assert A.fragment_matches(text, start, end=end, blocks=whole) == plain(text, start, end, None, None, whole)
    one_block = [(0, 12)]
    assert A.fragment_matches("a%b c a% b c", "a%", end="b c", blocks=one_block) == [(0, 5), (6, 12)]
    assert A.fragment_matches("net1 2 net 1 2", "net", end="1 2") == [(7, 14)]
    assert A.fragment_matches("a%b c a% b c", "a%", end="b c") == [(0, 5), (6, 12)]


def test_a_term_printed_over_itself_is_found_at_each_place():
    assert A.fragment_matches("a a a", "a a") == plain("a a a", "a a") == [(0, 3), (2, 5)]
    assert A.fragment_matches("x 1 1 1 y", "x", end="1 1", suffix="y") == plain("x 1 1 1 y", "x", "1 1", None, "y") == [(0, 7)]


def test_a_suffix_that_ends_in_a_sign_needs_no_word_boundary_after_it():
    text = "total fee 1.00%% net, total fee 1.00%x"
    assert A.fragment_matches(text, "total", end="fee", suffix="1.00%") == plain(text, "total", "fee", None, "1.00%") \
        == [(0, 9), (22, 31)]
    text = "total fee net1, total fee net 1"                       # a suffix that ends in a letter does need it
    assert A.fragment_matches(text, "total", end="fee", suffix="net") == plain(text, "total", "fee", None, "net") == [(0, 25), (16, 25)]


def test_a_suffix_of_spaces_only_is_treated_as_the_plain_search_treats_it():
    text, blocks = "total fee 0.5 total fee 0.6", [(0, 13), (14, 27)]
    for b in (None, blocks):
        assert A.fragment_matches(text, "total", end="fee", suffix=" ", blocks=b) == plain(text, "total", "fee", None, " ", b)
        assert A.fragment_matches(text, "total", suffix=" ", blocks=b) == plain(text, "total", None, None, " ", b)


def test_what_is_kept_for_one_document_never_answers_for_another():
    one, two = "total fee 0.5 other fee 0.6", "other fee 0.6 total fee 0.5 total fee 0.5"
    for _ in range(3):
        for text in (one, two, one + " ", two.upper()):
            for blocks in (None, [(0, 13), (14, len(text))]):
                for ask in (("total", "0.5", None, None), ("fee", "0.6", "other", None), ("total fee", None, None, "0.5")):
                    assert A.fragment_matches(text, ask[0], end=ask[1], prefix=ask[2], suffix=ask[3], blocks=blocks) == \
                        plain(text, *ask, blocks)


def test_the_answers_are_the_same_when_what_is_kept_has_to_be_dropped_on_the_way(monkeypatch):
    monkeypatch.setattr(A, "_FINDS_KEPT_AT_MOST", 5)            # nearly every question drops what was kept
    rng = random.Random(7)
    for _ in range(40):
        text, blocks, asks = made_up(rng)
        for start, end, prefix, suffix in asks:
            assert A.fragment_matches(text, start, end=end, prefix=prefix, suffix=suffix, blocks=blocks) == \
                plain(text, start, end, prefix, suffix, blocks)
            assert sum(len(v[0]) > 5 for v in A._finds["terms"].values()) <= 1   # what was kept really is dropped
            assert sum(bool(v[0]) for v in A._finds["terms"].values()) <= 7


def test_asking_about_the_same_document_again_does_not_search_it_again(monkeypatch):
    rows = "".join(f"Total annual fund operating expenses 0.{i % 7}5 0.{i % 5}7 0.52 Other expenses 0.06 0.06 "
                   for i in range(400))
    text = rows + "Total annual fund operating expenses 9.99 0.77 0.52 Net 1"
    looked = [0]
    real = A.at_word_boundary

    def counting(hay, pos):
        looked[0] += 1
        return real(hay, pos)

    monkeypatch.setattr(A, "at_word_boundary", counting)
    first = A.fragment_matches(text, "Total annual", end="0.52", suffix="Net")
    # every one of the 401 starts runs on to the only end the suffix follows
    assert first == plain(text, "Total annual", "0.52", None, "Net") and len(first) == 401
    assert {e for _, e in first} == {text.index(" Net 1")}
    once = looked[0]
    assert once > 1000                                          # the document really was searched
    for _ in range(25):
        assert A.fragment_matches(text, "Total annual", end="0.52", suffix="Net") == first
    assert looked[0] == once                                    # and not again for the same question
    other = A.fragment_matches(text, "Total annual", end="0.52", suffix="Other")
    assert looked[0] - once < once                              # a new suffix reuses where the terms are printed
    assert other == plain(text, "Total annual", "0.52", None, "Other") and other != first and len(other) == 400
    assert A.fragment_matches(text, "Total annual", end="0.52", suffix="Net") == first      # and the first still stands


def test_with_blocks_an_end_is_only_looked_at_as_far_as_a_start_needs(monkeypatch):
    # With blocks the check of one place is slow (it walks the blocks), so it is made from each start only up to
    # the first end that fits, and never twice for the same place.
    text = "Total 0.52 " * 300
    blocks = [(i * 11, i * 11 + 11) for i in range(300)]
    asked = []
    real = A.term_in_one_block
    monkeypatch.setattr(A, "term_in_one_block", lambda b, s, e: asked.append((s, e)) or real(b, s, e))
    got = A.fragment_matches(text, "Total", end="0.52", blocks=blocks)
    monkeypatch.setattr(A, "term_in_one_block", real)
    assert got == plain(text, "Total", "0.52", None, None, blocks) and len(got) == 300
    assert len(asked) == 600 and len(set(asked)) == 600          # each start once, each end once
    # two starts that both pass an end the suffix does not follow: that end is still looked at once
    text, blocks, asked = "Total Total 0.52 x 0.52 y", [(0, 25)], []
    monkeypatch.setattr(A, "term_in_one_block", lambda b, s, e: asked.append((s, e)) or real(b, s, e))
    got = A.fragment_matches(text, "Total", end="0.52", suffix="y", blocks=blocks)
    monkeypatch.setattr(A, "term_in_one_block", real)
    assert got == plain(text, "Total", "0.52", None, "y", blocks) == [(0, 23), (6, 23)]
    assert len(asked) == len(set(asked)), asked
