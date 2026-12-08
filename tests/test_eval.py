from sheetmapper.evaluate import Counts, compare_records, markdown_table, score_case, values_equal
from sheetmapper.mapping import Mapping, Proposal
from sheetmapper.reader import build_sheet
from sheetmapper.transforms import transform_key


def P(sources, target, transform, confidence=0.9):
    return Proposal(sources, target, transform, confidence, [], "t")


ROWS = [
    ["ID", "Name", "Created", "Fax", "Addr 1", "Addr 2"],
    ["C-1", "Maria Okafor", "03/04/2024", "512-555-0100", "1 Elm St", "Apt 3"],
    ["C-2", "James Smith", "03/05/2024", "512-555-0101", "9 Oak Ave", ""],
]
GOLD = {
    "file": "x.csv",
    "entity": "customers",
    "columns": [
        {"source": "ID", "target": "customer_id", "transform": {"op": "copy"}},
        {
            "source": "Name",
            "target": "full_name",
            "transform": {"op": "split_name", "order": "first_last"},
        },
        {
            "source": "Created",
            "target": "created_at",
            "transform": {"op": "parse_date", "format": "%m/%d/%Y"},
        },
        {"source": "Fax", "target": None, "transform": None},
        {"source": "Addr 1", "target": "street", "transform": {"op": "copy"}},
        {"source": "Addr 2", "target": "street", "transform": None, "merge_into": "street"},
    ],  # fmt: skip
    "records": [
        {
            "customer_id": "C-1",
            "first_name": "Maria",
            "last_name": "Okafor",
            "created_at": "2024-03-04",
            "street": "1 Elm St Apt 3",
        },
        {
            "customer_id": "C-2",
            "first_name": "James",
            "last_name": "Smith",
            "created_at": "2024-03-05",
            "street": "9 Oak Ave",
        },
    ],  # fmt: skip
}


def test_perfect_mapping_scores_full_marks(schema):
    sheet = build_sheet(ROWS, "x.csv")
    m = Mapping("customers", [
        P(["ID"], "customer_id", {"op": "copy"}),
        P(["Name"], "full_name", {"op": "split_name", "order": "first_last"}),
        P(["Created"], "created_at", {"op": "parse_date", "format": "%m/%d/%Y"}),
        P(["Fax"], None, None, confidence=0.95),
        P(["Addr 1", "Addr 2"], "street", {"op": "copy"}),
    ])  # fmt: skip
    c = score_case(GOLD, sheet, m, schema.entity("customers"))
    s = c.summary()
    assert (c.mapped_correct, c.mapped_total) == (5, 5)
    assert (c.nomatch_correct, c.nomatch_total) == (1, 1)
    assert (c.transform_correct, c.transform_total) == (5, 5)
    assert (c.high_correct, c.high_total, c.columns_total) == (6, 6, 6)
    assert s["rows_correct_rate"] == 1.0 and c.rows_silent_wrong == 0


def test_errors_are_counted_where_they_belong(schema):
    sheet = build_sheet(ROWS, "x.csv")
    m = Mapping("customers", [
        P(["ID"], "customer_id", {"op": "copy"}),
        P(["Name"], "full_name", {"op": "split_name", "order": "first_last"}),
        # right target, wrong day/month order: silently wrong dates
        P(["Created"], "created_at", {"op": "parse_date", "format": "%d/%m/%Y"}),
        P(["Fax"], "phone", {"op": "parse_phone"}, confidence=0.95),  # should be no match
        P(["Addr 1"], "street", {"op": "copy"}, confidence=0.5),  # merge missed
        P(["Addr 2"], None, None, confidence=0.5),
    ])  # fmt: skip
    c = score_case(GOLD, sheet, m, schema.entity("customers"))
    assert (c.mapped_correct, c.mapped_total) == (4, 5)  # Addr 2 should map to street
    assert (c.nomatch_correct, c.nomatch_total) == (0, 1)
    assert (c.high_correct, c.high_total) == (3, 4)  # Fax high and wrong
    # transforms judged on the 4 right targets: Created format wrong, Addr 1 not merged
    assert (c.transform_correct, c.transform_total) == (2, 4)
    assert c.rows_correct == 0
    assert c.rows_silent_wrong == 2


def test_rows_missing_a_field_count_as_incomplete(schema):
    sheet = build_sheet(ROWS, "x.csv")
    m = Mapping("customers", [
        P(["ID"], "customer_id", {"op": "copy"}),
        P(["Name"], "full_name", {"op": "split_name", "order": "first_last"}),
        P(["Addr 1", "Addr 2"], "street", {"op": "copy"}),
    ])  # fmt: skip
    c = score_case(GOLD, sheet, m, schema.entity("customers"))
    assert c.rows_incomplete == 2 and c.rows_silent_wrong == 0


def test_record_comparison():
    assert compare_records({"a": 1.004, "b": None}, {"a": 1.0}) == "correct"
    assert compare_records({"a": 1.0}, {"a": 1.0, "b": "x"}) == "incomplete"
    assert compare_records({"a": 1.0, "c": 2}, {"a": 1.0}) == "wrong"
    assert values_equal(True, True) and not values_equal(True, 1)


def test_transform_keys():
    assert transform_key({"op": "parse_date", "format": "%m/%d/%Y"}) == (
        "parse_date", ("format", "%m/%d/%Y"))  # fmt: skip
    assert transform_key({"op": "copy"}, 2) == ("merge",)
    assert transform_key(None) == ("none",)


def test_counts_add_and_table():
    a, b = Counts(mapped_total=2, mapped_correct=1), Counts(mapped_total=2, mapped_correct=2)
    a.add(b)
    assert a.summary()["mapping_accuracy"] == 0.75
    assert a.summary()["no_match_recall"] is None
    report = {"tiers": {"deterministic": {**a.summary(), "errors": []}}}
    assert "| deterministic | 75.0% (3/4) | n/a (0/0)" in markdown_table(report)
