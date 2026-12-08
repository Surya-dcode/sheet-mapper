"""Header normalization: 'Cust Nm' -> 'customer name', 'PHONE#' -> 'phone number'.

Bracketed hints such as '(MM/DD)', '(m)' or '(USD)' are removed from the text and kept
as structured hints, because they describe the values, not the meaning of the column.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .values import UNITS

ABBREVIATIONS = {
    "cust": "customer",
    "cstmr": "customer",
    "nm": "name",
    "nme": "name",
    "no": "number",
    "num": "number",
    "nbr": "number",
    "nr": "number",
    "dt": "date",
    "addr": "address",
    "adr": "address",
    "ph": "phone",
    "tel": "telephone",
    "qty": "quantity",
    "amt": "amount",
    "desc": "description",
    "descr": "description",
    "crtd": "created",
    "actv": "active",
    "flg": "flag",
    "pct": "percent",
    "prc": "price",
    "ord": "order",
    "ln": "line",
    "wt": "weight",
    "len": "length",
    "lgth": "length",
    "co": "company",
    "fname": "first name",
    "lname": "last name",
    "eml": "email",
    "e-mail": "email",
    "mob": "mobile",
    "ref": "reference",
    "acct": "account",
    "dob": "date of birth",
    "zipcode": "zip code",
    "postcode": "postcode",
    "shipto": "ship to",
    "tot": "total",
    "stat": "status",
    "inv": "invoice",
    "cty": "city",
    "lvl": "level",
    "cd": "code",
    "disc": "discount",
    "ea": "each",
}

# Spelling variants folded to one form before matching.
FOLD = {"e mail": "email", "zip postal": "zip postal", "post code": "postcode"}

DATE_HINTS = {
    "mm/dd": "md",
    "mm/dd/yy": "md",
    "mm/dd/yyyy": "md",
    "dd/mm": "dm",
    "dd/mm/yy": "dm",
    "dd/mm/yyyy": "dm",
    "dd.mm.yyyy": "dm",
    "yyyy-mm-dd": "iso",
}
CURRENCY_HINTS = {"usd": "USD", "$": "USD", "eur": "EUR", "€": "EUR", "gbp": "GBP", "cad": "CAD"}
STOPWORDS = {"the", "of", "w", "with", "in"}


@dataclass
class Header:
    raw: str
    normalized: str
    tokens: list[str]
    unit: str | None = None
    date_order: str | None = None
    currency: str | None = None
    notes: list[str] = field(default_factory=list)


def _hint(text: str, header: Header) -> bool:
    """Read one bracketed hint into `header`. Returns True if it was a value hint."""
    t = text.strip().lower()
    if t in DATE_HINTS:
        header.date_order = DATE_HINTS[t]
        header.notes.append(f"header says dates are {text.strip()}")
        return True
    if t in CURRENCY_HINTS:
        header.currency = CURRENCY_HINTS[t]
        header.notes.append(f"header says currency is {header.currency}")
        return True
    if t in UNITS:
        header.unit = t
        header.notes.append(f"header says unit is {t}")
        return True
    return t in {"w/ ext", "w/ext", "with ext", "incl ext", "y/n", "yes/no", "%"}


def normalize_header(raw: str) -> Header:
    header = Header(raw=raw, normalized="", tokens=[])
    text = str(raw or "").strip()
    for inner in re.findall(r"[(\[]([^)\]]*)[)\]]", text):
        if _hint(inner, header):
            text = text.replace(f"({inner})", " ").replace(f"[{inner}]", " ")
    # trailing unit written without brackets: "Weight kg", "Length_m"
    m = re.search(r"[\s_\-]([A-Za-z]{1,3})\s*$", text)
    if m and m.group(1).lower() in {"kg", "lb", "lbs", "ft", "m", "cm", "mm", "in", "oz"}:
        candidate = m.group(1).lower()
        if candidate != "in" or len(text.split()) > 1:
            header.unit = candidate
            header.notes.append(f"header says unit is {candidate}")
            text = text[: m.start()]
    text = text.replace("#", " number ").replace("%", " percent ").replace("&", " and ")
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)  # camelCase
    text = text.lower()
    text = re.sub(r"\be[\s_-]?mail\b", "email", text)
    text = re.sub(r"[_/\\.\-:;,()\[\]?*$€£!]+", " ", text)
    text = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", text)  # addr2 -> addr 2
    tokens = []
    for tok in text.split():
        expanded = ABBREVIATIONS.get(tok, tok)
        tokens.extend(expanded.split())
    tokens = [t for t in tokens if t not in STOPWORDS]
    normalized = " ".join(tokens)
    normalized = FOLD.get(normalized, normalized)
    header.normalized = normalized
    header.tokens = normalized.split()
    return header
