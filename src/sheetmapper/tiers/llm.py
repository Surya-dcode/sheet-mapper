"""Tier (c): ask a language model for mappings as JSON, then check every part of the answer.

The model only picks targets. Code checks the reply against a JSON schema, rejects any
target the schema does not have, and rejects any mapping whose cited sample values are
not in the column. Transforms are still built from the inferred value formats, because
those can be checked against every row.

Providers:
  FakeLLMProvider          default; deterministic, no network, can inject bad replies
  OpenAICompatibleProvider any POST /chat/completions endpoint; off unless configured
"""

from __future__ import annotations

import difflib
import json
import os
import random
import re
import urllib.request
from typing import Protocol

import jsonschema

from ..infer import ColumnProfile
from ..mapping import Candidate, Mapping, assemble
from ..schema import Entity

MIN_SCORE = 0.5

RESPONSE_SCHEMA = {
    "type": "object",
    "required": ["mappings"],
    "additionalProperties": False,
    "properties": {
        "mappings": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["column", "target", "cited_values", "confidence", "reason"],
                "additionalProperties": False,
                "properties": {
                    "column": {"type": "string"},
                    "target": {"type": ["string", "null"]},
                    "cited_values": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "reason": {"type": "string", "maxLength": 400},
                },
            },
        }
    },
}

SYSTEM = (
    "You map columns of a customer's spreadsheet export to fields of a target schema. "
    "Reply with JSON only, matching the response schema. For every column give the target "
    "field name, or null when no field fits. For every mapped column, copy one to three of "
    "its sample values exactly into cited_values as evidence. Never use a target name that "
    "is not in the list."
)
RETRY_NOTE = "Your previous reply was rejected:"


class Provider(Protocol):
    name: str

    def complete(self, messages: list[dict]) -> str: ...


class LLMResponseError(ValueError):
    """The whole reply is unusable (not JSON, or not the required shape)."""


def build_request(profiles: list[ColumnProfile], entity: Entity) -> dict:
    return {
        "entity": entity.name,
        "targets": {t: entity.describe(t) for t in entity.targets()},
        "columns": [{"column": p.name, "samples": p.samples[:5]} for p in profiles],
        "response_schema": RESPONSE_SCHEMA,
    }


def build_messages(profiles: list[ColumnProfile], entity: Entity) -> list[dict]:
    payload = json.dumps(build_request(profiles, entity), indent=1)
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"<request>\n{payload}\n</request>"},
    ]


def _extract_json(text: str) -> object:
    text = text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMResponseError(f"reply is not valid JSON: {exc.msg} at char {exc.pos}") from None


def validate_response(text: str, profiles: list[ColumnProfile], entity: Entity):
    """Returns (candidates by column index, list of item-level rejections).

    Raises LLMResponseError when the reply as a whole is unusable.
    """
    data = _extract_json(text)
    try:
        jsonschema.validate(data, RESPONSE_SCHEMA)
    except jsonschema.ValidationError as exc:
        where = "/".join(str(p) for p in exc.absolute_path) or "reply"
        raise LLMResponseError(
            f"reply does not match the schema at {where}: {exc.message}"
        ) from None

    by_name = {p.name: p for p in profiles}
    targets = set(entity.targets())
    out: dict[int, list[Candidate]] = {}
    rejected: list[str] = []
    for item in data["mappings"]:
        col = item["column"]
        if col not in by_name:
            rejected.append(f"unknown column {col!r}")
            continue
        p = by_name[col]
        if p.index in out:
            rejected.append(f"column {col!r} answered twice; kept the first")
            continue
        target = item["target"]
        if target is None:
            out[p.index] = []
            continue
        if target not in targets:
            rejected.append(f"column {col!r}: invented target {target!r} is not in the schema")
            out[p.index] = []
            continue
        cited = item["cited_values"]
        present = set(p.values)
        missing = [v for v in cited if v not in present]
        if not cited:
            rejected.append(f"column {col!r} -> {target}: no sample values cited")
            out[p.index] = []
            continue
        if missing:
            rejected.append(
                f"column {col!r} -> {target}: cited values {missing} are not in the column"
            )
            out[p.index] = []
            continue
        reasons = [
            f"model: {item['reason']}" if item["reason"] else "model gave no reason",
            f"cited values {cited} found in the column",
        ]
        out[p.index] = [Candidate(target, float(item["confidence"]), reasons)]
    return out, rejected


def propose(profiles, entity: Entity, provider: Provider, retries: int = 1) -> Mapping:
    messages = build_messages(profiles, entity)
    notes = []
    for attempt in range(retries + 1):
        reply = provider.complete(messages)
        try:
            cands, rejected = validate_response(reply, profiles, entity)
            break
        except LLMResponseError as exc:
            notes.append(f"attempt {attempt + 1}: {exc}")
            messages = messages + [
                {"role": "assistant", "content": reply},
                {"role": "user", "content": f"{RETRY_NOTE} {exc}. Reply again with JSON only."},
            ]
    else:
        mapping = assemble(profiles, entity, {}, f"llm:{provider.name}", MIN_SCORE)
        mapping.notes = notes + ["no usable reply; every column left unmapped"]
        return mapping
    mapping = assemble(profiles, entity, cands, f"llm:{provider.name}", MIN_SCORE)
    by_column = {}
    for r in rejected:
        hit = re.match(r"column '([^']*)'", r)
        if hit:
            by_column.setdefault(hit.group(1), []).append(f"rejected model answer: {r}")
    for p in mapping.proposals:
        if p.target is None:
            p.reasons = by_column.get(p.sources[0]) or ["model answered no match"]
    mapping.notes = notes + [f"rejected: {r}" for r in rejected]
    return mapping


class FakeLLMProvider:
    """A stand-in model for tests and keyless runs. It is a plumbing check, not a model.

    It reads the request JSON out of the prompt and picks, for each column, the target
    whose name is most similar as a string (difflib ratio). It can be told to break its
    own replies: send malformed JSON, invent target names, or cite values that are not
    in the column, so the validation path runs.
    """

    name = "fake"

    def __init__(self, seed: int = 0, malformed_rate=0.0, invent_rate=0.0, bad_cite_rate=0.0):
        self.rng = random.Random(seed)
        self.malformed_rate = malformed_rate
        self.invent_rate = invent_rate
        self.bad_cite_rate = bad_cite_rate
        self.calls = 0

    def complete(self, messages: list[dict]) -> str:
        self.calls += 1
        request = None
        for m in messages:
            hit = re.search(r"<request>\n(.*)\n</request>", m["content"], re.DOTALL)
            if hit:
                request = json.loads(hit.group(1))
        if request is None:
            return '{"mappings": []}'
        retry = any(RETRY_NOTE in m["content"] for m in messages if m["role"] == "user")
        if not retry and self.rng.random() < self.malformed_rate:
            return '{"mappings": [{"column": "' + request["columns"][0]["column"]  # cut off
        from ..headers import normalize_header

        items = []
        names = list(request["targets"])
        for col in request["columns"]:
            norm = normalize_header(col["column"]).normalized
            scored = [
                (difflib.SequenceMatcher(None, norm, t.replace("_", " ")).ratio(), t) for t in names
            ]
            ratio, best = max(scored)
            target = best if ratio >= 0.6 and col["samples"] else None
            cited = col["samples"][:2] if target else []
            if target and self.rng.random() < self.invent_rate:
                target = target + "_text"
            if target and self.rng.random() < self.bad_cite_rate:
                cited = ["N/A (made up)"]
            items.append(
                {
                    "column": col["column"],
                    "target": target,
                    "cited_values": cited,
                    "confidence": round(ratio, 2),
                    "reason": f"name similarity {ratio:.2f}" if target else "nothing similar",
                }
            )
        return json.dumps({"mappings": items})


class OpenAICompatibleProvider:
    """POST /chat/completions on any OpenAI-compatible server. Configured only from env:

    SHEETMAPPER_LLM_BASE_URL  e.g. http://localhost:11434/v1
    SHEETMAPPER_LLM_MODEL     model name the server expects
    SHEETMAPPER_LLM_API_KEY   optional; sent as a bearer token
    """

    def __init__(self, base_url: str | None = None, model: str | None = None, timeout: float = 60):
        self.base_url = (base_url or os.environ.get("SHEETMAPPER_LLM_BASE_URL", "")).rstrip("/")
        self.model = model or os.environ.get("SHEETMAPPER_LLM_MODEL", "")
        if not self.base_url or not self.model:
            raise RuntimeError(
                "set SHEETMAPPER_LLM_BASE_URL and SHEETMAPPER_LLM_MODEL to use a real endpoint"
            )
        self.name = f"openai-compatible:{self.model}"
        self.timeout = timeout

    def complete(self, messages: list[dict]) -> str:  # pragma: no cover - needs a server
        body = json.dumps(
            {
                "model": self.model,
                "messages": messages,
                "temperature": 0,
                "response_format": {"type": "json_object"},
            }
        ).encode()
        headers = {"Content-Type": "application/json"}
        key = os.environ.get("SHEETMAPPER_LLM_API_KEY")
        if key:
            headers["Authorization"] = f"Bearer {key}"
        req = urllib.request.Request(f"{self.base_url}/chat/completions", body, headers)
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read())
        return data["choices"][0]["message"]["content"]
