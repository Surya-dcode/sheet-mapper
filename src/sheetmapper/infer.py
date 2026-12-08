"""Infer what kind of values a column holds, with the sample values that prove it.

A column gets a match rate for every kind it could be (date, number, phone, ...), so a
column of 1/0 is both 'integer' and 'boolean' at 100% and the mapper decides from the
header and the target field which reading to use.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from . import values as V
from .headers import Header, normalize_header

MAX_EXAMPLES = 3
MAX_PROFILE_VALUES = 2000  # inference reads at most this many filled cells per column


@dataclass
class KindMatch:
    kind: str
    matched: int
    total: int
    params: dict = field(default_factory=dict)
    examples: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    @property
    def rate(self) -> float:
        return self.matched / self.total if self.total else 0.0

    def evidence(self) -> str:
        params = ", ".join(f"{k}={v}" for k, v in self.params.items() if k != "ambiguous")
        head = f"{self.kind}{f' ({params})' if params else ''}: {self.matched}/{self.total} values"
        if self.examples:
            head += ", e.g. " + ", ".join(repr(e) for e in self.examples)
        if self.failures:
            head += "; not matching: " + ", ".join(repr(e) for e in self.failures)
        if self.params.get("ambiguous"):
            head += f"; {self.params['ambiguous']}"
        return head


@dataclass
class ColumnProfile:
    index: int
    header: Header
    values: list[str]
    filled: int
    samples: list[str]
    kinds: dict[str, KindMatch]

    @property
    def name(self) -> str:
        return self.header.raw

    def rate(self, kind: str) -> float:
        k = self.kinds.get(kind)
        return k.rate if k else 0.0

    def best_kind(self) -> KindMatch | None:
        order = [
            "email", "phone", "date", "city_state_zip", "boolean", "money", "percent",
            "unit", "us_state", "zip", "integer", "number", "person_name", "text",
        ]  # fmt: skip
        for kind in order:
            k = self.kinds.get(kind)
            if k and k.rate >= 0.9:
                return k
        return self.kinds.get("text")


def _parses(fn):
    """Turn a parser (raises on bad input, may return 0 or False) into a predicate."""

    def test(v):
        fn(v)
        return True

    return test


def _match(kind, vals, test, params=None) -> KindMatch:
    km = KindMatch(kind, 0, len(vals), dict(params or {}))
    for v in vals:
        ok = False
        try:
            ok = bool(test(v))
        except (ValueError, TypeError):
            ok = False
        if ok:
            km.matched += 1
            if len(km.examples) < MAX_EXAMPLES and v not in km.examples:
                km.examples.append(v)
        elif len(km.failures) < MAX_EXAMPLES and v not in km.failures:
            km.failures.append(v)
    return km


def infer_date(vals: list[str], header: Header) -> KindMatch | None:
    best = None
    for fmt in V.DATE_FORMATS:
        km = _match("date", vals, lambda v, f=fmt: V.date_matches(v, f), {"format": fmt})
        if km.matched and (best is None or km.matched > best.matched):
            best = km
    if best is None:
        return None
    fmt = best.params["format"]
    swap = V.DAY_MONTH_SWAPS.get(fmt)
    if swap:
        other = _match("date", vals, lambda v: V.date_matches(v, swap), {"format": swap})
        if other.matched == best.matched:
            # every value reads both ways: no day above 12 anywhere
            wants_day_first = header.date_order == "dm"
            if wants_day_first != fmt.startswith("%d"):
                best = other
            how = "header hint" if header.date_order else "US default"
            chosen = "day first" if best.params["format"].startswith("%d") else "month first"
            best.params["ambiguous"] = f"no day above 12, so {chosen} chosen by {how}"
    return best


def infer_number(vals: list[str]) -> tuple[str, Counter]:
    votes = Counter(v for v in (V.decimal_vote(x) for x in vals) if v)
    decimal = "," if votes[","] > votes["."] else "."
    return decimal, votes


def profile_column(index: int, raw_header: str, column: list[str]) -> ColumnProfile:
    header = normalize_header(raw_header)
    filled = [v for v in column if v.strip()]
    vals = filled[:MAX_PROFILE_VALUES]
    samples = list(dict.fromkeys(vals))[:5]
    kinds: dict[str, KindMatch] = {}
    if not vals:
        return ColumnProfile(index, header, column, 0, [], {})

    kinds["email"] = _match("email", vals, _parses(V.parse_email))
    kinds["phone"] = _match("phone", vals, _parses(V.parse_phone))
    kinds["phone_local"] = _match(
        "phone_local", vals, lambda v: re.fullmatch(r"\d{3}[-. ]?\d{4}", v.strip())
    )
    exts = sum(1 for v in vals if V.EXT_RE.search(v) and len(v) > 10)
    if exts:
        kinds["phone"].params["extensions"] = exts

    d = infer_date(vals, header)
    if d:
        kinds["date"] = d

    lower = Counter(v.strip().lower() for v in vals)
    vocab = sorted(lower)
    kinds["boolean"] = _match("boolean", vals, _parses(V.parse_bool))
    if len(vocab) > 3 or (set(vocab) <= {"0", "1"} and len(vals) < 3):
        kinds["boolean"].matched = min(kinds["boolean"].matched, len(vals) // 2)
    if kinds["boolean"].matched:
        kinds["boolean"].params["vocabulary"] = "/".join(vocab[:4])

    decimal, votes = infer_number(vals)
    nparams = {"decimal": decimal}
    if not votes:
        nparams["ambiguous"] = "no value shows its decimal separator, '.' assumed"
    kinds["number"] = _match("number", vals, _parses(lambda v: V.parse_number(v, decimal)), nparams)
    kinds["integer"] = _match(
        "integer", vals, _parses(lambda v: V.parse_integer(v, decimal)), nparams
    )
    currencies = Counter(c for c in (V.money_currency(v) for v in vals) if c)
    if currencies:
        cur = currencies.most_common(1)[0][0]
        kinds["money"] = _match(
            "money",
            vals,
            _parses(lambda v: V.parse_number(v, decimal)),
            {**nparams, "currency": cur},
        )
    if any(v.strip().endswith("%") for v in vals):
        kinds["percent"] = _match(
            "percent", vals, _parses(lambda v: V.parse_percent(v, decimal)), nparams
        )

    units = Counter(u for u in (V.unit_of(v) for v in vals) if u)
    if units:
        unit = units.most_common(1)[0][0]
        dim = V.UNITS[unit][0]
        kinds["unit"] = _match(
            "unit",
            vals,
            lambda v: V.unit_of(v) is not None and V.UNITS[V.unit_of(v)][0] == dim,
            {"dimension": dim, "units": "/".join(sorted(units))},
        )
    elif header.unit and kinds["number"].rate > 0.9:
        dim = V.UNITS[header.unit][0]
        kinds["unit"] = KindMatch(
            "unit",
            kinds["number"].matched,
            len(vals),
            {"dimension": dim, "units": header.unit, "from_header": True},
            kinds["number"].examples,
        )

    kinds["city_state_zip"] = _match("city_state_zip", vals, _parses(V.split_city_state_zip))
    kinds["us_state"] = _match(
        "us_state",
        vals,
        lambda v: v.strip().upper() in V_STATE_CODES or v.strip().upper() in _state_names(),
    )
    kinds["zip"] = _match("zip", vals, _parses(V.parse_zip))
    kinds["person_name"] = _match("person_name", vals, V.looks_like_person_name)
    if kinds["person_name"].matched and sum("," in v for v in vals) > len(vals) / 2:
        kinds["person_name"].params["order"] = "last, first"
    kinds["code"] = _match("code", vals, V.looks_like_code)
    kinds["text"] = KindMatch("text", len(vals), len(vals), {}, samples[:MAX_EXAMPLES])

    kinds = {k: v for k, v in kinds.items() if v.matched}
    return ColumnProfile(index, header, column, len(filled), samples, kinds)


def _state_names():
    from .schema import US_STATES

    return US_STATES


V_STATE_CODES = set(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH "
    "NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split()
)


def profile_sheet(sheet) -> list[ColumnProfile]:
    return [profile_column(i, h, sheet.column(i)) for i, h in enumerate(sheet.headers)]
