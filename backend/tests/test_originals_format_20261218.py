"""Originals' wording before the approval lane opens (rehearsal on live data, 2026-12-18): no "months:." headline, no "$-20.09" label."""

import pytest

from app.growth.detectors.compare import _per_100
from app.models.findings import TmFinding
from app.terminal import findings


@pytest.mark.parametrize(("head", "want"), [
    ("Amazon vs Walmart, profit over the past 12 months:", "Amazon vs Walmart, profit over the past 12 months:"),
    ("Washington now spends more on interest than on its military.", "Washington now spends more on interest than on its military."),
    ("The euro is the lowest since November 2022", "The euro is the lowest since November 2022."),
    ("Who earns more?", "Who earns more?"),
])
def test_a_headline_keeps_its_own_closing_mark(head: str, want: str) -> None:
    r = TmFinding(key="k", kind="original", headline=head, body=f"{head}\nAmazon: $135 billion", facts={}, sources=["sec_edgar"])
    htm, plain = findings._caption(r)
    assert plain.startswith(want + "\n") and f"<b>{want}</b>" in htm
    assert ":." not in plain and ":." not in htm and "?." not in plain and ":." not in findings.x_text(r)
    assert "Amazon: $135 billion" in plain


def test_a_loss_per_100_dollars_has_its_minus_before_the_dollar_sign() -> None:
    assert _per_100(-20.09) == "−$20.09" and _per_100(62.53) == "$62.53"
