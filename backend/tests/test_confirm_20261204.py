"""Owner, 2026-12-04: "Independently verify the Buffett story and other major reported events before publication. Do not treat repeated
reporting as proof." (app/newsdesk/confirm.py, importance.judge(confirmed=...), events flow hold)."""
from __future__ import annotations

from types import SimpleNamespace

from app.newsdesk import confirm, importance


def _src(name: str, title: str = "", lede: str = "") -> dict:
    return {"name": name, "url": f"https://{name.lower().replace(' ', '')}.example/x", "at": None, "title": title, "lede": lede}


def _ev(sources: list[dict], title: str = "Warren Buffett dies at 96", evidence: str = "", summary: str = "") -> SimpleNamespace:
    return SimpleNamespace(title=title, headline=title, summary=summary, sources=sources, evidence=evidence, kind="news", facts={})


def test_outlets_repeating_one_report_are_one_report() -> None:
    ev = _ev([_src("Axios", "Warren Buffett dies at 96"),
              _src("Cointelegraph", "Warren Buffett has died, according to Axios"),
              _src("The Block", "Buffett dead at 96, Axios reports")])
    assert confirm.independent(ev) == {confirm.owner("axios")}
    ok, why = confirm.confirmed(ev)
    assert not ok and "1 independent report" in why


def test_one_owner_counts_once() -> None:
    ev = _ev([_src("MarketWatch", "Warren Buffett dies at 96"), _src("Wall Street Journal", "Warren Buffett dies at 96")])
    assert len(confirm.independent(ev)) == 1
    assert not confirm.confirmed(ev)[0]


def test_an_official_source_confirms() -> None:
    assert confirm.confirmed(_ev([_src("Berkshire Hathaway")], evidence="official"))[0]


def test_a_primary_outlets_own_reporting_and_a_second_owner_confirm() -> None:
    ev = _ev([_src("Reuters", "Warren Buffett dies at 96"), _src("CNBC", "Warren Buffett dies at 96")])
    ok, why = confirm.confirmed(ev, strict=True)
    assert ok and "Reuters" in why


def test_a_primary_outlet_repeating_someone_else_is_not_its_own_reporting() -> None:
    ev = _ev([_src("Bloomberg", "Warren Buffett has died, according to Axios"), _src("Axios", "Warren Buffett dies at 96")])
    assert not confirm.confirmed(ev)[0]


def test_two_owners_carrying_the_subjects_statement_confirm() -> None:
    ev = _ev([_src("Axios", "Warren Buffett dies at 96", "Berkshire Hathaway said in a statement that Buffett died peacefully."),
              _src("CNBC", "Warren Buffett dies at 96")])
    assert confirm.confirmed(ev, strict=True)[0]


def test_two_original_owners_confirm_a_major_event_but_not_a_death() -> None:
    ev = _ev([_src("DW", "Drone attack hits Bahrain refinery"), _src("The National", "Drones strike Bahrain refinery, officials say")],
             title="Drone attack hits Bahrain refinery")
    assert confirm.confirmed(ev)[0]
    death = _ev([_src("Axios", "Warren Buffett dies at 96"), _src("CNBC", "Warren Buffett dies at 96")])
    assert confirm.confirmed(death)[0] and not confirm.confirmed(death, strict=True)[0]


def test_unconfirmed_death_of_a_major_figure_waits() -> None:
    d = importance.judge("Warren Buffett dies at 96", outlets=3, confirmed=True, attested=False)
    assert d.tier == importance.NOTABLE and not d.verified and importance.AWAITING in d.facts
    assert importance.judge("Warren Buffett dies at 96", outlets=3, confirmed=True, attested=True).tier == importance.SIGNIFICANT
    assert importance.judge("Warren Buffett dies at 96", outlets=3).tier == importance.SIGNIFICANT  # no sources known: unchanged


def test_unconfirmed_major_event_is_held_not_broken() -> None:
    d = importance.judge("Fed cuts rates by 50 basis points in emergency move", outlets=3, confirmed=False)
    assert d.tier != importance.MAJOR and importance.UNCONFIRMED_MAJOR in d.facts


def test_judge_event_reads_the_sources() -> None:
    repeated = _ev([_src("Axios", "Warren Buffett dies at 96"), _src("Decrypt", "Buffett has died, citing Axios")])
    assert importance.AWAITING in importance.judge_event(repeated, 10).facts
    official = _ev([_src("Berkshire Hathaway")], evidence="official")
    assert importance.AWAITING not in importance.judge_event(official, 10).facts
