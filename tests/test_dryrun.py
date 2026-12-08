from sheetmapper.dryrun import apply_mapping, clean_records, dry_run
from sheetmapper.mapping import Mapping, Proposal


def prop(sources, target, transform, decision="accepted", join=" "):
    return Proposal(sources, target, transform, 0.9, [], "test", decision, join)


CSV = """
Order #,Customer,Ordered,Total,Status,Gift?,Rep
SO-1,C-1,03/14/2024,"$1,234.50",Shipped,Y,jlee
SO-2,,03/15/2024,$10.00,Shiped,N,jlee
SO-3,C-3,2024-03-16,$5.00,complete,,kim
SO-4,C-4,03/17/2024,ten dollars,paid,maybe,kim
,,,,,,
TOTAL,,,"$1,249.50",,,
"""


def setup(sheet_from):
    import csv
    import io

    from sheetmapper.reader import build_sheet

    sheet = build_sheet(list(csv.reader(io.StringIO(CSV.strip()))), "orders.csv")
    mapping = Mapping(
        "orders",
        [
            prop(["Order #"], "order_id", {"op": "copy"}),
            prop(["Customer"], "customer_id", {"op": "copy"}),
            prop(["Ordered"], "order_date", {"op": "parse_date", "format": "%m/%d/%Y"}),
            prop(["Total"], "total_amount", {"op": "parse_number", "decimal": "."}),
            prop(["Status"], "status", {"op": "map_enum"}),
            prop(["Gift?"], "is_gift", {"op": "parse_bool"}),
            prop(["Rep"], None, None, decision="skipped"),
        ],
    )
    return sheet, mapping


def test_report_counts(sheet_from, schema):
    sheet, mapping = setup(sheet_from)
    r = dry_run(sheet, mapping, schema.entity("orders"))
    assert r["rows_total"] == 4
    assert r["rows_ok"] == 1
    assert r["rows_failing"] == 3
    assert r["failure_reasons"] == {
        "customer_id: required field is empty": 1,
        "order_date: date in a different format": 1,
        "total_amount: is not a number (decimal separator '.')": 1,
    }
    assert [d["reason"] for d in r["dropped_rows"]] == ["blank row", "totals row"]
    assert r["unmapped_columns"] == ["Rep"]
    assert r["unmapped_required"] == []


def test_enum_misses_come_with_suggestions(sheet_from, schema):
    sheet, mapping = setup(sheet_from)
    r = dry_run(sheet, mapping, schema.entity("orders"))
    assert r["enum_misses"]["status"] == {"Shiped": {"count": 1, "suggestion": "shipped"}}


def test_nulls_and_coercions(sheet_from, schema):
    sheet, mapping = setup(sheet_from)
    r = dry_run(sheet, mapping, schema.entity("orders"))
    # optional fields that could not be read become empty, and are counted
    assert r["nulls_introduced"]["status"] == 1
    assert r["nulls_introduced"]["is_gift"] == 1
    assert r["coerced"]["total_amount"]["examples"][0] == ["$1,234.50", 1234.5]
    assert r["coerced"]["status"]["count"] == 2  # Shipped, complete -> delivered; paid unchanged
    warned = {(w["row"], w["field"]) for w in r["warnings"]}
    assert (3, "status") in warned and (5, "is_gift") in warned


def test_records_and_clean_import(sheet_from, schema):
    sheet, mapping = setup(sheet_from)
    results = apply_mapping(sheet, mapping, schema.entity("orders"))
    assert results[0].record["total_amount"] == 1234.5
    assert results[0].record["status"] == "shipped"
    assert results[2].record["status"] == "delivered"  # alias
    assert results[2].record["is_gift"] is None  # blank cell
    ok = clean_records(results)
    assert len(ok) == 1 and "_coerced" not in ok[0]


def test_unmapped_required_fields_are_listed(sheet_from, schema):
    sheet, mapping = setup(sheet_from)
    mapping.proposals = mapping.proposals[:1]
    r = dry_run(sheet, mapping, schema.entity("orders"))
    assert set(r["unmapped_required"]) == {"customer_id", "order_date", "total_amount"}
    assert r["rows_ok"] == 0


def test_split_and_merge(schema):
    from sheetmapper.reader import build_sheet

    sheet = build_sheet(
        [
            ["ID", "Name", "Where", "Addr 1", "Addr 2"],
            ["C-1", "Okafor, Maria", "Austin, Tex. 78701", "1 Elm St", "Apt 3"],
            ["C-2", "Smith, James", "Boston, MA 2134", "9 Oak Ave", ""],
        ],
        "c.csv",
    )
    mapping = Mapping(
        "customers",
        [
            prop(["ID"], "customer_id", {"op": "copy"}),
            prop(["Name"], "full_name", {"op": "split_name", "order": "last_first"}),
            prop(["Where"], "city_state_zip", {"op": "split_city_state_zip"}),
            prop(["Addr 1", "Addr 2"], "street", {"op": "copy"}),
        ],
    )
    results = apply_mapping(sheet, mapping, schema.entity("customers"))
    first = results[0].record
    assert (first["first_name"], first["last_name"]) == ("Maria", "Okafor")
    assert (first["city"], first["state"], first["postal_code"]) == ("Austin", "TX", "78701")
    assert first["street"] == "1 Elm St Apt 3"
    second = results[1]
    assert second.record["street"] == "9 Oak Ave"
    # a 4-digit ZIP does not fit 'City, ST 12345': the parts become empty, with a warning
    assert second.ok and second.record["city"] is None
    assert second.warnings[0]["field"] == "city_state_zip"
