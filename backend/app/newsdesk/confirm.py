"""Independent confirmation of a high-stakes report (owner, 2026-12-04: "Independently verify the Buffett story and other major reported
events before publication. Do not treat repeated reporting as proof.").

Counting outlets is not verification: sixteen outlets rewriting one outlet's report is one report. So:
- outlets of one owner count once (terminal.reference.OWNERS: MarketWatch and the Wall Street Journal, CNBC and NBC News);
- an outlet whose own title or opening says the news came from another outlet ("according to Axios", "Bloomberg reported") counts as that
  outlet, not as a second confirmation;
- a story that would break as major is CONFIRMED by an official source (a tier-0 feed: the desk's evidence "official"), or by two
  independent owners each reporting it themselves (confirmed(ev));
- a high-stakes claim (a death of a major figure, a bank failure: HIGH_STAKES), the kind a hoax or a premature report gets wrong, is
  confirmed only by an official source, or by two independent owners where one is a primary news organisation reporting it itself
  (PRIMARY) or the reporting carries the subject's own statement ("said in a statement", "announced", a filing) (confirmed(ev, strict=True)).
Unconfirmed, both wait in the flow (events: stage verify) and each pass re-checks, so confirmation releases them. Pure: no database, no
network."""
from __future__ import annotations

import re
from typing import Any

HIGH_STAKES = ("the death of a major figure", "a bank failure")
PRIMARY = {"reuters", "associated press", "ap", "afp", "agence france-presse", "bloomberg", "bbc", "financial times", "wall street journal", "npr"}
OUTLETS = PRIMARY | {"axios", "cnbc", "cbs news", "nbc news", "abc news", "fox business", "fox news", "the new york times", "new york times",
                     "the washington post", "washington post", "the guardian", "guardian", "politico", "semafor", "the information", "marketwatch",
                     "yahoo finance", "business insider", "coindesk", "the block", "decrypt", "cointelegraph", "cryptoslate", "the defiant",
                     "bitcoin magazine", "al jazeera", "sky news", "cnn", "barron's", "barrons", "seeking alpha", "the national", "nikkei",
                     "nikkei asia", "dow jones", "dow jones newswires", "unchained", "wu blockchain", "tass", "interfax", "ria novosti", "xinhua"}
_NAME = r"([A-Z][\w&.'’-]*(?:\s+[A-Z][\w&.'’-]*){0,3})"
ATTRIB = re.compile(rf"\b(?:according to|citing|cited by|reported by|as reported by|first reported by|via)\s+(?:the\s+)?{_NAME}|{_NAME}\s+(?:reported|reports|said, citing)\b")
STATEMENT = re.compile(r"\b(?:said in a statement|in a statement|statement from|confirmed|confirms|announced|announces|press release|"
                       r"(?:regulatory |securities )?filing|told reporters|family said|spokes(?:man|woman|person) (?:said|confirmed))\b", re.I)


def owner(name: str) -> str:
    from app.terminal.reference import owner_of

    return owner_of(name)


def origin(src: dict[str, Any]) -> str:
    """The outlet a source's report comes from: another known outlet it attributes the news to, else itself (lower case)."""
    own = str(src.get("name") or "").strip().lower()
    text = f"{src.get('title') or ''} {src.get('lede') or ''}"
    for m in ATTRIB.finditer(text):
        who = (m.group(1) or m.group(2) or "").strip().lower()
        who = re.sub(r"^the\s+", "", who)
        for cand in (who, " ".join(who.split()[:2]), who.split()[0] if who else ""):
            if cand and cand in OUTLETS and cand != own:
                return cand
    return own


def independent(ev: Any) -> set[str]:
    """The owners whose own reporting the event rests on (repeats of one outlet's report collapse into that outlet's owner)."""
    return {owner(origin(s)) for s in (getattr(ev, "sources", None) or []) if str(s.get("name") or "").strip()}


def confirmed(ev: Any, strict: bool = False) -> tuple[bool, str]:
    if str(getattr(ev, "evidence", "") or "") == "official":
        return True, "an official source"
    srcs = [s for s in (getattr(ev, "sources", None) or []) if str(s.get("name") or "").strip()]
    owners = independent(ev)
    primary = [s for s in srcs if str(s.get("name") or "").strip().lower() in PRIMARY and origin(s) == str(s.get("name") or "").strip().lower()]
    text = " ".join([str(getattr(ev, "summary", "") or "")] + [f"{s.get('title') or ''} {s.get('lede') or ''}" for s in srcs])
    if len(owners) >= 2 and not strict:
        return True, f"{len(owners)} independent owners, each reporting it themselves"
    if len(owners) >= 2 and primary:
        return True, f"{primary[0].get('name')}'s own reporting, and {len(owners)} independent owners"
    if len(owners) >= 2 and STATEMENT.search(text):
        return True, f"{len(owners)} independent owners carrying the subject's own statement"
    if len(owners) < 2:
        return False, f"{len(owners)} independent report{'s' if len(owners) != 1 else ''} ({len(srcs)} outlets repeat it)"
    return False, f"{len(owners)} independent owners, but no official source, primary outlet's own reporting or statement"
