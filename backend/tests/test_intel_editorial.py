"""The editorial verification gate (app.intel.editorial): what may become a verified story, what waits for corroboration, what is refused."""

from datetime import datetime, timedelta, timezone

from app.intel import editorial as ED

AT = datetime(2026, 12, 18, 0, 7, tzinfo=timezone.utc)
HIST = [("2025-03-01", 8.0e9), ("2025-06-01", 9.3e9), ("2025-08-28", 11.3e9), ("2025-11-27", 13.6e9), ("2026-02-26", 15.0e9), ("2026-05-28", 16.1e9),
        ("2026-08-27", 17.0e9), ("2026-09-03", 18.0e9)]


def filing(rev=63.613e9, ago=13.643e9, net=47.211e9, text=None, **ctx):
    return {"kind": "filing", "at": AT, "text": text or "Micron quarterly revenue reaches $63.6 billion, up from $13.6 billion a year earlier. Net income $47.2 billion.",
            "evidence": {"revenue": rev, "revenue_year_ago": ago, "net_income": net, "period_end": "2026-12-03",
                         "context": {"form": "10-Q", "unit": "USD", "days": 91, "segment": False, **ctx},
                         "revenue_history": HIST, "margin_history": [0.1, 0.2, 0.25, 0.3]}}


def test_an_extraordinary_result_waits_for_corroboration_instead_of_being_told_or_thrown_away():
    r = ED.review(filing())
    assert r["decision"] == "investigate" and "extraordinary" in r["problems"][0]
    assert any("net margin" in p for p in r["problems"]) and any("largest quarter" in p for p in r["problems"])


def test_the_company_release_corroborates_it_and_then_it_passes():
    release = "MICRON TECHNOLOGY ... (in millions, except per share) Revenue 63,613 13,643 Net income 47,211 ..."
    f = filing()
    f["evidence"]["corroboration"] = ED.corroborate(f["evidence"], release, "https://www.sec.gov/x")
    assert f["evidence"]["corroboration"]["ok"] and ED.review(f)["decision"] == "pass"
    f["evidence"]["corroboration"] = ED.corroborate(f["evidence"], "(in millions) Revenue 13,613 Net income 4,721", "")
    assert not f["evidence"]["corroboration"]["ok"] and ED.review(f)["decision"] == "investigate"


def test_an_ordinary_result_passes_without_waiting():
    f = filing(rev=19.0e9, ago=13.6e9, net=4.0e9, text="Micron quarterly revenue rises 40% to $19.0 billion. Net income $4.0 billion.")
    assert ED.review(f)["decision"] == "pass"


def test_unfinished_templates_and_unsupported_figures_are_refused():
    for text in ("China's OECD leading indicator hits {v}, lowest since {since}", "U.S. debt hit {t} in {days} days", "Revenue of None"):
        assert ED.review({"kind": "official", "text": text, "evidence": {}})["decision"] == "reject", text
    r = ED.review(filing(rev=19.0e9, ago=13.6e9, net=4.0e9, text="Micron quarterly revenue rises 40% to $21.0 billion."))
    assert r["decision"] == "reject" and "not in the filing" in r["problems"][0]


def test_period_unit_context_and_definitions_must_be_the_ones_the_story_names():
    ok = dict(rev=19.0e9, ago=13.6e9, net=4.0e9, text="Micron quarterly revenue rises 40% to $19.0 billion. Net income $4.0 billion.")
    assert "period" in ED.review(filing(days=273, **ok))["problems"][0]             # nine months told as a quarter
    assert "EUR" in ED.review(filing(unit="EUR", **ok))["problems"][0]
    assert "segment" in ED.review(filing(segment=True, **ok))["problems"][0]
    annual = filing(**{**ok, "text": "Micron annual revenue rises 40% to $19.0 billion. Net income $4.0 billion."})
    assert any("quarterly" in p for p in ED.review(annual)["problems"])               # a 10-Q's quarter called a year
    late = filing(**ok)
    late["evidence"]["period_end"] = "2026-01-01"
    assert any("days before the filing" in p for p in ED.review(late)["problems"])


def test_a_genuine_jump_in_a_company_that_has_jumped_before_is_not_held():
    f = filing(rev=30.0e9, ago=13.6e9, net=4.0e9, text="X quarterly revenue reaches $30.0 billion, up from $13.6 billion a year earlier.")
    f["evidence"]["revenue_history"] = [("2024-01-01", 3e9), ("2024-04-01", 3.2e9), ("2024-07-01", 3.4e9), ("2024-10-01", 3.6e9), ("2025-01-01", 9e9),
                                        ("2025-04-01", 10e9), ("2025-07-01", 12e9), ("2025-10-01", 13e9)]
    assert ED.review(f)["decision"] == "pass"                                       # tripling before makes doubling ordinary for it


def test_release_figures_read_the_table_scale():
    got = ED.release_figures("Revenue $63.6 billion. (In millions) Revenue 63,613 Net income 47,211 Shares 1,123")
    assert 63.6e9 in got and 63.613e9 in got and 47.211e9 in got


class _DB:
    """Just enough of a session for recheck and mark_mistake."""

    def __init__(self, cases, drafts):
        self.cases, self.drafts, self.committed = cases, drafts, 0

    def scalars(self, q):
        s = str(q)
        rows = self.cases if "inv_cases" in s and "inv_drafts" not in s else self.drafts

        class R(list):
            def all(self):
                return list(self)

            def first(self):
                return self[0] if self else None
        return R(rows)

    def get(self, model, i):
        return (self.drafts if model.__name__ == "InvDraft" else self.cases)[0]

    def commit(self):
        self.committed += 1


def test_held_stories_are_verified_when_corroborated_and_rejected_when_never():
    from types import SimpleNamespace as NS

    now = AT + timedelta(days=1)
    c = NS(id=1, status="corroborating", origin="wire", opened_at=AT, finding={"evidence": {"revenue": 1}}, error="")
    d = NS(id=7, case_id=1, verified=False, problems=["extraordinary"])
    ED.recheck(_DB([c], [d]), now, lambda case: {"ok": True, "note": "the results release states the same figures"})
    assert c.status == "verified" and d.verified and c.finding["evidence"]["corroboration"]["ok"]
    c2 = NS(id=2, status="corroborating", origin="wire", opened_at=AT, finding={}, error="")
    d2 = NS(id=8, case_id=2, verified=False, problems=[])
    ED.recheck(_DB([c2], [d2]), AT + timedelta(days=ED.CORROBORATE_DAYS + 1), lambda case: {"ok": False, "note": "no results release found yet"})
    assert c2.status == "rejected" and "not corroborated" in c2.error and not d2.verified


def test_a_story_found_wrong_stays_on_record_as_a_mistake():
    from types import SimpleNamespace as NS

    c = NS(id=1, status="verified", error="")
    d = NS(id=7, case_id=1, verified=True, review="pending", review_reason="", reviewed_at=None)
    ED.mark_mistake(_DB([c], [d]), 7, "revenue was a nine-month figure", AT)
    assert (d.verified, d.review, c.status) == (False, "mistake", "rejected") and "nine-month" in c.error
