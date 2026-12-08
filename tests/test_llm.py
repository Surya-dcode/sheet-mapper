import json

import pytest

from sheetmapper.infer import profile_sheet
from sheetmapper.tiers.llm import (
    FakeLLMProvider,
    LLMResponseError,
    build_messages,
    propose,
    validate_response,
)

CSV = """
Cust Nm,EML,Stylist
Maria Okafor,maria@example.com,Dee
James Smith,james@example.com,Marco
"""


@pytest.fixture
def ctx(sheet_from, schema):
    return profile_sheet(sheet_from(CSV)), schema.entity("customers")


def reply(*items):
    return json.dumps({"mappings": list(items)})


def item(column, target, cited, confidence=0.9, reason="r"):
    return {"column": column, "target": target, "cited_values": cited,
            "confidence": confidence, "reason": reason}  # fmt: skip


def test_valid_reply(ctx):
    profiles, ent = ctx
    cands, rejected = validate_response(
        reply(item("Cust Nm", "full_name", ["Maria Okafor"]), item("Stylist", None, [])),
        profiles,
        ent,
    )
    assert cands[0][0].target == "full_name"
    assert cands[2] == []  # an explicit no match
    assert rejected == []


@pytest.mark.parametrize(
    "text",
    [
        '{"mappings": [{"column": "Cust Nm"',  # cut off
        "Sure! Here is the mapping: Cust Nm -> full_name",
        "",
    ],
)
def test_malformed_json_is_rejected(ctx, text):
    profiles, ent = ctx
    with pytest.raises(LLMResponseError, match="not valid JSON"):
        validate_response(text, profiles, ent)


@pytest.mark.parametrize(
    "data",
    [
        {"mapping": []},
        {"mappings": [{"column": "Cust Nm", "target": "full_name"}]},
        {"mappings": [item("Cust Nm", "full_name", ["Maria Okafor"], confidence=1.7)]},
        {"mappings": [{**item("Cust Nm", "full_name", ["Maria Okafor"]), "extra": 1}]},
        {"mappings": [item("Cust Nm", 5, ["Maria Okafor"])]},
    ],
)
def test_schema_violations_are_rejected(ctx, data):
    profiles, ent = ctx
    with pytest.raises(LLMResponseError, match="does not match the schema"):
        validate_response(json.dumps(data), profiles, ent)


def test_fenced_json_is_accepted(ctx):
    profiles, ent = ctx
    text = "```json\n" + reply(item("EML", "email", ["maria@example.com"])) + "\n```"
    cands, _ = validate_response(text, profiles, ent)
    assert cands[1][0].target == "email"


def test_invented_target_is_rejected(ctx):
    profiles, ent = ctx
    cands, rejected = validate_response(
        reply(item("Stylist", "stylist_name", ["Dee"])), profiles, ent
    )
    assert cands[2] == []
    assert "invented target 'stylist_name'" in rejected[0]


def test_citations_must_come_from_the_column(ctx):
    profiles, ent = ctx
    cands, rejected = validate_response(
        reply(item("EML", "email", ["someone@else.com"]), item("Cust Nm", "full_name", [])),
        profiles,
        ent,
    )
    assert cands[1] == [] and cands[0] == []
    assert "not in the column" in rejected[0]
    assert "no sample values cited" in rejected[1]


def test_unknown_and_duplicate_columns(ctx):
    profiles, ent = ctx
    _, rejected = validate_response(
        reply(
            item("Nope", "email", ["x"]),
            item("EML", "email", ["maria@example.com"]),
            item("EML", "company", ["maria@example.com"]),
        ),
        profiles,
        ent,
    )
    assert "unknown column 'Nope'" in rejected[0]
    assert "answered twice" in rejected[1]


def test_retry_after_malformed_reply(ctx):
    profiles, ent = ctx
    provider = FakeLLMProvider(seed=0, malformed_rate=1.0)
    m = propose(profiles, ent, provider)
    assert provider.calls == 2
    assert "not valid JSON" in m.notes[0]
    assert any(p.target for p in m.proposals)


def test_gives_up_after_retries(ctx):
    profiles, ent = ctx

    class Broken:
        name = "broken"

        def complete(self, messages):
            return "not json"

    m = propose(profiles, ent, Broken(), retries=1)
    assert all(p.target is None for p in m.proposals)
    assert "no usable reply" in m.notes[-1]


def test_rejected_answer_shows_on_the_column(ctx):
    profiles, ent = ctx

    class Inventive:
        name = "inventive"

        def complete(self, messages):
            return reply(item("Stylist", "hair_person", ["Dee"]))

    m = propose(profiles, ent, Inventive())
    stylist = next(p for p in m.proposals if p.sources == ["Stylist"])
    assert stylist.target is None
    assert "invented target" in stylist.reasons[0]


def test_prompt_carries_targets_and_samples(ctx):
    profiles, ent = ctx
    msgs = build_messages(profiles, ent)
    assert "full_name" in msgs[1]["content"]
    assert "maria@example.com" in msgs[1]["content"]
