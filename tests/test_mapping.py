from sheetmapper.infer import profile_sheet
from sheetmapper.tiers import combined, deterministic, embedding
from sheetmapper.tiers.embedding import HashingEmbedder

MESSY = """
Cust Nm,PHONE#,Zip/Postal,Created (MM/DD),Credit $,Active (Y/N),Addr 1,Addr 2,Row Color
Maria Okafor,(512) 555-0142 ext. 31,78701,03/14/2024,"$1,234.50",Y,412 Alder St,Apt 3,blue
James Smith,512.555.0101,2134,11/02/2023,$99.00,N,9 Elm St,,red
Aisha Patel,512-555-0199,97205,01/30/2024,"$2,500.00",Y,77 Fir Ct,Suite 2,
"""


def messy_sheet(sheet_from):
    import csv
    import io

    from sheetmapper.reader import build_sheet

    rows = list(csv.reader(io.StringIO(MESSY.strip())))
    return build_sheet(rows, "messy.csv")


def by_source(mapping):
    return {p.sources[0]: p for p in mapping.proposals}


def test_deterministic_maps_messy_headers(sheet_from, schema, synonyms):
    sheet = messy_sheet(sheet_from)
    profiles = profile_sheet(sheet)
    m = deterministic.propose(profiles, schema.entity("customers"), synonyms)
    got = by_source(m)
    assert got["Cust Nm"].target == "full_name"
    assert got["Cust Nm"].transform == {"op": "split_name", "order": "first_last"}
    assert got["PHONE#"].target == "phone"
    assert got["Zip/Postal"].target == "postal_code"
    assert got["Zip/Postal"].transform == {"op": "parse_zip"}
    assert got["Created (MM/DD)"].target == "created_at"
    assert got["Created (MM/DD)"].transform == {"op": "parse_date", "format": "%m/%d/%Y"}
    assert got["Credit $"].transform == {"op": "parse_number", "decimal": "."}
    assert got["Active (Y/N)"].target == "is_active"
    assert got["Row Color"].target is None
    assert got["Row Color"].reasons  # says why
    assert got["Cust Nm"].level == "high"


def test_address_lines_merge_into_one_target(sheet_from, schema, synonyms):
    profiles = profile_sheet(messy_sheet(sheet_from))
    m = deterministic.propose(profiles, schema.entity("customers"), synonyms)
    street = [p for p in m.proposals if p.target == "street"]
    assert len(street) == 1
    assert street[0].sources == ["Addr 1", "Addr 2"]
    assert street[0].join == " "
    assert not any(p.sources == ["Addr 2"] for p in m.proposals)


def test_area_code_merges_before_the_number(sheet_from, schema, synonyms):
    sheet = sheet_from(
        """
Customer ID,Area Code,Phone
C-1,512,555-0142
C-2,503,555-0101
"""
    )
    m = deterministic.propose(profile_sheet(sheet), schema.entity("customers"), synonyms)
    phone = next(p for p in m.proposals if p.target == "phone")
    assert phone.sources == ["Area Code", "Phone"]
    assert phone.join == ""


def test_targets_are_used_once(sheet_from, schema, synonyms):
    sheet = sheet_from(
        """
Email,E-mail Address,Customer ID
a@example.com,a@example.com,C-1
b@example.com,b@example.com,C-2
"""
    )
    m = deterministic.propose(profile_sheet(sheet), schema.entity("customers"), synonyms)
    emails = [p for p in m.proposals if p.target == "email"]
    assert len(emails) == 1
    loser = next(p for p in m.proposals if p.target is None)
    assert "already taken" in loser.reasons[0]


def test_values_alone_can_map_a_column(sheet_from, schema, synonyms):
    sheet = sheet_from(
        """
Customer ID,Contact Info
C-1,maria@example.com
C-2,james@example.com
"""
    )
    m = deterministic.propose(profile_sheet(sheet), schema.entity("customers"), synonyms)
    p = by_source(m)["Contact Info"]
    assert p.target == "email"
    assert p.level == "medium"


def test_type_mismatch_lowers_the_score(sheet_from, schema, synonyms):
    sheet = sheet_from(
        """
Customer ID,Created
C-1,banana
C-2,apple
"""
    )
    m = deterministic.propose(profile_sheet(sheet), schema.entity("customers"), synonyms)
    assert by_source(m)["Created"].target is None


def test_embedding_and_combined_tiers_run_with_a_stub_embedder(sheet_from, schema, synonyms):
    profiles = profile_sheet(messy_sheet(sheet_from))
    ent = schema.entity("customers")
    emb = embedding.propose(profiles, ent, HashingEmbedder())
    assert {p.tier for p in emb.proposals} == {"embedding"}
    comb = combined.propose(profiles, ent, synonyms, HashingEmbedder())
    got = by_source(comb)
    assert got["PHONE#"].target == "phone"
    assert any("agree" in r for r in got["PHONE#"].reasons) or got["PHONE#"].confidence >= 0.85


def test_embedding_only_match_is_never_high(schema):
    from sheetmapper.mapping import Candidate

    det = {0: []}
    emb = {0: [Candidate("company", 1.0, ["emb"])]}
    merged = combined.merge_scores(det, emb)
    assert merged[0][0].score < 0.85


def test_mapping_round_trips_through_json(sheet_from, schema, synonyms, tmp_path):
    from sheetmapper.mapping import Mapping

    m = deterministic.propose(
        profile_sheet(messy_sheet(sheet_from)), schema.entity("customers"), synonyms
    )
    m.save(tmp_path / "m.json")
    again = Mapping.load(tmp_path / "m.json")
    assert again.to_dict() == m.to_dict()
