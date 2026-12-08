"""Score each mapping tier against an eval set of exports with gold mappings and rows.

Metrics, all counted per source column unless noted:
  mapping accuracy   gold-mapped columns whose proposed target is the gold target
  no-match recall    gold-unmapped columns the tier left unmapped
  high-conf precision  of the columns a tier marks high confidence (mapped or not), the
                     share that are right; with how many columns got that mark
  transform accuracy of correctly targeted columns, the share whose transform (op and key
                     parameters: date format, decimal separator, source unit, name order)
                     matches gold
  rows correct       data rows whose imported record equals the gold record exactly
  rows incomplete    rows where every imported value is right but some gold fields are
                     missing (a column was left unmapped)
  rows silently wrong  rows with a wrong or extra value that the dry run raised nothing
                     about: the garbage that would reach the database unnoticed
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from .dryrun import apply_mapping
from .infer import profile_sheet
from .mapping import Mapping
from .pipeline import Mapper
from .reader import read_sheet
from .tiers import llm as llm_tier
from .transforms import transform_key

FLOAT_TOL = 0.011


@dataclass
class Counts:
    mapped_total: int = 0
    mapped_correct: int = 0
    nomatch_total: int = 0
    nomatch_correct: int = 0
    high_total: int = 0
    high_correct: int = 0
    columns_total: int = 0
    transform_total: int = 0
    transform_correct: int = 0
    rows_total: int = 0
    rows_correct: int = 0
    rows_incomplete: int = 0
    rows_silent_wrong: int = 0
    errors: list[str] = field(default_factory=list)

    def add(self, other: Counts) -> None:
        for k, v in other.__dict__.items():
            if isinstance(v, int):
                setattr(self, k, getattr(self, k) + v)
            else:
                getattr(self, k).extend(v)

    @staticmethod
    def ratio(a: int, b: int) -> float | None:
        return a / b if b else None

    def summary(self) -> dict:
        r = self.ratio
        return {
            "mapping_accuracy": r(self.mapped_correct, self.mapped_total),
            "no_match_recall": r(self.nomatch_correct, self.nomatch_total),
            "high_conf_precision": r(self.high_correct, self.high_total),
            "high_conf_share": r(self.high_total, self.columns_total),
            "transform_accuracy": r(self.transform_correct, self.transform_total),
            "rows_correct_rate": r(self.rows_correct, self.rows_total),
            "rows_silently_wrong_rate": r(self.rows_silent_wrong, self.rows_total),
            **{k: v for k, v in self.__dict__.items() if isinstance(v, int)},
        }


def values_equal(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= FLOAT_TOL
    return a == b


def compare_records(pred: dict, gold: dict) -> str:
    """'correct', 'incomplete' (only missing fields) or 'wrong' (a wrong or extra value)."""
    p = {k: v for k, v in pred.items() if v is not None and not k.startswith("_")}
    for k, v in p.items():
        if k not in gold or not values_equal(v, gold[k]):
            return "wrong"
    return "correct" if set(p) == set(gold) else "incomplete"


def _key(transform: dict | None, n: int) -> tuple:
    key = transform_key(transform, n)
    if key and key[0] == "parse_integer":
        return ("parse_integer",)  # the decimal separator cannot matter for whole numbers
    return key


def score_case(gold: dict, sheet, mapping: Mapping, entity) -> Counts:
    c = Counts()
    gold_cols = gold["columns"]
    primary = {g["target"]: g for g in gold_cols if g["target"] and not g.get("merge_into")}
    n_sources = {t: 1 + sum(1 for g in gold_cols if g.get("merge_into") == t) for t in primary}
    for g in gold_cols:
        c.columns_total += 1
        prop = mapping.for_source(g["source"])
        if prop is None:
            c.errors.append(f"{gold['file']}: column {g['source']!r} not found by the reader")
        pred = prop.target if prop and prop.decision != "skipped" else None
        right = pred == g["target"]
        if g["target"] is None:
            c.nomatch_total += 1
            c.nomatch_correct += right
        else:
            c.mapped_total += 1
            c.mapped_correct += right
        if prop and prop.level == "high":
            c.high_total += 1
            c.high_correct += right
        if g["target"] is not None and right:
            c.transform_total += 1
            gt = primary[g["target"]]["transform"] if g["target"] in primary else g["transform"]
            gold_key = _key(gt, n_sources.get(g["target"], 1))
            c.transform_correct += _key(prop.transform, len(prop.sources)) == gold_key

    results = apply_mapping(sheet, mapping, entity)
    golds = gold["records"]
    c.rows_total = max(len(golds), len(results))
    for i in range(c.rows_total):
        if i >= len(results) or i >= len(golds):
            if i < len(results) and results[i].ok and not results[i].warnings:
                c.rows_silent_wrong += 1  # an extra row that would import quietly
            continue
        rr = results[i]
        verdict = compare_records(rr.record, golds[i])
        if verdict == "correct":
            c.rows_correct += 1
        elif verdict == "incomplete":
            c.rows_incomplete += 1
        elif rr.ok and not rr.warnings:
            c.rows_silent_wrong += 1
    return c


def load_cases(directory: str | Path) -> list[tuple[Path, dict]]:
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_text())
    return [
        (directory / e["file"], json.loads((directory / e["gold"]).read_text()))
        for e in manifest["files"]
    ]


def run_eval(directory: str | Path, tiers: list[str], mapper: Mapper, llm_faults=(0.2, 0.05, 0.05)):
    cases = load_cases(directory)
    report = {"directory": str(directory), "files": len(cases), "tiers": {}, "per_file": []}
    prepared = []
    for path, gold in cases:
        sheet = read_sheet(path)
        prepared.append((path, gold, sheet, profile_sheet(sheet)))
    for tier in tiers:
        total = Counts()
        llm_notes = 0
        start = time.perf_counter()
        for i, (path, gold, sheet, profiles) in enumerate(prepared):
            entity = mapper.schema.entity(gold["entity"])
            if tier == "llm":
                mapper.provider = llm_tier.FakeLLMProvider(i, *llm_faults)
            mapping = mapper.propose(profiles, entity, tier)
            llm_notes += len(mapping.notes) if tier == "llm" else 0
            counts = score_case(gold, sheet, mapping, entity)
            total.add(counts)
            report["per_file"].append({"tier": tier, "file": path.name, **counts.summary()})
        summary = total.summary()
        summary["seconds"] = round(time.perf_counter() - start, 2)
        if tier == "llm":
            summary["llm_rejections_and_retries"] = llm_notes
        if tier in ("embedding", "combined"):
            summary["embedder"] = mapper.embedder.name
        summary["errors"] = total.errors
        report["tiers"][tier] = summary
    return report


def _pct(v: float | None) -> str:
    return "n/a" if v is None else f"{100 * v:.1f}%"


def markdown_table(report: dict) -> str:
    lines = [
        "| Tier | Mapping accuracy | No-match recall | High-conf precision (share marked high) "
        "| Transform accuracy | Rows correct | Rows silently wrong |",
        "|---|---|---|---|---|---|---|",
    ]
    for tier, s in report["tiers"].items():
        label = "llm (fake provider, not representative)" if tier == "llm" else tier
        lines.append(
            f"| {label} "
            f"| {_pct(s['mapping_accuracy'])} ({s['mapped_correct']}/{s['mapped_total']}) "
            f"| {_pct(s['no_match_recall'])} ({s['nomatch_correct']}/{s['nomatch_total']}) "
            f"| {_pct(s['high_conf_precision'])} ({s['high_correct']}/{s['high_total']}; "
            f"{_pct(s['high_conf_share'])}) "
            f"| {_pct(s['transform_accuracy'])} ({s['transform_correct']}/{s['transform_total']}) "
            f"| {_pct(s['rows_correct_rate'])} ({s['rows_correct']}/{s['rows_total']}) "
            f"| {_pct(s['rows_silently_wrong_rate'])} "
            f"({s['rows_silent_wrong']}/{s['rows_total']}) |"
        )
    return "\n".join(lines)
