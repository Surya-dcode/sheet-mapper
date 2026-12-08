"""Transforms from source cells to target values, and how they are chosen.

A transform is a small dict such as {"op": "parse_date", "format": "%d.%m.%Y"}. Proposals
carry it, reviewers can read it, and the dry run applies it to every row.
"""

from __future__ import annotations

import difflib

from . import values as V
from .infer import ColumnProfile
from .schema import Entity, Field

TYPE_OPS = {
    "string": "copy",
    "email": "parse_email",
    "phone": "parse_phone",
    "date": "parse_date",
    "boolean": "parse_bool",
    "integer": "parse_integer",
    "decimal": "parse_number",
    "money": "parse_number",
    "percent": "parse_percent",
    "enum": "map_enum",
    "length": "parse_unit",
    "weight": "parse_unit",
}
SPLIT_OPS = {"name": "split_name", "city_state_zip": "split_city_state_zip"}
DIMENSION = {"length": "length", "weight": "weight"}

# The parameters that decide whether a transform is right, used by the eval.
KEY_PARAMS = {"format", "decimal", "from", "order", "sep"}


class EnumMiss(ValueError):
    def __init__(self, raw: str, suggestion: str | None):
        self.raw, self.suggestion = raw, suggestion
        hint = f"; did you mean {suggestion!r}?" if suggestion else ""
        super().__init__(f"{raw!r} is not an allowed value{hint}")


def enum_lookup(raw: str, fld: Field) -> str | None:
    """The allowed value for `raw` (case-insensitive, aliases applied), or None."""
    key = raw.strip().upper()
    for value in fld.values:
        if value.upper() == key:
            return value
    return fld.aliases.get(key) or fld.aliases.get(key.rstrip(".")) or fld.aliases.get(key + ".")


def map_enum(raw: str, fld: Field) -> str:
    hit = enum_lookup(raw, fld)
    if hit is not None:
        return hit
    key = raw.strip().upper()
    choices = {v.upper(): v for v in fld.values}
    choices.update(fld.aliases)
    close = difflib.get_close_matches(key, list(choices), n=1, cutoff=0.6)
    raise EnumMiss(raw, choices[close[0]] if close else None)


def compat(profile: ColumnProfile, entity: Entity, target: str) -> tuple[float, str]:
    """How well the column's values fit the target: 0..1, with the evidence."""
    if profile.filled == 0:
        return 0.5, "column is empty"
    if target in entity.composites:
        kind = "person_name" if entity.composites[target].split == "name" else "city_state_zip"
        rate = profile.rate(kind)
        return rate, _ev(profile, kind, rate)
    fld = entity.fields[target]
    t = fld.type
    if t == "string":
        if fld.identifier:
            rate = profile.rate("code")
            return rate, _ev(profile, "code", rate)
        if fld.pattern and "5" in fld.pattern:
            rate = profile.rate("zip")
            return rate, _ev(profile, "zip", rate)
        if profile.rate("date") > 0.9 or profile.rate("money") > 0.9 or profile.rate("email") > 0.9:
            return 0.5, f"values look like {profile.best_kind().kind}, target is free text"
        return 0.8, "free text target accepts any value"
    if t == "enum":
        filled = [v for v in profile.values if v.strip()]
        hits = sum(1 for v in filled if enum_lookup(v, fld) is not None)
        rate = hits / len(filled)
        return rate, f"{hits}/{len(filled)} values are allowed {fld.name} values or aliases"
    kind = {
        "email": "email",
        "phone": "phone",
        "date": "date",
        "boolean": "boolean",
        "integer": "integer",
        "decimal": "number",
        "money": "number",
        "percent": "number",
        "length": "unit",
        "weight": "unit",
    }[t]
    rate = profile.rate(kind)
    if t in ("length", "weight"):
        unit = profile.kinds.get("unit")
        if unit and unit.params.get("dimension") != t:
            return 0.0, f"values are {unit.params['dimension']}s, target is a {t}"
        if not unit:
            rate = profile.rate("number") * 0.8
            return rate, _ev(profile, "number", rate) + "; no unit given, assuming the stored unit"
    if t == "phone" and profile.rate("phone_local") > rate:
        rate = 0.6 * profile.rate("phone_local")
        return rate, _ev(profile, "phone_local", 1.0) + "; local numbers, need an area code"
    if t == "boolean" and profile.rate("boolean") < 0.9:
        rate = profile.rate("boolean")
    return rate, _ev(profile, kind, rate)


def _ev(profile: ColumnProfile, kind: str, rate: float) -> str:
    km = profile.kinds.get(kind)
    if km:
        return km.evidence()
    return f"no values look like {kind}"


def build_transform(profile: ColumnProfile, entity: Entity, target: str) -> tuple[dict, list[str]]:
    """Pick the transform for a column mapped to `target`, with the reasons."""
    if target in entity.composites:
        comp = entity.composites[target]
        op = SPLIT_OPS[comp.split]
        if op == "split_name":
            pn = profile.kinds.get("person_name")
            order = "last_first" if pn and pn.params.get("order") else "first_last"
            return {"op": op, "order": order}, [f"split into {', '.join(comp.parts)} ({order})"]
        return {"op": op}, [f"split 'City, ST 12345' into {', '.join(comp.parts)}"]
    fld = entity.fields[target]
    op = TYPE_OPS[fld.type]
    reasons = []
    t: dict = {"op": op}
    if fld.type == "string" and fld.pattern and "5" in fld.pattern:
        t = {"op": "parse_zip"}
        reasons.append("ZIP codes padded to 5 digits if a spreadsheet dropped leading zeros")
    elif op == "parse_date":
        km = profile.kinds.get("date")
        t["format"] = km.params["format"] if km else "%Y-%m-%d"
        reasons.append(
            f"parse dates with {t['format']}" + (f" ({km.matched}/{km.total})" if km else "")
        )
        if km and km.params.get("ambiguous"):
            reasons.append(km.params["ambiguous"])
    elif op in ("parse_number", "parse_integer", "parse_percent"):
        km = profile.kinds.get("number") or profile.kinds.get("integer")
        t["decimal"] = km.params.get("decimal", ".") if km else "."
        money = profile.kinds.get("money")
        what = f"decimal separator {t['decimal']!r}"
        if money:
            what += f", currency {money.params['currency']} stripped"
        reasons.append(what)
        if km and km.params.get("ambiguous"):
            reasons.append(km.params["ambiguous"])
    elif op == "parse_unit":
        unit = profile.kinds.get("unit")
        dim = DIMENSION[fld.type]
        canon = V.CANONICAL_UNIT[dim]
        src = profile.header.unit or canon
        t["from"] = src
        if unit and not unit.params.get("from_header"):
            reasons.append(
                f"units read from each value ({unit.params['units']}), bare numbers in {src}"
            )
        else:
            reasons.append(
                f"values are in {src}, converted to {canon}"
                if src != canon
                else f"values already in {canon}"
            )
    elif op == "parse_bool":
        km = profile.kinds.get("boolean")
        if km:
            reasons.append(f"yes/no vocabulary: {km.params.get('vocabulary', '')}")
    elif op == "parse_phone":
        km = profile.kinds.get("phone")
        if km and km.params.get("extensions"):
            reasons.append(f"{km.params['extensions']} values carry an extension, kept as x<ext>")
    return t, reasons


def apply_transform(transform: dict, raw: str, entity: Entity, target: str):
    """Apply one transform to one non-empty cell. Returns a value or a tuple for splits."""
    op = transform["op"]
    if op == "split_name":
        return V.split_name(raw, transform.get("order", "first_last"))
    if op == "split_city_state_zip":
        city, state, zipc = V.split_city_state_zip(raw)
        parts = entity.composites[target].parts
        return city, map_enum(state, entity.fields[parts[1]]), zipc
    fld = entity.fields[target]
    if op == "copy":
        return " ".join(raw.split())
    if op == "parse_zip":
        return V.parse_zip(raw)
    if op == "parse_email":
        return V.parse_email(raw)
    if op == "parse_phone":
        return V.parse_phone(raw)
    if op == "parse_date":
        return V.parse_date(raw, transform["format"])
    if op == "parse_bool":
        return V.parse_bool(raw)
    if op == "parse_integer":
        return V.parse_integer(raw, transform.get("decimal", "."))
    if op == "parse_number":
        return round(V.parse_number(raw, transform.get("decimal", ".")), 2)
    if op == "parse_percent":
        return V.parse_percent(raw, transform.get("decimal", "."))
    if op == "parse_unit":
        return V.parse_unit(raw, DIMENSION[fld.type], transform.get("from"))
    if op == "map_enum":
        return map_enum(raw, fld)
    raise ValueError(f"unknown transform op {op!r}")


def transform_key(transform: dict | None, n_sources: int = 1) -> tuple:
    """The parts of a transform that the eval compares."""
    if not transform:
        return ("none",)
    op = "merge" if n_sources > 1 else transform["op"]
    return (op,) + tuple(sorted((k, v) for k, v in transform.items() if k in KEY_PARAMS))
