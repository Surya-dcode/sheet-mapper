import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from sheetmapper.web import create_app  # noqa: E402

CSV = b"""Cust #,Cust Nm,EML,Created (MM/DD),Stylist
C-1,Maria Okafor,maria@example.com,03/14/2024,Dee
C-2,James Smith,james@example.com,11/02/2023,Marco
"""


@pytest.fixture
def client(tmp_path, mapper):
    return TestClient(create_app(tmp_path, mapper))


def upload(client, customer="acme"):
    r = client.post(
        "/api/analyze",
        files={"file": ("export.csv", CSV, "text/csv")},
        data={"entity": "customers", "customer": customer, "tier": "deterministic"},
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_page_and_schema(client):
    assert "sheet-mapper review" in client.get("/").text
    s = client.get("/api/schema").json()
    assert "full_name" in s["entities"]["customers"]["targets"]


def test_review_flow(client, tmp_path):
    state = upload(client)
    props = {p["sources"][0]: p for p in state["mapping"]["proposals"]}
    assert props["Cust Nm"]["target"] == "full_name"
    assert state["drift"] is None
    cols = {c["name"]: c for c in state["columns"]}
    assert cols["EML"]["kind"] == "email"

    # reviewer maps Stylist to company (a change), then runs the dry run
    props["Stylist"].update(target="company", decision="changed")
    report = client.post("/api/dryrun", json={"token": state["token"], "mapping": state["mapping"]})
    assert report.status_code == 200
    assert report.json()["rows_ok"] == 2

    r = client.post("/api/confirm", json={"token": state["token"], "mapping": state["mapping"],
                                          "customer": "acme"})  # fmt: skip
    assert r.status_code == 200
    assert (tmp_path / "acme.json").exists()

    again = upload(client)
    assert again["drift"]["clean"] is True
    stylist = next(p for p in again["mapping"]["proposals"] if p["sources"] == ["Stylist"])
    assert stylist["target"] == "company" and stylist["decision"] == "changed"


def test_two_columns_on_one_field_is_refused(client):
    state = upload(client)
    for p in state["mapping"]["proposals"]:
        if p["sources"] == ["Stylist"]:
            p.update(target="email", decision="changed")
    r = client.post("/api/dryrun", json={"token": state["token"], "mapping": state["mapping"]})
    assert r.status_code == 400
    assert "mapped from both" in r.json()["detail"]


def test_confirm_needs_required_fields(client):
    state = upload(client)
    for p in state["mapping"]["proposals"]:
        if p["sources"] == ["Cust #"]:
            p["decision"] = "skipped"
    r = client.post("/api/confirm", json={"token": state["token"], "mapping": state["mapping"],
                                          "customer": "acme"})  # fmt: skip
    assert r.status_code == 400 and "customer_id" in r.json()["detail"]


def test_bad_inputs(client):
    r = client.post("/api/analyze", files={"file": ("x.csv", b"1,2\n3,4\n")},
                    data={"entity": "customers"})  # fmt: skip
    assert r.status_code == 400
    r = client.post("/api/analyze", files={"file": ("x.csv", CSV)}, data={"entity": "planets"})
    assert r.status_code == 400
    assert client.post("/api/dryrun", json={"token": "nope", "mapping": {}}).status_code == 404
