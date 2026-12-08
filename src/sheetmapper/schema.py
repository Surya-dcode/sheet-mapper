"""Load the target schema (entities, fields, composites) from YAML."""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

import yaml

FIELD_TYPES = {
    "string",
    "integer",
    "decimal",
    "money",
    "percent",
    "date",
    "boolean",
    "email",
    "phone",
    "enum",
    "length",
    "weight",
}

US_STATES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA",
    "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE", "FLORIDA": "FL", "GEORGIA": "GA",
    "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA",
    "KANSAS": "KS", "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD",
    "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN", "MISSISSIPPI": "MS",
    "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY",
    "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK",
    "OREGON": "OR", "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC",
    "SOUTH DAKOTA": "SD", "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT",
    "VIRGINIA": "VA", "WASHINGTON": "WA", "WEST VIRGINIA": "WV", "WISCONSIN": "WI",
    "WYOMING": "WY", "DISTRICT OF COLUMBIA": "DC", "CALIF.": "CA", "CALIF": "CA",
    "TEX.": "TX", "ORE.": "OR", "WASH.": "WA", "MASS.": "MA", "PENN.": "PA", "N.Y.": "NY",
}  # fmt: skip

ALIAS_TABLES = {"us_states": US_STATES}


@dataclass(frozen=True)
class Field:
    name: str
    type: str
    description: str
    required: bool = False
    examples: tuple[str, ...] = ()
    values: tuple[str, ...] = ()
    aliases: dict[str, str] = field(default_factory=dict)
    pattern: str | None = None
    identifier: bool = False


@dataclass(frozen=True)
class Composite:
    name: str
    parts: tuple[str, ...]
    split: str
    description: str


@dataclass(frozen=True)
class Entity:
    name: str
    description: str
    fields: dict[str, Field]
    composites: dict[str, Composite]

    def targets(self) -> list[str]:
        """Every name a source column can map to: fields plus composites."""
        return list(self.fields) + list(self.composites)

    def parts_of(self, target: str) -> tuple[str, ...]:
        if target in self.composites:
            return self.composites[target].parts
        return (target,)

    def describe(self, target: str) -> str:
        if target in self.composites:
            return self.composites[target].description
        return self.fields[target].description


@dataclass(frozen=True)
class Schema:
    name: str
    entities: dict[str, Entity]

    def entity(self, name: str) -> Entity:
        if name not in self.entities:
            raise KeyError(f"unknown entity {name!r}; choose one of {sorted(self.entities)}")
        return self.entities[name]


class SchemaError(ValueError):
    pass


def _load_field(name: str, raw: dict) -> Field:
    ftype = raw.get("type")
    if ftype not in FIELD_TYPES:
        raise SchemaError(f"field {name}: unknown type {ftype!r}")
    aliases = {str(k).upper(): str(v) for k, v in (raw.get("aliases") or {}).items()}
    table = raw.get("alias_table")
    if table:
        if table not in ALIAS_TABLES:
            raise SchemaError(f"field {name}: unknown alias_table {table!r}")
        aliases = {**ALIAS_TABLES[table], **aliases}
    values = tuple(str(v) for v in raw.get("values") or ())
    if ftype == "enum" and not values:
        raise SchemaError(f"field {name}: enum needs values")
    for target in aliases.values():
        if values and target not in values:
            raise SchemaError(f"field {name}: alias points to unknown value {target!r}")
    return Field(
        name=name,
        type=ftype,
        description=str(raw.get("description", "")).strip(),
        required=bool(raw.get("required", False)),
        examples=tuple(str(e) for e in raw.get("examples") or ()),
        values=values,
        aliases=aliases,
        pattern=raw.get("pattern"),
        identifier=bool(raw.get("identifier", False)),
    )


def parse_schema(raw: dict) -> Schema:
    entities = {}
    for ename, eraw in (raw.get("entities") or {}).items():
        fields = {fname: _load_field(fname, fraw) for fname, fraw in eraw["fields"].items()}
        composites = {}
        for cname, craw in (eraw.get("composites") or {}).items():
            parts = tuple(craw["parts"])
            missing = [p for p in parts if p not in fields]
            if missing:
                raise SchemaError(f"composite {cname}: unknown parts {missing}")
            if craw["split"] not in {"name", "city_state_zip"}:
                raise SchemaError(f"composite {cname}: unknown split {craw['split']!r}")
            composites[cname] = Composite(cname, parts, craw["split"], craw["description"])
        entities[ename] = Entity(ename, eraw.get("description", ""), fields, composites)
    if not entities:
        raise SchemaError("schema has no entities")
    return Schema(raw.get("name", "schema"), entities)


def load_schema(path: str | Path | None = None) -> Schema:
    if path is None:
        text = resources.files("sheetmapper.data").joinpath("crm_schema.yaml").read_text()
    else:
        text = Path(path).read_text()
    return parse_schema(yaml.safe_load(text))


def load_synonyms(path: str | Path | None = None) -> dict:
    if path is None:
        text = resources.files("sheetmapper.data").joinpath("synonyms.yaml").read_text()
    else:
        text = Path(path).read_text()
    return yaml.safe_load(text)
