"""Confirmed mappings, saved per customer, reused on their next export with drift checks."""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .infer import ColumnProfile
from .mapping import Mapping, Proposal
from .schema import Entity
from .transforms import build_transform


def _slug(customer: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", customer.lower()).strip("-")
    if not slug:
        raise ValueError("customer name needs at least one letter or digit")
    return slug


def _fingerprint(p: ColumnProfile) -> dict:
    best = p.best_kind()
    fp = {"header": p.name, "kind": best.kind if best else "empty"}
    if "date" in p.kinds:
        fp["date_format"] = p.kinds["date"].params["format"]
    if "number" in p.kinds:
        fp["decimal"] = p.kinds["number"].params.get("decimal")
    return fp


@dataclass
class Drift:
    unchanged: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    renamed: list[tuple[str, str]] = field(default_factory=list)  # (old, new)
    format_changes: list[str] = field(default_factory=list)
    reordered: bool = False

    @property
    def clean(self) -> bool:
        return not (self.added or self.removed or self.renamed or self.format_changes)

    def to_dict(self) -> dict:
        return {
            "clean": self.clean,
            "unchanged": self.unchanged,
            "added": self.added,
            "removed": self.removed,
            "renamed": [{"old": o, "new": n} for o, n in self.renamed],
            "format_changes": self.format_changes,
            "reordered": self.reordered,
        }


def detect_drift(saved: dict, profiles: list[ColumnProfile]) -> Drift:
    old = {c["header"]: c for c in saved["columns"]}
    new = {p.name: _fingerprint(p) for p in profiles}
    drift = Drift()
    drift.unchanged = [h for h in new if h in old]
    added = [h for h in new if h not in old]
    removed = [h for h in old if h not in new]
    for o in list(removed):
        best, best_ratio = None, 0.0
        for a in added:
            if new[a]["kind"] != old[o]["kind"]:
                continue
            ratio = difflib.SequenceMatcher(None, o.lower(), a.lower()).ratio()
            if ratio > best_ratio:
                best, best_ratio = a, ratio
        if best is not None and (best_ratio >= 0.5 or (len(removed) == 1 and len(added) == 1)):
            drift.renamed.append((o, best))
            removed.remove(o)
            added.remove(best)
    drift.added, drift.removed = added, removed
    for h in drift.unchanged:
        for key in ("date_format", "decimal"):
            if old[h].get(key) and new[h].get(key) and old[h][key] != new[h][key]:
                drift.format_changes.append(f"{h}: {key} was {old[h][key]}, now {new[h][key]}")
    shared_old = [h for h in old if h in new]
    shared_new = [h for h in new if h in old]
    drift.reordered = shared_old != shared_new
    return drift


class MappingStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def path(self, customer: str) -> Path:
        return self.root / f"{_slug(customer)}.json"

    def load(self, customer: str) -> dict | None:
        path = self.path(customer)
        return json.loads(path.read_text()) if path.exists() else None

    def confirm(self, customer: str, mapping: Mapping, profiles: list[ColumnProfile]) -> dict:
        """Save a reviewed mapping. Any proposal still 'proposed' counts as accepted."""
        for p in mapping.proposals:
            if p.decision == "proposed":
                p.decision = "accepted" if p.target else "skipped"
        saved = {
            "customer": customer,
            "entity": mapping.entity,
            "confirmed_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "columns": [_fingerprint(p) for p in profiles],
            "mapping": mapping.to_dict(),
        }
        self.root.mkdir(parents=True, exist_ok=True)
        self.path(customer).write_text(json.dumps(saved, indent=2))
        return saved


def reuse(
    saved: dict, profiles: list[ColumnProfile], entity: Entity, fresh: Mapping
) -> tuple[Mapping, Drift]:
    """Start from the confirmed mapping; only new or changed columns need review."""
    drift = detect_drift(saved, profiles)
    old_map = Mapping.from_dict(saved["mapping"])
    present = {p.name for p in profiles}
    by_name = {p.name: p for p in profiles}
    renamed = dict(drift.renamed)  # old -> new
    changed_fmt = {f.split(":")[0] for f in drift.format_changes}
    proposals: list[Proposal] = []
    covered: set[str] = set()
    used_targets: set[str] = set()
    for op in old_map.proposals:
        sources = [renamed.get(s, s) for s in op.sources]
        if not all(s in present for s in sources):
            continue
        p = Proposal.from_dict(op.to_dict())
        p.sources, p.tier = sources, "saved"
        stamp = saved["confirmed_at"][:10]
        if any(s in renamed.values() for s in sources):
            p.decision, p.confidence = "proposed", 0.7
            old = [s for s in op.sources if s not in present]
            p.reasons = [
                f"looks like {old[0]!r} was renamed to {sources[0]!r} (same kind of values)"
            ]
        elif any(s in changed_fmt for s in sources):
            p.decision, p.confidence = "proposed", 0.6
            if p.target:
                p.transform, why = build_transform(by_name[sources[-1]], entity, p.target)
                p.reasons = [f"value format changed since {stamp}; transform rebuilt"] + why
        else:
            p.reasons = [f"confirmed for this customer on {stamp}"] + [
                r for r in op.reasons if not r.startswith("confirmed for")
            ]
        proposals.append(p)
        covered.update(sources)
        if p.target:
            used_targets.update(entity.parts_of(p.target))
    for fp in fresh.proposals:
        if any(s in covered for s in fp.sources):
            continue
        fp = Proposal.from_dict(fp.to_dict())
        fp.reasons = ["new column since the last confirmed export"] + fp.reasons
        if fp.target and set(entity.parts_of(fp.target)) & used_targets:
            fp.reasons.insert(1, f"{fp.target} is already filled by a confirmed column")
            fp.target, fp.transform, fp.confidence = None, None, 0.5
        proposals.append(fp)
    order = {p.name: i for i, p in enumerate(profiles)}
    proposals.sort(key=lambda p: order.get(p.sources[0], 0))
    mapping = Mapping(entity.name, proposals, "saved+" + fresh.tier)
    mapping.notes = [f"drift: {json.dumps(drift.to_dict())}"]
    return mapping, drift
