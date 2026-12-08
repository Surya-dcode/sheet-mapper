"""One call from a file to proposals: read, profile, map, and reuse a saved mapping."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .infer import ColumnProfile, profile_sheet
from .mapping import Mapping
from .reader import Sheet, read_sheet
from .schema import Entity, Schema, load_schema, load_synonyms
from .store import Drift, MappingStore, reuse
from .tiers import combined, deterministic, embedding, llm

TIERS = ("deterministic", "embedding", "llm", "combined")


@dataclass
class Analysis:
    sheet: Sheet
    profiles: list[ColumnProfile]
    entity: Entity
    mapping: Mapping
    drift: Drift | None = None


class Mapper:
    """Holds the schema, synonyms and models so repeated calls reuse them."""

    def __init__(
        self,
        schema: Schema | None = None,
        synonyms: dict | None = None,
        embedder=None,
        provider=None,
    ):
        self.schema = schema or load_schema()
        self.synonyms = synonyms if synonyms is not None else load_synonyms()
        self._embedder = embedder
        self.provider = provider or llm.FakeLLMProvider()

    @property
    def embedder(self):
        if self._embedder is None:
            self._embedder = embedding.default_embedder()
        return self._embedder

    def propose(
        self, profiles: list[ColumnProfile], entity: Entity, tier: str = "combined"
    ) -> Mapping:
        if tier == "deterministic":
            return deterministic.propose(profiles, entity, self.synonyms)
        if tier == "embedding":
            return embedding.propose(profiles, entity, self.embedder)
        if tier == "llm":
            return llm.propose(profiles, entity, self.provider)
        if tier == "combined":
            return combined.propose(profiles, entity, self.synonyms, self.embedder)
        raise ValueError(f"unknown tier {tier!r}; choose one of {TIERS}")

    def analyze(
        self,
        path: str | Path,
        entity: str,
        tier: str = "combined",
        data: bytes | None = None,
        customer: str | None = None,
        store: MappingStore | None = None,
    ) -> Analysis:
        sheet = read_sheet(path, data)
        profiles = profile_sheet(sheet)
        ent = self.schema.entity(entity)
        mapping = self.propose(profiles, ent, tier)
        drift = None
        if customer and store:
            saved = store.load(customer)
            if saved and saved["entity"] == entity:
                mapping, drift = reuse(saved, profiles, ent, mapping)
        return Analysis(sheet, profiles, ent, mapping, drift)
