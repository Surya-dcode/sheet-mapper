"""Value parsers shared by type inference and transforms.

Every parser takes a raw cell string and returns a canonical value or raises ValueError
with a short reason. Empty cells are handled by the caller.
"""

from __future__ import annotations

import re
from datetime import date, datetime

DATE_FORMATS = [
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%d/%m/%Y",
    "%d.%m.%Y",
    "%m/%d/%y",
    "%d/%m/%y",
    "%m-%d-%Y",
    "%d-%m-%Y",
    "%Y/%m/%d",
    "%d-%b-%Y",
    "%d %b %Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%d-%b-%y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%m/%d/%Y %H:%M",
    "%m/%d/%Y %I:%M %p",
    "%d.%m.%Y %H:%M",
]

# Pairs of formats that read the same strings with day and month swapped.
DAY_MONTH_SWAPS = {
    "%m/%d/%Y": "%d/%m/%Y",
    "%d/%m/%Y": "%m/%d/%Y",
    "%m/%d/%y": "%d/%m/%y",
    "%d/%m/%y": "%m/%d/%y",
    "%m-%d-%Y": "%d-%m-%Y",
    "%d-%m-%Y": "%m-%d-%Y",
}

TRUE_WORDS = {"yes", "y", "true", "t", "1", "x", "ja", "si", "on", "active", "✓"}
FALSE_WORDS = {"no", "n", "false", "f", "0", "nein", "off", "inactive", "-"}

CURRENCY_SIGNS = {"$": "USD", "US$": "USD", "€": "EUR", "£": "GBP", "C$": "CAD"}
CURRENCY_CODES = {"USD", "EUR", "GBP", "CAD"}

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
EXT_RE = re.compile(r"\s*(?:ext\.?|extension|x|#)\s*(\d{1,6})\s*$", re.IGNORECASE)
PHONE_CHARS_RE = re.compile(r"^[\d\s().+\-/]+$")
CSZ_RE = re.compile(
    r"^\s*([A-Za-z][A-Za-z .'\-]*?)\s*,\s*([A-Za-z][A-Za-z.]*)\.?\s+(\d{5}(?:-\d{4})?)\s*$"
)
ZIP_RE = re.compile(r"^\d{5}(-\d{4})?$")

# unit -> (dimension, factor to the canonical unit of that dimension)
UNITS = {
    "ft": ("length", 1.0),
    "feet": ("length", 1.0),
    "foot": ("length", 1.0),
    "'": ("length", 1.0),
    "in": ("length", 1 / 12),
    "inch": ("length", 1 / 12),
    "inches": ("length", 1 / 12),
    '"': ("length", 1 / 12),
    "m": ("length", 3.28084),
    "meter": ("length", 3.28084),
    "meters": ("length", 3.28084),
    "cm": ("length", 0.0328084),
    "mm": ("length", 0.00328084),
    "lb": ("weight", 1.0),
    "lbs": ("weight", 1.0),
    "pound": ("weight", 1.0),
    "pounds": ("weight", 1.0),
    "oz": ("weight", 1 / 16),
    "kg": ("weight", 2.20462),
    "g": ("weight", 0.00220462),
}
CANONICAL_UNIT = {"length": "ft", "weight": "lb"}
UNIT_VALUE_RE = re.compile(r"^\s*(-?\d+(?:[.,]\d+)?)\s*([A-Za-z'\"]+)\.?\s*$")


def parse_date(raw: str, fmt: str) -> str:
    text = raw.strip()
    try:
        return datetime.strptime(text, fmt).date().isoformat()
    except ValueError:
        raise ValueError(f"{raw!r} does not match date format {fmt}") from None


def date_matches(raw: str, fmt: str) -> date | None:
    try:
        return datetime.strptime(raw.strip(), fmt).date()
    except ValueError:
        return None


def _strip_money(raw: str) -> tuple[str, str | None, bool]:
    """Remove currency markers and sign wrappers. Returns (text, currency, negative)."""
    text = raw.strip()
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1].strip()
    if text.endswith("-") and not text.startswith("-"):
        negative, text = True, text[:-1].strip()
    if text.startswith("-"):
        negative, text = True, text[1:].strip()
    currency = None
    for sign in sorted(CURRENCY_SIGNS, key=len, reverse=True):
        if text.startswith(sign) or text.endswith(sign):
            currency = CURRENCY_SIGNS[sign]
            text = text.replace(sign, "").strip()
            break
    parts = text.split()
    if len(parts) == 2 and parts[0].upper() in CURRENCY_CODES:
        currency, text = parts[0].upper(), parts[1]
    elif len(parts) == 2 and parts[1].upper() in CURRENCY_CODES:
        currency, text = parts[1].upper(), parts[0]
    if text.startswith("-"):
        negative, text = True, text[1:].strip()
    return text, currency, negative


def decimal_vote(raw: str) -> str | None:
    """Which decimal separator one value implies: '.', ',' or None when ambiguous."""
    text, _, _ = _strip_money(raw)
    text = text.rstrip("%").replace(" ", "").replace("\u00a0", "")
    if "." in text and "," in text:
        return "." if text.rfind(".") > text.rfind(",") else ","
    for sep, other in ((",", "."), (".", ",")):
        if sep in text:
            head, _, tail = text.rpartition(sep)
            if text.count(sep) > 1:
                return other  # repeated separator can only be grouping
            if len(tail) == 3 and head.lstrip("-").isdigit() and len(head) <= 3:
                return None  # "1,234" or "1.234": cannot tell
            return sep
    return None


def parse_number(raw: str, decimal: str = ".") -> float:
    text, _, negative = _strip_money(raw)
    text = text.rstrip("%").strip().replace(" ", "").replace("\u00a0", "").replace("'", "")
    group = "," if decimal == "." else "."
    text = text.replace(group, "").replace(decimal, ".")
    if not re.fullmatch(r"\d+(\.\d+)?|\.\d+", text):
        raise ValueError(f"{raw!r} is not a number (decimal separator {decimal!r})")
    value = float(text)
    return -value if negative else value


def money_currency(raw: str) -> str | None:
    return _strip_money(raw)[1]


def parse_integer(raw: str, decimal: str = ".") -> int:
    value = parse_number(raw, decimal)
    if value != int(value):
        raise ValueError(f"{raw!r} is not a whole number")
    return int(value)


def parse_percent(raw: str, decimal: str = ".") -> float:
    text = raw.strip()
    had_sign = text.endswith("%")
    value = parse_number(text, decimal)
    if not had_sign and 0 < value < 1 and "." in text.replace(",", "."):
        value *= 100  # 0.15 written as a fraction
    return round(value, 4)


def parse_bool(raw: str) -> bool:
    word = raw.strip().lower()
    if word in TRUE_WORDS:
        return True
    if word in FALSE_WORDS:
        return False
    raise ValueError(f"{raw!r} is not a yes/no value")


def parse_phone(raw: str, default_country: str = "1") -> str:
    text = raw.strip()
    ext = None
    m = EXT_RE.search(text)
    if m and len(re.sub(r"\D", "", text[: m.start()])) >= 10:
        ext, text = m.group(1), text[: m.start()]
    if not PHONE_CHARS_RE.match(text):
        raise ValueError(f"{raw!r} is not a phone number")
    digits = re.sub(r"\D", "", text)
    if len(digits) == 11 and digits.startswith(default_country):
        digits = digits[1:]
    if len(digits) != 10:
        raise ValueError(f"{raw!r} has {len(digits)} digits, expected 10")
    out = f"+{default_country}{digits}"
    return f"{out}x{ext}" if ext else out


def parse_email(raw: str) -> str:
    text = raw.strip().strip("<>").lower()
    if text.startswith("mailto:"):
        text = text[7:]
    if not EMAIL_RE.match(text):
        raise ValueError(f"{raw!r} is not an email address")
    return text


def unit_of(raw: str) -> str | None:
    m = UNIT_VALUE_RE.match(raw)
    if not m:
        return None
    unit = m.group(2).lower()
    return unit if unit in UNITS else None


def parse_unit(raw: str, dimension: str, default_unit: str | None = None) -> float:
    """Parse '12 ft', '3.5 m', or a bare number in `default_unit`, into the canonical unit."""
    text = raw.strip()
    m = UNIT_VALUE_RE.match(text)
    if m:
        number, unit = m.group(1), m.group(2).lower()
    else:
        number, unit = text, default_unit or CANONICAL_UNIT[dimension]
    if unit not in UNITS:
        raise ValueError(f"{raw!r}: unknown unit {unit!r}")
    unit_dim, factor = UNITS[unit]
    if unit_dim != dimension:
        raise ValueError(f"{raw!r}: {unit} is a {unit_dim}, expected a {dimension}")
    value = parse_number(number, "," if "," in number and "." not in number else ".")
    return round(value * factor, 2)


def parse_zip(raw: str) -> str:
    text = raw.strip()
    if text.endswith(".0"):
        text = text[:-2]
    if text.isdigit() and 3 <= len(text) < 5:
        text = text.zfill(5)  # leading zeros lost in a spreadsheet
    if not ZIP_RE.match(text):
        raise ValueError(f"{raw!r} is not a US ZIP code")
    return text


CODE_RE = re.compile(r"^(?=.*\d)[A-Za-z0-9][A-Za-z0-9._/#-]{0,23}$")


def looks_like_code(raw: str) -> bool:
    """Identifier-like: one token, at least one digit, such as C-10021 or LUM-2X4."""
    return bool(CODE_RE.match(raw.strip()))


HONORIFICS = {"mr", "mrs", "ms", "dr", "miss", "prof"}


def split_name(raw: str, order: str = "first_last") -> tuple[str, str]:
    text = " ".join(raw.split())
    if "," in text:
        last, _, first = text.partition(",")
        first, last = first.strip(), last.strip()
    else:
        tokens = [t for t in text.split(" ") if t.lower().rstrip(".") not in HONORIFICS]
        if len(tokens) < 2:
            raise ValueError(f"{raw!r} has no separate first and last name")
        if order == "last_first":
            first, last = " ".join(tokens[1:]), tokens[0]
        else:
            first, last = " ".join(tokens[:-1]), tokens[-1]
    if not first or not last:
        raise ValueError(f"{raw!r} has no separate first and last name")
    return first, last


def split_city_state_zip(raw: str) -> tuple[str, str, str]:
    m = CSZ_RE.match(raw)
    if not m:
        raise ValueError(f"{raw!r} is not 'City, ST 12345'")
    return m.group(1).strip(), m.group(2).strip().rstrip("."), m.group(3)


CORPORATE_WORDS = {
    "inc", "llc", "ltd", "co", "corp", "company", "group", "supply", "supplies", "services",
    "partners", "&", "and", "gmbh", "holdings", "outfitters", "works", "studio", "labs",
}  # fmt: skip


def looks_like_person_name(raw: str) -> bool:
    text = raw.strip()
    if "," in text:
        last, _, first = text.partition(",")
        parts = [last.strip(), first.strip()]
        if not all(parts):
            return False
        tokens = " ".join(parts).split()
    else:
        tokens = text.split()
    tokens = [t for t in tokens if t.lower().rstrip(".") not in HONORIFICS]
    if not 2 <= len(tokens) <= 4:
        return False
    if any(t.lower().strip(".,") in CORPORATE_WORDS for t in tokens):
        return False
    return all(re.fullmatch(r"[A-Z][A-Za-z'\-.]*", t) for t in tokens)
