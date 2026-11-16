"""
keyword_forms.py
────────────────
Fold the inflected forms of a keyword into one: 'recycle', 'recycled' and
'recycling' become 'recycle'; 'shoes' becomes 'shoe'; 'work shoes' becomes
'work shoe'. The dashboard shows a word once instead of three times, and a
filter on it finds every company that used any form.

Only inflections are folded (plural -s/-es/-ies, -ed, -ing), and only into a
form that the vocabulary itself contains: a base form is never made up. A
keyword whose forms do not otherwise occur is left exactly as it is.

KEEP_APART lists the words whose inflected form means something else ('goods'
is not 'good', 'clothing' is not 'clothe', 'marketing' is not 'market'). They
are neither folded nor folded into.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Iterable

KEEP_APART = {
    # plurals with a meaning of their own
    "goods", "glasses", "shorts", "news", "clothes", "jeans", "arts",
    "basics", "specials", "socials", "sales", "works", "states", "graphics",
    "customs", "means", "sports", "tights", "electronics", "cosmetics",
    "acoustics",
    # -ing words that name a product, a material or a trade
    "clothing", "bedding", "flooring", "covering", "coverings", "lining",
    "linings", "padding", "webbing", "netting", "stocking", "stockings",
    "packaging", "marketing", "building", "housing", "wedding", "living",
    "setting", "fitting", "fittings", "dressing", "holding", "sailing",
    "shipping", "trimming", "trimmings", "filling", "binding", "piping",
    "tufting", "carpeting", "painting", "paintings", "clipping", "drawing",
    "drawings", "evening", "morning", "during", "including", "according",
    "following", "pudding", "ceiling", "railing", "siding", "carding",
    "coating", "coatings", "matting", "banding", "roofing", "lettering",
    "lighting", "heating", "training", "engineering", "advertising",
    "catering", "camping", "fishing", "boxing", "banking", "landscaping",
    "leading", "shielding",
    # -ed words that are not the verb
    "united", "used", "based", "coated",
}


def _bases(word: str, plurals_only: bool = False) -> list[str]:
    """The forms `word` could be an inflection of, most likely first."""
    out = []
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        out.append(word[:-1])                         # shoes -> shoe
    if len(word) > 4 and word.endswith("ies"):
        out.append(word[:-3] + "y")                   # accessories -> accessory
    if len(word) > 4 and word.endswith("es"):
        out.append(word[:-2])                         # dresses -> dress
    if plurals_only:
        return out
    for suffix in ("ing", "ed"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            stem = word[:-len(suffix)]
            out += [stem + "e", stem]                 # recycling -> recycle, printed -> print
            if len(stem) > 2 and stem[-1] == stem[-2]:
                out.append(stem[:-1])                 # knitted -> knit
            if suffix == "ed" and stem.endswith("i"):
                out.append(stem[:-1] + "y")           # dyed is 'dye' + 'd'; supplied -> supply
    return out


def neutral_forms(counts: Counter) -> dict[str, str]:
    """{keyword: its neutral form} for every keyword in `counts` that has one
    other than itself. `counts` is how many companies use each keyword.

    Words are folded one at a time, so multi-word keywords fold too. The
    neutral form of a group is, of the keywords the vocabulary has: the fully
    folded one ('recycle', 'work shoe'); else the one with only its plurals
    folded ('sewing lesson', not 'sewing lessons'); else the most used. A
    made-up phrase like 'recycle polyester' is never shown.
    """
    words = {w for term in counts for w in term.split()}

    def fold(word: str, plurals_only: bool = False) -> str:
        if word in KEEP_APART:
            return word
        for base in _bases(word, plurals_only):
            if base in words and base not in KEEP_APART:
                return base
        return word

    def folded(term: str, plurals_only: bool = False) -> str:
        return " ".join(fold(w, plurals_only) for w in term.split())

    groups = defaultdict(list)
    for term in counts:
        groups[folded(term)].append(term)

    mapping = {}
    for key, members in groups.items():
        if len(members) < 2:
            continue
        singular = {folded(t, plurals_only=True) for t in members} & set(members)
        if key in counts:
            target = key
        elif singular:
            target = max(singular, key=lambda t: (counts[t], -len(t)))
        else:
            target = max(members, key=lambda t: (counts[t], -len(t)))
        for term in members:
            if term != target:
                mapping[term] = target
    return mapping


def apply(tags: Iterable[str], mapping: dict[str, str]) -> list[str]:
    """A company's keywords in their neutral forms, in order, each once."""
    out = []
    for tag in tags:
        tag = mapping.get(tag, tag)
        if tag not in out:
            out.append(tag)
    return out
