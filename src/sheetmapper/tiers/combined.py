"""Combined proposals: the deterministic and embedding scores for each (column, target),
plus the LLM's answer when an LLM tier is run.

score = max(deterministic, 0.85 x embedding), + AGREE_BONUS when the target is the top
candidate in both tiers. A synonym hit keeps its full score; an embedding-only match is
capped below the high-confidence line so a person always looks at it.
"""

from __future__ import annotations

from ..mapping import HIGH, Candidate, Mapping, assemble
from ..schema import Entity
from . import deterministic, embedding

EMB_WEIGHT = 0.85
AGREE_BONUS = 0.1
MIN_SCORE = 0.45


def _top(cands: list[Candidate]) -> str | None:
    return max(cands, key=lambda c: c.score).target if cands else None


def merge_scores(det: dict, emb: dict, llm: dict | None = None) -> dict[int, list[Candidate]]:
    out: dict[int, list[Candidate]] = {}
    for col in set(det) | set(emb):
        d = {c.target: c for c in det.get(col, [])}
        e = {c.target: c for c in emb.get(col, [])}
        l_ = {c.target: c for c in (llm or {}).get(col, [])}
        top_d, top_e, top_l = (
            _top(det.get(col, [])),
            _top(emb.get(col, [])),
            _top((llm or {}).get(col, [])),
        )
        cands = []
        for target in sorted(set(d) | set(e)):
            ds = d[target].score if target in d else 0.0
            es = e[target].score * EMB_WEIGHT if target in e else 0.0
            score = max(ds, es)
            reasons = []
            if ds >= es and target in d:
                reasons += d[target].reasons
            elif target in e:
                reasons += e[target].reasons
                if ds < 0.3:
                    score = min(score, HIGH - 0.01)
                    reasons.append("embedding match only; no synonym supports it")
            agree = top_d == target and top_e == target and ds > 0 and es > 0
            if agree:
                score += AGREE_BONUS
                reasons.append("deterministic and embedding tiers agree")
            if top_l is not None and target in l_ and top_l == target:
                score += AGREE_BONUS / 2
                reasons.append("LLM tier agrees")
            cands.append(Candidate(target, round(min(score, 1.0), 4), reasons))
        out[col] = cands
    return out


def propose(profiles, entity: Entity, synonyms: dict, embedder, llm_candidates=None) -> Mapping:
    det = deterministic.score(profiles, entity, synonyms)
    emb = embedding.score(profiles, entity, embedder)
    merged = merge_scores(det, emb, llm_candidates)
    return assemble(profiles, entity, merged, "combined", MIN_SCORE, synonyms)
