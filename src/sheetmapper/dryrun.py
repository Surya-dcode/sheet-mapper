"""Apply a mapping to every row without importing anything, and report what would happen."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .mapping import Mapping
from .reader import Sheet
from .schema import Entity
from .transforms import EnumMiss, apply_transform

MAX_LISTED = 50


@dataclass
class RowResult:
    line: int
    record: dict
    errors: list[dict] = field(default_factory=list)  # make the row fail
    warnings: list[dict] = field(default_factory=list)  # value dropped to null

    @property
    def ok(self) -> bool:
        return not self.errors


def _same(raw: str, value) -> bool:
    return str(value) == raw.strip()


def apply_mapping(sheet: Sheet, mapping: Mapping, entity: Entity) -> list[RowResult]:
    col = {h: i for i, h in enumerate(sheet.headers)}
    active = mapping.active()
    results = []
    for line, row in zip(sheet.row_numbers, sheet.rows, strict=True):
        rr = RowResult(line, {})
        for p in active:
            parts = entity.parts_of(p.target)
            pieces = [row[col[s]] for s in p.sources if s in col]
            raw = p.join.join(x for x in pieces if x.strip()).strip()
            if not raw:
                for f in parts:
                    rr.record[f] = None
                continue
            try:
                value = apply_transform(p.transform, raw, entity, p.target)
            except EnumMiss as exc:
                for f in parts:
                    rr.record[f] = None
                issue = {
                    "field": p.target,
                    "column": " + ".join(p.sources),
                    "value": raw,
                    "error": str(exc),
                    "enum_miss": True,
                    "suggestion": exc.suggestion,
                }
                required = any(entity.fields[f].required for f in parts)
                (rr.errors if required else rr.warnings).append(issue)
                continue
            except ValueError as exc:
                for f in parts:
                    rr.record[f] = None
                issue = {
                    "field": p.target,
                    "column": " + ".join(p.sources),
                    "value": raw,
                    "error": str(exc),
                }
                required = any(entity.fields[f].required for f in parts)
                (rr.errors if required else rr.warnings).append(issue)
                continue
            values = value if isinstance(value, tuple) else (value,)
            for f, v in zip(parts, values, strict=True):
                rr.record[f] = v
            rr.record.setdefault("_coerced", []).append((p.target, raw, value))
        for name, fld in entity.fields.items():
            if fld.required and rr.record.get(name) is None:
                already = any(name in entity.parts_of(e["field"]) for e in rr.errors)
                if not already:
                    rr.errors.append(
                        {
                            "field": name,
                            "column": None,
                            "value": "",
                            "error": "required field is empty",
                        }
                    )
        results.append(rr)
    return results


def dry_run(sheet: Sheet, mapping: Mapping, entity: Entity) -> dict:
    results = apply_mapping(sheet, mapping, entity)
    mapped_fields = {f for p in mapping.active() for f in entity.parts_of(p.target)}
    coerced: dict[str, dict] = defaultdict(lambda: {"count": 0, "examples": []})
    nulls = Counter()
    enum_misses: dict[str, dict] = defaultdict(dict)
    failures, warnings = [], []
    for rr in results:
        for target, raw, value in rr.record.get("_coerced", []):
            shown = value if isinstance(value, tuple) else value
            if not _same(raw, shown if not isinstance(shown, tuple) else " ".join(map(str, shown))):
                c = coerced[target]
                c["count"] += 1
                if len(c["examples"]) < 3:
                    c["examples"].append([raw, list(value) if isinstance(value, tuple) else value])
        for issue in rr.errors + rr.warnings:
            if issue.get("enum_miss"):
                slot = enum_misses[issue["field"]].setdefault(
                    issue["value"], {"count": 0, "suggestion": issue["suggestion"]}
                )
                slot["count"] += 1
            if issue["column"] is not None:
                nulls[issue["field"]] += 1
        for issue in rr.errors:
            failures.append(
                {"row": rr.line, **{k: v for k, v in issue.items() if k != "enum_miss"}}
            )
        for issue in rr.warnings:
            warnings.append(
                {"row": rr.line, **{k: v for k, v in issue.items() if k != "enum_miss"}}
            )
    failing = [rr for rr in results if not rr.ok]
    reasons = Counter(f"{e['field']}: {_short(e['error'])}" for rr in failing for e in rr.errors)
    return {
        "entity": entity.name,
        "rows_total": len(results),
        "rows_ok": len(results) - len(failing),
        "rows_failing": len(failing),
        "failure_reasons": dict(reasons.most_common()),
        "failures": failures[:MAX_LISTED],
        "failures_total": len(failures),
        "warnings": warnings[:MAX_LISTED],
        "warnings_total": len(warnings),
        "coerced": dict(coerced),
        "nulls_introduced": dict(nulls),
        "enum_misses": dict(enum_misses),
        "unmapped_required": [
            f for f, fld in entity.fields.items() if fld.required and f not in mapped_fields
        ],
        "unmapped_columns": [
            p.sources[0] for p in mapping.proposals if not p.target or p.decision == "skipped"
        ],
        "dropped_rows": [
            {"row": r, "reason": why, "preview": prev} for r, why, prev in sheet.dropped
        ],
        "header_row": sheet.header_row,
    }


def _short(error: str) -> str:
    if "does not match date format" in error:
        return "date in a different format"
    if "is not an allowed value" in error:
        return "value not in the allowed list"
    if error == "required field is empty":
        return error
    return re.sub(r"^'.*?'\s*", "", error) or "could not parse value"


def clean_records(results: list[RowResult]) -> list[dict]:
    return [{k: v for k, v in rr.record.items() if k != "_coerced"} for rr in results if rr.ok]
