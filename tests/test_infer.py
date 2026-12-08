import pytest

from sheetmapper import values as V
from sheetmapper.headers import normalize_header
from sheetmapper.infer import profile_column


def kinds(header, values):
    return profile_column(0, header, values).kinds


@pytest.mark.parametrize(
    ("values", "fmt"),
    [
        (["2024-03-14", "2023-11-02"], "%Y-%m-%d"),
        (["03/14/2024", "11/02/2023"], "%m/%d/%Y"),
        (["14/03/2024", "02/11/2023"], "%d/%m/%Y"),
        (["14.03.2024", "02.11.2023"], "%d.%m.%Y"),
        (["03/14/24", "11/02/23"], "%m/%d/%y"),
        (["14-Mar-2024", "02-Nov-2023"], "%d-%b-%Y"),
        (["2024-03-14 09:30:00", "2023-11-02 17:00:00"], "%Y-%m-%d %H:%M:%S"),
    ],
)
def test_date_formats(values, fmt):
    k = kinds("Date", values)["date"]
    assert k.params["format"] == fmt
    assert k.rate == 1.0


def test_ambiguous_dates_follow_the_header_hint():
    vals = ["03/04/2024", "05/06/2024", "07/08/2024"]
    us = kinds("Created", vals)["date"]
    assert us.params["format"] == "%m/%d/%Y"
    assert "no day above 12" in us.params["ambiguous"]
    eu = kinds("Created (DD/MM/YYYY)", vals)["date"]
    assert eu.params["format"] == "%d/%m/%Y"


def test_a_few_dates_in_another_format_are_reported():
    k = kinds("Created (MM/DD)", ["03/14/2024", "11/02/2023", "2024-01-05"])["date"]
    assert k.params["format"] == "%m/%d/%Y"
    assert (k.matched, k.total) == (2, 3)
    assert "2024-01-05" in k.failures


@pytest.mark.parametrize(
    ("values", "decimal", "currency"),
    [
        (["$1,234.50", "$99.00", "$12,000.00"], ".", "USD"),
        (["1.234,50 €", "99,00 €"], ",", "EUR"),
        (["1.234,50", "7,25", "12.000,00"], ",", None),
        (["1234.5", "99", "0.25"], ".", None),
        (["USD 1,200.00", "USD 15.00"], ".", "USD"),
    ],
)
def test_money_and_decimal_separators(values, decimal, currency):
    k = kinds("Amount", values)
    assert k["number"].params["decimal"] == decimal
    assert k["number"].rate == 1.0
    if currency:
        assert k["money"].params["currency"] == currency


def test_number_values_parse():
    assert V.parse_number("$1,234.50") == 1234.5
    assert V.parse_number("1.234,50", ",") == 1234.5
    assert V.parse_number("(12.00)") == -12.0
    assert V.parse_number("1 234,50 €", ",") == 1234.5
    with pytest.raises(ValueError):
        V.parse_number("12 apples")


def test_phone_with_extensions():
    k = kinds("PHONE#", ["(512) 555-0142 ext. 31", "512.555.0101 x4", "+1 512-555-0199"])
    assert k["phone"].rate == 1.0
    assert k["phone"].params["extensions"] == 2
    assert V.parse_phone("(512) 555-0142 ext. 31") == "+15125550142x31"
    assert V.parse_phone("1-512-555-0142") == "+15125550142"
    with pytest.raises(ValueError):
        V.parse_phone("555-0142")


def test_email():
    k = kinds("E-mail", ["a@example.com", "B.C@Example.org", "not an email"])
    assert (k["email"].matched, k["email"].total) == (2, 3)
    assert V.parse_email(" Mailto:B.C@Example.ORG ") == "b.c@example.org"


@pytest.mark.parametrize(
    "vocab",
    [["Yes", "No"], ["Y", "N"], ["TRUE", "FALSE"], ["1", "0", "1"], ["x", "", "X"], ["ja", "nein"]],
)
def test_boolean_vocabularies(vocab):
    k = kinds("Active?", vocab)
    assert k["boolean"].rate == 1.0


def test_parse_bool_values():
    assert V.parse_bool("Yes") is True and V.parse_bool("n") is False
    assert V.parse_bool("TRUE") is True and V.parse_bool("0") is False
    with pytest.raises(ValueError):
        V.parse_bool("maybe")


def test_units_in_values_and_in_the_header():
    k = kinds("Length", ["12 ft", "3.5 m", "140 cm", "6'"])
    assert k["unit"].params["dimension"] == "length"
    assert k["unit"].rate == 1.0
    assert V.parse_unit("3.5 m", "length") == 11.48
    assert V.parse_unit("140 cm", "length") == 4.59
    assert V.parse_unit("96 in", "length") == 8.0
    assert V.parse_unit("2", "weight", "kg") == 4.41
    assert V.parse_unit("3,81", "length", "m") == 12.5
    header_unit = kinds("Weight (kg)", ["1.5", "2.25"])
    assert header_unit["unit"].params == {"dimension": "weight", "units": "kg", "from_header": True}
    with pytest.raises(ValueError):
        V.parse_unit("5 kg", "length")


def test_city_state_zip_and_names():
    k = kinds("Location", ["Austin, TX 78701", "Boston, MA 02134-1120"])
    assert k["city_state_zip"].rate == 1.0
    assert V.split_city_state_zip("St. Paul, MN 55101") == ("St. Paul", "MN", "55101")
    names = kinds("Client", ["Okafor, Maria", "Nguyen, Chen"])
    assert names["person_name"].params["order"] == "last, first"
    assert V.split_name("Okafor, Maria") == ("Maria", "Okafor")
    assert V.split_name("Dr. Mary Ann Smith") == ("Mary Ann", "Smith")
    assert not V.looks_like_person_name("Bluefin Outfitters LLC")


def test_zip_padding_and_percent():
    assert V.parse_zip("2134") == "02134"
    assert V.parse_zip("2134.0") == "02134"
    assert V.parse_zip("97205-1123") == "97205-1123"
    with pytest.raises(ValueError):
        V.parse_zip("ABC12")
    assert V.parse_percent("15%") == 15.0
    assert V.parse_percent("0.15") == 15.0
    assert V.parse_percent("15,0 %", ",") == 15.0


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("Cust Nm", "customer name"),
        ("PHONE#", "phone number"),
        ("Zip/Postal", "zip postal"),
        ("Created (MM/DD)", "created"),
        ("E-Mail Address", "email address"),
        ("ADDR2", "address 2"),
        ("customerName", "customer name"),
        ("Credit $", "credit"),
        ("Weight kg", "weight"),
    ],
)
def test_header_normalization(raw, normalized):
    assert normalize_header(raw).normalized == normalized


def test_header_hints_are_kept():
    h = normalize_header("Created (MM/DD)")
    assert h.date_order == "md"
    assert normalize_header("Length (m)").unit == "m"
    assert normalize_header("Price (USD)").currency == "USD"
