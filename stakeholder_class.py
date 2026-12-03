"""
stakeholder_class.py
────────────────────
What kind of stakeholder an organisation is, judged from its website:

    Value chain business  makes, trades, sells, repairs, collects or recycles
                          textile products
    Facilitator           supports the sector without being in the chain:
                          trade associations, research and education, networks
                          and platforms, NGOs, museums, consultancies, funds
    Governmental          municipalities, provinces, ministries, water boards,
                          their agencies, and the EU institutions

Rules, not a trained model: each class has words that count for it, a word in
the site's name or description counts extra, and the class with the most points
wins if it is ahead by enough. Otherwise the answer is None ("cannot tell"),
which is also the answer for a business that has nothing to do with textile.
"""

from __future__ import annotations

import re

BUSINESS = 'Value chain business'
FACILITATOR = 'Facilitator'
GOVERNMENTAL = 'Governmental'

# Domains only public bodies can have
_GOVERNMENT_HOST = re.compile(
    r'(^|\.)(overheid\.nl|rijksoverheid\.nl|europa\.eu|vlaanderen\.be|belgium\.be|fgov\.be|bund\.de'
    r'|gov|gov\.[a-z]{2}|gouv\.[a-z]{2}|gob\.[a-z]{2})$')
_EDUCATION_HOST = re.compile(r'(^|\.)(edu|edu\.[a-z]{2}|ac\.[a-z]{2})$')

# (pattern, points). Dutch compounds and plurals are covered by open endings.
_SIGNALS = {
    GOVERNMENTAL: [
        (r'gemeenteraad\w*|raadsvergadering\w*|city council|municipal council', 4),
        (r'burgemeester|wethouders?|college van b&w|gedeputeerde staten|provinciale staten', 4),
        (r'paspoort\w*|rijbewij\w+|identiteitskaart\w*|uittreksel brp|burgerzaken', 3),
        (r'omgevingsvergunning\w*|bestemmingsplan\w*|omgevingsplan|omgevingsvisie', 2),
        (r'gemeentelijke belasting\w*|waterschapsbelasting\w*', 3),
        (r'rijksoverheid|rijksdienst\w*|zelfstandig bestuursorgaan', 3),
        (r'ministerie\w*|ministry of|ministers?|staatssecretaris\w*', 2),
        (r'toezichthouder|wettelijke taken?|wet open overheid|woo-verzoek\w*|bekendmakingen', 3),
        (r'gemeente|municipality|provincie|waterschap|government|regering|overheid', 1),
        (r'european commission|europese commissie|european union institutions', 3),
    ],
    FACILITATOR: [
        (r'branche-?(?:vereniging|organisatie)\w*|trade association|industry association', 5),
        (r'hogescho\w+|universit\w+|university|lectora\w+|faculteit\w*|faculty', 4),
        (r'opleiding\w*|studenten|students|bachelor\w*|masteropleiding\w*|mbo|hbo|curriculum', 2),
        (r'museum\w*|musea|tentoonstelling\w*|exhibitions?|biennale|festival\w*', 3),
        (r'onderzoek(?:ers?|sprojecten|sprogramma\w*|sinstitu\w+)|researchers?|research (?:projects?|institutes?|programmes?)|knowledge (?:centre|institute)|kennis(?:centrum|instituut|instelling\w*|deling)', 3),
        (r'stichting|foundation|non-?profit|not-for-profit|ngo|anbi|charity', 2),
        (r'onze leden|ledenvoordeel|lid worden|word lid|lidmaatschap\w*|our members|become a member|membership', 3),
        (r'academ(?:ie|y)|innovators?|innovation (?:platform|programmes?|programs?)|pilots?|pilotproject\w*', 2),
        (r'ecosyste(?:em|m)|samenwerkingsverband\w*|partnerships?|convenant|green deal|regio deal', 1),
        (r'netwerk\w*|network|platform|cluster|consortium|community|coalition|coalitie', 1),
        (r'incubator|accelerator|ontwikkelingsmaatschappij|subsidie\w*|funding|investeringsfonds\w*|programma|programme', 1),
        (r'consultancy|consultants?|adviesbureau|impact assessment|life cycle assessment|lca', 2),
        (r'systems? change|transitie|policy makers|beleidsmakers|advocacy|lobby|belangenbehartig\w+|campaigns?', 2),
        (r'workshops?|webinars?|masterclass\w*|kennisbank|evenementen|events?', 1),
    ],
    BUSINESS: [
        (r'winkel(?:wagen|mand)\w*|shopping (?:cart|bag)|add to cart|in winkelwagen|checkout|afrekenen', 4),
        (r'gratis verzending|verzendkosten|free shipping|retourneren|retourbeleid|returns?|levertijd\w*', 2),
        (r'webshop|webwinkel|online shop|shop now|shop nu|bestellen|bestel', 2),
        (r'fabrikant\w*|producent\w*|manufacturers?|weverij|spinnerij|ververij|breierij|confectie\w*|naaiatelier|atelier', 3),
        (r'groothandel\w*|wholesalers?|wholesale|importeur\w*|dealers?|distributeur\w*|verkooppunten', 3),
        (r'assortiment|collectie\w*|collections?|producten|our products|onze producten', 2),
        (r'offerte\w*|maatwerk|op maat|request a quote|custom made|private label|minimum order', 2),
        (r'b\.?v\.?|gmbh|ltd', 1),
        (r'onze klanten|our customers|klantenservice|customer service|showroom|openingstijden', 1),
        (r'textielrecycling|textile recycling|textielsorte\w+|kledinginzameling|sorting (?:plant|centre)', 3),
    ],
}
_COMPILED = {label: [(re.compile(rf'(?<!\w)(?:{p})(?!\w)'), w) for p, w in signals]
             for label, signals in _SIGNALS.items()}
_TEXTILE_POINTS = {'yes': 5, 'adjacent': 3}
PROMINENT = 4               # points for a word in the name or description
MIN_POINTS = 6              # below this there is too little to go on
MIN_LEAD = 1.15             # the winner needs this much more than the next


def _points(label: str, body: str, prominent: str) -> float:
    total = 0.0
    for pattern, weight in _COMPILED[label]:
        n = len(pattern.findall(body))
        if n:
            # Repeating a word helps a little, it never decides
            total += weight * (1 if n == 1 else 1.5 if n <= 4 else 2)
        if pattern.search(prominent):
            total += PROMINENT if weight > 1 else PROMINENT / 2
    return total


def scores(text: str, name: str = '', description: str = '', host: str = '',
           textile: str = 'unknown') -> dict[str, float]:
    """Points per class."""
    body, prominent = (text or '').lower(), f'{name} {description}'.lower()
    out = {label: _points(label, body, prominent) for label in _COMPILED}
    if _EDUCATION_HOST.search(host):
        out[FACILITATOR] += 15
    out[BUSINESS] += _TEXTILE_POINTS.get(textile, 0)
    return out


def classify(text: str, name: str = '', description: str = '', host: str = '',
             textile: str = 'unknown') -> str | None:
    """One of the three classes, or None when the website does not tell.
    `textile` is the scraper's verdict: yes, adjacent, no or unknown."""
    if _GOVERNMENT_HOST.search(host):
        return GOVERNMENTAL
    ranked = sorted(scores(text, name, description, host, textile).items(), key=lambda s: -s[1])
    (label, best), (_, second) = ranked[:2]
    if best < MIN_POINTS or best < second * MIN_LEAD:
        return None
    if label == BUSINESS and textile not in _TEXTILE_POINTS:
        return None             # a business, but not in the textile value chain
    return label
