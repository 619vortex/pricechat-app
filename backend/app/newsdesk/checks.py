"""What a post must pass to go out, whoever or whatever wrote it. Any failure stops it.

A URL makes a post cost $0.20 instead of $0.015 on X's pay-per-use pricing. Since 2026-11-11 the owner wants the original reporting linked
on every post: a link may appear only when it is one of the event's own verified source links (`links`); any other address still fails.
Numbers must be ones a source gave: a model can't invent a figure and have it published (digits inside an allowed link don't count).
"""

import functools
import re
from dataclasses import dataclass, field
from typing import Any

MAX_LEN = 280
STOP = set("the a an and or of to in on at for from by with as is are was were be been it its this that after before over under into out up down says say said new not no has have had will would can could may might than amid about who what when how why more most their his her they he she we you your our but if while".split())
NOT_NEWS = re.compile(r"\b(rumou?rs?|reportedly|allegedly|unconfirmed|sources? say|speculat\w+|price predictions?|prediction|opinion|analysis|editorial|sponsored|podcast|quiz|how to|explained|what to know|what we know|why you|should you|best \w+ to|top \d+|\d+ (ways|things|reasons|stocks to)|watch:|live:|live updates|newsletter)\b", re.I)
FORBIDDEN = re.compile(r"\b(guaranteed|risk[- ]free|buy now|sell now|you should buy|you should sell|to the moon|100x|1000x|get rich|can't lose|financial advice|insider tip)\b", re.I)
URLISH = re.compile(r"(https?://|www\.|\b[\w-]+\.(com|net|org|io|co|ai|gov|uk|live|xyz|finance|news|eu|me|tv|app|dev)\b)", re.I)
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
EXPLAINER = re.compile(r"^(what|what's|why|how|who|when|where|is|are|does|do|can|will|should)\b|\?\s*$", re.I)
URGENT = ("🚨", "BREAKING", "MARKET ALERT", "BIG MOVE")
# Too common to mean two stories are the same one.
COMMON_NAMES = {"bitcoin", "ethereum", "crypto", "crypto's", "solana", "stocks", "markets", "market", "wall", "street", "trump", "china", "europe", "america", "american", "federal", "reserve", "bank", "treasury", "government", "congress", "senate", "white", "house", "president", "ceo", "new", "york", "world", "global", "oil", "gold", "silver"}


@dataclass
class Result:
    ok: bool
    checks: list[dict[str, Any]] = field(default_factory=list)

    @property
    def reason(self) -> str:
        return next((c["detail"] for c in self.checks if not c["passed"]), "")


# a figure with what it measures: its sign, currency, value and unit ("+6.7%", "$17B", "−3.1%", "17 billion", "$70K")
_UNIT_FIGURE = re.compile(r"(?<![\w.,])([+\-−]\s?)?([$€£]\s?)?(\d[\d,]*(?:\.\d+)?)"
                          r"(?:\s?(%|percent\b|per cent\b|bn\b|billion\b|mn\b|million\b|tn\b|trillion\b|[bmkt]\b))?", re.I)
_SCALE = {"%": "%", "percent": "%", "per cent": "%", "bn": "b", "billion": "b", "b": "b", "mn": "m", "million": "m", "m": "m", "tn": "t",
          "trillion": "t", "t": "t", "k": "k"}


def _unit_figures(text: str) -> list[tuple[str, str, str, bool]]:
    """(sign, value, unit, money) for every figure: sign "+", "-" or "" (none written); unit "%", "m", "b", "t" or "" (a plain number); money
    when a currency sign leads it. "$70K" is 70000 with no unit, as "70,000" is."""
    out = []
    for m in _UNIT_FIGURE.finditer((text or "").replace("−", "-")):
        sign = (m.group(1) or "").strip().replace("−", "-")
        n = m.group(3).replace(",", "")
        unit = _SCALE.get((m.group(4) or "").lower(), "")
        if unit == "k":
            n, unit = f"{float(n) * 1000:.6f}", ""
        n = n.rstrip("0").rstrip(".") if "." in n else n
        out.append((sign, n, unit, bool(m.group(2))))
    return out


def unit_problems(story: str, source_text: str) -> list[str]:
    """Figures whose digits the sources have, but not as the story states them (owner, 2026-11-21: the digits-only check would pass "$17B"
    for "$17M", "+6.7%" for "-6.7%", "6.7%" for "$6.7"). A figure the story gives a unit, a scale or a sign must be in the sources with that
    unit and scale, and never only with the opposite sign. A plain number keeps the digits rule (numbers())."""
    src: dict[str, list[tuple[str, str, bool]]] = {}
    for sign, n, unit, money in _unit_figures(source_text):
        src.setdefault(n, []).append((sign, unit, money))
    bad = []
    for sign, n, unit, money in _unit_figures(story):
        have = src.get(n)
        if not have:
            continue  # digits no source gave: numbers() reports it
        if unit:
            same = [h for h in have if h[1] == unit]
        elif money:
            same = [h for h in have if h[1] != "%"]
        else:
            same = have
        if not same:
            bad.append(f"{sign}{'$' if money else ''}{n}{unit} (the sources give {', '.join(sorted({f'{h[0]}{n}{h[1]}' for h in have}))})")
        elif sign and not any(h[0] in (sign, "") for h in same):
            bad.append(f"{sign}{n}{unit} (the sources give {same[0][0]}{n}{same[0][1]})")
    return list(dict.fromkeys(bad))


def numbers(text: str) -> set[str]:
    """Every number, comparable: 1,000.50 and 1000.5 are the same."""
    out = set()
    for raw in NUMBER.findall(text or ""):
        n = raw.replace(",", "")
        out.add(n.rstrip("0").rstrip(".") if "." in n else n)
    return out


# Headline features are pure functions of the text, asked for again and again when stories are compared pairwise (the Terminal's
# merge_desk compared ~67,000 pairs per page load: a median 5 s, production audit 2026-12-01). Each is computed once per text (an
# immutable value in a bounded cache) and every caller still gets its own mutable copy.
_MEMO = 20_000


@functools.lru_cache(maxsize=_MEMO)
def _tokens(text: str) -> frozenset[str]:
    words = re.findall(r"[a-z0-9$%]+", text.lower())
    return frozenset(w for w in words if len(w) > 2 and w not in STOP)


def tokens(text: str) -> set[str]:
    return set(_tokens(text or ""))


@functools.lru_cache(maxsize=_MEMO)
def _fingerprint(text: str) -> str:
    return " ".join(sorted(_tokens(text)))


def fingerprint(text: str) -> str:
    return _fingerprint(text or "")


@functools.lru_cache(maxsize=_MEMO)
def _names(title: str) -> frozenset[str]:
    words = re.findall(r"[A-Z][A-Za-z0-9']{3,}", title)
    return frozenset(w.lower() for w in words if w.lower() not in COMMON_NAMES and w.lower() not in STOP)


def names(title: str) -> set[str]:
    """The names a headline is about (Binance, Nvidia), for telling that two different headlines are one story."""
    return set(_names(title or ""))


def is_explainer(title: str) -> bool:
    return bool(EXPLAINER.search((title or "").strip()))


def similarity(a: str, b: str) -> float:
    x, y = set(a.split()), set(b.split())
    return len(x & y) / len(x | y) if x and y else 0.0


EXCLUSIVE = re.compile(r"\b(exclusive|scoop|we can reveal|first reported by price chat|our reporting|price chat (has )?learned)\b", re.I)


def check_post(text: str, *, source_text: str, source_names: list[str], breaking: bool = False, as_edited: bool = False, max_len: int = MAX_LEN,
               links: list[str] | tuple[str, ...] = ()) -> Result:
    """source_text: everything the sources said, plus the verified figures. as_edited: a person changed it, and may add figures they checked.
    links: the event's own verified source links; only these may appear in the text."""
    checks: list[dict[str, Any]] = []

    def add(name: str, passed: bool, detail: str = "") -> None:
        checks.append({"check": name, "passed": bool(passed), "detail": detail or name})

    t = (text or "").strip()
    bare = t
    for url in sorted(links, key=len, reverse=True):
        bare = bare.replace(url, "")
    weighted = len(bare) + 23 * sum(t.count(u) for u in links) if links else len(t)  # X counts a link as 23 characters
    add("length", 0 < weighted <= max_len, f"{weighted} characters (limit {max_len})")
    add("no_link", not URLISH.search(bare), "It contains a link that isn't one of the story's own sources" if links else
        "It contains a link or web address, which costs $0.20 instead of $0.015 on X")
    add("not_exclusive", not EXCLUSIVE.search(bare), "It claims exclusive or original reporting: the outlets reported it")
    add("no_mentions", "@" not in t, "It mentions an account")
    add("hashtags", t.count("#") <= 1, "Too many hashtags")
    add("claims", not FORBIDDEN.search(t), "It makes a promise or gives investment advice")
    add("not_rumour", not NOT_NEWS.search(t) or as_edited, "It reads as rumour or opinion, not reported fact")
    add("attribution", not source_names or any(n.lower() in t.lower() for n in source_names), f"It doesn't name its source ({', '.join(source_names)})")
    add("urgency", breaking or not any(w in t for w in URGENT[:2]), "It says BREAKING, but isn't a verified breaking story")
    if not as_edited:
        extra = numbers(bare) - numbers(source_text)
        add("figures", not extra, f"Figures no source gave: {', '.join(sorted(extra))}")
        wrong = unit_problems(bare, source_text)
        add("figure_units", not wrong, f"Figures the sources give with another unit, scale or sign: {', '.join(wrong)}")
    unsupported = unsupported_tickers(t, source_text)
    add("tickers", not unsupported, f"Tickers the sources don't establish: {', '.join(unsupported)} (a company's name never brings its token or stock)")
    cut = dangling(t)
    add("complete", not cut, f"A sentence ends mid-thought: “…{cut}.” (a shortened headline lost its last word)")
    open_ = unclosed(t)
    add("cut_off", not open_, f"The text was cut off by its source: {open_}")
    return Result(all(c["passed"] for c in checks), checks)


def unclosed(text: str) -> str:
    """Why the story reads as cut off by its source, or "" (QA 2026-12-03, Telegram 259: a feed's 140-character title ended
    "...outside ST. Petersburg. (Russia has not Offi" and went out as it was): a bracket or a curly quote opened and never closed."""
    story = story_of(text or "")
    for a, b in (("(", ")"), ("[", "]"), ("“", "”")):
        if story.count(a) > story.count(b):
            tail = story[story.rfind(a):].strip()
            return f"“{tail[:60]}” is never closed"
    return ""


# a sentence can't end on a negation, an article, a conjunction or a linking word (production audit 2026-12-01, TG88: "...an attack both U.S.
# intelligence and Trump say did not." where the source said "did not happen"). Kept narrow: "Powell said." or "investors cash in." are fine
DANGLING = re.compile(r"(?:^|\s)((?:\S+\s+){0,2}(?:not|\S*n't|the|a|an|and|or|but|of|to|from|than|with|by|is|are|was|were))$", re.I)


def dangling(text: str) -> str:
    """The last words of the first story sentence that ends mid-thought, or "" (never the sources line or signature)."""
    for para in re.split(r"\n\s*\n", story_of(text or "")):
        for sent in re.split(r"(?<=[.!?])\s+", para.strip()):
            sent = re.sub(r"[\s\"”’')\]]+$", "", sent.strip())
            if not sent.endswith((".", "!", "?")) or len(sent.split()) < 4:
                continue
            m = DANGLING.search(sent.rstrip(".!?").rstrip())
            if m:
                return m.group(1).strip()
    return ""


CASHTAG = re.compile(r"(?<![\w$])\$([A-Z]{2,6})\b")


def unsupported_tickers(text: str, source_text: str) -> list[str]:
    """Cashtags in the text that the sources don't establish (owner, 2026-11-13, after "stolen Binance $BNB crypto"): a tag passes only when
    the source text names the symbol itself or clean.established() finds the asset there (Bitcoin; Nvidia's shares...)."""
    from app.newsdesk import clean

    tags = list(dict.fromkeys(f"${m.group(1)}" for m in CASHTAG.finditer(text or "")))
    if not tags:
        return []
    src = source_text or ""
    ok = {tag for _, tag in clean.established(src)}
    return [tag for tag in tags if tag not in ok and not re.search(rf"(?<![\w$])\$?{tag[1:]}\b", src)]


# X refuses (403 Forbidden) a post made through the API with more than one cashtag (owner, 2026-11-14). X keeps the first cashtag; the
# others go back to plain words. This only takes "$" signs away, so it can't add a claim, and the final gate still holds what is sent.
X_MAX_CASHTAGS = 1
_TAG_WITH_SPACE = re.compile(r"( ?)(?<![\w$])\$([A-Z]{2,6})\b")


def cashtag_count(text: str) -> int:
    """How many "$" cashtags the text has (each mention counts: X's limit is on cashtags in a post)."""
    return len(CASHTAG.findall(text or ""))


def _names_tag(before: str, tag: str) -> bool:
    """Whether the words just before a cashtag are the asset's name or symbol, so the tag was added after them and can simply go."""
    from app.newsdesk import clean

    tail = before[-60:]
    if re.search(rf"\b{re.escape(tag)}$", tail):
        return True
    for rx, t in clean.established(tail):
        if t == f"${tag}" and any(m.end() == len(tail) for m in rx.finditer(tail)):
            return True
    return False


def limit_cashtags(text: str, n: int) -> str:
    """The text with at most n distinct cashtags, each only at its first mention (owner, 2026-11-15: "Tesla and Solana mentioned twice",
    "too many cashtags"). A later or extra tag right after its name ("Ether $ETH") is dropped; one standing for the name ("$ETH rose")
    becomes the bare symbol. n = 0 removes them all; n = 1 is one_cashtag."""
    kept: list[str] = []

    def repl(m: re.Match[str]) -> str:
        space, tag = m.group(1), m.group(2)
        if tag not in kept and len(kept) < n:
            kept.append(tag)
            return m.group(0)
        if space and _names_tag(m.string[:m.start()], tag):
            return ""
        return space + tag

    return _TAG_WITH_SPACE.sub(repl, text or "")


def one_cashtag(text: str) -> str:
    """The text with only its first cashtag. A later tag right after its name ("Ether $ETH", as clean.cashtag writes it) is dropped, so
    the sentence reads as the reporting wrote it; a tag standing for the name ("$ETH rose", "$SOL -4%") becomes the bare symbol."""
    kept = False

    def repl(m: re.Match[str]) -> str:
        nonlocal kept
        space, tag = m.group(1), m.group(2)
        if not kept:
            kept = True
            return m.group(0)
        if space and _names_tag(m.string[:m.start()], tag):
            return ""
        return space + tag

    return _TAG_WITH_SPACE.sub(repl, text or "")


def final_gate(text: str, source_text: str, chart_symbol: str = "", *, wire: bool = False) -> list[str]:
    """The last check on what actually goes out, after every formatting step (cashtags, credits, labels): the problems, or [] to send.
    A hard gate, whatever wrote the words (the desk's writer, a person, the viral hooks) and whatever the story's score.
    wire: the wire style (app/newsdesk/wire) also holds hype and superlatives the sources don't support (wording_problems), on top."""
    from app.newsdesk import clean

    problems = []
    bad = unsupported_tickers(text, source_text)
    if bad:
        problems.append(f"tickers the sources don't establish: {', '.join(bad)}")
    tag = next((t for t, sym in clean.CHARTED.items() if sym == chart_symbol), "") if chart_symbol else ""
    if tag and tag not in {t for _, t in clean.established(source_text or "")} and not re.search(rf"\b{tag[1:]}\b", source_text or ""):
        problems.append(f"a {tag} price chart the sources don't establish")
    problems += claim_problems(story_of(text), source_text)
    if wire:
        problems += wording_problems(story_of(text), source_text)
        problems += qualifier_problems(story_of(text), source_text)  # "six" where the sources say "at least six"
    return problems


# The wire style's wording rules (owner, 2026-11-14: no "massive", "huge", "explodes" unless the figures support it; no unsupported
# superlatives). Deterministic: a word passes only on the sources' own use of it (and, for intensity words, a figure in the same sentence).
INTENSE = re.compile(r"\b(massive(?:ly)?|huge(?:ly)?|enormous(?:ly)?|gigantic|colossal|monster|mega|stunning(?:ly)?|shock(?:ing|ingly)?|explod(?:e|es|ed|ing)|"
                     r"explosive|skyrocket(?:s|ed|ing)?|rocket(?:s|ed|ing)|moon(?:s|ed|ing)|bloodbath|carnage|meltdown|frenzy|mania|insane(?:ly)?|crazy|"
                     r"wild(?:ly)?|epic|nuked?)\b", re.I)
SUPERLATIVE = re.compile(r"\b(record(?:-breaking|-high|-low)?|all-time|biggest|largest|highest|lowest|worst|best|fastest|steepest|sharpest|deepest|"
                         r"strongest|weakest|first[- ]ever|ever|unprecedented|historic|never before)\b", re.I)
MOVE_WORDS = re.compile(r"\b(crash(?:es|ed|ing)?|plung(?:e|es|ed|ing)|plummet(?:s|ed|ing)?|soar(?:s|ed|ing)?|surg(?:e|es|ed|ing)|spik(?:e|es|ed)|"
                        r"tank(?:s|ed|ing)?|collaps(?:e|es|ed|ing)|tumbl(?:e|es|ed|ing)|slump(?:s|ed|ing)?)\b", re.I)


def _word_rx(word: str) -> str:
    """The word's family as a pattern: 'plunges' matches plunge/plunged/plunging; a word with no suffix matches only itself ('ever' is not
    'every')."""
    w = re.escape(word.lower()).replace(r"\ ", "[- ]").replace("\\-", "[- ]")
    for suffix in ("ingly", "ing", "ed", "es", "ly", "s", "e"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 4:
            return rf"\b{w[: -len(suffix)]}\w*"
    return rf"\b{w}\b"


def _sources_use(word: str, source_text: str) -> bool:
    return bool(re.search(_word_rx(word), source_text or "", re.I))


def wording_problems(story: str, source_text: str) -> list[str]:
    """Hype, superlatives and loaded move words the sources don't support. Per sentence: an intensity word needs the sources' own word AND
    a figure in the sentence; a superlative needs the sources' own word; a crash/plunge/soar word needs a figure in the sentence or the
    sources' own word."""
    from app.newsdesk.telegram import sentences as _sents

    out: list[str] = []
    parts = [s for p in re.split(r"\n\s*\n", story or "") for s in (_sents(p) or [p])]
    for s in parts:
        figure = bool(re.search(r"\d", s))
        for m in INTENSE.finditer(s):
            if not (_sources_use(m.group(0), source_text) and figure):
                out.append(f"hype the figures don't support: {m.group(0)}")
        for m in SUPERLATIVE.finditer(s):
            if not _sources_use(m.group(0), source_text):
                out.append(f"a superlative no source uses: {m.group(0)}")
        for m in MOVE_WORDS.finditer(s):
            if not figure and not _sources_use(m.group(0), source_text):
                out.append(f"a loaded move word without a figure: {m.group(0)}")
    return list(dict.fromkeys(out))


# --- factual qualifiers (owner, 2026-11-14: "at least six" must never go out as "six") ------------------------------------------------
# A figure the sources give only with a qualifier ("at least six", "up to $3 billion", "an estimated 40%") is not an exact figure. Wire copy
# that drops the qualifier gets it back (restore_qualifiers); the wire final gate holds whatever is still stated as exact (qualifier_problems).
QUALIFIERS = ("at least", "up to", "as many as", "as much as", "as few as", "more than", "less than", "fewer than", "no fewer than", "at most",
              "nearly", "almost", "about", "around", "roughly", "approximately", "close to", "an estimated", "estimated", "reportedly", "allegedly",
              "upwards of", "just over", "just under", "some")
_Q_ALT = "|".join(sorted((re.escape(q) for q in QUALIFIERS), key=len, reverse=True))
NUMBER_WORDS = {"two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
                "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17",
                "eighteen": "18", "nineteen": "19", "twenty": "20", "thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70",
                "eighty": "80", "ninety": "90", "hundreds": "100s", "thousands": "1000s", "dozens": "12s"}
_FIGURE = re.compile(r"(?<![\w.,$€£])(?:[$€£]\s?)?\d[\d,]*(?:\.\d+)?(?:\s?(?:%|percent\b|[BMK]\b|bn\b|billion\b|million\b|trillion\b))?"
                     r"|\b(?:" + "|".join(NUMBER_WORDS) + r")\b", re.I)
_QUAL_BEFORE = re.compile(rf"(?:(\w+)\W+)?\b({_Q_ALT})\s+$", re.I)  # "... reported. At least six ...": a sentence may start with one
# "talks about 30,000 bitcoin", "worries around $2 billion": there "about" / "around" is a preposition, not a qualifier
_PREPOSITIONAL = {"about", "around", "some"}
_TALK = {"talk", "talks", "talked", "worry", "worries", "worried", "concern", "concerns", "concerned", "question", "questions", "know", "knew",
         "think", "thinks", "care", "cares", "news", "report", "reports", "said", "says", "say", "asked", "asks", "story", "stories", "came",
         "comes", "bring", "brings", "brought", "built", "centred", "centered", "revolves", "focus", "focused"}
# a word between a qualifier and its figure that keeps them together: "reportedly killed six", "at least another six"
_BRIDGE = re.compile(r"\b(killed|kills|kill|injured|wounded|dead|died|another|a further|an additional)\s+$", re.I)


def _figure_key(raw: str) -> str:
    """'six' and '6' are one figure; '$2.7 million' and '$2.7M' too."""
    s = raw.lower().strip()
    if s in NUMBER_WORDS:
        return NUMBER_WORDS[s]
    m = re.match(r"([$€£]?)\s?(\d[\d,]*(?:\.\d+)?)\s?(%|percent|bn|billion|million|trillion|[bmk])?", s)
    if not m:
        return s
    n = m.group(2).replace(",", "")
    unit = {"percent": "%", "bn": "b", "billion": "b", "million": "m", "trillion": "t"}.get(m.group(3) or "", m.group(3) or "")
    if unit == "k":  # "$70K" is "$70,000"
        n, unit = f"{float(n) * 1000:.6f}", ""
    n = n.rstrip("0").rstrip(".") if "." in n else n
    return f"{m.group(1)}{n}{unit}"


def _noun_after(text: str, end: int) -> str | None:
    """The word a figure counts ("six Palestinians" -> palestinian); "" when a small word follows ("$1 billion of ..."); None when nothing
    does (punctuation, the end: "at least six, Gaza ...")."""
    m = re.match(r"\s+([A-Za-z]+)", text[end:])
    if not m:
        return None
    w = m.group(1).lower()
    if w in STOP or len(w) < 3:
        return ""
    return w[:-1] if w.endswith("s") and len(w) > 4 else w


def _qualifier(before: str) -> str:
    q = _QUAL_BEFORE.search(before)
    if q is None:
        return ""
    word = q.group(2).lower()
    if word in _PREPOSITIONAL and (q.group(1) or "").lower() in _TALK:
        return ""
    return word


def _figures(text: str) -> list[tuple[str, str, str | None, int, int]]:
    """(key, qualifier or "", counted noun, start, end) for every figure in the text."""
    return list(_figures_memo(text or ""))


@functools.lru_cache(maxsize=_MEMO)
def _figures_memo(text: str) -> tuple[tuple[str, str, str | None, int, int], ...]:
    return tuple(_figures_uncached(text))


def _figures_uncached(text: str) -> list[tuple[str, str, str | None, int, int]]:
    out = []
    t = text or ""
    for m in _FIGURE.finditer(t):
        before = t[:m.start()]
        q = _qualifier(before)
        if not q:  # "reportedly killed six": a qualifier one bridging word back
            b = _BRIDGE.search(before)
            if b is not None:
                q = _qualifier(before[:b.start()])
        out.append((_figure_key(m.group(0)), q, _noun_after(t, m.end()), m.start(), m.end()))
    return out


def _source_qualifier(key: str, noun: str | None, source_figures: list[tuple[str, str, str | None, int, int]]) -> str:
    """The qualifier the sources attach to this figure counting the same thing (the same noun after it, or nothing after one of them), or ""."""
    for k, q, n, _, _ in source_figures:
        if k == key and q and (noun is None or n is None or n == noun):
            return q
    return ""


# hedges on the claim rather than on the figure ("reportedly killed 20"): never moved in front of a figure, only held (qualifier_problems)
HEDGES = {"reportedly", "allegedly"}


def qualifier_problems(story: str, source_text: str) -> list[str]:
    """Figures the story states as exact where the sources qualify them ("six" when the sources say "at least six")."""
    src = _figures(source_text or "")
    out = []
    for key, q, noun, s, e in _figures(story or ""):
        if q:
            continue
        theirs = _source_qualifier(key, noun, src)
        if theirs and theirs in HEDGES and re.search(r"\b(reportedly|allegedly|said|says|according to|claims?|claimed)\b", story, re.I):
            continue  # the post attributes or hedges the claim itself
        if theirs:
            out.append(f"a figure stated as exact that the sources qualify: {story[s:e]} (the sources say {theirs} {story[s:e]})")
    return list(dict.fromkeys(out))


def restore_qualifiers(text: str, source_text: str) -> str:
    """The same text with each qualifier the sources attach to a figure put back in front of it. Only the sources' own words are added."""
    src = _figures(source_text or "")
    out, last = [], 0
    t = text or ""
    for key, q, noun, s, e in _figures(t):
        if q:
            continue
        theirs = _source_qualifier(key, noun, src)
        if not theirs or theirs in HEDGES:
            continue
        out.append(t[last:s])
        out.append(f"{theirs} ")
        last = s
    out.append(t[last:])
    return "".join(out)


# --- same event (owner, 2026-11-14: post 166 linked an unrelated Al Jazeera story because both said "Israeli") -------------------------
# Countries, capitals, regions and their adjectives say where, not what happened: two stories never become one on these alone.
PLACES = set("""afghanistan africa albania algeria america argentina armenia asia australia austria azerbaijan bahrain bangladesh beijing beirut
belarus belgium berlin brazil britain brussels bulgaria cairo california canada caribbean chile china colombia crimea cuba cyprus damascus delhi
denmark donbas doha dubai egypt england europe finland france gaza geneva georgia germany greece haiti hungary india indonesia iran iraq
ireland israel istanbul italy japan jerusalem jordan kabul kashmir kazakhstan kenya korea kuwait kyiv lebanon libya london madrid malaysia
mexico moscow netherlands nigeria norway oman pakistan palestine paris peru philippines poland portugal pyongyang qatar rafah riyadh romania
russia scotland seoul serbia singapore somalia spain sudan sweden switzerland syria taiwan tehran texas thailand tokyo turkey ukraine venezuela
vietnam wales washington yemen""".split())
DEMONYMS = set("""afghan african albanian algerian american americans arab argentine armenian asian australian austrian azerbaijani bahraini
belarusian belgian brazilian british bulgarian canadian chilean chinese colombian cuban cypriot danish dutch egyptian emirati english european
filipino finnish french georgian german greek indian indonesian iranian iranians iraqi irish israeli israelis italian japanese jordanian kazakh
kenyan korean kuwaiti lebanese libyan malaysian mexican nigerian norwegian omani pakistani palestinian palestinians peruvian polish portuguese
qatari romanian russian russians saudi scottish serbian somali spanish sudanese swedish swiss syrian taiwanese thai turkish ukrainian ukrainians
venezuelan vietnamese welsh yemeni western eastern northern southern""".split())
# capitalised in a Title Case Headline, but ordinary words: never evidence that two stories are one
ORDINARY = set("""about after again against ahead amid army attack attacks back backs bank banks bans become becomes bill bills board breaks
brings buys calls chief city civil clients cuts deal deals debuts defence defense digital ends exchange faces falls files fire first force
forces gets gives goes group grows health hits holds hospital jumps kills killed launches leader leaders live makes military minister ministry
more most network news nuclear official officials opens order over plans plunges police president prime probe raises record report reports
rises says sees seeks sells settle shares signs site soars state states strike strikes takes talks troops urges warns week wins world year
years below above under sets new lows highs low high selloff sell-off slides tumbles drops sinks dips rally rallies amid""".split())


def distinctive_names(title: str) -> set[str]:
    """The names that say who or what a headline is about (Bybaz, Nasser, Aramco, Abdel-Malek): no places, no adjectives of nationality, no
    ordinary words a Title Case Headline capitalises, none of the desk's common names."""
    return set(_distinctive_names(title or ""))


@functools.lru_cache(maxsize=_MEMO)
def _distinctive_names(title: str) -> frozenset[str]:
    out = set()
    for n in _names(title):
        n = re.sub(r"'s$", "", n)
        if n in COMMON_NAMES or n in PLACES or n in DEMONYMS or n in ORDINARY or n in STOP or len(n) < 4:
            continue
        out.add(n)
    return frozenset(out)


@functools.lru_cache(maxsize=_MEMO)
def _places_in(title: str) -> frozenset[str]:
    return frozenset(w for w in re.findall(r"[a-z]+", title.lower()) if w in PLACES)


def places_in(title: str) -> set[str]:
    return set(_places_in(title or ""))


LEVEL_ASSETS = {"bitcoin", "btc", "ether", "ethereum", "eth", "solana", "xrp", "gold", "silver", "oil", "brent", "crude", "nasdaq", "dow"}
_LEVEL = re.compile(r"\b(below|under|beneath|above|over|past|tops?|topped|crosses|crossed|to)\s+(\$\s?\d[\d,]*(?:\.\d+)?\s?[kK]?)", re.I)
_LEVEL_SIDE = {"below": "down", "under": "down", "beneath": "down", "to": "to"}


def price_levels(title: str) -> set[tuple[str, str]]:
    """(side, level) for each price level a headline says an asset went through: ("down", "$69000")."""
    return set(_price_levels(title or ""))


@functools.lru_cache(maxsize=_MEMO)
def _price_levels(title: str) -> frozenset[tuple[str, str]]:
    return frozenset((_LEVEL_SIDE.get(m.group(1).lower(), "up"), _figure_key(m.group(2).replace(" ", ""))) for m in _LEVEL.finditer(title)
                     if m.group(1).lower() != "to")


# --- the specific entities a headline is about (2026-12-17 audit: "two outlets" confirmed unrelated stories) ---------------------------
# Before, every capitalised word of a Title Case Headline was a "name", and a two-word name counted twice: "India's Reliance Joins $7.5
# Billion Oil Project" was confirmed by "UST Global Said to Weigh $1 Billion IPO in India" (shared "Billion"), "Cathie Wood ... ARK Adds
# $16M of Coinbase" by "Aave Adds Seven Coinbase Stock Tokens" ("Adds" + "Coinbase"), and any two Goldman Sachs stories were "two names".
# An entity is now a run of capitalised words that are not ordinary English (wire.ordinary_word: the SCOWL list the wire style uses), not
# numbers, months, weekdays, places, nationalities or the desk's common subjects, and a multi-word name ("Goldman Sachs", "Jensen Huang")
# is ONE entity. Two headlines are one event only when they share an entity AND say something specific in common beyond it.
MONTHS = set("january february march april may june july august september october november december jan feb mar apr jun jul aug sep sept oct "
             "nov dec".split())
WEEKDAYS = set("monday tuesday wednesday thursday friday saturday sunday".split())
NUMBER_NAMES = set(NUMBER_WORDS) | set("one zero hundred thousand million millions billion billions trillion trillions dozen half quarter "
                                       "first second third fourth fifth".split())
# capitalised, but never who or what a story is about: generic acronyms and institutions every story of a kind names
GENERIC_CAPS = set("""us usa uk eu un ai ceo cfo cto coo ipo etf etfs gdp pm am tv live latest update updates breaking exclusive watch video
podcast opinion analysis commentary explainer report reports g7 g20 g-20 nato sec fed u.s u.k u.n e.u""".split())
# words a headline uses for what happened or for its own framing: never what makes two headlines one event
GENERIC_WORDS = set("""adds add added joins join joined buys buy bought sells sell sold says said sees saw set sets get gets got take takes took
make makes made eyes eyeing weighs weigh mulls mull plans plan planning launches launch launched expected expects expect could would should
amid ahead after before against despite since until while during week weeks day days month months year years today tomorrow yesterday
latest live news update updates report reports reported here what why how whats more most less least just still again also another other
first last next biggest largest lowest highest level levels high low record time times people company companies firm firms deal deals
stock stocks share shares price prices market markets investor investors trader traders analyst analysts according""".split())


def _stem(w: str) -> str:
    """A crude stem, enough for headlines: "investigates" and "investigation" are one word, so are "chip" and "chips"."""
    w = re.sub(r"['’]s$", "", w)
    if len(w) >= 7:
        return w[:6]
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _ordinary_english(low: str) -> bool:
    try:
        from app.newsdesk import wire

        return bool(wire.ordinary_word(low))
    except Exception:  # noqa: BLE001 - without the word list, only the desk's own lists apply
        return False


def _not_entity(low: str) -> bool:
    low = re.sub(r"['’]s$", "", low)
    return (len(low) < 2 or low in STOP or low in COMMON_NAMES or low in PLACES or low in DEMONYMS or low in ORDINARY or low in MONTHS
            or low in WEEKDAYS or low in NUMBER_NAMES or low in GENERIC_CAPS or low in GENERIC_WORDS or low.isdigit()
            or (len(low) < 3 and not low.isalpha()) or _ordinary_english(low))


# institutions and regions named in two or more capitalised words that many unrelated stories name: never a shared subject on their own
GENERIC_PHRASES = re.compile(r"\b(?:Middle East|Far East|Security Council|Supreme Court|High Court|Wall Street|White House|Federal Reserve|"
                             r"European (?:Union|Commission|Central Bank|Parliament)|United (?:Nations|States|Kingdom|Arab Emirates)|Silicon Valley|"
                             r"Prime Minister|Foreign Minister|Defen[cs]e (?:Minister|Secretary|Department|Ministry)|Justice Department|"
                             r"State Department|Capitol Hill|Treasury Secretary|Commerce Secretary|Secretary of (?:State|War|Defense)|"
                             r"New York|Hong Kong|Saudi Arabia|North Korea|South Korea|Red Sea|Black Sea|Gulf of \w+|Persian Gulf|West Bank|"
                             r"Gaza Strip|Live (?:News|Updates)|Breaking News|Markets? (?:Wrap|Today|Live))\b", re.I)


@functools.lru_cache(maxsize=_MEMO)
def _entities(title: str) -> tuple[frozenset[str], ...]:
    out: list[frozenset[str]] = []
    run: list[str] = []
    title = GENERIC_PHRASES.sub(",", title)
    # a word with its trailing punctuation: a comma, colon or dash ends a name ("Goldman Sachs, Apollo" are two)
    for m in re.finditer(r"([A-Za-z][A-Za-z0-9'’&.\-]*)([,:;!?()\"“”‘’]|\s[-–—|]\s|\s*$|\s)", title):
        word, sep = m.group(1).rstrip(".’'"), m.group(2)
        acronym = word.isupper() and 2 <= len(word.replace("-", "")) <= 6
        parts = [p.lower() for p in word.split("-") if p]
        # "Temasek-Backed" names Temasek; "Post-Quantum" and "Decade-Long" name nobody (a compound's name comes first)
        named = ([] if _not_entity(parts[0]) else [parts[0]]) if len(parts) > 1 else ([] if _not_entity(word.lower()) else [word.lower()])
        if word[:1].isupper() and named and (acronym or len(word) >= 3):
            run.extend(re.sub(r"['’]s$", "", p) for p in named)
        elif run:
            out.append(frozenset(run))
            run = []
        if run and sep.strip():
            out.append(frozenset(run))
            run = []
    if run:
        out.append(frozenset(run))
    return tuple(dict.fromkeys(e for e in out if e))


def entities(title: str) -> list[set[str]]:
    """The specific entities a headline names, each a set of its words: "Goldman Sachs" is one entity ({goldman, sachs}), so is "Jensen
    Huang"; "Billion", "Adds", "Golden Globe", "Middle East" and "Supreme Court" are none."""
    return [set(e) for e in _entities(title or "")]


def _shared_entities(a: str, b: str) -> list[set[str]]:
    """The entities of `a` that `b` names too (one shared word is the same entity: "Huang" and "Jensen Huang")."""
    eb = entities(b)
    return [e for e in entities(a) if any(e & f for f in eb)]


# what happened, in the words outlets swap for one another: one canonical word each, so "killed Hamas commander" and "targeted Hamas
# military chief" say the same thing. These are kept even where ORDINARY drops the word (an attack is no subject, but it is the event).
EVENT_WORDS = {w: k for k, ws in {
    "=kill": "kill kills killed killing dead deaths death toll",
    "=attack": "attack attacks attacked strike strikes struck targeted targets target bomb bombs bombed bombing hit hits",
    "=probe": "probe probes inquiry inquiries investigation investigations investigate investigates investigating",
    "=outage": "outage outages disruption disruptions down",
    "=truce": "ceasefire ceasefires truce truces",
    "=chief": "chief commander head leader",
    "=blast": "blast blasts explosion explosions explode exploded",
    "=hack": "hack hacked hackers breach breached exploit exploited",
    "=oust": "oust ousted ousting ousts unseat unseats unseated topple topples toppled",
    "=profit": "profit profits earnings",
    "=outflow": "outflow outflows",
    "=tanker": "tanker tankers",
}.items() for w in ws.split()}


def _distinctive_tokens(text: str, skip: set[str]) -> set[str]:
    out = set()
    for w in tokens(GENERIC_PHRASES.sub(" ", text or "")):
        if not w.isalpha():
            continue
        if w in EVENT_WORDS:
            out.add(EVENT_WORDS[w])
            continue
        s = _stem(w)
        if (len(w) < 4 or w in STOP or w in COMMON_NAMES or w in ORDINARY or w in GENERIC_WORDS or w in MONTHS or w in WEEKDAYS
                or w in NUMBER_NAMES or w in PLACES or w in DEMONYMS or w in GENERIC_CAPS or s in skip or w in skip):
            continue
        out.add(s)
    return out


_AMOUNT_SCALE = {"t": 1e12, "b": 1e9, "m": 1e6, "k": 1e3}


def _amounts(text: str) -> list[float]:
    """The sums of money a headline states, in units ($7.5 billion = 7.5e9)."""
    out = []
    for k, *_ in _figures(text):
        if k[:1] in "$€£":
            m = re.match(r"[$€£](\d+(?:\.\d+)?)([tbmk]?)$", k)
            if m:
                out.append(float(m.group(1)) * _AMOUNT_SCALE.get(m.group(2), 1.0))
    return [x for x in out if x > 0]


# a report of what is still to come: it never confirms one of what happened
AHEAD = re.compile(r"\b(expected to|set to|poised to|to (?:vote|face|grill|testify|decide)|on (?:the )?eve of|ahead of|preview\w*)\b", re.I)


def corroborates(a: str, b: str, hours_apart: float | None = None, *, a_lede: str = "", b_lede: str = "") -> bool:
    """Is `b` a second outlet's report of the event `a` tells? Stricter than same_event (which also decides repeats, where a miss is a
    double post): the evidence ladder counts it as confirmation, so a shared subject is not enough ("Goldman Sachs drops its Bitcoin ETF"
    is not confirmed by "Goldman Sachs sees Gulf oil exports rising"; "Nvidia chip smuggling executive resigns" not by "Banned Nvidia chips
    power Chinese defence projects"). It needs the same event (same_event) AND: two shared entities and something specific both say, or
    one entity and two specific words both say, or one entity and the same sum or figure, or most of the words in common. With the two
    reports' first paragraphs (`a_lede`, `b_lede`), three specific words in common across headline and paragraph also do, beside a
    shared entity (outlets word one event differently: "Anthropic Bars Claude Use ... Attacks on Cryptography" / "Anthropic bans using
    Claude chatbot to crack encryption")."""
    if not same_event(a, b, hours_apart):
        return False
    if a.strip().lower() == b.strip().lower():
        return True
    if bool(AHEAD.search(a)) != bool(AHEAD.search(b)):
        return False  # "Fed expected to raise rates" does not confirm "Fed raises rates"; "lawmakers to grill" does not confirm "lawmakers blast"
    la, lb = price_levels(a), price_levels(b)
    if la & lb and {w for w in tokens(a) & tokens(b) if w in LEVEL_ASSETS}:
        return True
    near = similarity(fingerprint(a), fingerprint(b))
    if near >= 0.34:
        return True
    shared = _shared_entities(a, b)
    eb = entities(b)
    names = set().union(*shared, *(f for f in eb if any(f & e for e in shared))) if shared else set()
    said = _distinctive_tokens(a, names) & _distinctive_tokens(b, names)
    fa, fb = {k for k, *_ in _figures(a)}, {k for k, *_ in _figures(b)}
    figure = bool(fa & fb) or _close_amounts(a, b)
    money = _close_amounts(a, b) or any(k[:1] in "$€£" for k in fa & fb)  # the same sum: "$10 billion" and "$10B"
    if shared and ((len(shared) >= 2 and bool(said or figure)) or len(said) >= 2 or (bool(said) and figure) or money):
        return True
    if not shared and (len(said) >= 3 or (len(said) >= 2 and figure)):
        return True
    if a_lede and b_lede:
        ta, tb = f"{a}. {a_lede}", f"{b}. {b_lede}"
        ea = [e for part in re.split(r"(?<=[.!?])\s+", ta) for e in entities(part)]
        eb2 = [e for part in re.split(r"(?<=[.!?])\s+", tb) for e in entities(part)]
        both = [e for e in ea if any(e & f for f in eb2)]
        if both:
            names = set().union(*both, *(f for f in eb2 if any(f & e for e in both)))
            return len(_distinctive_tokens(ta, names) & _distinctive_tokens(tb, names)) >= 3
    return False


def _close_amounts(a: str, b: str) -> bool:
    """The same sum, reported twice ($42 million and $44 million; $10bn and $10.4 billion): within 15% of each other."""
    return any(abs(x - y) <= 0.15 * max(x, y) for x in _amounts(a) for y in _amounts(b))


SAME_EVENT_HOURS = 72.0  # the widest window two reports of one event are kept apart, when the caller gives their times


def same_event(a: str, b: str, hours_apart: float | None = None) -> bool:
    """Two headlines tell the same event. Nothing may say otherwise (different places, price levels, figures or subjects), and they
    must share named subjects: two different entities, or one entity and something specific both say (a distinctive word, the same
    figure or the same sum). With no entity on one side, most of their words must be the same. This also decides repeats (a miss is a
    double post), so it stays looser than corroborates, which decides what counts as a second outlet. Generic overlap ("Israeli", "Gaza", "kills", "Billion", "Adds", "Middle East") is never enough. `hours_apart`, when given,
    keeps reports more than SAME_EVENT_HOURS apart from being one event."""
    if not a or not b:
        return False
    if hours_apart is not None and hours_apart > SAME_EVENT_HOURS:
        return False
    if a.strip().lower() == b.strip().lower():
        return True
    pa, pb = places_in(a), places_in(b)
    if pa and pb and not pa & pb:
        return False  # a strike in Gaza and a strike in Lebanon
    la, lb = price_levels(a), price_levels(b)
    if la & lb and {w for w in tokens(a) & tokens(b) if w in LEVEL_ASSETS}:
        return True  # one asset through one price level, the same way: "Bitcoin breaks below $69,000" / "Bitcoin tumbles below $69,000"
    if la and lb and not la & lb:
        return False  # below $69,000 and above $69,000; $70,000 and $4,000
    ea, eb = entities(a), entities(b)
    shared = _shared_entities(a, b)
    if ea and eb and not shared:
        return False  # Bybaz hacked and Qorvex hacked; a footballer killed and a hospital struck
    near = similarity(fingerprint(a), fingerprint(b))
    fa, fb = {k for k, *_ in _figures(a)}, {k for k, *_ in _figures(b)}
    money = {k for k in fa & fb if k[:1] in "$€£" or k.endswith(("%", "b", "m"))}  # the same amount: "$1.2B" and "$1.2 billion"
    if (ma := _amounts(a)) and (mb := _amounts(b)) and min(max(ma) / max(mb), max(mb) / max(ma)) < 1 / 3 and near < 0.5:
        return False  # "$7.5 billion" and "$1 billion": two different deals ("$42 million" and "$44 million" are one, measured twice)
    if shared:
        names = set().union(*shared, *(f for f in eb if any(f & e for e in shared)))
        said = (_distinctive_tokens(a, names) & _distinctive_tokens(b, names)) | {f"#{k}" for k in fa & fb}  # a figure both state counts
        if _close_amounts(a, b):
            said.add("#amount")  # one sum reported twice: "$8 billion" and "$8.3 billion"
        # two different named subjects in common ("Rubio" and "Zelenskyy"), or one and something specific both say ("Tatneft" + "fuel")
        return len(shared) >= 2 or bool(said)
    # no named subject on at least one side: most of the words in common (as before), or two specific words ("SEC Proposes ... Broker-Dealers")
    if near >= 0.34:  # "kills six" and "kills 20" with little else in common: not shown to be one event ("$1.8 billion" and "$1.77 billion" are)
        return not (near < 0.5 and fa and fb and not fa & fb and not _close_amounts(a, b))
    return len(_distinctive_tokens(a, set()) & _distinctive_tokens(b, set())) >= 2 and near >= 0.15


# what a caption carries besides the story: the sources line, the photo credit, the signature (their names and numbers aren't claims)
# 🥝 opened the signature until 2026-12-20; since then it is "Price Chat" alone, or followed by its source: only those exact forms, so a
# story that merely starts with "Price Chat ..." is still checked
NOT_STORY = re.compile(r"^(?:🔗|🥝|Price Chat News|Price Chat(?:\s*$| · (?:via|Data:) |\s+https?://)|Source:|Sources:|Via |Photo|Image|Illustration|AI illustration|Credit|Chart:|Data:|@thepricechat)", re.I)
# accusations and legal actions: the caption may use one only when the sources do (same stem)
ACCUSE = {
    "steal": r"\b(?:stole|stolen|steal\w*|theft|thie(?:f|ves))\b", "hack": r"\bhack(?:s|ed|er|ers|ing)?\b", "launder": r"\blaunder\w*\b",
    "fraud": r"\bfraud\w*\b", "scam": r"\bscam\w*\b", "charge": r"\b(?:charged|charges|indict\w*)\b", "sue": r"\b(?:sue[sd]?|suing|lawsuit)\b",
    "arrest": r"\barrest\w*\b", "seize": r"\b(?:seiz\w+|confiscat\w+|forfeit\w*)\b", "convict": r"\b(?:convict\w*|guilty|sentenced)\b",
    "embezzle": r"\bembezzl\w*\b", "bribe": r"\bbrib\w+\b", "sanction": r"\bsanction\w*\b", "manipulate": r"\bmanipulat\w+\b",
    "ponzi": r"\bponzi\b", "insider": r"\binsider trading\b", "exploit": r"\bexploit\w*\b", "bankrupt": r"\bbankrupt\w*\b",
}
QUOTED = re.compile(r"[\"“]([^\"”]{12,})[\"”]")


def story_of(caption: str) -> str:
    """The claims part of a final caption: every paragraph except the sources line, credits and signature."""
    return "\n\n".join(p for p in re.split(r"\n\s*\n", caption or "") if p.strip() and not NOT_STORY.match(p.strip()))


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[’‘]", "'", s or "")).strip().lower()


def claim_problems(story: str, source_text: str) -> list[str]:
    """Claims in the story the sources don't support (owner, 2026-11-13): figures, named people, accusations / legal actions, quotations.
    Deterministic and conservative: a word the sources use passes; anything new is a problem, never silently rewritten."""
    from app.newsdesk import photos

    src = source_text or ""
    low = _norm(src)
    out = []
    extra = numbers(story) - numbers(src)
    if extra:
        out.append(f"figures no source gave: {', '.join(sorted(extra))}")
    wrong = unit_problems(story, src)
    if wrong:
        out.append(f"figures with another unit, scale or sign than the sources: {', '.join(wrong)}")
    people = [p for p in dict.fromkeys(photos.people_named(story)) if p.split()[-1].lower().strip("'s") not in low]
    if people:
        out.append(f"people no source names: {', '.join(people)}")
    accused = [k for k, rx in ACCUSE.items() if re.search(rx, story, re.I) and not re.search(rx, src, re.I)]
    if accused:
        out.append(f"accusations or legal actions no source makes: {', '.join(accused)}")
    quotes = [q for q in QUOTED.findall(story) if _norm(q) not in low]
    if quotes:
        out.append(f"quotations not in the sources: {'; '.join(q[:60] for q in quotes)}")
    return out
