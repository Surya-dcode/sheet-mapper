"""Proposals: one per source column, with a target, a transform, a confidence and reasons.

Each tier scores (column, target) pairs. `assemble` turns those scores into a one-to-one
assignment, adds merges for helper columns (address line 2, area code), builds the
transform for every mapped column, and records why anything was left unmapped.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .headers import normalize_header
from .infer import ColumnProfile
from .schema import Entity
from .transforms import build_transform

HIGH, MEDIUM = 0.85, 0.6
NO_MATCH_CAP = 0.8


def level(confidence: float) -> str:
    if confidence >= HIGH:
        return "high"
    if confidence >= MEDIUM:
        return "medium"
    return "low"


@dataclass
class Candidate:
    target: str
    score: float
    reasons: list[str] = field(default_factory=list)


@dataclass
class Proposal:
    sources: list[str]
    target: str | None
    transform: dict | None
    confidence: float
    reasons: list[str]
    tier: str
    decision: str = "proposed"  # proposed | accepted | changed | skipped
    join: str = " "
    alternatives: list[list] = field(default_factory=list)

    @property
    def level(self) -> str:
        return level(self.confidence)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["level"] = self.level
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Proposal:
        d = {k: v for k, v in d.items() if k != "level"}
        return cls(**d)


@dataclass
class Mapping:
    entity: str
    proposals: list[Proposal]
    tier: str = ""
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "entity": self.entity,
            "tier": self.tier,
            "notes": self.notes,
            "proposals": [p.to_dict() for p in self.proposals],
        }

    @classmethod
    def from_dict(cls, d: dict) -> Mapping:
        return cls(
            d["entity"],
            [Proposal.from_dict(p) for p in d["proposals"]],
            d.get("tier", ""),
            d.get("notes", []),
        )

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2))

    @classmethod
    def load(cls, path: str | Path) -> Mapping:
        return cls.from_dict(json.loads(Path(path).read_text()))

    def active(self) -> list[Proposal]:
        """Proposals that will import: mapped and not skipped."""
        return [p for p in self.proposals if p.target and p.decision != "skipped"]

    def for_source(self, header: str) -> Proposal | None:
        for p in self.proposals:
            if header in p.sources:
                return p
        return None


def assemble(
    profiles: list[ColumnProfile],
    entity: Entity,
    candidates: dict[int, list[Candidate]],
    tier: str,
    min_score: float,
    synonyms: dict | None = None,
) -> Mapping:
    pairs = [
        (c.score, p.index, c)
        for p in profiles
        for c in candidates.get(p.index, [])
        if c.score >= min_score
    ]
    pairs.sort(key=lambda x: (-x[0], x[1]))
    top = {col: max(c.score for c in cs) for col, cs in candidates.items() if cs}
    used_fields: set[str] = set()
    chosen: dict[int, Candidate] = {}
    for _, col, cand in pairs:
        if col in chosen:
            continue
        if cand.score < top[col] and cand.score < MEDIUM:
            continue  # the column's best target went elsewhere; a weak second choice is a guess
        parts = set(entity.parts_of(cand.target))
        if parts & used_fields:
            continue
        chosen[col] = cand
        used_fields |= parts

    by_index = {p.index: p for p in profiles}
    merged: dict[int, tuple[int, dict]] = {}
    if synonyms is not None:
        merged = _find_merges(profiles, entity, chosen, synonyms)

    proposals = []
    for p in profiles:
        if any(p.index == helper for helper, _ in merged.values()):
            continue  # folded into its primary column below
        ranked = sorted(candidates.get(p.index, []), key=lambda c: -c.score)
        alts = [[c.target, round(c.score, 3)] for c in ranked[:4]]
        if p.index in chosen:
            cand = chosen[p.index]
            transform, treasons = build_transform(p, entity, cand.target)
            sources, join = [p.name], " "
            reasons = list(cand.reasons) + treasons
            if p.index in merged:
                helper, rule = merged[p.index]
                helper_name = by_index[helper].name
                sources = (
                    [helper_name, p.name] if rule["position"] == "before" else [p.name, helper_name]
                )
                join = rule.get("sep", " ")
                reasons.append(
                    f"merged with {helper_name!r} ({rule['position']}, joined by {join!r})"
                )
            proposals.append(
                Proposal(
                    sources,
                    cand.target,
                    transform,
                    round(min(cand.score, 1.0), 3),
                    reasons,
                    tier,
                    join=join,
                    alternatives=alts,
                )
            )
        else:
            if p.filled == 0:
                why = ["column is empty"]
            elif ranked:
                best = ranked[0]
                taken = set(entity.parts_of(best.target)) & used_fields
                if best.score >= min_score and taken:
                    why = [
                        f"best match {best.target} ({best.score:.2f}) "
                        "is already taken by another column"
                    ]
                else:
                    why = [
                        f"best candidate {best.target} scored {best.score:.2f}, below {min_score}"
                    ]
            else:
                why = ["no target field matches the header or the values"]
            # never more than medium: an unmapped column always gets a human look
            conf = min(NO_MATCH_CAP, 1 - ranked[0].score if ranked else NO_MATCH_CAP)
            proposals.append(
                Proposal(
                    [p.name],
                    None,
                    None,
                    round(max(0.0, min(conf, 1.0)), 3),
                    why,
                    tier,
                    alternatives=alts,
                )
            )
    return Mapping(entity.name, proposals, tier)


def _find_merges(profiles, entity: Entity, chosen: dict[int, Candidate], synonyms: dict):
    """Helper columns (area code, address line 2) that belong with an already mapped column."""
    table = synonyms.get(entity.name, {})
    target_col = {c.target: col for col, c in chosen.items()}
    merges: dict[int, tuple[int, dict]] = {}
    for p in profiles:
        if p.index in chosen or p.filled == 0:
            continue
        norm = normalize_header(p.name).normalized
        for target, spec in table.items():
            rule = spec.get("secondary")
            if not rule or target not in target_col:
                continue
            names = {normalize_header(n).normalized for n in rule["names"]}
            primary = target_col[target]
            hit = any(norm == n or norm.endswith(" " + n) for n in names)
            if hit and primary not in merges:
                merges[primary] = (p.index, rule)
                break
    return merges
