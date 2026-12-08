"""Tier (b): embed each column (header + sample values) and each target field (name +
description + examples), match by cosine similarity, and weight by value-type fit.

The default model is sentence-transformers all-MiniLM-L6-v2, run locally. Tests use
`HashingEmbedder`, a character-trigram embedder that needs no model download.
"""

from __future__ import annotations

import hashlib
import math
import os
from typing import Protocol

from ..infer import ColumnProfile
from ..mapping import Candidate, Mapping, assemble
from ..schema import Entity
from ..transforms import compat

MIN_SCORE = 0.4
COS_FLOOR, COS_SPAN = 0.15, 0.55  # cosine 0.15 -> 0, cosine 0.70 -> 1


class Embedder(Protocol):
    name: str

    def encode(self, texts: list[str]) -> list[list[float]]: ...


def _unit(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class HashingEmbedder:
    """Bag of character trigrams hashed into a fixed vector. Deterministic, no download."""

    name = "hashing-trigram-256"

    def __init__(self, dim: int = 256):
        self.dim = dim

    def encode(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dim
            t = f"  {text.lower()}  "
            for i in range(len(t) - 2):
                h = int(hashlib.md5(t[i : i + 3].encode()).hexdigest()[:8], 16)
                vec[h % self.dim] += 1.0
            out.append(_unit(vec))
        return out


class SentenceTransformerEmbedder:
    def __init__(self, model: str = "sentence-transformers/all-MiniLM-L6-v2"):
        self.name = model
        self._model = None

    def encode(self, texts: list[str]) -> list[list[float]]:
        if self._model is None:
            os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
            os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:  # pragma: no cover - depends on the install
                raise RuntimeError(
                    "the embedding tier needs sentence-transformers: pip install -e '.[embed]'"
                ) from exc
            self._model = SentenceTransformer(self.name, device="cpu")
        vecs = self._model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        return [list(map(float, v)) for v in vecs]


def default_embedder() -> Embedder:
    return SentenceTransformerEmbedder()


def column_text(p: ColumnProfile) -> str:
    header = p.header.normalized or p.name
    if header != p.name.lower():
        header = f"{p.name} ({header})"
    samples = " | ".join(p.samples[:3])
    return f"{header}. Example values: {samples}" if samples else header


def target_text(entity: Entity, target: str) -> str:
    label = target.replace("_", " ")
    if target in entity.composites:
        return f"{label}: {entity.composites[target].description}"
    fld = entity.fields[target]
    ex = ", ".join(fld.examples[:2])
    return f"{label}: {fld.description}" + (f" Example values: {ex}" if ex else "")


def _cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


_CACHE: dict[tuple[str, str], list[float]] = {}


def _encode_cached(embedder: Embedder, texts: list[str]) -> list[list[float]]:
    missing = [t for t in dict.fromkeys(texts) if (embedder.name, t) not in _CACHE]
    if missing:
        for t, v in zip(missing, embedder.encode(missing), strict=True):
            _CACHE[(embedder.name, t)] = v
    return [_CACHE[(embedder.name, t)] for t in texts]


def score(
    profiles: list[ColumnProfile], entity: Entity, embedder: Embedder
) -> dict[int, list[Candidate]]:
    targets = entity.targets()
    tvecs = _encode_cached(embedder, [target_text(entity, t) for t in targets])
    live = [p for p in profiles if p.filled]
    cvecs = _encode_cached(embedder, [column_text(p) for p in live])
    out: dict[int, list[Candidate]] = {p.index: [] for p in profiles}
    for p, cv in zip(live, cvecs, strict=True):
        for target, tv in zip(targets, tvecs, strict=True):
            cos = _cos(cv, tv)
            sim = max(0.0, min(1.0, (cos - COS_FLOOR) / COS_SPAN))
            c, cev = compat(p, entity, target)
            total = sim * (0.4 + 0.6 * c)
            if total <= 0:
                continue
            reasons = [
                f"embedding similarity {cos:.2f} between {column_text(p)!r} "
                f"and the {target} description",
                f"values: {cev}",
            ]
            out[p.index].append(Candidate(target, round(total, 4), reasons))
    return out


def propose(profiles, entity: Entity, embedder: Embedder) -> Mapping:
    return assemble(profiles, entity, score(profiles, entity, embedder), "embedding", MIN_SCORE)
