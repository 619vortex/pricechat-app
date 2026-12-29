"""QA 12-03, Telegram 259: a source's truncated title went out cut mid-word inside an unclosed bracket."""
from app.newsdesk import checks

T259 = ("Journalists identify one of the pilots killed in Ukraine's drone attack on the port of Ust-Luga outside ST. Petersburg. "
        "(Russia has not Offi")  # the story as checked (the signature is added after the checks)


def test_a_title_cut_inside_a_bracket_is_held() -> None:
    r = checks.check_post(T259, source_text=T259, source_names=[])
    bad = [c for c in r.checks if not c["passed"]]
    assert not r.ok and [c["check"] for c in bad] == ["cut_off"]


def test_closed_brackets_and_plain_posts_pass() -> None:
    for text in ("Nvidia (NVDA) rises 4.1% in 15 minutes to $187.55.", "Bitcoin falls 13.3% in 24 hours to $51,965.",
                 "“We will not sell,” the CEO said."):
        assert checks.unclosed(text) == "", text
