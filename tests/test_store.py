import json
from pathlib import Path

import pytest

from sheetmapper.cli import main
from sheetmapper.infer import profile_sheet
from sheetmapper.reader import build_sheet
from sheetmapper.store import MappingStore, detect_drift, reuse
from sheetmapper.tiers import deterministic

ORIGINAL = [
    ["Cust #", "Cust Nm", "Email Address", "Created (MM/DD)", "Rep"],
    ["C-1", "Maria Okafor", "maria@example.com", "03/14/2024", "jlee"],
    ["C-2", "James Smith", "james@example.com", "11/02/2023", "kim"],
]


def analyze(rows, schema, synonyms):
    sheet = build_sheet(rows, "x.csv")
    profiles = profile_sheet(sheet)
    ent = schema.entity("customers")
    return sheet, profiles, ent, deterministic.propose(profiles, ent, synonyms)


@pytest.fixture
def saved(tmp_path, schema, synonyms):
    store = MappingStore(tmp_path)
    _, profiles, _, mapping = analyze(ORIGINAL, schema, synonyms)
    store.confirm("Acme Tools", mapping, profiles)
    return store


def test_confirm_marks_every_proposal(saved):
    data = saved.load("Acme Tools")
    decisions = {p["sources"][0]: p["decision"] for p in data["mapping"]["proposals"]}
    assert decisions["Cust Nm"] == "accepted"
    assert decisions["Rep"] == "skipped"
    assert saved.path("Acme Tools").name == "acme-tools.json"
    assert [c["header"] for c in data["columns"]] == ORIGINAL[0]


def test_same_headers_reuse_everything(saved, schema, synonyms):
    rows = [ORIGINAL[0], ["C-9", "Ava Kim", "ava@example.com", "01/05/2025", "kim"]]
    _, profiles, ent, fresh = analyze(rows, schema, synonyms)
    mapping, drift = reuse(saved.load("Acme Tools"), profiles, ent, fresh)
    assert drift.clean and not drift.reordered
    assert all(p.tier == "saved" for p in mapping.proposals)
    assert {p.decision for p in mapping.proposals} == {"accepted", "skipped"}
    assert mapping.for_source("Cust Nm").reasons[0].startswith("confirmed for this customer")


def test_reordered_columns_are_still_clean(saved):
    order = [4, 0, 1, 3, 2]
    rows = [[r[i] for i in order] for r in ORIGINAL]
    drift = detect_drift(saved.load("Acme Tools"), profile_sheet(build_sheet(rows, "x.csv")))
    assert drift.clean and drift.reordered


def test_rename_add_remove_and_format_change(saved, schema, synonyms):
    rows = [
        ["Cust #", "Customer Name", "Email Address", "Created (MM/DD)", "Phone"],
        ["C-1", "Maria Okafor", "maria@example.com", "2024-03-14", "512-555-0142"],
        ["C-2", "James Smith", "james@example.com", "2023-11-02", "512-555-0101"],
    ]
    _, profiles, ent, fresh = analyze(rows, schema, synonyms)
    data = saved.load("Acme Tools")
    drift = detect_drift(data, profiles)
    assert not drift.clean
    assert drift.renamed == [("Cust Nm", "Customer Name")]
    assert drift.added == ["Phone"] and drift.removed == ["Rep"]
    assert drift.format_changes == ["Created (MM/DD): date_format was %m/%d/%Y, now %Y-%m-%d"]

    mapping, _ = reuse(data, profiles, ent, fresh)
    renamed = mapping.for_source("Customer Name")
    assert renamed.target == "full_name" and renamed.decision == "proposed"
    assert "renamed" in renamed.reasons[0]
    created = mapping.for_source("Created (MM/DD)")
    assert created.transform == {"op": "parse_date", "format": "%Y-%m-%d"}
    assert created.decision == "proposed"
    phone = mapping.for_source("Phone")
    assert phone.target == "phone" and phone.reasons[0].startswith("new column")
    assert mapping.for_source("Cust #").decision == "accepted"


def test_new_column_cannot_take_a_confirmed_target(saved, schema, synonyms):
    rows = [ORIGINAL[0] + ["E-mail"]] + [r + [r[2]] for r in ORIGINAL[1:]]
    _, profiles, ent, fresh = analyze(rows, schema, synonyms)
    mapping, drift = reuse(saved.load("Acme Tools"), profiles, ent, fresh)
    assert drift.added == ["E-mail"]
    assert mapping.for_source("E-mail").target is None


def write_csv(path, rows):
    path.write_text("\n".join(",".join(r) for r in rows) + "\n")


def test_cli_import_needs_confirmation_and_refuses_on_drift(tmp_path, capsys):
    src = tmp_path / "export.csv"
    write_csv(src, ORIGINAL)
    store = str(tmp_path / "store")
    out = str(tmp_path / "out.jsonl")
    assert main(["import", str(src), "--customer", "acme", "--store", store, "--out", out]) == 2
    m = str(tmp_path / "m.json")
    args = ["propose", str(src), "--entity", "customers", "--tier", "deterministic", "--out", m]
    assert main(args) == 0
    assert main(["confirm", str(src), "--mapping", m, "--customer", "acme", "--store", store]) == 0
    assert main(["import", str(src), "--customer", "acme", "--store", store, "--out", out]) == 0
    records = [json.loads(line) for line in Path(out).read_text().splitlines()]
    assert records[0] == {
        "customer_id": "C-1",
        "first_name": "Maria",
        "last_name": "Okafor",
        "email": "maria@example.com",
        "created_at": "2024-03-14",
    }
    drifted = tmp_path / "next.csv"
    write_csv(
        drifted, [["Cust #", "Name", "Email Address", "Created (MM/DD)", "Rep"]] + ORIGINAL[1:]
    )
    code = main(["import", str(drifted), "--customer", "acme", "--store", store, "--out", out])
    assert code == 3
    assert "refusing" in capsys.readouterr().out


def test_customer_name_needs_a_letter(tmp_path):
    with pytest.raises(ValueError):
        MappingStore(tmp_path).path("  ##  ")
