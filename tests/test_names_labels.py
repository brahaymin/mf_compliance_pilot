"""Names page labels: real phrases from filings seen on 2 Dec 2026, true and false."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import names_labels as N  # noqa: E402

TRUE_LIQ = [
    "the Board of Trustees approved a Plan of Liquidation (the “Plan”) for the Federated Hermes U.S. SMID Fund",
    "the Fund’s investment adviser will begin positioning the Fund for liquidation, which may cause",
]
FALSE_LIQ = [
    "mergers, takeovers, tender offers, leveraged buyouts, spin-offs, liquidations and other corporate transactions",
    "the entity will not emerge from bankruptcy and will be forced to liquidate its assets",
    "dividends and a fixed share of the proceeds resulting from a liquidation of the company",
]
TRUE_DEV = ["which may cause the Fund to deviate from its stated investment objectives and strategies, including"]
FALSE_DEV = [
    "The lowest weighted average of one-, five-, and ten-year downside deviation; a record of positive earnings",
    "Fund management is authorized to deviate from full replication and to invest instead in a statistically",
]
TRUE_MERGER = [
    "announce a proposed reorganization of the Equity Income Portfolio into the Disciplined U.S. Value Equity Portfolio",
    "pursuant to an Agreement and Plan of Reorganization, the Fund will be reorganized into the Acquiring Fund",
]
FALSE_MERGER = [
    "“Special risks of companies undergoing reorganization, restructuring or a spin‑off” are deleted",
    "such as an initial public offering, sale, merger, or other transaction resulting in the distribution",
    "IMPORTANT NOTICE REGARDING CHANGE IN INVESTMENT POLICY Calamos Merger Arbitrage Fund (the “Fund”)",
]


def test_liquidation_phrases():
    assert all(N.LIQ.search(t) for t in TRUE_LIQ)
    assert not any(N.LIQ.search(t) for t in FALSE_LIQ)


def test_deviation_phrases():
    assert all(N.DEV.search(t) for t in TRUE_DEV)
    assert not any(N.DEV.search(t) for t in FALSE_DEV)


def test_merger_phrases():
    assert all(N.MERGER.search(t) for t in TRUE_MERGER)
    assert not any(N.MERGER.search(t) for t in FALSE_MERGER)


def test_policy_change_dates():
    text = ("IMPORTANT NOTICE REGARDING CHANGE IN INVESTMENT POLICY ... The change in policy will become effective "
            "concurrent with the effective date of the Fund's next registration statement, which is anticipated to "
            "be December 29, 2026, unless the SEC postpones")
    row = {"policy_sentence": "Under normal circumstances, the Fund will invest at least 80% of its net assets in "
                              "equity securities.", "filing_date": "2026-06-16"}
    role, labels, notes = N.label_row(row, text, date(2026, 12, 2))
    assert role == "policy" and labels == ["policy_change_pending"] and "2026-12-29" in notes[0]
    role, labels, _ = N.label_row(row, text, date(2027, 1, 5))
    assert labels == ["policy_change_effective"]


def test_liquidation_notice_is_a_notice_not_a_policy():
    row = {"policy_sentence": "Accordingly, the Fund's investment adviser will begin positioning the Fund for "
                              "liquidation, which may cause the Fund to deviate from its stated investment "
                              "objectives and strategies, including, but not limited to, the Fund's policy to "
                              "invest at least 80% of its net assets", "filing_date": "2026-08-17"}
    role, labels, notes = N.label_row(row, "short supplement text", date(2026, 12, 2))
    assert role == "notice" and set(labels) == {"liquidating", "may_deviate"}
    assert notes[0].startswith("Liquidation notice filed 2026-08-17")


def test_every_label_is_defined_with_a_rule():
    for key, (label, rule) in N.LABELS.items():
        assert key and label and len(rule) > 20
