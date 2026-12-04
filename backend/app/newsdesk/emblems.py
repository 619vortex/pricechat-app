"""Emblems: a reusable library of permitted flags, locator maps, company logos and official seals (owner, 2026-12-04: "Add a reusable
library of permitted flags, company logos, public-domain photos and maps").

When no licensed photograph shows a story's subject, the story still gets a clean, honest picture instead of being skipped:
- a story about a country's government, economy or diplomacy: the country's flag;
- a war, a strike or a disaster: a locator map of where it happened (never a stand-in photo of the event itself);
- a regulator, court or agency: its official seal (US federal seals are public domain);
- a company: its logo, as published on Wikimedia Commons.

Every file below was looked at before it went in (2026-12-04 review sheet). As with the photo library (app/newsdesk/photography), no
licence is taken on trust: each file's record is read from Commons when used (cached EMBLEM_TTL) and must pass photos.verify_licence
(public domain, CC0, CC BY, CC BY-SA). The credit is the record's own and is drawn on the picture. An emblem is shown whole, never
cropped, centred on a plain background in the platform's frame.
"""

from __future__ import annotations

import io
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

from PIL import Image

logger = logging.getLogger(__name__)

EMBLEM_TTL = 12 * 3600
KIND_LABEL = {"flag": "Flag", "map": "Map", "logo": "Logo", "seal": "Seal"}


@dataclass(frozen=True)
class Emblem:
    key: str
    name: str
    kind: str  # flag | map | logo | seal
    pattern: str  # case-sensitive whole-word pattern: the story names this
    file: str  # the Commons file title

    def rx(self) -> re.Pattern[str]:
        return re.compile(self.pattern)


# country: (name, pattern, flag file, map file or "")
COUNTRIES: tuple[tuple[str, str, str, str], ...] = (
    ("Iran", r"\b(?:Iran|Iranian|Iranians|Tehran)\b", "File:Flag of Iran.svg", "File:Iran (orthographic projection).svg"),
    ("Israel", r"\b(?:Israel|Israeli|Israelis)\b", "File:Flag of Israel.svg", "File:Israel (orthographic projection).svg"),
    ("Russia", r"\b(?:Russia|Russian|Russians|Kremlin|Moscow)\b", "File:Flag of Russia.svg", "File:Russia (orthographic projection).svg"),
    ("Ukraine", r"\b(?:Ukraine|Ukrainian|Ukrainians|Kyiv|Kiev)\b", "File:Flag of Ukraine.svg", "File:Ukraine (orthographic projection).svg"),
    ("China", r"\b(?:China|Chinese|Beijing)\b", "File:Flag of the People's Republic of China.svg", "File:China (orthographic projection).svg"),
    ("United States", r"\b(?:United States|U\.S\.|US|USA|America|American|Americans)\b(?!\$)", "File:Flag of the United States.svg", ""),
    ("United Kingdom", r"\b(?:United Kingdom|Britain|British|UK|U\.K\.)\b", "File:Flag of the United Kingdom.svg",
     "File:United Kingdom (orthographic projection).svg"),
    ("Saudi Arabia", r"\b(?:Saudi Arabia|Saudi|Saudis|Riyadh)\b", "File:Flag of Saudi Arabia.svg", "File:Saudi Arabia (orthographic projection).svg"),
    ("United Arab Emirates", r"\b(?:United Arab Emirates|UAE|Emirati|Dubai|Abu Dhabi)\b", "File:Flag of the United Arab Emirates.svg",
     "File:United Arab Emirates (orthographic projection).svg"),
    ("Qatar", r"\b(?:Qatar|Qatari|Doha)\b", "File:Flag of Qatar.svg", "File:Qatar on the globe (Afro-Eurasia centered).svg"),
    ("Bahrain", r"\b(?:Bahrain|Bahraini|Manama)\b", "File:Flag of Bahrain.svg", "File:Bahrain on the globe (Afro-Eurasia centered).svg"),
    ("Kuwait", r"\b(?:Kuwait|Kuwaiti)\b", "File:Flag of Kuwait.svg", "File:Kuwait on the globe (Afro-Eurasia centered).svg"),
    ("Oman", r"\b(?:Oman|Omani|Muscat)\b", "", "File:Oman (orthographic projection).svg"),
    ("Iraq", r"\b(?:Iraq|Iraqi|Baghdad)\b", "File:Flag of Iraq.svg", "File:Iraq (orthographic projection).svg"),
    ("Syria", r"\b(?:Syria|Syrian|Damascus)\b", "File:Flag of Syria.svg", "File:Syria (orthographic projection).svg"),
    ("Lebanon", r"\b(?:Lebanon|Lebanese|Beirut|Hezbollah)\b", "File:Flag of Lebanon.svg", "File:Lebanon (orthographic projection).svg"),
    ("Yemen", r"\b(?:Yemen|Yemeni|Houthi|Houthis)\b", "File:Flag of Yemen.svg", "File:Yemen (orthographic projection).svg"),
    ("Jordan", r"\b(?:Jordanian|Amman)\b", "File:Flag of Jordan.svg", "File:Jordan (orthographic projection).svg"),
    ("Egypt", r"\b(?:Egypt|Egyptian|Cairo|Suez)\b", "File:Flag of Egypt.svg", "File:Egypt (orthographic projection).svg"),
    ("Turkey", r"\b(?:Turkey|Türkiye|Turkish|Ankara)\b", "File:Flag of Turkey.svg", "File:Turkey (orthographic projection).svg"),
    ("Japan", r"\b(?:Japan|Japanese|Tokyo)\b", "File:Flag of Japan.svg", "File:Japan (orthographic projection).svg"),
    ("South Korea", r"\b(?:South Korea|South Korean|Seoul)\b", "File:Flag of South Korea.svg", "File:South Korea (orthographic projection).svg"),
    ("North Korea", r"\b(?:North Korea|North Korean|Pyongyang)\b", "File:Flag of North Korea.svg", "File:North Korea (orthographic projection).svg"),
    ("India", r"\b(?:India|Indian|New Delhi)\b(?! Ocean)", "File:Flag of India.svg", "File:India (orthographic projection).svg"),
    ("Pakistan", r"\b(?:Pakistan|Pakistani|Islamabad)\b", "File:Flag of Pakistan.svg", "File:Pakistan (orthographic projection).svg"),
    ("Taiwan", r"\b(?:Taiwan|Taiwanese|Taipei)\b", "File:Flag of the Republic of China.svg", "File:Taiwan in its region.svg"),
    ("Hong Kong", r"\bHong Kong\b", "File:Flag of Hong Kong.svg", "File:Hong Kong in its region.svg"),
    ("Singapore", r"\b(?:Singapore|Singaporean)\b", "File:Flag of Singapore.svg", "File:Singapore in its region.svg"),
    ("Germany", r"\b(?:Germany|German|Berlin)\b", "File:Flag of Germany.svg", "File:Germany (orthographic projection).svg"),
    ("France", r"\b(?:France|French|Paris)\b", "File:Flag of France.svg", "File:France (orthographic projection).svg"),
    ("Italy", r"\b(?:Italy|Italian|Rome)\b", "File:Flag of Italy.svg", "File:Italy (orthographic projection).svg"),
    ("Spain", r"\b(?:Spain|Spanish|Madrid)\b", "File:Flag of Spain.svg", "File:Spain (orthographic projection).svg"),
    ("Poland", r"\b(?:Poland|Polish|Warsaw)\b", "File:Flag of Poland.svg", "File:Poland (orthographic projection).svg"),
    ("Netherlands", r"\b(?:Netherlands|Dutch|Amsterdam|The Hague)\b", "File:Flag of the Netherlands.svg", "File:Netherlands (orthographic projection).svg"),
    ("Switzerland", r"\b(?:Switzerland|Swiss|Zurich|Geneva)\b", "File:Flag of Switzerland.svg", "File:Switzerland (orthographic projection).svg"),
    ("Canada", r"\b(?:Canada|Canadian|Ottawa)\b", "File:Flag of Canada.svg", "File:Canada in its region.svg"),
    ("Mexico", r"\b(?:Mexico|Mexican)\b", "File:Flag of Mexico.svg", "File:Mexico (orthographic projection).svg"),
    ("Brazil", r"\b(?:Brazil|Brazilian|Brasilia)\b", "File:Flag of Brazil.svg", "File:Brazil (orthographic projection).svg"),
    ("Argentina", r"\b(?:Argentina|Argentine|Argentinian|Buenos Aires)\b", "File:Flag of Argentina.svg", "File:Argentina (orthographic projection).svg"),
    ("Venezuela", r"\b(?:Venezuela|Venezuelan|Caracas)\b", "File:Flag of Venezuela.svg", "File:Venezuela (orthographic projection).svg"),
    ("Colombia", r"\b(?:Colombia|Colombian|Bogota|Bogotá)\b", "File:Flag of Colombia.svg", "File:Colombia (orthographic projection).svg"),
    ("El Salvador", r"\b(?:El Salvador|Salvadoran)\b", "File:Flag of El Salvador.svg", "File:El Salvador (orthographic projection).svg"),
    ("Panama", r"\b(?:Panama|Panamanian)\b", "File:Flag of Panama.svg", "File:Panama (orthographic projection).svg"),
    ("Cuba", r"\b(?:Cuba|Cuban|Havana)\b", "File:Flag of Cuba.svg", "File:Cuba (orthographic projection).svg"),
    ("Senegal", r"\b(?:Senegal|Senegalese|Dakar)\b", "File:Flag of Senegal.svg", "File:Senegal (orthographic projection).svg"),
    ("Nigeria", r"\b(?:Nigeria|Nigerian|Abuja|Lagos)\b", "File:Flag of Nigeria.svg", "File:Nigeria (orthographic projection).svg"),
    ("South Africa", r"\b(?:South Africa|South African|Pretoria|Johannesburg)\b", "File:Flag of South Africa.svg",
     "File:South Africa (orthographic projection).svg"),
    ("Ethiopia", r"\b(?:Ethiopia|Ethiopian|Addis Ababa)\b", "File:Flag of Ethiopia.svg", "File:Ethiopia (orthographic projection).svg"),
    ("Sudan", r"\b(?:Sudan|Sudanese|Khartoum)\b", "File:Flag of Sudan.svg", "File:Sudan (orthographic projection).svg"),
    ("Kenya", r"\b(?:Kenya|Kenyan|Nairobi)\b", "File:Flag of Kenya.svg", "File:Kenya (orthographic projection).svg"),
    ("Australia", r"\b(?:Australia|Australian|Canberra|Sydney)\b", "File:Flag of Australia.svg", "File:Australia (orthographic projection).svg"),
    ("Indonesia", r"\b(?:Indonesia|Indonesian|Jakarta)\b", "File:Flag of Indonesia.svg", "File:Indonesia (orthographic projection).svg"),
    ("Philippines", r"\b(?:Philippines|Philippine|Filipino|Manila)\b", "File:Flag of the Philippines.svg", "File:Philippines (orthographic projection).svg"),
    ("Vietnam", r"\b(?:Vietnam|Vietnamese|Hanoi)\b", "File:Flag of Vietnam.svg", "File:Vietnam (orthographic projection).svg"),
    ("Thailand", r"\b(?:Thailand|Thai|Bangkok)\b", "File:Flag of Thailand.svg", "File:Thailand (orthographic projection).svg"),
    ("Greenland", r"\bGreenland\b", "File:Flag of Greenland.svg", "File:Greenland (orthographic projection).svg"),
    ("Denmark", r"\b(?:Denmark|Danish|Copenhagen)\b", "File:Flag of Denmark.svg", "File:Denmark (orthographic projection).svg"),
    ("Norway", r"\b(?:Norway|Norwegian|Oslo)\b", "File:Flag of Norway.svg", "File:Norway (orthographic projection).svg"),
    ("Sweden", r"\b(?:Sweden|Swedish|Stockholm)\b", "File:Flag of Sweden.svg", "File:Sweden (orthographic projection).svg"),
    ("Finland", r"\b(?:Finland|Finnish|Helsinki)\b", "File:Flag of Finland.svg", "File:Finland (orthographic projection).svg"),
    ("Belarus", r"\b(?:Belarus|Belarusian|Minsk)\b", "File:Flag of Belarus.svg", "File:Belarus (orthographic projection).svg"),
    ("Armenia", r"\b(?:Armenia|Armenian|Yerevan)\b", "File:Flag of Armenia.svg", "File:Armenia (orthographic projection).svg"),
    ("Azerbaijan", r"\b(?:Azerbaijan|Azerbaijani|Baku)\b", "File:Flag of Azerbaijan.svg", "File:Azerbaijan (orthographic projection).svg"),
    ("Kazakhstan", r"\b(?:Kazakhstan|Kazakh|Astana)\b", "File:Flag of Kazakhstan.svg", "File:Kazakhstan (orthographic projection).svg"),
    ("Afghanistan", r"\b(?:Afghanistan|Afghan|Kabul|Taliban)\b", "", "File:Afghanistan on the globe (Afro-Eurasia centered).svg"),
    ("Libya", r"\b(?:Libya|Libyan|Tripoli)\b", "File:Flag of Libya.svg", "File:Libya (orthographic projection).svg"),
    ("Palestine", r"\b(?:Gaza|Palestinian|Palestinians|West Bank)\b", "", "File:Palestine on the globe (Afro-Eurasia centered).svg"),
    ("Mauritania", r"\b(?:Mauritania|Mauritanian)\b", "File:Flag of Mauritania.svg", "File:Mauritania (orthographic projection).svg"),
    ("Mali", r"\b(?:Mali|Malian|Bamako)\b", "File:Flag of Mali.svg", "File:Mali (orthographic projection).svg"),
    ("Ghana", r"\b(?:Ghana|Ghanaian|Accra)\b", "File:Flag of Ghana.svg", "File:Ghana (orthographic projection).svg"),
    ("Morocco", r"\b(?:Morocco|Moroccan|Rabat)\b", "File:Flag of Morocco.svg", "File:Morocco (orthographic projection).svg"),
    ("Algeria", r"\b(?:Algeria|Algerian|Algiers)\b", "File:Flag of Algeria.svg", "File:Algeria (orthographic projection).svg"),
    ("Greece", r"\b(?:Greece|Greek|Athens)\b", "File:Flag of Greece.svg", "File:Greece in its region.svg"),
    ("Cyprus", r"\b(?:Cyprus|Cypriot|Nicosia)\b", "File:Flag of Cyprus.svg", "File:Cyprus (orthographic projection).svg"),
    ("Romania", r"\b(?:Romania|Romanian|Bucharest)\b", "File:Flag of Romania.svg", "File:Romania (orthographic projection).svg"),
    ("Hungary", r"\b(?:Hungary|Hungarian|Budapest)\b", "File:Flag of Hungary.svg", "File:Hungary in its region.svg"),
    ("Austria", r"\b(?:Austria|Austrian|Vienna)\b", "File:Flag of Austria.svg", "File:Austria (orthographic projection).svg"),
    ("Ireland", r"\b(?:Ireland|Irish|Dublin)\b", "File:Flag of Ireland.svg", "File:Ireland in its region.svg"),
    ("Portugal", r"\b(?:Portugal|Portuguese|Lisbon)\b", "File:Flag of Portugal.svg", "File:Portugal (orthographic projection).svg"),
    ("New Zealand", r"\b(?:New Zealand|Wellington)\b", "File:Flag of New Zealand.svg", "File:New Zealand (orthographic projection).svg"),
    ("Chile", r"\b(?:Chile|Chilean|Santiago)\b", "File:Flag of Chile.svg", "File:Chile (orthographic projection).svg"),
    ("Peru", r"\b(?:Peru|Peruvian|Lima)\b", "File:Flag of Peru.svg", "File:Peru (orthographic projection).svg"),
    ("Bangladesh", r"\b(?:Bangladesh|Bangladeshi|Dhaka)\b", "File:Flag of Bangladesh.svg", "File:Bangladesh in its region.svg"),
    ("Myanmar", r"\b(?:Myanmar|Burmese|Yangon)\b", "File:Flag of Myanmar.svg", "File:Myanmar (orthographic projection).svg"),
    ("Malaysia", r"\b(?:Malaysia|Malaysian|Kuala Lumpur)\b", "File:Flag of Malaysia.svg", "File:Malaysia (orthographic projection).svg"),
    # owner, 2026-12-04 (library expansion): more of the countries the news names. Each file read live and looked at (review sheet); flags
    # public domain, maps CC BY / BY-SA. No map where Commons' only one is GFDL (Nepal) or missing (Moldova): the flag only. The US still
    # has no map ("US" names the actor in most strike stories).
    ("Belgium", r"\b(?:Belgium|Belgian|Belgians|Antwerp)\b", "File:Flag of Belgium.svg", "File:EU-Belgium.svg"),
    ("Czech Republic", r"\b(?:Czech Republic|Czechia|Czech|Prague)\b", "File:Flag of the Czech Republic.svg", "File:EU-Czech Republic.svg"),
    ("Lithuania", r"\b(?:Lithuania|Lithuanian|Vilnius)\b", "File:Flag of Lithuania.svg", "File:EU-Lithuania.svg"),
    ("Latvia", r"\b(?:Latvia|Latvian|Riga)\b", "File:Flag of Latvia.svg", "File:EU-Latvia.svg"),
    ("Estonia", r"\b(?:Estonia|Estonian|Tallinn)\b", "File:Flag of Estonia.svg", "File:EU-Estonia.svg"),
    ("Moldova", r"\b(?:Moldova|Moldovan|Chisinau|Transnistria)\b", "File:Flag of Moldova.svg", ""),
    ("Serbia", r"\b(?:Serbia|Serbian|Belgrade)\b", "File:Flag of Serbia.svg", "File:Serbia (orthographic projection).svg"),
    ("Croatia", r"\b(?:Croatia|Croatian|Zagreb)\b", "File:Flag of Croatia.svg", "File:EU-Croatia.svg"),
    ("Bulgaria", r"\b(?:Bulgaria|Bulgarian)\b", "File:Flag of Bulgaria.svg", "File:EU-Bulgaria.svg"),
    ("Slovakia", r"\b(?:Slovakia|Slovak|Bratislava)\b", "File:Flag of Slovakia.svg", "File:EU-Slovakia.svg"),
    ("Iceland", r"\b(?:Iceland|Icelandic|Reykjavik)\b", "File:Flag of Iceland.svg", "File:Iceland (orthographic projection).svg"),
    ("Somalia", r"\b(?:Somalia|Somali|Mogadishu|al-Shabaab)\b", "File:Flag of Somalia.svg", "File:Somalia (orthographic projection).svg"),
    ("DR Congo", r"\b(?:Democratic Republic of (?:the )?Congo|DR Congo|DRC|Kinshasa|Goma)\b", "File:Flag of the Democratic Republic of the Congo.svg",
     "File:Democratic Republic of the Congo (orthographic projection).svg"),
    ("Tunisia", r"\b(?:Tunisia|Tunisian|Tunis)\b", "File:Flag of Tunisia.svg", "File:Tunisia (orthographic projection).svg"),
    ("Sri Lanka", r"\b(?:Sri Lanka|Sri Lankan|Colombo)\b", "File:Flag of Sri Lanka.svg", "File:Sri Lanka (orthographic projection).svg"),
    ("Nepal", r"\b(?:Nepal|Nepalese|Nepali|Kathmandu)\b", "File:Flag of Nepal.svg", ""),
    ("Uzbekistan", r"\b(?:Uzbekistan|Uzbek|Tashkent)\b", "File:Flag of Uzbekistan.svg", "File:Uzbekistan (orthographic projection).svg"),
    ("Cambodia", r"\b(?:Cambodia|Cambodian|Phnom Penh)\b", "File:Flag of Cambodia.svg", "File:Cambodia (orthographic projection).svg"),
    ("Ecuador", r"\b(?:Ecuador|Ecuadorian|Quito)\b", "File:Flag of Ecuador.svg", "File:Ecuador (orthographic projection).svg"),
    ("Bolivia", r"\b(?:Bolivia|Bolivian|La Paz)\b", "File:Flag of Bolivia.svg", "File:Bolivia (orthographic projection).svg"),
    ("Uruguay", r"\b(?:Uruguay|Uruguayan|Montevideo)\b", "File:Flag of Uruguay.svg", "File:Uruguay (orthographic projection).svg"),
    ("Haiti", r"\b(?:Haiti|Haitian|Port-au-Prince)\b", "File:Flag of Haiti.svg", "File:Haiti (orthographic projection).svg"),
)

ORGS: tuple[Emblem, ...] = (
    Emblem("sec", "the SEC", "seal", r"\b(?:SEC|Securities and Exchange Commission)\b", "File:Seal of the United States Securities and Exchange Commission.svg"),
    Emblem("fed", "the Federal Reserve", "seal", r"\b(?:Federal Reserve|Fed|FOMC)\b", "File:Seal of the United States Federal Reserve System.svg"),
    Emblem("cftc", "the CFTC", "seal", r"\b(?:CFTC|Commodity Futures Trading Commission)\b", "File:US-CFTC-Seal.svg"),
    Emblem("occ", "the OCC", "seal", r"\b(?:OCC|Comptroller of the Currency)\b", "File:Seal of the Office of the Comptroller of the Currency.svg"),
    Emblem("treasury", "the US Treasury", "seal", r"\b(?:Treasury Department|Treasury Secretary|Treasury sanctions?|Department of the Treasury|OFAC)\b",
           "File:Seal of the United States Department of the Treasury.svg"),
    Emblem("doj", "the Justice Department", "seal", r"\b(?:DOJ|Justice Department|Department of Justice|federal prosecutors?)\b",
           "File:Seal of the United States Department of Justice.svg"),
    Emblem("fbi", "the FBI", "seal", r"\bFBI\b", "File:Seal of the Federal Bureau of Investigation.svg"),
    Emblem("faa", "the FAA", "seal", r"\b(?:FAA|Federal Aviation Administration)\b", "File:Seal of the United States Federal Aviation Administration.svg"),
    Emblem("pentagon", "the Pentagon", "seal", r"\b(?:Pentagon|Defense Department|Department of Defense|Department of War|War Department)\b",
           "File:United States Department of Defense Seal.svg"),
    Emblem("white_house", "the White House", "seal", r"\b(?:White House|Oval Office)\b", "File:Seal of the President of the United States.svg"),
    Emblem("senate", "the Senate", "seal", r"\b(?:Senate|Senators?|senators)\b", "File:Seal of the United States Senate.svg"),
    Emblem("house", "the House", "seal", r"\b(?:House of Representatives|House Republicans|House Democrats|House Speaker|the House)\b",
           "File:Seal of the United States House of Representatives.svg"),
    Emblem("congress", "Congress", "seal", r"\b(?:Congress|congressional|lawmakers)\b", "File:Seal of the United States Congress.svg"),
    Emblem("irs", "the IRS", "seal", r"\b(?:IRS|Internal Revenue Service)\b", "File:Seal of the United States Internal Revenue Service.svg"),
    Emblem("ecb", "the ECB", "logo", r"\b(?:ECB|European Central Bank|Lagarde)\b", "File:Logo European Central Bank.svg"),
    Emblem("un", "the United Nations", "flag", r"\b(?:United Nations|UN|U\.N\.)\b", "File:Flag of the United Nations.svg"),
    Emblem("nato", "NATO", "flag", r"\bNATO\b", "File:Flag of NATO.svg"),
    Emblem("opec", "OPEC", "flag", r"\bOPEC\+?", "File:Flag of OPEC.svg"),
    Emblem("eu", "the European Union", "flag", r"\b(?:European Union|EU|European Commission|Brussels)\b", "File:Flag of Europe.svg"),
    # owner, 2026-12-04 (library expansion): each file read live and looked at. Not here, because Commons marks every candidate file
    # {{trademarked}} and photos.verify_licence refuses that: the Department of Commerce's seal, FINRA, the World Bank, the BIS, the Swiss
    # National Bank, the Bank of Japan; none on Commons at all for the People's Bank of China
    Emblem("fdic", "the FDIC", "seal", r"\b(?:FDIC|Federal Deposit Insurance Corporation)\b",
           "File:Seal of the United States Federal Deposit Insurance Corporation.svg"),
    Emblem("scotus", "the US Supreme Court", "seal", r"\b(?:U\.?S\.? Supreme Court|SCOTUS|Supreme Court of the United States)\b|"
           r"(?<!['’]s )(?<!Indian )(?<!Brazilian )(?<!Israeli )(?<!Pakistani )(?<!UK )(?<!British )(?<!Korean )(?<!Mexican )(?<!Canadian )"
           r"(?<!German )(?<!Spanish )(?<!Philippine )(?<!Kenyan )(?<!Venezuelan )(?<!state )(?<!State )\bSupreme Court\b(?! of (?!the United States))",
           "File:Seal of the United States Supreme Court.svg"),
    Emblem("ftc", "the FTC", "seal", r"\b(?:FTC|Federal Trade Commission)\b", "File:Seal of the United States Federal Trade Commission.svg"),
    Emblem("cfpb", "the CFPB", "seal", r"\b(?:CFPB|Consumer Financial Protection Bureau)\b", "File:Seal of the Consumer Financial Protection Bureau.svg"),
    Emblem("state_dept", "the State Department", "seal", r"\b(?:State Department|Department of State)\b", "File:Seal of the United States Department of State.svg"),
    Emblem("doe", "the Energy Department", "seal", r"\b(?:Energy Department|Department of Energy|Energy Secretary)\b",
           "File:Seal of the United States Department of Energy.svg"),
    Emblem("imf", "the IMF", "seal", r"\b(?:IMF|International Monetary Fund)\b", "File:IMF-Seal ENG RGB.svg"),
    Emblem("boe", "the Bank of England", "logo", r"\b(?:Bank of England|BoE|BOE)\b", "File:Bank of England letters.svg"),
    Emblem("rbi", "the Reserve Bank of India", "seal", r"\b(?:RBI|Reserve Bank of India)\b", "File:Seal of the Reserve Bank of India.svg"),
    Emblem("sama", "the Saudi Central Bank", "logo", r"\b(?:Saudi Central Bank|SAMA|Saudi Arabian Monetary Authority)\b",
           "File:Logo Saudi Arabian Monetary Authority.svg"),
)

LOGOS: tuple[Emblem, ...] = (
    Emblem("binance", "Binance", "logo", r"\bBinance\b", "File:Binance logo.svg"),
    Emblem("coinbase", "Coinbase", "logo", r"\bCoinbase\b", "File:Coinbase.png"),
    Emblem("okx", "OKX", "logo", r"\bOKX\b", "File:OKX logo.png"),
    Emblem("ripple", "Ripple", "logo", r"\bRipple\b", "File:Ripple-logo.svg"),
    Emblem("robinhood", "Robinhood", "logo", r"\bRobinhood\b", "File:Robinhood Logo.png"),
    Emblem("amazon", "Amazon", "logo", r"\b(?:Amazon|AWS)\b(?! rainforest| River| basin)", "File:Amazon.com Logo.png"),
    Emblem("anthropic", "Anthropic", "logo", r"\bAnthropic\b", "File:Anthropic logo.svg"),
    Emblem("solana", "Solana", "logo", r"\bSolana\b", "File:Solana-sol-logo-horizontal-2025.svg"),
    Emblem("kalshi", "Kalshi", "logo", r"\bKalshi\b", "File:Kalshi-logo-2026.svg"),
    Emblem("xai", "xAI", "logo", r"\b(?:xAI|Grok)\b", "File:XAI Logo.svg"),
    Emblem("hyperliquid", "Hyperliquid", "logo", r"\bHyperliquid\b", "File:Hyperliquid Logo.png"),
    Emblem("chainlink", "Chainlink", "logo", r"\bChainlink\b", "File:Chainlink logo - Black.svg"),
    Emblem("tether", "Tether", "logo", r"\b(?:Tether|USDT)\b", "File:USDT Logo.png"),
    # owner, 2026-12-04 (library expansion): only these passed. Almost every company logo on Commons (Berkshire Hathaway, BlackRock,
    # Goldman Sachs, Morgan Stanley, Citi, Bank of America, Microsoft, Apple, Nvidia, Tesla, Meta, Google, Citadel, Bridgewater, Vanguard,
    # Visa, Mastercard, PayPal, Deutsche Bank, HSBC, UBS, Toyota, TSMC, Samsung, Intel, AMD, Ethereum...) is marked {{trademarked}},
    # which photos.verify_licence refuses; files that only escaped that mark by being re-uploaded under someone's "own work" licence are
    # not taken either. A company the photo library has (Apple, Microsoft, Nvidia, Tesla, Meta, Google, JPMorgan...) shows its own sign.
    Emblem("openai", "OpenAI", "logo", r"\b(?:OpenAI|ChatGPT)\b", "File:OpenAI.png"),
    Emblem("jpmorgan", "JPMorgan Chase", "logo", r"\b(?:JPMorgan(?:Chase)?|JP ?Morgan|J\.P\. Morgan)\b", "File:Jp morgan logo.jpg"),
    Emblem("bybit", "Bybit", "logo", r"\bBybit\b", "File:Bybit-logo (cropped).png"),
    Emblem("aramco", "Saudi Aramco", "logo", r"\b(?:Saudi Aramco|Aramco)\b", "File:Saudi aramco logo.svg"),
)

# owner, 2026-12-04: "Use a relevant company logo when a person's photo is unavailable." The person (a photography.PEOPLE key) -> the
# company or institution they lead: its photograph from the photo library when it has one (a company's own sign, a central bank's
# building), else its logo, seal or flag here (clean.picture). A person missing here has no picture that honestly stands for them (Ken
# Griffin's Citadel, Ray Dalio's Bridgewater, Cathie Wood's ARK, Larry Fink's BlackRock: no logo passes the licence check). Heads of
# state are not here: a story about a leader without their photo is a story about their country's politics, which the search and the
# flag after it already serve.
PERSON_ORG: dict[str, str] = {
    "buffett": "berkshire", "powell": "fed", "warsh": "fed", "yellen": "treasury", "bessent": "treasury", "lagarde": "ecb", "ueda": "boj",
    "bailey": "boe", "dimon": "jpmorgan", "cook": "apple", "nadella": "microsoft", "zuckerberg": "meta", "pichai": "google",
    "armstrong": "coinbase", "buterin": "ether", "musk": "tesla", "jensen_huang": "nvidia", "altman": "openai", "amodei": "anthropic",
    "cz": "binance",
}

FLAGS = tuple(Emblem(f"flag:{n}", n, "flag", p, f) for n, p, f, _ in COUNTRIES if f)
MAPS = tuple(Emblem(f"map:{n}", n, "map", p, m) for n, p, _, m in COUNTRIES if m)
# "strikes down" is a court ruling, not an attack (2026-12-04: "Supreme Court strikes down Trump tariffs" found no map and no seal)
HARM = re.compile(r"\b(?:attacks?|attacked|strikes?(?! down)|struck(?! down)|drones?|missiles?|shelling|bomb\w*|kill\w*|dead|deaths?|died|wounded|"
                  r"capsiz\w*|sinks?|sank|shipwreck|earthquake|quake|flood\w*|wildfire|landslide|explosion|blast|crash(?:es|ed)?\s+(?:in|near|off)|"
                  r"invasion|invade\w*|offensive|airstrikes?|raids?|targets?|targeted|pounds?|pounded|shelled)\b", re.I)
PLACE = re.compile(r"\b(?:in|on|across|off|near|over|into|at|inside)\s+(?:the\s+)?(?:coast\s+of\s+)?$")
# right after a country's name: it is the one acting ("Russia strikes", "Ukraine's drone attack", "Iranian missiles", "Israel launches")
ACTOR = re.compile(r"^(?:'s|’s)?\s*(?:[\w-]+\s+){0,2}?(?:attacks?|attacked|strikes?|struck|drones?|missiles?|shell\w*|bomb\w*|launch\w*|fires?|fired|"
                   r"pounds?|pounded|hits?|targets?|targeted|raids?|airstrikes?|forces|troops|army|military|navy|offensive|invades?|invaded|"
                   r"kills?|killed|shoots? down|shot down|downs?|downed)\b", re.I)  # replay 12-04: "Russia kills Ukrainian civilians" showed Russia
_cache: dict[str, tuple[float, Any]] = {}


def _first(text: str, emblems: tuple[Emblem, ...]) -> tuple[Emblem, int] | None:
    best = None
    for e in emblems:
        m = e.rx().search(text or "")
        if m and (best is None or m.start() < best[1]):
            best = (e, m.start())
    return best


def _where(text: str) -> Emblem | None:
    """The country where a war, strike or disaster happened: the one named after "in", "off", "near"... else the first named."""
    # owner QA 2026-12-04: "pilots killed in Ukraine's drone attack on the port of Ust-Luga" got a map of Ukraine. A country named right
    # before the harm ("Ukraine's drone attack", "Russian strikes", "Iran launches drones") is the one acting, never where it happened.
    # Where only the attacker is named, there is no map (better none than the wrong country).
    places = []
    for e in MAPS:
        for m in e.rx().finditer(text or ""):
            acting = bool(ACTOR.match(text[m.end():m.end() + 40]))
            places.append((2 if acting else 0 if PLACE.search(text[:m.start()][-30:]) else 1, m.start(), e))
    targets = [p for p in places if p[0] < 2]
    if not targets:
        return None
    return min(targets, key=lambda x: (x[0], x[1]))[2]


def choose(headline: str, summary: str = "", *, event_class: str = "", logo_first: str = "") -> Emblem | None:
    """The emblem for a story, or None. A war, strike or disaster: the map of where it happened. Otherwise whatever the headline names
    first: an agency's seal, a company's logo, or a country's flag (the summary is read only when the headline names none).
    logo_first: a library subject the story is about (a company shown elsewhere by its chief's portrait): its logo, if we have one; or a
    PERSON_ORG key (a logo, a seal or a flag)."""
    if logo_first:
        hit = next((e for e in (*LOGOS, *ORGS, *FLAGS) if e.key == logo_first), None)
        if hit is not None:
            return hit
    for n, text in enumerate((headline or "", summary or "")):
        if not text.strip():
            continue
        if n == 1 and event_class not in ("conflict", "disaster"):  # replay 12-04: Norse Atlantic got Iran's flag from "the war in Iran"
            found = [x for x in (_first(text, ORGS), _first(text, LOGOS)) if x]
            return min(found, key=lambda x: x[1])[0] if found else None
        if sum(c.isupper() for c in text) > 0.6 * sum(c.isalpha() for c in text):  # a shouted headline: names in their usual case
            text = " ".join(w if len(w) <= 4 and w.isalpha() else w.capitalize() for w in text.split())
        if event_class in ("conflict", "disaster") or HARM.search(text):
            got = _where(text)
            if got is not None:
                return got
            continue
        found = [x for x in (_first(text, ORGS), _first(text, LOGOS), _first(text, FLAGS)) if x]
        if found:
            return min(found, key=lambda x: x[1])[0]
    return None


async def _record(client: Any, e: Emblem) -> Any:
    from app.newsdesk import photos

    hit = _cache.get(e.file)
    if hit and time.time() - hit[0] < EMBLEM_TTL:
        return hit[1]
    r = await client.get(photos.COMMONS, params={"action": "query", "format": "json", "titles": e.file, "prop": "imageinfo",
                                                 "iiprop": "url|size|extmetadata|mime", "iiurlwidth": "1600"}, headers=photos.UA, timeout=photos.TIMEOUT)
    r.raise_for_status()
    page = next(iter(((r.json().get("query") or {}).get("pages") or {}).values()), None)
    rec = photos.record_from_commons(page, query=f"emblem:{e.key}") if page and "missing" not in page else None
    if rec is not None and (why := photos.verify_licence(rec)):
        logger.warning("emblems: %s refused: %s", e.file, why)
        rec = None
    _cache[e.file] = (time.time(), rec)
    return rec


def credit_of(e: Emblem, rec: Any) -> str:
    """The record's own credit, labelled by what the picture is ("Map: NordNordWest / Wikimedia Commons (CC BY-SA 3.0)")."""
    lic = str(getattr(rec, "licence", "") or "")
    if re.search(r"public domain|\bPD\b|CC0", lic, re.I):  # nothing to attribute: where it is from, plainly
        return f"{KIND_LABEL[e.kind]}: Wikimedia Commons ({'public domain' if 'CC0' not in lic else 'CC0'})"
    raw = re.sub(r"^\s*(?:Photo|Image)\s*:\s*", "", str(getattr(rec, "credit", "") or ""))
    return f"{KIND_LABEL[e.kind]}: {raw or ('Wikimedia Commons (' + lic + ')')}"


def compose(img: Image.Image, e: Emblem, credit: str, platform: str) -> Image.Image:
    """The emblem whole, centred on a plain background in the platform's frame: a flag fills most of a dark frame; a map, seal or logo
    sits on its own background colour (white for most), with generous space around it."""
    from app.newsdesk import clean, photography

    fw, fh = photography.FRAMES["x" if platform == "x" else "telegram"]
    rgba = img.convert("RGBA")
    if e.kind == "flag":
        bg = (17, 19, 23)
        scale = 0.86
    else:
        corner = rgba.getpixel((2, 2))
        bg = corner[:3] if corner[3] > 200 else (246, 246, 244)
        if e.kind == "logo" and corner[3] <= 200:  # a light logo (Binance's yellow) on dark, a dark one on light
            px = [p for p in rgba.resize((64, 64)).getdata() if p[3] > 128]
            if px and sum(0.299 * p[0] + 0.587 * p[1] + 0.114 * p[2] for p in px) / len(px) > 150:
                bg = (17, 19, 23)
        scale = 0.80 if e.kind == "map" else 0.62
    canvas = Image.new("RGBA", (fw, fh), (*bg, 255))
    w, h = rgba.size
    k = min(fw * scale / w, fh * scale / h)
    piece = rgba.resize((max(1, round(w * k)), max(1, round(h * k))), Image.LANCZOS)
    canvas.alpha_composite(piece, ((fw - piece.width) // 2, (fh - piece.height) // 2 - (12 if e.kind != "flag" else 0)))
    out = canvas.convert("RGB")
    clean._small(out, credit, "left")
    return out


async def picture(e: Emblem, platform: str = "telegram", *, transport: Any = None) -> tuple[bytes, dict[str, Any]] | None:
    """The emblem as the post's picture (PNG) and its record, or None when Commons can't be read or the licence no longer passes."""
    import httpx

    from app.newsdesk import photos

    try:
        async with httpx.AsyncClient(transport=transport, follow_redirects=True) as client:
            rec = await _record(client, e)
            if rec is None:
                return None
            r = await client.get(rec.url, headers=photos.UA, timeout=30)
            r.raise_for_status()
            img = Image.open(io.BytesIO(r.content))
            img.load()
    except Exception as ex:  # noqa: BLE001 - no emblem: the caller holds the story
        logger.info("emblems: %s unavailable (%s)", e.key, type(ex).__name__)
        return None
    credit = credit_of(e, rec)
    out = compose(img, e, credit, platform)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    meta = rec.to_meta() if hasattr(rec, "to_meta") else {}
    return buf.getvalue(), {"kind": "photo", "layout": "emblem", "emblem": e.kind, "emblem_key": e.key, "subject": e.name, "url": rec.url,
                            "page": getattr(rec, "page", ""), "title": e.file, "licence": getattr(rec, "licence", ""), "credit": credit,
                            "credit_line": credit, "photo": meta, "frame": list(out.size), "library": f"emblem:{e.key}",  # an editor-approved library file
                            "editor": {"ok": True, "depiction": "emblem", "role": "subject", "subject": e.name,
                                       "why": f"the {KIND_LABEL[e.kind].lower()} of {e.name}"}}
