"""Two editorial gate bugs found by the 2026-12-17 read-only audit (production 727cca2). Every headline here is real production data
(prod backup 2026-12-17: nd_events and their recorded sources).

Bug 1: the owner's 2026-11-18 audience gate (events._newsworthy -> newsworthy.judge: "why should anyone care, and is it new on any lane?")
was called by no release path. The slot and market-major paths that called it were removed (e3b8373 2026-11-23, 7ec5344 and 6b75b15
2026-12-08) and the breaking / flexible-pacing path never called it, so the verdict was measured (nd_validation) but not applied: event
#2766 was logged REJECT at 17:16 and delivered as Telegram message 413 at 17:24. Fixed: _release (the one function every release goes
through) asks it, and every platform's delivery check (editorial.delivery_gate, so X following Telegram, updates and the Telegram
substitute too) refuses a story the gate refused or never judged. NEWSDESK_NEWSWORTHY_GATE=shadow keeps the old measure-only behaviour.

Bug 2: "two outlets" confirmed unrelated stories. checks.same_event read every capitalised word of a Title Case headline as a name
("Billion", "Adds") and counted a two-word name twice ("Goldman Sachs"): X 296 "India's Reliance Joins $7.5 Billion Oil Project in
Venezuela" (event 2722) was "confirmed" by Bloomberg's "Temasek-Backed UST Global Said to Weigh $1 Billion IPO in India"; X 295 "Cathie
Wood ... ARK Adds $16M of Coinbase" (event 2687) by The Defiant's "Aave Adds Seven Coinbase Stock Tokens as Collateral on Base". Fixed:
entities are runs of non-ordinary capitalised words (one entity per name), and a second outlet counts as confirmation only through
checks.corroborates (a shared entity AND something specific both say).

Regression set: 181 real pairs the desk recorded as one event (sources of nd_events, 2026-11-17..12-17), labelled by hand: 74 the same
event, 107 different events. On it (2026-12-17): same_event before precision 0.45 / recall 0.91, after 0.64 / 0.85; corroborates
(headlines) 0.90 / 0.64.
"""
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow
from app.models.newsdesk import NdEvent
from app.newsdesk import checks, editorial, events, gate, importance

NOW = utcnow()

# --- bug 1: the audience gate on every release and delivery path -------------------------------------------------------------------------

REFUSED = "Citi and Circle to Help World Bank Study Stablecoin Payouts"  # event 671, delivered as Telegram 193 (11-18) with no consequence
REFUSED_UPDATE = "Binance Lifts Withdrawal Suspension From $6.3 Billion Hack, Says Recovery Is Complete"  # event 1414, delivered 11-27
PASSES = "Anthropic Shares Jump 35% in Their Nasdaq Trading Debut"  # event 790, delivered 11-19


def _event(db: Session, key: str, title: str, *, kind: str = "news", status: str = "candidate", facts: dict[str, Any] | None = None) -> NdEvent:
    ev = NdEvent(key=key, kind=kind, title=title, headline=title, summary="", topic="markets", evidence="two outlets", status=status,
                 first_seen=NOW - timedelta(minutes=20), released_at=NOW - timedelta(minutes=5) if status == "released" else None,
                 facts=facts or {}, parts={}, sources=[{"name": "Bloomberg", "url": f"https://b.example/{key}", "title": title},
                                                       {"name": "CNBC", "url": f"https://c.example/{key}", "title": title}])
    db.add(ev)
    db.commit()
    return ev


DECISION = importance.Decision(tier=importance.SIGNIFICANT, score=60.0, reason="fixture decision", verified=True)


@pytest.fixture
def checks_pass(monkeypatch: Any) -> None:
    monkeypatch.setattr(events, "preflight", lambda *a, **k: "")  # the factual checks are not under test here



@pytest.fixture(autouse=True)
def _enforce(monkeypatch: Any) -> None:
    """These tests exercise the gate itself, so it is enforced here (the production default is shadow since 2026-12-17)."""
    monkeypatch.setattr(get_settings(), "newsdesk_newsworthy_gate", "enforce")

@pytest.mark.usefixtures("checks_pass")
@pytest.mark.parametrize("slot_kind", ["breaking", "slot"])  # _release_slot (breaking) and _release_flow (flexible pacing) both end in _release
@pytest.mark.parametrize("kind,title", [("news", REFUSED), ("update", REFUSED_UPDATE)])
def test_a_refused_story_is_never_released_on_any_release_path(db: Session, slot_kind: str, kind: str, title: str) -> None:
    ev = _event(db, f"r-{slot_kind}-{kind}", title, kind=kind)
    assert events._release(db, ev, DECISION, NOW, slot_kind, "fixture") is None
    assert ev.status == "candidate" and ev.released_at is None  # held, not released (asked again next pass)
    assert ev.why.startswith("not published: why should anyone care?")  # the reason is on the event ...
    assert ev.facts["newsworthy"]["ok"] is False and "no concrete consequence" in ev.facts["newsworthy"]["why"] + ev.why or "statement" in ev.why
    last = ev.facts["decisions"][-1]
    assert (last["stage"], last["outcome"]) == ("newsworthy", "refused")  # ... and in its decision history (Admin shows it)


@pytest.mark.usefixtures("checks_pass")
def test_a_story_that_matters_is_released_and_carries_its_verdict(db: Session) -> None:
    ev = _event(db, "pass", PASSES)
    assert events._release(db, ev, DECISION, NOW, "slot", "fixture") is ev
    assert ev.status == events.RELEASED and ev.facts["newsworthy"]["ok"] is True


@pytest.mark.usefixtures("checks_pass")
def test_shadow_mode_measures_but_releases(db: Session, monkeypatch: Any) -> None:
    """NEWSDESK_NEWSWORTHY_GATE=shadow: how production ran by accident since 11-23 / 12-08; kept as the owner's switch."""
    monkeypatch.setattr(get_settings(), "newsdesk_newsworthy_gate", "shadow")
    ev = _event(db, "shadow", REFUSED)
    assert events._release(db, ev, DECISION, NOW, "slot", "fixture") is ev
    assert ev.facts["newsworthy"]["ok"] is False  # still measured and recorded
    assert editorial.delivery_gate(db, ev, NOW, "telegram") == ""  # and nothing holds it at delivery


def test_the_gate_defaults_to_shadow_until_the_owner_enforces(monkeypatch: Any) -> None:
    """Owner, 2026-12-17: deploy the corroboration fix, run the newsworthiness check in shadow. Unset = shadow."""
    monkeypatch.undo()
    assert type(get_settings()).model_fields["newsdesk_newsworthy_gate"].default == "shadow"
    monkeypatch.setattr(get_settings(), "newsdesk_newsworthy_gate", "enforce")
    assert events.newsworthy_mode() == "enforce"


def test_every_release_goes_through_release() -> None:
    """The regression: release paths were added and removed (slots, market-major, flexible pacing) and the gate lived in the old ones.
    Now there is ONE place that sets an event released, and it asks the gate first."""
    import inspect

    import re

    setters = re.findall(r"status(?:, [\w.]+)* = RELEASED\b", inspect.getsource(events))  # an assignment, never a comparison (==)
    assert len(setters) == 1
    body = inspect.getsource(events._release)
    assert setters[0] in body and body.index("_newsworthy(") < body.index(setters[0])


@pytest.mark.parametrize("platform", ["telegram", "x"])
def test_a_refused_story_is_held_on_every_platform(db: Session, platform: str) -> None:
    ev = _event(db, f"held-{platform}", REFUSED, status="released", facts={"newsworthy": {"ok": False, "why": "no concrete consequence"}})
    assert gate.repeat_problem(db, ev, NOW, platform).startswith("not newsworthy: no concrete consequence")


@pytest.mark.parametrize("platform", ["telegram", "x"])
def test_x_following_telegram_reads_the_release_verdict(db: Session, platform: str) -> None:
    ev = _event(db, f"ok-{platform}", REFUSED, status="released", facts={"newsworthy": {"ok": True, "why": "passed at release"}})
    assert not gate.repeat_problem(db, ev, NOW, platform).startswith("not newsworthy")  # a verdict given at release stands (e3b8373)


def test_a_story_released_without_a_verdict_is_judged_before_delivery(db: Session) -> None:
    """Released before the fix (or taken up by a path that never asked, such as the Telegram substitute): judged once, then kept."""
    ev = _event(db, "noverdict", REFUSED, status="released")
    assert gate.repeat_problem(db, ev, NOW, "telegram").startswith("not newsworthy")
    assert ev.facts["newsworthy"]["ok"] is False
    assert gate.repeat_problem(db, ev, NOW, "x").startswith("not newsworthy")  # X reads the kept verdict


def test_pending_skips_a_refused_story_with_its_reason(db: Session) -> None:
    ev = _event(db, "pending", REFUSED, status="released", facts={"newsworthy": {"ok": False, "why": "no concrete consequence"}})
    ev.tg_status = ev.x_status = "pending"
    db.commit()
    for platform in ("telegram", "x"):
        assert events.pending(db, platform, NOW) == []
    assert ev.tg_status == ev.x_status == "skipped"
    assert ev.tg_note.startswith("not newsworthy") and ev.x_note.startswith("not newsworthy")


# --- bug 2: a second outlet must report the same event ----------------------------------------------------------------------------------

SAME_EVENT = [
    ("Man arrested as crowds begin to gather at Sydney’s Bondi to honour victims of terror attack",
     "Thousands gather on Sydney's Bondi Beach for anniversary of deadly attack"),  # event 2029: The Guardian / CNBC
    ("DOJ says it doesn't have any evidence of Nvidia crimes as chip export scrutiny grows",
     "Blanche Says DOJ Has No Evidence of Nvidia or Huang Crimes"),  # event 2046: Seeking Alpha / The Defiant
    ("Trump Media Got Margin Call on Bitcoin-Backed Loan: Reuters",
     "Trump Media sent $25 million to cover a margin call on its Bitcoin-backed loan, Reuters reports"),  # event 2048: The Defiant / CryptoSlate
    ("Trump calls for ‘giant’ rate cut ahead of Federal Reserve meeting",
     "Trump calls for 'giant' cut to federal interest rate: 'Time is of the essence'"),  # event 2064: Al Jazeera / Fox Business
    ("Netanyahu on course to be ousted from power in Israel",
     "Eisenkot to become Israel’s new PM, ousting Netanyahu and promising change"),  # event 2071: NBC News / The Guardian
    ("Tesla and SpaceX end talks over blockbuster merger",
     "Tesla slides after officially ending talks with SpaceX over a merger"),  # event 2087: Financial Times / Seeking Alpha
    ("Vestas shares sink after wind turbine blade breaks at new Netherlands wind farm",
     "Vestas Shares Plunge After Another Wind Turbine Blade Breaks"),  # event 2095: Seeking Alpha / Bloomberg
    ("Britain to give Ukraine more long-range missiles, Burnham says as Zelenskyy visits",
     "Ukraine: Zelenskyy to meet with UK's Andy Burnham in London"),  # event 2136: NBC News / DW
    ("Trump threatens to pull overseas troops, cut Ukraine aid if government shuts down",
     "Trump threatens to cut military aid to Ukraine"),  # event 2155: CNBC / Financial Times
    ("Qatari LNG Tanker Attack Threatens Recovery in Exports",
     "Qatari LNG Tanker Caught Fire in Strait of Hormuz After Attack"),  # event 2168: gCaptain / Bloomberg
    ("Trafigura to pay a record $8 billion to its 1,400 traders on Iran war windfall",
     "Trafigura posts record $8.3 billion profit, nearly triples dividend"),  # event 2171: CNBC / CNA
    ("Executive charged with diverting Nvidia tech to China",
     "Executive tied to Megaspeed charged with conspiring to divert Nvidia chips to China"),  # event 2201: CBS News / BBC
    ("Trump aide Natalie Harp emailed Fed officials to demand rate cut",
     "Trump aide Natalie Harp emailed Fed board members demand for interest-rate cuts"),  # event 2215: Financial Times / CNBC
    ("US Accuses Chinese CEO of Smuggling Nvidia AI Chips to China",
     "DOJ Says Chinese CEO Diverted Nvidia Chips to China"),  # event 2252: NBC News / Bloomberg
    ("Fed expected to raise interest rates",
     "US Fed expected to raise rates in battle against sustained inflation"),  # event 2259: Financial Times / CNA
    ("Rubio calls Zelenskyy ‘ungrateful’ as he downplays peace deal",
     "Rubio calls Ukraine's Zelensky 'ungrateful' for questioning Trump's support"),  # event 2288: Financial Times / BBC
    ("Rubio says Zelenskyy ‘ungrateful’ to Trump, offers grim view of talks to end Russia-Ukraine war",
     "Rubio says Zelenskyy 'ungrateful' for questioning US stance on Ukraine"),  # event 2301: CNBC / CNA
    ("Senate set to take up funding bill, hours before government shutdown deadline",
     "Senate races to pass funding bill ahead of government shutdown deadline – US politics live"),  # event 2401: CNBC / The Guardian
    ("Putin and Zelenskyy support proposal for Russia-Ukraine holiday ceasefire",
     "Trump Says Putin Agrees to ‘Holiday Ceasefire’ in Phone Call"),  # event 2422: Al Jazeera / Bloomberg
    ("India's biggest airline cancels more than 200 flights after Microsoft outage",
     "India's IndiGo cancels over 230 flights, delays 870 due to Microsoft service outage"),  # event 2492: BBC / CNA
    ("Earthquake Kills Dozens in Northwest China",
     "Earthquake in northwest China kills at least 39"),  # event 2494: New York Times / Al Jazeera
    ("St. Louis Fed President Musalem sees 'a few more' rate hikes to control inflation",
     "St. Louis Fed's Musalem says a 'few' more rate hikes are needed"),  # event 2514: CNBC / Seeking Alpha
    ("Trezor Says Skladon Breach Exposed 114,133 Customers’ Data",
     "Trezor Says Skladon Leaked Two More Datasets Covering 114,133 Customers"),  # event 2520: The Defiant / Bitcoin Magazine
    ("Kremlin proposes joint fund with U.S. to rebuild war-damaged territories in Ukraine — but doesn’t say which ones",
     "Kremlin Awaits U.S. Response to Proposal for Joint Ukraine Reconstruction Fund"),  # event 2529: Meduza / Moscow Times
    ("Trump says he spoke to Xi about allegations against Nvidia CEO Jensen Huang",
     "Trump Says He Spoke With Xi About Nvidia’s Jensen Huang"),  # event 2632: CNBC / The Defiant
    ("Israel PM condemns 'racist' attacks on Arabs at anti-government protest",
     "Eisenkot Condemns Attacks on Arabs in Anti-Government Protests in Israel"),  # event 2673: BBC / New York Times
    ("‘We were basically flying blind’ — Schwab customers bristle as popular Thinkorswim desktop platform hit with outage",
     "Charles Schwab's thinkorswim trading platform experiencing outage"),  # event 2705: MarketWatch / CNBC
    ("AI chip thefts mount as police recover $200m in stolen Nvidia hardware",
     "California police recover $200m in stolen Nvidia chips in freeway chase"),  # event 2714: The National / Al Jazeera
    ("CNA Now: US indicts Chinese man in Nvidia chip diversion case linked to Megaspeed, plus other news as it happens",
     "Executive tied to Megaspeed charged with conspiring to divert Nvidia chips to China"),  # event 2209: CNA / BBC
    ("Blue Origin pulls in over $10 billion from Nvidia, OpenAI and others in bid to challenge SpaceX",
     "AM Markets Need to Know: Trump demands Fed rate cuts, Blue Origin raises $10B, and more"),  # event 2099: MarketWatch / Seeking Alpha
    ("Lutnick to face tough questions as Nvidia scandal threatens Trump’s second-term agenda",
     "The Senate is set to hammer Howard Lutnick over Nvidia tomorrow. Here’s the possible danger to markets."),  # event 2703: NBC News / MarketWatch
    ("Nepal demands probe after Israeli attack kills UN peacekeepers in Syria",
     "Houthis attack Saudi power plant, Israel strikes UN base in Syria and Fifa delays Dubai awards event"),  # event 2716: Al Jazeera / The National
    ("CNA Now: US indicts Chinese man in Nvidia chip diversion case linked to Megaspeed, plus other news as it happens",
     "DOJ charges Chinese executive working on Megaspeed’s behalf of diverting Nvidia chips, with two others also accused"),  # event 2209: CNA / MarketWatch
    ("Tatneft Caps Fuel Sales as Ukrainian Drones Cripple Russian Supply",
     "Tatneft Becomes Latest Gas Station Chain in Russia to Reimpose Fuel Rationing"),  # event 2112: OilPrice / Moscow Times
    ("Bitcoin crashes below $45,000 as Hyperliquid whales bet on further downside",
     "Bitcoin falls below $45K as tech sell-off spreads to Asia"),  # event 2580: CryptoSlate / Cointelegraph
    ("Russian missile attack kills seven in Kyiv, Zelenskyy says Moscow hurting peace efforts",
     "Deadly Russian air strikes hit Kyiv amid prisoner exchange"),  # event 2631: NBC News / Al Jazeera
    ("Anthropic Bars Claude Use to Develop New or Improved Attacks on Widely Used Cryptography",
     "Anthropic bans using Claude chatbot to crack encryption systems"),  # event 2192: The Defiant / The Guardian
    ("Iran-backed Houthi strike on Saudi skyscraper injures at least 13",
     "Saudi Kingdom Tower damaged, 13 injured in latest Houthi attack on a Riyadh landmark"),  # event 2245: NBC News / CNA
    ("Burnham defends his ‘firm line’ on Russia as Wallace joins in with Johnson’s attacks – UK politics live",
     "Former UK Prime Minister Boris Johnson criticizes Prime Minister Andy Burnham for saying Britain isn’t seeking Russia’s ‘strategic defeat’"),  # event 2583: The Guardian / Meduza
    ("Houthis claim new attack on office tower in Riyadh",
     "A skyscraper in Saudi Arabia’s capital is hit in attack claimed by Iran-backed Houthis"),  # event 2049: The National / NBC News
    ("Nvidia’s Teter and Huang Differ on Export Control Roles",
     "Nvidia’s Top Lawyer Contradicts Jensen Huang Testimony on Capitol Hill"),  # event 2208: The Defiant / Bloomberg
    ("Putin demands Macron and British Prime Minister Andy Burnham personally deny fake ‘transcript’ of them plotting to blockade Kaliningrad",
     "Putin Ramps Up Military Tensions Over Bogus Macron-Burnham Call"),  # event 2303: Meduza / Bloomberg
    ("Trump expected to sign Vietnam trade deal and meet China's Xi at G20 summit",
     "Trump-Xi Meeting Set to Dominate Miami G-20 Summit"),  # event 2445: CNBC / Bloomberg
    ("India's largest airline cancels hundreds of flights amid global Microsoft outage",
     "Azure Storage Outage Persists as Microsoft Restores Servers"),  # event 2487: CNBC / The Defiant
    ("FirstFT: Trump and Xi cap G20 with fourth meeting of 2026",
     "‘Containment dressed up as deal-making’: Trump, Xi set for 4th meet of 2026"),  # event 2626: Financial Times / Al Jazeera
    ("Trump ends G20 saying Putin wants peace deal and that US open to agreeing AI guardrails if China does too – US politics live",
     "Trump closes G20 summit by defending relationship with Putin"),  # event 2652: The Guardian / BBC
    ("Iran-Linked Gas Tankers Struck as US Steps Up Blockade Pressure",
     "U.S. Strikes Tanker Trying to Breach Blockade Against Iran"),  # event 2092: Bloomberg / OilPrice
    ("Britain to give Ukraine more long-range missiles, Burnham says as Zelenskyy visits",
     "PM meeting with President Zelenskyy of Ukraine: 7 December 2026"),  # event 2136: NBC News / UK Prime Minister
    ("Russia Says Eight Dead in Attack on Southern City of Taganrog",
     "Ukraine strikes Russia’s Taganrog. Governor reports deaths and injuries."),  # event 2261: Bloomberg / Meduza
    ("Iran says five tankers hit naval mines in Strait of Hormuz",
     "Tanker Hit in Hormuz Had 19 Indian Sailors Aboard, Ministry Says"),  # event 2471: CNA / Bloomberg
    ("Iran Says Five Tankers Hit Naval Mines In Strait Of Hormuz",
     "Tanker Hit in Hormuz Had 19 Indian Sailors Aboard, Ministry Says"),  # event 2478: gCaptain / Bloomberg
    ("Fed’s Williams Says More Tightening Needed to Curb Inflation",
     "FOMC's John Williams sees need for further policy tightening in 2027"),  # event 2614: Bloomberg / Seeking Alpha
    ("EU court backs Nvidia in fight against EU antitrust scrutiny of AI startup",
     "EU Court Voids Decision to Review Nvidia’s Run:ai Deal"),  # event 2643: CNA / The Defiant
    ("Ukrainian missile strike hits Russia’s Perm, injuring five",
     "Worker Killed in Ukrainian Rocket Attack on Perm Region"),  # event 2646: Meduza / Moscow Times
    ("Imperial shares rise as investors bet on higher takeover bid",
     "Imperial Brands gets fresh £28.5bn takeover offer"),  # event 2676: CNA / Financial Times
    ("Strategy’s MSTR stock continues fall as unrealized bitcoin losses near $23 billion",
     "Strategy (MSTR), Strive (ASST) Slide Again As Bitcoin Flirts with Below $50,000"),  # event 1926: The Block / Bitcoin Magazine
    ("Australia's Woolworths says took US$117 million sales hit since cyberattack",
     "Woolworths suffers $180m hit after cyber-attack as Australia Post stolen customer offered for sale online"),  # event 2485: CNA / The Guardian
    ("Samsung Nears $15 Billion Acquisition of Modexus Solutions",
     "Modexus jumps on report Samsung near $15B takeover"),  # event 1918: Bloomberg / Seeking Alpha
    ("Bitcoin drops below $42,000 as two days of crypto liquidations top $7 billion",
     "Bitcoin nears three-year low of under $42,000 as AI encryption fears grow"),  # event 1988: CryptoSlate / The National
    ("Rubio calls Zelenskyy ‘ungrateful’ as he downplays peace deal",
     "Rubio urges Zelenskyy to show US ‘gratitude’ after Trump remarks"),  # event 2288: Financial Times / Al Jazeera
    ("Israeli PM Eisenkot to launch independent probe into October 7 attacks",
     "Israel’s Eisenkot to establish inquiry into October 7 attack failures"),  # event 2469: DW / Al Jazeera
    ("Russia Agrees to Another Holiday Ceasefire on Catholic Christmas",
     "Russia confirms three Christmas and New Year ceasefires in Ukraine"),  # event 2530: Bloomberg / DW
    ("Nearly $42 Million Exits Tornado Cash as Ethereum Foundation Calls Its BN254 Cryptography ‘Insecure’",
     "Tornado Cash Sees $44 Million Net Outflow After Warning"),  # event 2129: Unchained / The Defiant
    ("SEC Proposes Rules Letting Broker-Dealers Custody Bitcoin Alongside Stocks",
     "SEC Proposes Amendments to Broker-Dealer Financial Responsibility Requirements for Crypto Assets"),  # event 2178: Bitcoin Magazine / SEC
    ("UK investigates Meta over alleged curbs on rival AI assistants on WhatsApp",
     "UK watchdog opens investigation into Meta’s WhatsApp AI restrictions"),  # event 2248: CNA / Seeking Alpha
    ("Kremlin-backed fintech laundered $10bn using Tether",
     "Kremlin-Backed A7 Took In $10.4 Billion in USDT, FT Says"),  # event 2461: Financial Times / The Defiant
    ("G20 Diplomacy Begins & Meta Hit By Outages",
     "Meta platforms WhatsApp and Instagram hit by service disruption"),  # event 2509: Bloomberg / The National
    ("Nestlé confirms data breach as hackers demand $80 million in bitcoin, monero",
     "Nestlé confirms cyberattack exposed sensitive employee, customer and partner data"),  # event 2347: The Block / Fox Business
    ("LNG tanker attacked in Hormuz as Vance says U.S. not eyeing ‘major combat operations’ against Iran",
     "Qatari LNG Tanker Caught Fire in Strait of Hormuz After Attack"),  # event 2149: CNBC / Bloomberg
    ("Man arrested as crowds begin to gather at Sydney’s Bondi to honour victims of terror attack",
     "Crowds gather on Bondi Beach to mark anniversary of mass shooting"),  # event 2029: The Guardian / BBC
    ("Putin tells G20 leaders Russia didn’t invade Ukraine, then disconnects as European leaders take aim at him. Kremlin insists he kept listening.",
     "Full speech: Putin tells G20 Ukraine war was not an ‘invasion’"),  # event 2597: Meduza / Al Jazeera
    ("Putin vows to take all of Donetsk, refuses to say when Ukraine war will end",
     "As Ukraine War Weighs on Russians, Putin Holds Marathon Annual News Conference"),  # event 2302: Le Monde / New York Times
    ("US inflation held steady at 3.7% in November",
     "US CPI Report November 2026: Live News on Inflation, Consumer Price Index"),  # event 2316: Financial Times / Bloomberg
    ("Russia Agrees to Another Holiday Ceasefire on Catholic Christmas",
     "Russia confirms Christmas and New Year ceasefires in Ukraine"),  # event 2530: Bloomberg / BBC
]

DIFFERENT_EVENTS = [
    ("US Federal Reserve raises interest rates in final meeting of the year",
     "Federal Reserve expected to raise interest rates"),  # event 2275: Al Jazeera / NPR
    ("Federal Reserve defies Trump with second rate hike",
     "Trump Scolds US Federal Reserve on Eve of Expected Rate Hike"),  # event 2285: France 24 / Bloomberg
    ("US lawmakers blast Nvidia CEO after classified hearing",
     "US lawmakers to grill Nvidia CEO in classified intelligence briefing"),  # event 2370: Al Jazeera / CNA
    ("Trump signs funding bill to avoid government shutdown",
     "US Congress passes funding bill to avert government shutdown"),  # event 2456: CNBC / Le Monde
    ("G20 Summit Exposes Deep Divisions Between Trump and Europe Over Russia",
     "Trump Ends G20 Summit With Criticism of Zelensky and Dinner With Xi"),  # event 2681: OilPrice / New York Times
    ("Philippine vice-president Sara Duterte convicted in impeachment trial",
     "Philippine Senate set to vote on impeaching Vice President Sara Duterte"),  # event 2723: Financial Times / Al Jazeera
    ("Bracing for Round-the-Clock Trading, CIA Director on Nvidia Scandal",
     "Wall Street’s Biggest Stock Markets Introduce Round-the-Clock Trading"),  # event 2050: Bloomberg / New York Times
    ("DOJ probes former Megaspeed executive as Nvidia faces congressional scrutiny",
     "Nvidia CEO Faces Bipartisan Scrutiny Over China"),  # event 2065: Seeking Alpha / Bloomberg
    ("Russia Bans Power Grid Data as Ukrainian Drones Close In",
     "Ukrainian drones attack oil refinery in Russia’s Tyumen"),  # event 2118: OilPrice / Meduza
    ("Vance: US told Nvidia's Jensen Huang he is not under investigation",
     "Alice Huang under DOJ investigation amid affair with Nvidia CEO Jensen Huang"),  # event 2126: CNA / CBS News
    ("US in talks to sell F-35 jets to Turkey after Russia missile pledge, Trump says",
     "Trump hosts G20 leaders at his Miami golf resort. Putin to address the summit remotely. Zelensky wasn’t invited."),  # event 2560: Financial Times / Meduza
    ("CEO of Russia's sanctioned sovereign wealth fund positive on Ukraine talks and Trump plan",
     "G20 Summit 2026: Trump’s Golf Resort Gathering Won’t Have Putin in Attendance"),  # event 2481: The National / Bloomberg
    ("With Each Pro-Russia Move by Trump, Ukrainians’ Faith in Talks Evaporates",
     "First Thing: European leaders rebuke Putin at G20 summit criticised for enriching Trump"),  # event 2611: New York Times / The Guardian
    ("Asian stocks rebound on tech recovery and lower oil ahead of Trump–Xi meeting",
     "Xi Kicks Off G20 Diplomacy With EU, Merz Talks as Trump Awaits"),  # event 2495: Seeking Alpha / Bloomberg
    ("Bitcoin slips below $47K as US stocks rise ahead of Trump-Xi talks",
     "China's Xi Jinping arrives at G20 summit, another chance for Trump meeting"),  # event 2537: Cointelegraph / CBS News
    ("With Each Pro-Russia Move by Trump, Ukrainians’ Faith in Talks Evaporates",
     "Western leaders confront Putin over Ukraine war at Trump’s G20 summit"),  # event 2611: New York Times / CNBC
    ("The United Kingdom remains committed to a lasting diplomatic solution that ensures Iran never develops or acquires a nuclear weapon: UK statement at the UN Security Council",
     "Two High Ranking Members of the United Cartels Charged with Drug Trafficking and Firearms Offenses as Part of Homeland Security Task Force Initiative"),  # event 2133: UK FCDO / US Justice Dept
    ("China's Xi Talks With EU, Merz as Trump Hosts G20",
     "Asian stocks rebound on tech recovery and lower oil ahead of Trump–Xi meeting"),  # event 2497: Bloomberg / Seeking Alpha
    ("Microsoft Outage Affects Cloud Services, a Month After Major Disruption",
     "Etherscan says attackers exploited two Microsoft flaws on some of its servers"),  # event 2504: New York Times / The Block
    ("US-China AI dialogue stalled ahead of Xi-Trump meeting in Miami",
     "China’s Xi Leaves for G20 Summit in US, CCTV Reports"),  # event 2470: Financial Times / Bloomberg
    ("China's Xi Talks With EU, Merz as Trump Hosts G20",
     "Rare Earth Shortages Raise the Stakes for Trump’s Meeting With Xi"),  # event 2497: Bloomberg / New York Times
    ("Security Council Remains Divided on Iranian Nuclear Issue",
     "World News in Brief: First UN youth townhall, Security Council adopts tool to protect healthcare in wars, condemns terrorist attacks in Pakistan"),  # event 2182: UN Press / UN News
    ("Goldman Sachs, Apollo mull $17B chip debt deal for Anthropic - report",
     "Did New York Fed President John Williams just tip the central bank’s hand? Goldman Sachs thinks so."),  # event 2679: Seeking Alpha / MarketWatch
    ("The United Kingdom remains committed to a lasting diplomatic solution that ensures Iran never develops or acquires a nuclear weapon: UK statement at the UN Security Council",
     "Security Council Live: Myanmar crisis in the spotlight"),  # event 2133: UK FCDO / UN News
    ("Nvidia Shares Plunge as Secret China Deal Surfaces, Board Sued Over Jensen Huang’s Return",
     "Blanche insists there's no evidence against Huang, Nvidia, as DOJ probes Alice Huang"),  # event 2124: Decrypt / CBS News
    ("Ukrainian drone hits apartment building in central Bryansk, a Russian border city, injuring five, governor says",
     "Deadly Russian air strike hits northern Ukraine shopping centre"),  # event 2367: Meduza / Al Jazeera
    ("IEA Sees Russian Refining at Decades Low After Ukrainian Attacks",
     "Ukrainian drone hits apartment building in central Bryansk, a Russian border city, injuring five, governor says"),  # event 2376: Bloomberg / Meduza
    ("Middle East latest: Houthi ballistic missile intercepted heading towards Riyadh",
     "Oil Prices Slide as Traders Bet on a Supply Glut Despite Middle East Attacks"),  # event 2576: The National / OilPrice
    ("Cathie Wood Buys the Dip Again: ARK Adds $16M of Coinbase and Circle at One-Year Lows",
     "Aave Adds Seven Coinbase Stock Tokens as Collateral on Base"),  # event 2687: Decrypt / The Defiant
    ("Anthropic Bars Claude Use to Develop New or Improved Attacks on Widely Used Cryptography",
     "Anthropic, OpenAI Found Flaw in Weaker Version of Elliptic Curve Cryptography: Report"),  # event 2190: The Defiant / Decrypt
    ("Suspects conspired to divert Nvidia products to China, US Justice Department claims",
     "State Department payment tool hacked and Nvidia lawyer’s testimony revealed: Morning Rundown"),  # event 2193: The National / NBC News
    ("House Intel Chair Crawford to press Jensen Huang on Chinese espionage risks",
     "Jensen Huang didn't start the leather jacket trend, and he won't end it either"),  # event 2249: CNBC / NPR
    ("Nvidia has lost nearly $1 trillion in market cap since Jensen Huang’s return",
     "House intelligence committee to grill Jensen Huang in classified hearing – US politics live"),  # event 2366: MarketWatch / The Guardian
    ("BlackRock and Fidelity wipe out nearly all of Bitcoin ETFs’ $809 million rebound",
     "Coinbase launches tokens tracking BlackRock’s IBIT and 10 other iShares ETFs on Base"),  # event 2697: CryptoSlate / The Block
    ("Goldman Sachs drops plans for Bitcoin Premium Income ETF after NEOS acquisition",
     "Goldman Sachs Sees Gulf Oil Exports Rising Despite Attacks"),  # event 2408: The Block / OilPrice
    ("Goldman Sachs, Apollo mull $17B chip debt deal for Anthropic - report",
     "Goldman Sachs expects Hormuz disruption to spur global energy investment"),  # event 2679: Seeking Alpha / CNA
    ("Trump says he believes Putin wants to make a deal to end Ukraine war, Zelenskyy does not",
     "Zelenskyy Backs Truce Extension, Putin Talks on Neutral Turf"),  # event 2686: CBS News / Bloomberg
    ("BlackRock and Fidelity wipe out nearly all of Bitcoin ETFs’ $809 million rebound",
     "From Apple Shares to Treasuries: Coinbase Adds BlackRock ETFs to Its Base Lineup"),  # event 2697: CryptoSlate / Decrypt
    ("From the Iran war to the Mecca Pact: The Middle East’s year of strategic realignment",
     "Oil prices rise as Middle East tanker attacks revive supply concerns"),  # event 2715: Breaking Defense / CNA
    ("Binance Puts $10 Million Into Post-Quantum Grants After OKX’s Call for an Industry Fund",
     "Ethlabs Maps a Path to Post-Quantum Ethereum Accounts"),  # event 2088: Unchained / The Defiant
    ("New Export Controls Put on Fast Track After Jensen Huang Hearing",
     "Nvidia’s Jensen Huang will be back in the hot seat on Thursday — this time, in a classified setting"),  # event 2211: Bloomberg / MarketWatch
    ("Nvidia boss Huang agrees to $1 salary, forfeits $189 million in stock",
     "Commentary: Daily Nvidia revelations expose Jensen Huang’s deep failure"),  # event 2286: Le Monde / CNA
    ("Clear Street to Clear Trades for NYSE's Tokenized Stock Venue",
     "Nasdaq (NDAQ) Plans Latitude ATS, a Trading Venue for Tokenized Equities Set for Q2 2027"),  # event 2329: The Defiant / Bitcoin Magazine
    ("Goldman Sachs scraps Bitcoin income ETF as acquisitions change the playbook",
     "Goldman Sachs Sees Gulf Oil Exports Rising Despite Attacks"),  # event 2403: Cointelegraph / OilPrice
    ("US Supreme Court turns down Apple Watch import ban case",
     "Supreme Court lets Louisiana, Texas mandate Ten Commandments in public schools"),  # event 2531: CNA / Axios
    ("Manus on Markets: Nvidia tumbles 50% from peak amid fresh claims about Huang’s affairs",
     "Trump says he spoke to Xi about allegations against Nvidia CEO Jensen Huang"),  # event 2644: The National / CNBC
    ("Gridless, Block and Btrust Launch Open-Source Bitcoin Mining Lab in Nairobi",
     "Pump.fun Says Its 1% Same-Block Launch Fee Is Live"),  # event 1930: Bitcoin Magazine / The Defiant
    ("U.S. F-16 went down in the Middle East after ‘incorrect targeting’ by another American aircraft, military says",
     "Qatar PM says Middle East security must come from within the region"),  # event 2059: CNBC / Al Jazeera
    ("Forbes Ukraine profiles Warren Buffett’s son Howard, who gave Ukraine more than $1.3 billion and visited 28 times",
     "The Oil Lesson Warren Buffett Wrote in 1979"),  # event 2125: Meduza / OilPrice
    ("Nvidia’s Teter and Huang Differ on Export Control Roles",
     "Nvidia’s Jensen Huang will be back in the hot seat on Thursday — this time, in a classified setting"),  # event 2208: The Defiant / MarketWatch
    ("A Free AI Tool Let Chinese Hackers Attack 290 Targets Worldwide, Says CrowdStrike",
     "New AI Tool Aims to Foil Hackers Targeting the Crypto Industry"),  # event 2361: Decrypt / Bloomberg
    ("Lawmakers Push $2 Billion for NSA After Classified Briefings on AI and Encryption",
     "'I Don't Think He Should Be CEO': Lawmakers Rebuke Jensen Huang After Classified Hearing"),  # event 2398: Bitcoin Magazine / Decrypt
    ("Goldman Sachs scraps Bitcoin income ETF as acquisitions change the playbook",
     "Resilient Consumers Overcome Holiday Inflation Headwinds: Goldman Sachs"),  # event 2403: Cointelegraph / Bloomberg
    ("Asian stocks rebound on tech recovery and lower oil ahead of Trump–Xi meeting",
     "Rare Earth Shortages Raise the Stakes for Trump’s Meeting With Xi"),  # event 2495: Seeking Alpha / New York Times
    ("Ukraine and Russia to Begin Biggest POW Swap Since 2022 Invasion",
     "Full speech: Putin tells G20 Ukraine war was not an ‘invasion’"),  # event 2586: Bloomberg / Al Jazeera
    ("Chinese executive accused in Nvidia chip smuggling case resigns",
     "Banned Nvidia chips now powering some Chinese defense projects"),  # event 2587: Seeking Alpha / CBS News
    ("Ukrainian missile strike hits Russia’s Perm, injuring five",
     "Russia hits Ukraine with deadly attacks as biggest prisoner swap under way"),  # event 2646: Meduza / Al Jazeera
    ("Middle East latest: Ballistic missile targeting Riyadh intercepted",
     "Middle East Oil Recovery Suffers Setback From Attacks on Tankers"),  # event 1970: The National / Bloomberg
    ("The improbable maths of Elon Musk’s mega-merger",
     "Elon Musk Says Bitcoin Faces 'No Immediate Risk' From AI as Crypto Security Fears Mount"),  # event 1972: Financial Times / Decrypt
    ("Tatneft Caps Fuel Sales as Ukrainian Drones Cripple Russian Supply",
     "Ukrainian drones attack oil refinery in Russia’s Tyumen"),  # event 2112: OilPrice / Meduza
    ("New Export Controls Put on Fast Track After Jensen Huang Hearing",
     "Nvidia's credit rating could be next casualty of Jensen Huang scandal"),  # event 2211: Bloomberg / CNBC
    ("Russia says it is planning to storm Ukraine’s Zaporizhzhia, a key target in Putin’s war",
     "Tracing the victims of one of Russia's deadliest attacks on Ukraine"),  # event 2242: NBC News / BBC
    ("Ukrainian strike on Russian city of Taganrog kills 14, authorities say",
     "Deadly Russian air strike hits northern Ukraine shopping centre"),  # event 2351: BBC / Al Jazeera
    ("Ukraine Says It Struck Russian Plant Used in Missile Production",
     "Russian car bomb attack kills civilians, military leaders in Ukraine"),  # event 2436: Bloomberg / CBS News
    ("Putin ‘highly likely’ to intensify Ukraine attacks, says UK military chief",
     "Ukraine’s Zelensky Urges Allies Not To Ignore Intensifying Russian Attacks"),  # event 2484: Financial Times / Moscow Times
    ("Kushner, Witkoff decline to say if Russia illegally invaded Ukraine",
     "Ukraine and Russia to Begin Biggest POW Swap Since 2022 Invasion"),  # event 2615: CBS News / Bloomberg
    ("OpenAI prez shifts priority to revenue gains, efficiency ahead of IPO: report",
     "Live news: Bitcoin tests $50,000 as OpenAI revenue report sparks global tech selloff"),  # event 1914: Seeking Alpha / CoinDesk
    ("Yemen’s Houthis attack Saudi Arabia’s Red Sea port as coalition bombs Sanaa",
     "Saudi Arabia says it destroyed ballistic missile launched by Iran-backed Houthis towards Riyadh region"),  # event 1996: Al Jazeera / CNBC
    ("Anthropic, OpenAI face EU investigations over agent breakouts: report",
     "Anthropic and OpenAI systems vulnerable to Chinese state hackers, FT reports"),  # event 1907: Seeking Alpha / CNA
    ("OpenAI Tells Staff to Target Revenue as ‘North Star’ Before IPO",
     "Oracle, Chip Stocks Fall After OpenAI Revenue Report"),  # event 1908: Bloomberg / The Defiant
    ("Gadi Eisenkot faces uphill battle to reset Israel’s damaged relationship with US",
     "Eisenkot secures agreement to form a government in Israel"),  # event 2055: The Guardian / Al Jazeera
    ("Ukraine: Zelenskyy says US 'pressure' on Russia can stop the war",
     "Britain to give Ukraine more long-range missiles, Burnham says as Zelenskyy visits"),  # event 2153: DW / NBC News
    ("Glencore anchors copper growth in $13.5 billion Argentina bet",
     "US in talks with Glencore and First Quantum to build copper smelter"),  # event 2176: Mining.com / Financial Times
    ("Glencore anchors copper growth in $13.5 billion Argentina bet",
     "U.S. in talks with Glencore, First Quantum for new copper smelter - report"),  # event 2176: Mining.com / Seeking Alpha
    ("Security Council Remains Divided on Iranian Nuclear Issue",
     "UN Security Council plans record 11th poll to agree on new UN chief"),  # event 2182: UN Press / Al Jazeera
    ("Blast rocks Riyadh as Saudi Arabia intercepts Houthi missiles",
     "Saudi Arabia to Resume Oil Loadings From Mediterranean in Days"),  # event 2212: Al Jazeera / Bloomberg
    ("Trump Wrote Directly to Fed Officials to Push for Lower Rates",
     "The Fed Will Decide on Interest Rates Tomorrow: Here’s What to Expect"),  # event 2216: New York Times / Decrypt
    ("Nvidia boss Huang agrees to $1 salary, forfeits $189 million in stock",
     "Nvidia and this beaten-down neocloud stock are buys, Canaccord says"),  # event 2286: Le Monde / CNBC
    ("Rep. Raskin accuses Patel of cover-up after FBI data hacked",
     "US confirms FBI’s Patel made unannounced trip to Russia"),  # event 2308: CBS News / Al Jazeera
    ("General grilled by senators over Kuwait attack early in Iran war",
     "Secretary of War General Officer Announcements for December 10, 2026"),  # event 2368: CBS News / US Defense Releases
    ("Oil falls after US House vote to curb Iran war, Netanyahu ouster",
     "Eisenkot Topples Netanyahu in Landmark Israeli Vote"),  # event 2372: CNA / New York Times
    ("Putin and Zelenskyy support proposal for Russia-Ukraine holiday ceasefire",
     "Ukraine’s central bank governor resigns over tensions with Zelenskyy"),  # event 2407: Al Jazeera / Financial Times
    ("Sienik: Kyiv Hopes Holiday Truce Can Lead to Peace",
     "Oil Prices Slide 7% as Peace Hopes Outrun Gulf Risks"),  # event 2420: Bloomberg / OilPrice
    ("Putin ‘highly likely’ to intensify Ukraine attacks, says UK military chief",
     "Burnham hopes to confront Putin over Ukraine at G20 summit"),  # event 2484: Financial Times / The Guardian
    ("Finland's Stubb on Russia-Ukraine War, China, Energy",
     "Britain Blames Russia’s FSB for June Cyberattack on Energy Sector"),  # event 2517: Bloomberg / Moscow Times
    ("EU to Explore Tighter Russian Visa Curbs in Next Sanctions Push",
     "Dual U.S. and Russian Citizen Indicted for Conspiring to Violate Sanctions"),  # event 2550: Bloomberg / US Justice Dept
    ("Chinese executive accused in Nvidia chip smuggling case resigns",
     "Nvidia tells Amazon it can delay chip payments for up to a year"),  # event 2585: Seeking Alpha / Financial Times
    ("Raizen Launches $1.7 Billion Local Bond Sale in Debt Overhaul",
     "Anthropic in Talks for $17 Billion in Chip Debt: Bloomberg"),  # event 2682: Bloomberg / The Defiant
    ("India’s Reliance Joins $7.5 Billion Oil Project in Venezuela",
     "Temasek-Backed UST Global Said to Weigh $1 Billion IPO in India"),  # event 2722: OilPrice / Bloomberg
    ("Nvidia delays SEC quarterly report as it probes Huang's affairs",
     "Trump Says He Doesn't Want Nvidia to Lose Huang"),  # event 1974: CBS News / Bloomberg
    ("Latest on the Nvidia scandal with Lutnick set to testify this week",
     "Trading Day: AI, Nvidia jitters set gloomy tone"),  # event 2137: CBS News / CNA
    ("Nato countries can withstand Russian air strikes for just a week, Estonia warns",
     "NATO Allies Split on Ukraine Drone Strikes Against Russian Ships in Baltic Sea"),  # event 2180: Financial Times / Bloomberg
    ("The U.S.’s Economic War Is Driving a Medical Care Crisis in Iran",
     "Rubio Says US Will Maintain Economic Pressure Campaign Against Iran"),  # event 2296: New York Times / Bloomberg
    ("HUB Cyber Security eyes $350M deal with Brazilian Transition Metals",
     "Cyber Security Model and Defence Cyber Certification"),  # event 2360: Mining.com / UK Ministry of Defence
    ("Tax Loophole at Center of US ETF Industry to Cost $240B",
     "Roundhill COST WeeklyPay ETF declares $0.2211 dividend"),  # event 2546: Bloomberg / Seeking Alpha
    ("Crude oil bounces off four-month lows on escalating Middle East tanker attacks",
     "India’s Crude Oil Imports Slump 16% to Three-Month Low"),  # event 2668: Seeking Alpha / OilPrice
    ("Canadian Oil and Gas M&A Hits Highest Level Since 2014",
     "Stablecoin Supply Lowest Level Since 2025"),  # event 2678: OilPrice / The Block
    ("Australia Dec. Inflation Expectations Fall to Lowest Since July",
     "Stablecoin Supply Lowest Level Since 2025"),  # event 2700: Bloomberg / The Block
    ("Singapore's non-oil exports rise 28.3% in November as AI-related demand fuels electronics growth",
     "Singapore export growth plunges sharply in November, missing expectations by a wide margin"),  # event 2706: CNA / CNBC
    ("NATO Allies Split on Ukraine Drone Strikes Against Russian Ships in Baltic Sea",
     "Drone strikes force children underground as Ukraine enters ‘deadliest winter’"),  # event 2174: Bloomberg / UN News
    ("Germany inflation eases to 2.6% in November, lowest since June",
     "Cheaper Fuel Likely Pulled U.S. Inflation Down 0.1% in November"),  # event 2312: Seeking Alpha / OilPrice
    ("Gulf attacks wipe out oil supply recovery as Saudi and UAE output slumps, IEA says",
     "Oil Prices Slide as Recovering Gulf Exports Ease Supply Fears"),  # event 2388: The National / OilPrice
    ("Cathie Wood continues buying SpaceX despite Tesla merger collapse",
     "Tesla under pressure to find new growth driver as SpaceX merger talks hit wall"),  # event 2152: Seeking Alpha / CNBC
    ("Putin says Russia spared Coca-Cola’s assets from state takeover after Trump personally asked him to",
     "Russia to deploy upgraded military ‘assets’ in Kaliningrad: Putin"),  # event 2313: Meduza / Al Jazeera
    ("NVIDIA investigating former senior level executive",
     "Nvidia Board Is in a Lot of Trouble, Former Rep. Murphy Says"),  # event 1927: NBC News / Bloomberg
    ("Anthropic, OpenAI face EU investigations over agent breakouts: report",
     "Anthropic and OpenAI systems vulnerable to Chinese state hackers"),  # event 1907: Seeking Alpha / Financial Times
    ("Zelensky says Russia plans to station 40,000 troops in Kaliningrad exclave",
     "Russia to deploy upgraded military ‘assets’ in Kaliningrad: Putin"),  # event 2339: Le Monde / Al Jazeera
]


def _score(fn: Any, pairs_same: list[tuple[str, str]], pairs_diff: list[tuple[str, str]]) -> tuple[float, float]:
    tp = sum(1 for a, b in pairs_same if fn(a, b))
    fp = sum(1 for a, b in pairs_diff if fn(a, b))
    return tp / max(1, tp + fp), tp / max(1, len(pairs_same))


def test_the_regression_set_is_real_and_large_enough() -> None:
    assert len(SAME_EVENT) >= 30 and len(DIFFERENT_EVENTS) >= 30


def test_corroboration_precision_and_recall_on_real_pairs() -> None:
    precision, recall = _score(checks.corroborates, SAME_EVENT, DIFFERENT_EVENTS)
    assert precision >= 0.85 and recall >= 0.6, (precision, recall)  # 2026-12-17: 0.90 / 0.64 (727cca2's same_event: 0.45 / 0.91)


def test_same_event_is_more_precise_and_keeps_most_of_its_recall() -> None:
    precision, recall = _score(checks.same_event, SAME_EVENT, DIFFERENT_EVENTS)
    assert precision >= 0.6 and recall >= 0.8, (precision, recall)  # 2026-12-17: 0.64 / 0.85 (before: 0.45 / 0.91)


@pytest.mark.parametrize("a,b", [
    ("India’s Reliance Joins $7.5 Billion Oil Project in Venezuela", "Temasek-Backed UST Global Said to Weigh $1 Billion IPO in India"),  # X 296
    ("Cathie Wood Buys the Dip Again: ARK Adds $16M of Coinbase and Circle at One-Year Lows",
     "Aave Adds Seven Coinbase Stock Tokens as Collateral on Base"),  # X 295
    ("Goldman Sachs drops plans for Bitcoin Premium Income ETF after NEOS acquisition", "Goldman Sachs Sees Gulf Oil Exports Rising Despite Attacks"),
    ("Jensen Huang didn't start the leather jacket trend, and he won't end it either", "House Intel Chair Crawford to press Jensen Huang on Chinese espionage risks"),
    ("Security Council Remains Divided on Iranian Nuclear Issue", "UN Security Council plans record 11th poll to agree on new UN chief"),
])
def test_the_published_false_confirmations_are_not_one_event(a: str, b: str) -> None:
    assert not checks.corroborates(a, b) and not checks.corroborates(b, a)
    assert not checks.same_event(a, b)


def test_multi_word_names_are_one_entity_and_ordinary_capitals_none() -> None:
    assert checks.entities("Goldman Sachs Sees Gulf Oil Exports Rising Despite Attacks") == [{"goldman", "sachs"}]
    assert {"billion"} not in checks.entities("India’s Reliance Joins $7.5 Billion Oil Project in Venezuela")
    assert checks.entities("Aave Adds Seven Coinbase Stock Tokens as Collateral on Base")[:2] == [{"aave"}, {"coinbase"}]


def test_a_preview_never_confirms_the_outcome() -> None:
    assert not checks.corroborates("US Federal Reserve raises interest rates in final meeting of the year", "Federal Reserve expected to raise interest rates")


def test_one_sum_reported_twice_confirms() -> None:
    assert checks.corroborates("Reliance to Pay $1.8 Billion to End Decade-Long Indian Gas Dispute", "Reliance to Pay India $1.77 Billion to Settle Gas Dispute")


def test_reports_days_apart_are_not_one_event() -> None:
    a, b = "Rubio calls Zelenskyy ‘ungrateful’ as he downplays peace deal", "Rubio says Zelenskyy 'ungrateful' for questioning US stance on Ukraine"
    assert checks.same_event(a, b, hours_apart=2) and not checks.same_event(a, b, hours_apart=96)


def test_the_importance_path_no_longer_counts_an_unrelated_outlet() -> None:
    """Event 2722 in production: the important-story path (editorial.corroborating) took Bloomberg's UST Global IPO as Reliance's second outlet."""
    from types import SimpleNamespace

    at = NOW.replace(tzinfo=None)
    rows = [SimpleNamespace(id=0, source="OilPrice", title="India’s Reliance Joins $7.5 Billion Oil Project in Venezuela", summary="", published_at=at),
            SimpleNamespace(id=1, source="Bloomberg", title="Temasek-Backed UST Global Said to Weigh $1 Billion IPO in India", summary="", published_at=at)]
    assert editorial.corroborating(rows[0], rows) == []
