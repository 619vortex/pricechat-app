"""The Finding record (doc §3): one computed, re-runnable fact with every figure that may appear in a post, its proof and its chart."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

from app.growth import sources as src

FORMATS = ("extremes", "history", "breadth", "crowded", "relative", "everyday", "filings", "macro")
FORMAT_LABEL = {"extremes": "Market extremes", "history": "Historical comparison", "breadth": "Market breadth", "crowded": "Crowded trades",
                "relative": "Relative performance", "everyday": "Everyday prices", "filings": "SEC filings", "macro": "Public finances"}
CHART_KINDS = ("rank_table", "rebased_lines", "spread_lines", "histogram_marker", "seasonality_bars", "drawdown_overlay", "rolling_line",
               "heat_grid", "ratio_line", "move_card", "series_with_marker", "candles")
PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")


@dataclass
class Finding:
    key: str  # stable identity of the fact (detector:subject:window:as_of)
    format: str
    detector: str
    subject: str  # the asset / universe it is about (variety and dedupe)
    headline: str  # the claim in one plain sentence (deterministic)
    numbers: dict[str, dict[str, Any]]  # name -> {value, text, label}: EVERY figure the text may show
    words: dict[str, str]  # non-numeric fill-ins (asset name, direction word): never a figure
    templates: list[str]  # deterministic post texts with {name} placeholders (numbers + words); [0] is the default
    window: str
    series: list[str]
    sources: list[str]  # registry names (app.growth.sources)
    as_of: date
    calculation: str  # human-readable formula with its inputs
    rarity: float  # 0..1: how unusual vs the series' own history
    chart: dict[str, Any]
    comparatives: list[str] = field(default_factory=list)  # superlatives / "first since" style words the text may use
    novelty: float = 1.0
    freshness: float = 1.0
    notes: list[str] = field(default_factory=list)
    coverage: list[str] = field(default_factory=list)  # extra phrases every wording must keep (e.g. "perpetual"): see required_phrases
    # why it happened (owner, 2026-12-17: investigate every unusual move in primary sources; never invent a cause). {} = not a move (a
    # filing or a statistic is its own primary source). A market-anomaly finding sets {"status": "verified", "url", "source", "title"} or
    # {"status": "none confirmed", "searched": [what was checked]}; discovery's fact gate refuses a move without one.
    catalyst: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        assert self.format in FORMATS, self.format
        assert self.chart.get("kind") in CHART_KINDS, self.chart.get("kind")
        for t in self.templates:
            for name in PLACEHOLDER.findall(t):
                assert name in self.numbers or name in self.words, f"{self.detector}: template placeholder {name} has no value"
        for k, n in self.numbers.items():
            assert isinstance(n.get("text"), str) and n["text"], f"{self.detector}: number {k} has no text"

    @property
    def score(self) -> float:
        return round(100.0 * max(0.0, min(1.0, self.rarity)) * self.novelty * self.freshness, 2)

    @property
    def attribution(self) -> list[str]:
        return src.attribution(self.sources)

    @property
    def publishable(self) -> bool:
        """Terms research cleared every source: it may be collected and drafted for review (Growth's own queue)."""
        return src.publishable(self.sources)

    def rights_missing(self, settings: object = None) -> list[str]:
        """The sources that keep it from being PUBLISHED: the one licence gate (terms cleared AND owner-confirmed, strictest wins)."""
        return src.rights_missing(self.sources, settings)

    def fill(self, template: str) -> str:
        values = {k: v["text"] for k, v in self.numbers.items()} | self.words
        return PLACEHOLDER.sub(lambda m: values[m.group(1)], template)

    def text(self, variant: int = 0) -> str:
        return self.fill(self.templates[variant % len(self.templates)])

    def required_phrases(self) -> list[str]:
        """What every wording must still say about the instrument and the history the figures are measured in (owner, 2026-11-27: "every
        claim accurately represents its underlying instrument and historical coverage"): the data source and the coverage start when every
        template names them ("Hyperliquid", "February 2023"), plus the Finding's own `coverage` phrases. A rewording that drops them reads as
        a claim about all of history or about the spot market, so the figures gate refuses it."""
        filled = [self.fill(t).lower() for t in self.templates]
        out: list[str] = []
        if filled and all("hyperliquid" in t for t in filled):
            out.append("Hyperliquid")
        for k, v in self.numbers.items():  # where the stored history starts ("since": "February 2023")
            t = str(v.get("text") or "")
            if (k == "since" or "history starts" in str(v.get("label") or "")) and t and filled and all(t.lower() in x for x in filled):
                out.append(t)
        return out + [c for c in self.coverage if c not in out]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["as_of"] = self.as_of.isoformat()
        d["score"] = self.score
        d["attribution"] = self.attribution
        d["source_labels"] = src.labels(self.sources)
        d["publishable"] = self.publishable
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Finding":
        keep = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        keep["as_of"] = date.fromisoformat(str(d["as_of"]))
        return cls(**keep)


def chart(kind: str, title: str, kicker: str, series: list[dict[str, Any]], *, annotations: list[dict[str, Any]] | None = None,
          sources: list[str], as_of: date, **extra: Any) -> dict[str, Any]:
    """The chart dict (converted to the renderer's ChartSpec by app.growth.graphics.to_spec). `extra` carries what the graphic says, as
    templates over the Finding's numbers/words: hero (a number key or a template), hero_role, headline, dek, every annotation label; plus
    y_format, options, rows (rank_table / heat_grid) and variants ({other kind: overrides}, Regenerate -> "Other chart"). An annotation
    with "number": key is checked against the plotted value (the chart shows the Finding's own figures)."""
    return {"kind": kind, "title": title, "kicker": kicker, "series": series, "annotations": annotations or [],
            "source": " · ".join(src.attribution(sources)), "as_of": as_of.isoformat(), **extra}


def pts(pairs: list[tuple[Any, float]], dp: int = 4) -> list[list[Any]]:
    return [[(k.isoformat() if isinstance(k, date) else k), round(float(v), dp)] for k, v in pairs]


def n(value: float, text: str, label: str) -> dict[str, Any]:
    return {"value": float(value), "text": text, "label": label}
