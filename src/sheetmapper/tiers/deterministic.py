"""Tier (a): header normalization + synonym table + value-type compatibility."""

from __future__ import annotations

import difflib

from ..headers import normalize_header
from ..infer import ColumnProfile
from ..mapping import Candidate, Mapping, assemble
from ..schema import Entity
from ..transforms import compat

MIN_SCORE = 0.45
# Kinds specific enough to map a column on its values alone when the header says nothing.
VALUE_ONLY = {"email": "email", "phone": "phone", "city_state_zip": "city_state_zip"}


def _tokens_match(a: str, b: str) -> bool:
    return a == b or (len(a) > 3 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.85)


def name_score(header: str, phrases: list[str]) -> tuple[float, str | None]:
    """1.0 for an exact synonym; 0.75 to 0.9 when a synonym ends the header; else 0.85 x
    token overlap (Dice) with the closest synonym."""
    if not header:
        return 0.0, None
    tokens = header.split()
    best, best_phrase = 0.0, None
    for phrase in phrases:
        if header == phrase:
            return 1.0, phrase
        ptoks = phrase.split()
        used: set[int] = set()
        hits = 0
        for t in tokens:
            for j, p in enumerate(ptoks):
                if j not in used and _tokens_match(t, p):
                    used.add(j)
                    hits += 1
                    break
        dice = 2 * hits / (len(tokens) + len(ptoks))
        candidate = dice * 0.85
        if len(tokens) > len(ptoks) and tokens[-len(ptoks) :] == ptoks:
            # a group label or qualifier in front: 'billing address city' ends with 'city'
            candidate = max(candidate, 0.75 + 0.15 * len(ptoks) / len(tokens))
        if candidate > best:
            best, best_phrase = candidate, phrase
    return best, best_phrase


def _phrases(entity: Entity, target: str, synonyms: dict) -> list[str]:
    spec = synonyms.get(entity.name, {}).get(target, {})
    names = [normalize_header(n).normalized for n in spec.get("names", [])]
    return [target.replace("_", " ")] + names


def score(
    profiles: list[ColumnProfile], entity: Entity, synonyms: dict
) -> dict[int, list[Candidate]]:
    out: dict[int, list[Candidate]] = {}
    phrases = {t: _phrases(entity, t, synonyms) for t in entity.targets()}
    for p in profiles:
        cands = []
        for target in entity.targets():
            ns, phrase = name_score(p.header.normalized, phrases[target])
            c, cev = compat(p, entity, target)
            reasons = []
            if ns >= 1.0:
                reasons.append(
                    f"header {p.name!r} reads as {p.header.normalized!r}, a known name for {target}"
                )
            elif ns > 0:
                reasons.append(
                    f"header {p.name!r} reads as {p.header.normalized!r}, "
                    f"close to {phrase!r} ({ns:.2f})"
                )
            reasons.append(f"values: {cev}")
            reasons.extend(p.header.notes)
            total = ns * (0.4 + 0.6 * c)
            kind = next((k for k, t in VALUE_ONLY.items() if _type_key(entity, target) == t), None)
            if total < 0.6 and kind and p.rate(kind) >= 0.95:
                total = max(total, 0.6)
                reasons.insert(0, f"header says nothing useful, but values are all {kind}")
            if total > 0:
                cands.append(Candidate(target, round(total, 4), reasons))
        out[p.index] = cands
    return out


def _type_key(entity: Entity, target: str) -> str:
    if target in entity.composites:
        return entity.composites[target].split
    return entity.fields[target].type


def propose(profiles, entity: Entity, synonyms: dict) -> Mapping:
    return assemble(
        profiles, entity, score(profiles, entity, synonyms), "deterministic", MIN_SCORE, synonyms
    )
