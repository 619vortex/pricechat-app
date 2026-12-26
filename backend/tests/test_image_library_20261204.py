"""Owner, 2026-12-04: "Expand the permitted image library for major financial personalities, companies, institutions and countries. Use a
relevant company logo when a person's photo is unavailable."

The people (app/newsdesk/photography.PEOPLE) are matched by name without catching their namesakes; the emblem library (app/newsdesk/
emblems) names the new agencies, banks, companies and countries without catching ordinary words; and a story led by a person with no
usable photograph gets their company or institution (emblems.PERSON_ORG) instead of being held. Nothing real is called here."""

from __future__ import annotations

import io
from typing import Any

import httpx
import pytest
from PIL import Image

from app.newsdesk import clean, emblems, photography, photos
from tests.test_newsdesk_photography_20261119 import AT, ev, pic, rec


# --- people: the person, never a namesake -------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("headline", "key"), [
    ("Warren Buffett, the billionaire investor, dies at 96", "buffett"),
    ("Buffett's Berkshire trims its Apple stake again", "buffett"),
    ("Fed Chair Powell signals a December rate cut", "powell"),
    ("Jerome Powell steps down from the Fed board", "powell"),
    ("Markets cheer Powell as rate cuts loom", "powell"),
    ("Jamie Dimon warns of 'cockroaches' in private credit", "dimon"),
    ("BlackRock's Fink says tokenization is next", "fink"),
    ("Apple CEO Tim Cook meets Trump at the White House", "cook"),
    ("Cook says Apple will invest $500 billion in the US", "cook"),
    ("Satya Nadella says Microsoft will double AI spending", "nadella"),
    ("Zuckerberg unveils Meta's new glasses", "zuckerberg"),
    ("Sundar Pichai testifies before the Senate", "pichai"),
    ("Coinbase CEO Brian Armstrong sells $50 million in shares", "armstrong"),
    ("Vitalik Buterin proposes a simpler Ethereum", "buterin"),
    ("Janet Yellen says the deficit is unsustainable", "yellen"),
    ("BOJ's Ueda hints at a hike as the yen slides", "ueda"),
    ("Bank of England's Bailey holds rates at 4%", "bailey"),
    ("Citadel's Griffin says rates are too high", "griffin"),
    ("Ray Dalio warns of a debt crisis", "dalio"),
    ("Cathie Wood's ARK buys the Tesla dip", "wood"),
    ("Howard Lutnick says chip tariffs are coming", "lutnick"),
])
def test_the_story_names_the_person(headline: str, key: str) -> None:
    who = photography.people_of(headline)
    assert who is not None and who[0].key == key


@pytest.mark.parametrize("headline", [
    "Jimmy Buffett tribute concert sells out",
    "Colin Powell's memoir is reissued",
    "Cook Islands signs a seabed deal with China",
    "Mike Fink wins the race",
    "Neil Armstrong museum reopens",
    "Lance Armstrong returns to cycling",
    "Blake Griffin retires from the NBA",
    "Randi Zuckerberg launches a podcast",
    "Bailey wins her first golf title",
    "Powell River mill closes",  # a place, nothing about the Fed
    "PDD's Colin Huang steps back",
])
def test_a_namesake_is_not_the_person(headline: str) -> None:
    assert photography.people_of(headline) is None


def test_lisa_cook_is_not_tim_cook() -> None:
    who = photography.people_of("Fed governor Lisa Cook sues Trump over her firing")
    assert who is not None and who[0].key == "trump"


def test_every_new_person_file_has_a_caption_saying_who_where_and_when() -> None:
    for s in photography.PEOPLE:
        for f in s.files:
            assert photography.CAPTIONS.get(f), f"{s.key}: {f} has no caption"


def test_every_person_org_is_in_a_library() -> None:
    emblem_keys = {e.key for e in (*emblems.LOGOS, *emblems.ORGS, *emblems.FLAGS)}
    people = {s.key for s in photography.PEOPLE}
    for person, org in emblems.PERSON_ORG.items():
        assert person in people, person
        lib = photography.BY_KEY.get(org)
        assert org in emblem_keys or (lib is not None and lib.key not in photography.PORTRAITS), (person, org)


# --- emblems: the institution, company or country, never an ordinary word -----------------------------------------------------------

@pytest.mark.parametrize(("headline", "kind", "name"), [
    ("FDIC seizes Midwest lender in the year's third bank failure", "seal", "the FDIC"),
    ("Regulators close Heartland Tri-State Bank; FDIC named receiver", "seal", "the FDIC"),
    ("Supreme Court strikes down Trump's tariffs", "seal", "the US Supreme Court"),
    ("FTC sues Amazon over Prime cancellations", "seal", "the FTC"),
    ("IMF cuts its global growth forecast", "seal", "the IMF"),
    ("Bank of England holds rates as inflation sticks", "logo", "the Bank of England"),
    ("RBI raises the repo rate by 25 basis points", "seal", "the Reserve Bank of India"),
    ("Saudi Aramco's profit falls 15%", "logo", "Saudi Aramco"),
    ("OpenAI raises $40 billion at a $300 billion valuation", "logo", "OpenAI"),
    ("JPMorgan beats estimates on trading revenue", "logo", "JPMorgan Chase"),
    ("Bybit hacked for $1.5 billion in ether", "logo", "Bybit"),
    ("Belgium refuses to release frozen Russian assets", "flag", "Belgium"),
    ("Czech election won by Babis's ANO", "flag", "Czech Republic"),
    ("Serbia's students lead the biggest protest in decades", "flag", "Serbia"),
    ("Lithuania closes its border with Belarus over balloons", "flag", "Lithuania"),
])
def test_the_emblem_names_the_new_library_entries(headline: str, kind: str, name: str) -> None:
    e = emblems.choose(headline)
    assert e is not None and (e.kind, e.name) == (kind, name)


@pytest.mark.parametrize("headline", [
    "Salesforce outlook beats estimates",  # "outlook" is not Microsoft, "Salesforce" is not in the library
    "Visa applications surge after the new rules",
    "Intel agency warns of election meddling",
    "apple prices jump after a poor harvest",
    "Circle of friends: how traders talk",
    "Meta-analysis finds no link",
    "India's Supreme Court rules on crypto tax",  # India's own court: India's flag, never the US seal
])
def test_no_false_emblem(headline: str) -> None:
    e = emblems.choose(headline)
    assert e is None or (e.kind, e.name) == ("flag", "India")


def test_a_court_striking_down_a_law_is_no_attack() -> None:
    assert not emblems.HARM.search("Supreme Court strikes down tariffs")
    assert emblems.HARM.search("Russia strikes Kyiv overnight")


# --- the person's company when their photo can't be used ----------------------------------------------------------------------------

def _commons() -> httpx.MockTransport:
    """Commons for the emblem library: any file is a public-domain image."""
    buf = io.BytesIO()
    Image.new("RGB", (900, 300), (20, 40, 120)).save(buf, "PNG")

    def handler(request: httpx.Request) -> httpx.Response:
        if "api.php" in str(request.url):
            title = request.url.params.get("titles", "File:x.svg")
            page = {"title": title, "imageinfo": [{
                "thumburl": "https://upload.wikimedia.org/x.png", "descriptionurl": "https://commons.wikimedia.org/wiki/" + title.replace(" ", "_"),
                "width": 900, "height": 300, "mime": "image/png",
                "extmetadata": {"LicenseShortName": {"value": "Public domain"}, "Artist": {"value": "Someone"}}}]}
            return httpx.Response(200, json={"query": {"pages": {"1": page}}})
        return httpx.Response(200, content=buf.getvalue(), headers={"content-type": "image/png"})
    return httpx.MockTransport(handler)


def _library(monkeypatch: pytest.MonkeyPatch, have: dict[str, list[Any]]) -> list[str]:
    asked: list[str] = []

    async def records(client: Any, subject: Any) -> list[Any]:
        asked.append(subject.key)
        return list(have.get(subject.key, []))

    async def fetch(client: Any, p: Any, min_width: int = 0, colour: bool = True) -> Image.Image:
        return pic()

    async def no_search(*a: Any, **k: Any) -> list[Any]:
        return []

    monkeypatch.setattr(photography, "_records", records)
    monkeypatch.setattr(photos, "fetch", fetch)
    monkeypatch.setattr(photos, "discover", no_search)
    return asked


BERKSHIRE = rec("File:Berkshire Hathaway Annual Meeting 2025.jpg", "Good-investing", "CC0", 4000, 2252)
BUFFETT = rec("File:Warren Buffett KU Visit.jpg", "Mark Hirschey", "CC BY-SA 2.0", 1395, 1700)


async def test_buffetts_death_shows_berkshire_never_his_face(monkeypatch: pytest.MonkeyPatch) -> None:
    """QA 2026-12-04: the Buffett obituary (16 outlets) had no picture: a death story never shows the person's face, and nothing else
    stood in. Now Berkshire Hathaway's own picture."""
    asked = _library(monkeypatch, {"berkshire": [BERKSHIRE], "buffett": [BUFFETT]})
    data, meta = await clean.picture(ev("Warren Buffett, the billionaire investor, dies at 96"), now=AT)
    assert data and meta.get("library") == "berkshire"
    assert "buffett" not in asked  # his portrait is never even looked at on a death story
    assert meta.get("who") == "Berkshire Hathaway's annual meeting in Omaha, May 2025"


@pytest.mark.real_emblem
async def test_bailey_falls_back_to_the_bank_of_england_logo(monkeypatch: pytest.MonkeyPatch) -> None:
    _library(monkeypatch, {})
    emblems._cache.clear()
    data, meta = await clean.picture(ev("Andrew Bailey warns inflation will stay above target"), now=AT, transport=_commons())
    emblems._cache.clear()
    assert data and meta["layout"] == "emblem" and meta["emblem_key"] == "boe" and meta["credit_line"].startswith("Logo:")


@pytest.mark.real_emblem
async def test_when_every_berkshire_and_buffett_file_fails_nothing_else_stands_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """No library photo of Berkshire and no Berkshire emblem (its logo is {{trademarked}}): held, never another company's picture."""
    _library(monkeypatch, {})
    emblems._cache.clear()
    data, meta = await clean.picture(ev("Warren Buffett, the billionaire investor, dies at 96"), now=AT, transport=_commons())
    emblems._cache.clear()
    assert not data and meta["kind"] == "text"


async def test_the_persons_own_photo_still_comes_first(monkeypatch: pytest.MonkeyPatch) -> None:
    _library(monkeypatch, {"berkshire": [BERKSHIRE], "buffett": [BUFFETT]})
    data, meta = await clean.picture(ev("Warren Buffett says Berkshire is sitting on record cash"), now=AT)
    assert data and meta.get("library") == "buffett"


async def test_a_company_photo_stands_in_for_its_chief(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tim Cook's files all fail (gone, licence changed): Apple's own sign."""
    apple = rec("File:Apple logo at dusk (1595556910).jpg", "Someone", "CC BY 2.0", 3000, 2000)
    _library(monkeypatch, {"apple": [apple]})
    data, meta = await clean.picture(ev("Tim Cook to step down as chief executive next year"), now=AT)
    assert data and meta.get("library") == "apple"


def test_the_audit_accepts_the_persons_company() -> None:
    from app.newsdesk import validation

    meta = {"kind": "photo", "library": "berkshire", "licence": "CC0", "page": "https://commons.wikimedia.org/wiki/File:x.jpg",
            "credit_line": "Photo: Good-investing / CC0", "who": "Berkshire Hathaway's annual meeting in Omaha, May 2025"}
    buf = io.BytesIO()
    Image.new("RGB", (1280, 1024), (40, 40, 40)).save(buf, "JPEG")
    problems = validation.audit_image("Warren Buffett, the billionaire investor, dies at 96", buf.getvalue(), meta, "telegram")
    assert not [p for p in problems if "off-subject" in p], problems
