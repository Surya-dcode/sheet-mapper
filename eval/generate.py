"""Generate the eval set: messy exports from five made-up source systems, with gold answers.

Each file comes from canonical records rendered the way one source system would export
them: its own header names, date and number formats, yes/no words, and layout quirks
(title rows, group headers, totals rows, repeated headers, page breaks). The gold file
records, for every source column, the target field and transform, and for every data row
the values a correct import produces.

    python eval/generate.py --seed 7 --files 32 --out eval/test --hand
    python eval/generate.py --seed 1 --files 15 --out eval/dev

The header variants below were written as plausible exports, separately from the synonym
table the deterministic tier uses; some of them are in that table and many are not.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import random
from datetime import date, datetime, timedelta
from pathlib import Path

FIRST = "Maria James Aisha Chen Liam Sofia Noah Priya Mateo Hannah Omar Grace Lucas Mei Ethan Zara Diego Nora Ravi Elena Samuel Ines Kofi Ava".split()  # noqa: E501
LAST = "Okafor Lindqvist Patel Nguyen Garcia Smith Kowalski Haddad Brennan Rossi Tanaka Mensah Fischer Alvarez Moreau Chowdhury Novak Silva Murphy Dubois Kim Osei Larsen Reyes".split()  # noqa: E501
COMPANIES = [
    "Bluefin Outfitters", "Harbor Lane Bakery", "Northgate Dental", "Quarry Hill Farms",
    "Copperline Electric", "Juniper & Vale", "Redwood Print Co", "Summit Physio",
    "Lantern Books", "Mossbank Supply", "Orchard Street Cafe", "Tidewater Marine",
]  # fmt: skip
PLACES = [
    ("Austin", "TX", "78701"), ("Portland", "OR", "97205"), ("Boston", "MA", "02134"),
    ("Denver", "CO", "80202"), ("Newark", "NJ", "07102"), ("Madison", "WI", "53703"),
    ("Tucson", "AZ", "85701"), ("Providence", "RI", "02903"), ("Raleigh", "NC", "27601"),
    ("Boise", "ID", "83702"), ("Columbus", "OH", "43215"), ("Spokane", "WA", "99201"),
    ("Burlington", "VT", "05401"), ("Savannah", "GA", "31401"), ("Fresno", "CA", "93721"),
]  # fmt: skip
STATE_NAMES = {
    "TX": "Texas", "OR": "Oregon", "MA": "Massachusetts", "CO": "Colorado", "NJ": "New Jersey",
    "WI": "Wisconsin", "AZ": "Arizona", "RI": "Rhode Island", "NC": "North Carolina",
    "ID": "Idaho", "OH": "Ohio", "WA": "Washington", "VT": "Vermont", "GA": "Georgia",
    "CA": "California",
}  # fmt: skip
STREETS = "Alder St|Birch Ave|Cedar Ln|Dogwood Dr|Elm St|Fir Ct|Grove Rd|Hawthorn Way|Ivy Pl|Juniper Blvd".split(  # noqa: E501
    "|"
)  # noqa: E501
UNITS2 = ["Apt 3", "Suite 210", "Unit B", "Apt 12C", "Floor 2"]
AREAS = ["512", "503", "617", "303", "973", "608", "520", "401", "919", "208"]
PRODUCTS = [
    ("PIPE-075-CU", "Copper pipe 3/4 in"), ("CBL-12-2", "Cable 12/2 NM-B"),
    ("TRM-OAK-08", "Oak trim 8 ft"), ("RAIL-AL-10", "Aluminium rail"),
    ("HOSE-50", "Garden hose 50 ft"), ("ROPE-NY-38", "Nylon rope 3/8"),
    ("BRKT-ST-4", "Steel bracket 4 in"), ("LUM-2X4", "Lumber 2x4 stud"),
]  # fmt: skip
NOTES = ["Leave at back door", "Call before delivery", "Gift wrap please", "", "", "", "Fragile"]
STATUSES = ["pending", "paid", "shipped", "delivered", "cancelled", "refunded"]
TIERS = ["bronze", "silver", "gold", "platinum"]

FT_PER = {"ft": 1.0, "m": 3.28084, "cm": 0.0328084, "in": 1 / 12}
LB_PER = {"lb": 1.0, "kg": 2.20462}

# ---------------------------------------------------------------- canonical records


def rand_date(rng, start=date(2022, 1, 1), days=1200):
    return start + timedelta(days=rng.randrange(days))


def make_phone(rng):
    return rng.choice(AREAS), f"{rng.randrange(200, 999)}", f"{rng.randrange(0, 9999):04d}"


def customer(rng, i):
    first, last = rng.choice(FIRST), rng.choice(LAST)
    city, state, zipc = rng.choice(PLACES)
    has_unit = rng.random() < 0.35
    return {
        "customer_id": f"C-{10000 + i * 7 + rng.randrange(7)}",
        "first_name": first,
        "last_name": last,
        "email": f"{first.lower()}.{last.lower()}{rng.randrange(10, 99)}@example.com",
        "phone": make_phone(rng),
        "phone_ext": str(rng.randrange(10, 400)) if rng.random() < 0.25 else None,
        "company": rng.choice(COMPANIES),
        "street1": f"{rng.randrange(10, 9999)} {rng.choice(STREETS)}",
        "street2": rng.choice(UNITS2) if has_unit else "",
        "city": city,
        "state": state,
        "postal_code": zipc,
        "country": "US",
        "created_at": rand_date(rng),
        "is_active": rng.random() < 0.8,
        "credit_limit": rng.choice([500, 1000, 1500, 2500, 5000, 7500, 12000])
        + rng.choice([0, 0, 0.5, 0.25]),
        "tier": rng.choice(TIERS),
    }


def order(rng, i):
    city, state, zipc = rng.choice(PLACES)
    od = rand_date(rng)
    status = rng.choice(STATUSES)
    shipped = status in ("shipped", "delivered", "refunded")
    return {
        "order_id": f"SO-{55000 + i * 3 + rng.randrange(3)}",
        "customer_id": f"C-{10000 + rng.randrange(900)}",
        "order_date": od,
        "ship_date": od + timedelta(days=rng.randrange(1, 9)) if shipped else None,
        "status": status,
        "total_amount": round(rng.uniform(12, 4800), 2),
        "currency": "USD",
        "ship_city": city,
        "ship_state": state,
        "ship_postal_code": zipc,
        "is_gift": rng.random() < 0.15,
        "notes": rng.choice(NOTES),
    }


def line_item(rng, i):
    sku, name = rng.choice(PRODUCTS)
    return {
        "order_id": f"SO-{55000 + (i // 3) * 3}",
        "line_number": i % 3 + 1,
        "sku": sku,
        "product_name": name,
        "quantity": rng.randrange(1, 40),
        "unit_price": round(rng.uniform(1.5, 320), 2),
        "discount_pct": rng.choice([0, 0, 5, 10, 15, 25]),
        "length_ft": round(rng.uniform(1, 40) * 2) / 2,
        "weight_lb": round(rng.uniform(0.2, 60), 1),
        "taxable": rng.random() < 0.7,
    }


# ---------------------------------------------------------------- source systems
#
# Each system: headers per target (one variant is picked per file), value style, layout.

SYSTEMS = {
    "shoplane": {
        "desc": "web shop admin export: snake_case, ISO dates, plain numbers",
        "date": "%Y-%m-%d",
        "decimal": ".",
        "money": "{:.2f}",
        "bool": ("true", "false"),
        "phone": "+1 {a}-{b}-{c}",
        "ext": " x{e}",
        "delimiter": ",",
        "full_name_rate": 0.3,
        "csz_rate": 0.0,
        "headers": {
            "customers": {
                "customer_id": ["customer_id", "id", "cust_id"],
                "first_name": ["first_name", "firstname"],
                "last_name": ["last_name", "lastname"],
                "full_name": ["name", "full_name"],
                "email": ["email", "email_address"],
                "phone": ["phone", "phone_number", "default_phone"],
                "company": ["company", "company_name"],
                "street": ["address1", "street_address"],
                "street2": ["address2"],
                "city": ["city"],
                "state": ["province_code", "state"],
                "postal_code": ["zip", "postal_code"],
                "country": ["country_code"],
                "created_at": ["created_at", "signup_date"],
                "is_active": ["active", "is_active", "accepts_marketing_active"],
                "credit_limit": ["credit_limit"],
                "tier": ["tier", "customer_tier"],
            },
            "orders": {
                "order_id": ["order_id", "name", "order_number"],
                "customer_id": ["customer_id"],
                "order_date": ["created_at", "processed_at", "order_date"],
                "ship_date": ["fulfilled_at", "shipped_at"],
                "status": ["fulfillment_status", "status"],
                "total_amount": ["total_price", "total"],
                "currency": ["currency"],
                "ship_city": ["shipping_city"],
                "ship_state": ["shipping_province_code", "shipping_state"],
                "ship_postal_code": ["shipping_zip"],
                "is_gift": ["gift", "is_gift"],
                "notes": ["note", "notes"],
            },
            "line_items": {
                "order_id": ["order_id", "order_name"],
                "line_number": ["line_number", "position"],
                "sku": ["sku", "variant_sku"],
                "product_name": ["title", "product_title", "name"],
                "quantity": ["quantity", "qty"],
                "unit_price": ["price", "unit_price"],
                "discount_pct": ["discount_percent", "discount"],
                "length_ft": ["length_ft", "length"],
                "weight_lb": ["weight_lb", "grams_weight"],
                "taxable": ["taxable", "requires_tax"],
            },
        },
        "junk": ["tags", "source_name", "updated_at", "admin_graphql_id", "fax"],
    },
    "kontor": {
        "desc": "European ERP: semicolons, dd.mm.yyyy, decimal commas",
        "date": "%d.%m.%Y",
        "decimal": ",",
        "money": "eu",
        "bool": ("1", "0"),
        "phone": "+1 ({a}) {b} {c}",
        "ext": " ext. {e}",
        "delimiter": ";",
        "full_name_rate": 0.0,
        "csz_rate": 0.0,
        "state_style": "name",
        "headers": {
            "customers": {
                "customer_id": ["Customer No.", "Debtor No.", "No."],
                "first_name": ["First Name", "Given Name"],
                "last_name": ["Surname", "Last Name"],
                "email": ["E-Mail", "E-Mail Address"],
                "phone": ["Phone No.", "Telephone"],
                "company": ["Company", "Firm Name"],
                "street": ["Address", "Street"],
                "street2": ["Address 2"],
                "city": ["City", "Town"],
                "state": ["County", "State"],
                "postal_code": ["Post Code", "ZIP Code"],
                "country": ["Country/Region Code", "Country"],
                "created_at": ["Created On", "Registration Date"],
                "is_active": ["Active"],
                "credit_limit": ["Credit Limit (LCY)", "Credit Limit"],
                "tier": ["Customer Price Group", "Price Group"],
            },
            "orders": {
                "order_id": ["Document No.", "Order No."],
                "customer_id": ["Sell-to Customer No.", "Customer No."],
                "order_date": ["Order Date", "Document Date"],
                "ship_date": ["Shipment Date", "Posting Date Shipped"],
                "status": ["Status"],
                "total_amount": ["Amount Including VAT", "Amount"],
                "currency": ["Currency Code"],
                "ship_city": ["Ship-to City"],
                "ship_state": ["Ship-to County"],
                "ship_postal_code": ["Ship-to Post Code"],
                "is_gift": ["Gift"],
                "notes": ["Comment", "Remarks"],
            },
            "line_items": {
                "order_id": ["Document No."],
                "line_number": ["Line No."],
                "sku": ["Item No.", "No."],
                "product_name": ["Description"],
                "quantity": ["Quantity"],
                "unit_price": ["Unit Price Excl. VAT", "Unit Price"],
                "discount_pct": ["Line Discount %"],
                "length_ft": ["Length (m)"],
                "weight_lb": ["Gross Weight (kg)", "Weight (kg)"],
                "taxable": ["VAT Liable", "Taxable"],
            },
        },
        "junk": ["Salesperson Code", "Global Dimension 1 Code", "Last Date Modified", "Fax No."],
    },
    "fieldbook": {
        "desc": "workbook export: title rows, merged group headers, native Excel cells, totals",
        "xlsx": True,
        "date": None,
        "decimal": ".",
        "money": "number",
        "bool": ("Yes", "No"),
        "phone": "{a}-{b}-{c}",
        "ext": " x{e}",
        "full_name_rate": 0.0,
        "csz_rate": 0.0,
        "groups": {
            "customers": {
                "Contact": ["first_name", "last_name", "email", "phone"],
                "Billing Address": ["street", "street2", "city", "state", "postal_code"],
            },
            "orders": {"Ship To": ["ship_city", "ship_state", "ship_postal_code"]},
            "line_items": {"Dimensions": ["length_ft", "weight_lb"]},
        },  # fmt: skip
        "headers": {
            "customers": {
                "customer_id": ["Account #", "Acct No"],
                "first_name": ["First"],
                "last_name": ["Last"],
                "email": ["Email"],
                "phone": ["Phone", "Cell"],
                "company": ["Business Name", "Company"],
                "street": ["Street", "Line 1"],
                "street2": ["Line 2"],
                "city": ["City"],
                "state": ["State"],
                "postal_code": ["Zip"],
                "country": ["Country"],
                "created_at": ["Customer Since", "Start Date"],
                "is_active": ["Active?", "Current"],
                "credit_limit": ["Credit Limit", "Terms Limit"],
                "tier": ["Tier", "Pricing Level"],
            },
            "orders": {
                "order_id": ["Order #", "Work Order"],
                "customer_id": ["Account #", "Customer"],
                "order_date": ["Date", "Order Date"],
                "ship_date": ["Shipped", "Ship Date"],
                "status": ["Status", "Stage"],
                "total_amount": ["Total", "Invoice Total"],
                "currency": ["Currency"],
                "ship_city": ["City"],
                "ship_state": ["State"],
                "ship_postal_code": ["Zip"],
                "is_gift": ["Gift?"],
                "notes": ["Notes", "Job Notes"],
            },
            "line_items": {
                "order_id": ["Order #", "Work Order"],
                "line_number": ["Line", "#"],
                "sku": ["Part #", "Item Code"],
                "product_name": ["Description", "Item"],
                "quantity": ["Qty", "Count"],
                "unit_price": ["Unit Price", "Each"],
                "discount_pct": ["Disc %", "Discount"],
                "length_ft": ["Length (ft)", "Length"],
                "weight_lb": ["Weight (lb)", "Weight"],
                "taxable": ["Taxable?", "Tax"],
            },
        },
        "junk": ["Crew", "Bin Location", "Color Code", "Fax"],
    },
    "oldcrm": {
        "desc": "legacy CRM: ALL_CAPS abbreviations, 2-digit years, Y/N, page breaks",
        "date": "%m/%d/%y",
        "decimal": ".",
        "money": "{:.2f}",
        "bool": ("Y", "N"),
        "phone": "{a}.{b}.{c}",
        "ext": " x{e}",
        "delimiter": ",",
        "full_name_rate": 1.0,
        "name_style": "last_first_upper",
        "csz_rate": 0.7,
        "upper_enums": True,
        "split_phone_rate": 0.4,
        "headers": {
            "customers": {
                "customer_id": ["CUST_ID", "CUST_NO", "CUSTNO"],
                "full_name": ["CUST_NM", "CUSTNAME", "NAME"],
                "email": ["EMAIL_ADDR", "EML"],
                "phone": ["PHONE#", "PH_NBR", "TEL"],
                "area_code": ["AREA_CD", "AREA_CODE"],
                "company": ["CO_NM", "COMPANY"],
                "street": ["ADDR1", "ADDR_LN1"],
                "street2": ["ADDR2", "ADDR_LN2"],
                "city": ["CITY"],
                "state": ["ST", "STATE"],
                "postal_code": ["ZIP", "ZIP_CD"],
                "city_state_zip": ["CITY_ST_ZIP", "CSZ"],
                "created_at": ["CRTD_DT", "OPEN_DT"],
                "is_active": ["ACTV_FLG", "STATUS_FLG"],
                "credit_limit": ["CR_LMT", "CREDIT_LIM"],
                "tier": ["TIER_CD", "LVL"],
            },
            "orders": {
                "order_id": ["ORD_NO", "ORDNUM"],
                "customer_id": ["CUST_NO", "CUST_ID"],
                "order_date": ["ORD_DT", "ENTRY_DT"],
                "ship_date": ["SHIP_DT", "SHP_DT"],
                "status": ["ORD_STAT", "STAT_CD"],
                "total_amount": ["ORD_TOT", "TOT_AMT"],
                "ship_city": ["SHIP_CITY"],
                "ship_state": ["SHIP_ST"],
                "ship_postal_code": ["SHIP_ZIP"],
                "ship_city_state_zip": ["SHIP_CSZ", "SHIPTO_CSZ"],
                "is_gift": ["GIFT_FLG"],
                "notes": ["CMNT", "ORD_NOTES"],
            },
            "line_items": {
                "order_id": ["ORD_NO"],
                "line_number": ["LN_NO", "SEQ"],
                "sku": ["ITEM_NO", "PART_NO"],
                "product_name": ["ITEM_DESC", "DESCR"],
                "quantity": ["QTY_ORD", "QTY"],
                "unit_price": ["UNIT_PRC", "PRC_EA"],
                "discount_pct": ["DISC_PCT"],
                "length_ft": ["LEN"],
                "weight_lb": ["WT_LBS", "WT"],
                "taxable": ["TAX_FLG"],
            },
        },
        "junk": ["REC_TYP", "UPD_USR", "UPD_DT", "FILLER", "FAX#"],
    },
    "tracksheet": {
        "desc": "hand-kept spreadsheet: notes row, $1,234.50, units in cells, typos, totals",
        "date": "%m/%d/%Y",
        "decimal": ".",
        "money": "us",
        "bool": ("Y", "N"),
        "phone": "({a}) {b}-{c}",
        "ext": " ext. {e}",
        "delimiter": ",",
        "full_name_rate": 0.6,
        "csz_rate": 0.3,
        "messy_values": True,
        "headers": {
            "customers": {
                "customer_id": ["Cust #", "Customer ID"],
                "full_name": ["Cust Nm", "Customer", "Name"],
                "first_name": ["First"],
                "last_name": ["Last"],
                "email": ["Email Address", "E-mail"],
                "phone": ["PHONE#", "Phone (w/ ext)", "Best Phone"],
                "company": ["Company / Org", "Business"],
                "street": ["Street Address", "Address"],
                "city": ["City"],
                "state": ["ST", "State"],
                "postal_code": ["Zip/Postal", "ZIP"],
                "city_state_zip": ["City, State Zip", "Location"],
                "created_at": ["Created (MM/DD)", "Date Added", "Customer Since"],
                "is_active": ["Active?", "Still Active (Y/N)"],
                "credit_limit": ["Credit $", "Limit"],
                "tier": ["Level", "Tier"],
            },
            "orders": {
                "order_id": ["Order #", "Invoice #"],
                "customer_id": ["Cust #", "Customer ID"],
                "order_date": ["Ordered (MM/DD)", "Date"],
                "ship_date": ["Shipped On", "Ship Date"],
                "status": ["Status", "Where is it"],
                "total_amount": ["Total $", "Amount"],
                "ship_city": ["Ship City"],
                "ship_state": ["Ship ST"],
                "ship_postal_code": ["Ship Zip"],
                "ship_city_state_zip": ["Ship To", "Deliver To"],
                "is_gift": ["Gift?"],
                "notes": ["Notes", "Comments"],
            },
            "line_items": {
                "order_id": ["Order #"],
                "line_number": ["Line", "Ln"],
                "sku": ["SKU", "Item #"],
                "product_name": ["Item", "Description"],
                "quantity": ["Qty", "How many"],
                "unit_price": ["Price ea", "Unit $"],
                "discount_pct": ["Disc", "% Off"],
                "length_ft": ["Length", "Len"],
                "weight_lb": ["Weight", "Wt"],
                "taxable": ["Tax?", "Taxable (Y/N)"],
            },
        },
        "junk": ["Rep", "Follow up?", "Last Contacted", "Internal Note", "Fax"],
    },
}

JUNK_VALUES = {
    "fax": lambda rng: f"{rng.choice(AREAS)}-{rng.randrange(200, 999)}-{rng.randrange(10000):04d}",
    "date": lambda rng: rand_date(rng, date(2025, 1, 1), 300),
    "code": lambda rng: rng.choice(["A1", "B2", "C3", "D7", "WEB", "POS"]),
    "person": lambda rng: rng.choice(["jlee", "mpatel", "admin", "kowens", "sysbatch"]),
    "text": lambda rng: rng.choice(["call back", "vip?", "", "", "check address", "n/a"]),
    "id": lambda rng: f"gid://shop/Customer/{rng.randrange(10**9)}",
    "yn": lambda rng: rng.choice(["Y", "N", ""]),
}


def junk_kind(name: str) -> str:
    n = name.lower()
    if "fax" in n:
        return "fax"
    if "date" in n or "upd_dt" in n or "updated" in n or "contacted" in n or "modified" in n:
        return "date"
    if "graphql" in n:
        return "id"
    if "follow" in n:
        return "yn"
    if n in ("rep", "salesperson code", "upd_usr", "crew"):
        return "person"
    if "note" in n or n in ("tags", "filler"):
        return "text"
    return "code"


# ---------------------------------------------------------------- value rendering


def fmt_money(style: dict, value: float) -> str:
    m = style["money"]
    if m == "eu":
        whole, frac = f"{value:,.2f}".split(".")
        return f"{whole.replace(',', '.')},{frac}"
    if m == "us":
        return f"${value:,.2f}"
    if m == "number":
        return value
    return m.format(value)


def fmt_decimal(style: dict, value: float, places=2) -> str:
    text = f"{value:.{places}f}"
    return text.replace(".", ",") if style["decimal"] == "," else text


def fmt_date(style: dict, d: date, rng, messy: bool):
    if style.get("xlsx"):
        return datetime(d.year, d.month, d.day)
    if messy and rng.random() < 0.06:
        return d.isoformat()  # someone typed it differently
    return d.strftime(style["date"])


def fmt_bool(style: dict, value: bool) -> str:
    return style["bool"][0] if value else style["bool"][1]


def fmt_phone(style, rec):
    a, b, c = rec["phone"]
    text = style["phone"].format(a=a, b=b, c=c)
    if rec.get("phone_ext"):
        text += style["ext"].format(e=rec["phone_ext"])
    return text


def canonical_phone(rec):
    a, b, c = rec["phone"]
    out = f"+1{a}{b}{c}"
    return f"{out}x{rec['phone_ext']}" if rec.get("phone_ext") else out


def fmt_enum(style, value, field, rng):
    if field in ("state", "ship_state"):
        if style.get("state_style") == "name":
            return STATE_NAMES[value]
        return value
    if style.get("upper_enums"):
        up = {"cancelled": "CANCELED", "delivered": "COMPLETE", "pending": "OPEN"}
        return up.get(value, value.upper())
    if field == "tier" and style.get("money") == "eu":
        return {"bronze": "STANDARD", "silver": "SILVER", "gold": "PREMIUM", "platinum": "VIP"}[
            value
        ]
    if field == "status" and style.get("money") == "eu":
        return {"pending": "Open", "paid": "Invoiced", "shipped": "Dispatched",
                "delivered": "Closed", "cancelled": "Cancelled",
                "refunded": "Returned"}[value]  # fmt: skip
    if style.get("messy_values"):
        if rng.random() < 0.05 and field == "status" and value == "shipped":
            return "Shiped"  # typo the dry run should catch
        return value.title()
    if style.get("xlsx"):
        return value.title()
    return value


# ---------------------------------------------------------------- one file


def tr(op, **params):
    return {"op": op, **params}


def build_file(rng, system_name: str, entity: str, n_rows: int, idx: int):
    style = SYSTEMS[system_name]
    heads = style["headers"][entity]
    messy = bool(style.get("messy_values"))
    pick = lambda key: rng.choice(heads[key])  # noqa: E731

    if entity == "customers":
        recs = [customer(rng, i + idx * 100) for i in range(n_rows)]
        required = ["customer_id"]
        optional = ["email", "phone", "company", "street", "city", "created_at", "is_active",
                    "credit_limit", "tier", "country"]  # fmt: skip
    elif entity == "orders":
        recs = [order(rng, i + idx * 100) for i in range(n_rows)]
        required = ["order_id", "customer_id", "order_date", "total_amount"]
        optional = ["ship_date", "status", "currency", "ship_city", "is_gift", "notes"]
    else:
        recs = [line_item(rng, i + idx * 30) for i in range(n_rows)]
        required = ["order_id", "sku", "quantity"]
        optional = ["line_number", "product_name", "unit_price", "discount_pct", "length_ft",
                    "weight_lb", "taxable"]  # fmt: skip

    fields = list(required) + [f for f in optional if f in heads and rng.random() < 0.75]
    columns = []  # (header, target, transform, render(rec) -> cell, gold(rec) -> {field: value})

    def add(key, target, transform, render, gold, merge_into=None):
        header = pick(key)
        columns.append({"key": key, "header": header, "target": target, "transform": transform,
                        "render": render, "gold": gold, "merge_into": merge_into})  # fmt: skip

    if entity == "customers":
        use_full = "full_name" in heads and rng.random() < style["full_name_rate"]
        if use_full or "first_name" not in heads:
            if style.get("name_style") == "last_first_upper":
                add("full_name", "full_name", tr("split_name", order="last_first"),
                    lambda r: f"{r['last_name'].upper()}, {r['first_name'].upper()}",
                    lambda r: {"first_name": r["first_name"].upper(),
                               "last_name": r["last_name"].upper()})  # fmt: skip
            else:
                add(
                    "full_name",
                    "full_name",
                    tr("split_name", order="first_last"),
                    lambda r: f"{r['first_name']} {r['last_name']}",
                    lambda r: {"first_name": r["first_name"], "last_name": r["last_name"]},
                )
        else:
            add(
                "first_name",
                "first_name",
                tr("copy"),
                lambda r: r["first_name"],
                lambda r: {"first_name": r["first_name"]},
            )
            add(
                "last_name",
                "last_name",
                tr("copy"),
                lambda r: r["last_name"],
                lambda r: {"last_name": r["last_name"]},
            )

    for f in fields:
        if entity == "customers" and f == "street":
            add(
                "street",
                "street",
                tr("copy"),
                lambda r: r["street1"],
                lambda r: {"street": f"{r['street1']} {r['street2']}".strip()},
            )
            if "street2" in heads and rng.random() < 0.6:
                add(
                    "street2",
                    "street",
                    None,
                    lambda r: r["street2"],
                    lambda r: {},
                    merge_into="street",
                )
            else:
                columns[-1]["render"] = lambda r: f"{r['street1']} {r['street2']}".strip()
            continue
        if f in ("city", "ship_city"):
            prefix = "ship_" if f == "ship_city" else ""
            csz_key = f"{prefix}city_state_zip"
            if csz_key in heads and rng.random() < style["csz_rate"]:
                add(csz_key, csz_key, tr("split_city_state_zip"),
                    lambda r, p=prefix: f"{r[p + 'city']}, {r[p + 'state']} {r[p + 'postal_code']}",
                    lambda r, p=prefix: {p + "city": r[p + "city"], p + "state": r[p + "state"],
                                         p + "postal_code": r[p + "postal_code"]})  # fmt: skip
                continue
            add(f, f, tr("copy"), lambda r, f=f: r[f], lambda r, f=f: {f: r[f]})
            sf, zf = prefix + "state", prefix + "postal_code"
            if sf in heads:
                add(
                    sf,
                    sf,
                    tr("map_enum"),
                    lambda r, sf=sf: fmt_enum(style, r[sf], sf, rng),
                    lambda r, sf=sf: {sf: r[sf]},
                )
            if zf in heads:
                zip_render = (
                    (lambda r, zf=zf: int(r[zf])) if style.get("xlsx") else (lambda r, zf=zf: r[zf])
                )  # noqa: E501
                add(zf, zf, tr("parse_zip"), zip_render, lambda r, zf=zf: {zf: r[zf]})
            continue
        if f == "phone":
            split = style.get("split_phone_rate", 0) and rng.random() < style["split_phone_rate"]
            if split:
                add(
                    "area_code",
                    "phone",
                    None,
                    lambda r: r["phone"][0],
                    lambda r: {},
                    merge_into="phone",
                )
                add(
                    "phone",
                    "phone",
                    tr("parse_phone"),
                    lambda r: f"{r['phone'][1]}-{r['phone'][2]}",
                    lambda r: {"phone": canonical_phone({**r, "phone_ext": None})},
                )  # noqa: E501
            else:
                add(
                    "phone",
                    "phone",
                    tr("parse_phone"),
                    lambda r: fmt_phone(style, r),
                    lambda r: {"phone": canonical_phone(r)},
                )
            continue
        if f in ("created_at", "order_date", "ship_date"):
            fmt = "%Y-%m-%d" if style.get("xlsx") else style["date"]
            add(
                f,
                f,
                tr("parse_date", format=fmt),
                lambda r, f=f: fmt_date(style, r[f], rng, messy) if r[f] else "",
                lambda r, f=f: {f: r[f].isoformat() if r[f] else None},
            )
            continue
        if f in ("is_active", "is_gift", "taxable"):
            add(
                f,
                f,
                tr("parse_bool"),
                lambda r, f=f: fmt_bool(style, r[f]),
                lambda r, f=f: {f: r[f]},
            )
            continue
        if f in ("credit_limit", "total_amount", "unit_price"):
            dec = "." if style["money"] in ("number", "us") else style["decimal"]
            add(
                f,
                f,
                tr("parse_number", decimal=dec),
                lambda r, f=f: fmt_money(style, r[f]),
                lambda r, f=f: {f: round(r[f], 2)},
            )
            continue
        if f in ("tier", "status", "country", "currency"):
            if f == "country":
                render = (lambda r: "USA") if style.get("upper_enums") else (lambda r: "US")
                if style.get("money") == "eu":
                    render = lambda r: "United States"  # noqa: E731
                add(f, f, tr("map_enum"), render, lambda r: {"country": "US"})
            elif f == "currency":
                cur = "EUR" if style.get("money") == "eu" else "USD"
                add(f, f, tr("map_enum"), lambda r, c=cur: c, lambda r, c=cur: {"currency": c})
            else:
                add(
                    f,
                    f,
                    tr("map_enum"),
                    lambda r, f=f: fmt_enum(style, r[f], f, rng),
                    lambda r, f=f: {f: r[f]},
                )
            continue
        if f == "line_number" or f == "quantity":
            add(
                f,
                f,
                tr("parse_integer", decimal="."),
                lambda r, f=f: str(r[f]),
                lambda r, f=f: {f: r[f]},
            )
            continue
        if f == "discount_pct":
            if style["decimal"] == ",":
                render = lambda r: f"{r['discount_pct']},0 %"  # noqa: E731
            elif system_name == "shoplane":
                render = lambda r: f"{r['discount_pct'] / 100:.2f}"  # noqa: E731
            elif messy or system_name == "fieldbook":
                render = lambda r: f"{r['discount_pct']}%"  # noqa: E731
            else:
                render = lambda r: str(r["discount_pct"])  # noqa: E731
            add(
                f,
                f,
                tr("parse_percent", decimal=style["decimal"]),
                render,
                lambda r: {"discount_pct": float(r["discount_pct"])},
            )
            continue
        if f == "length_ft":
            header = pick(f)
            unit = "m" if "(m)" in header else "ft"
            if system_name == "oldcrm":
                columns.append(
                    _unit_col(header, f, "ft", lambda r: (f"{r['length_ft']:g}'", r["length_ft"]))
                )
            elif messy:

                def mixed(r, rng=rng):
                    if rng.random() < 0.3:
                        cm = round(r["length_ft"] / FT_PER["cm"])
                        return f"{cm} cm", round(cm * FT_PER["cm"], 2)
                    return f"{r['length_ft']:g} ft", r["length_ft"]

                columns.append(_unit_col(header, f, "ft", mixed))
            elif unit == "m":

                def metres(r):
                    m = round(r["length_ft"] / FT_PER["m"], 2)
                    return fmt_decimal(style, m), round(m * FT_PER["m"], 2)

                columns.append(_unit_col(header, f, "m", metres))
            else:
                columns.append(
                    _unit_col(
                        header,
                        f,
                        "ft",
                        lambda r: (
                            r["length_ft"] if style.get("xlsx") else f"{r['length_ft']:g}",
                            r["length_ft"],
                        ),
                    )
                )  # noqa: E501
            continue
        if f == "weight_lb":
            header = pick(f)
            if "kg" in header.lower():

                def kilos(r):
                    kg = round(r["weight_lb"] / LB_PER["kg"], 2)
                    return fmt_decimal(style, kg), round(kg * LB_PER["kg"], 2)

                columns.append(_unit_col(header, f, "kg", kilos))
            elif messy:
                columns.append(
                    _unit_col(header, f, "lb", lambda r: (f"{r['weight_lb']:g} lb", r["weight_lb"]))
                )  # noqa: E501
            elif header == "grams_weight":

                def grams(r):
                    g = round(r["weight_lb"] * 453.592)
                    return str(g), round(g * 0.00220462, 2)

                columns.append(_unit_col(header, f, "g", grams))
            else:
                columns.append(
                    _unit_col(
                        header,
                        f,
                        "lb",
                        lambda r: (
                            r["weight_lb"] if style.get("xlsx") else f"{r['weight_lb']:g}",
                            r["weight_lb"],
                        ),
                    )
                )  # noqa: E501
            continue
        # plain text fields
        add(
            f,
            f,
            tr("copy") if f != "email" else tr("parse_email"),
            lambda r, f=f: r[f],
            lambda r, f=f: {f: (r[f] if r[f] != "" else None)},
        )

    # junk columns that have no target
    for name in rng.sample(style["junk"], k=rng.choice([1, 2, 2, 3])):
        kind = junk_kind(name)
        columns.append({"key": "junk", "header": name, "target": None, "transform": None,
                        "render": _junk_render(kind, style, rng), "gold": lambda r: {},
                        "merge_into": None})  # fmt: skip

    # shuffle, but keep merge helpers next to their primary column
    primaries = [c for c in columns if not c["merge_into"]]
    rng.shuffle(primaries)
    ordered = []
    for c in primaries:
        helpers = [h for h in columns if h["merge_into"] and h["merge_into"] == c["target"]]
        if c["target"] == "phone":
            ordered.extend(helpers + [c])
        else:
            ordered.extend([c] + helpers)
    # duplicate header names (e.g. City under two groups) get distinct names
    seen = {}
    for c in ordered:
        k = c["header"].lower()
        seen[k] = seen.get(k, 0) + 1
        if seen[k] > 1:
            c["header"] = f"{c['header']} {seen[k]}"
    return recs, ordered


def _unit_col(header, field, from_unit, fn, mapped=True):
    """A unit column: fn(rec) -> (cell, canonical value)."""
    cache = {}

    def render(r):
        cache[id(r)] = fn(r)
        return cache[id(r)][0]

    def gold(r):
        return {field: cache[id(r)][1]} if mapped else {}

    return {"key": field, "header": header, "target": field if mapped else None,
            "transform": {"op": "parse_unit", "from": from_unit} if mapped else None,
            "render": render, "gold": gold, "merge_into": None}  # fmt: skip


def _junk_render(kind, style, rng):
    gen = JUNK_VALUES[kind]

    def render(r):
        v = gen(rng)
        if isinstance(v, date):
            return (
                datetime(v.year, v.month, v.day) if style.get("xlsx") else v.strftime(style["date"])
            )  # noqa: E501
        return v

    return render


# ---------------------------------------------------------------- layout + writing


def write_file(out: Path, stem: str, system_name: str, entity: str, recs, columns, rng):
    style = SYSTEMS[system_name]
    headers = [c["header"] for c in columns]
    body, gold_rows = [], []
    for r in recs:
        body.append([c["render"](r) for c in columns])
        g = {}
        for c in columns:
            g.update(c["gold"](r))
        gold_rows.append({k: v for k, v in g.items() if v is not None and v != ""})

    gold_cols = []
    for c in columns:
        gold_cols.append({"source": c["header"], "target": c["target"],
                          "transform": c["transform"], "merge_into": c["merge_into"]})  # fmt: skip

    if style.get("xlsx"):
        path = out / f"{stem}.xlsx"
        _write_xlsx(path, system_name, entity, columns, headers, body, rng)
    else:
        path = out / f"{stem}.csv"
        rows = []
        if style.get("messy_values"):
            rows.append(
                [f"{entity.replace('_', ' ').title()} - updated by hand, ask Dana before editing"]
            )  # noqa: E501
            rows.append([])
        data_rows = []
        for i, row in enumerate(body):
            data_rows.append(row)
            if style.get("messy_values") and rng.random() < 0.08:
                data_rows.append([""] * len(row))
            if system_name == "oldcrm" and i and i % 20 == 0:
                data_rows.append(list(headers))  # page break repeats the header
        rows.append(headers)
        rows.extend(data_rows)
        money = [
            i for i, c in enumerate(columns) if c["target"] in ("credit_limit", "total_amount")
        ]
        if style.get("messy_values") and money:
            total = [""] * len(headers)
            total[0] = "TOTAL"
            for i in money:
                s = sum(r[columns[i]["target"]] for r in recs)
                total[i] = fmt_money(style, s)
            rows.append(total)
        if system_name == "oldcrm":
            rows.append([f"*** END OF REPORT *** {len(recs)} RECORDS"])
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=style["delimiter"], lineterminator="\n")
        for row in rows:
            writer.writerow([_csv_cell(v) for v in row])
        path.write_text(buf.getvalue(), encoding="utf-8")
    return path, gold_cols, gold_rows


def _csv_cell(v):
    if isinstance(v, datetime):
        return v.date().isoformat()
    return "" if v is None else v


def _write_xlsx(path, system_name, entity, columns, headers, body, rng):
    from openpyxl import Workbook

    style = SYSTEMS[system_name]
    wb = Workbook()
    ws = wb.active
    ws.title = entity
    ws.append([f"FieldBook - {entity.replace('_', ' ').title()} report"])
    ws.append([f"Run {date(2025, 2, 3).isoformat()} by office; figures exclude voided jobs"])
    ws.append([])
    groups = style["groups"].get(entity, {})
    group_row = [""] * len(headers)
    spans = []
    for label, members in groups.items():
        idx = [i for i, c in enumerate(columns) if c["key"] in members]
        # only group a run of adjacent columns
        if len(idx) >= 2 and idx == list(range(idx[0], idx[0] + len(idx))):
            group_row[idx[0]] = label
            spans.append((idx[0], idx[-1]))
    has_groups = bool(spans)
    if has_groups:
        ws.append(group_row)
        r = ws.max_row
        for c0, c1 in spans:
            ws.merge_cells(start_row=r, start_column=c0 + 1, end_row=r, end_column=c1 + 1)
    ws.append([c["raw_header"] for c in columns])
    for row in body:
        ws.append(row)
    money = [i for i, c in enumerate(columns) if c["target"] in ("credit_limit", "total_amount")]
    if money:
        total = [None] * len(headers)
        total[0] = "Total"
        for i in money:
            total[i] = round(sum(r[i] for r in body if isinstance(r[i], (int, float))), 2)
        ws.append(total)
    wb.save(path)
    return has_groups, spans


def group_headers(columns, system_name, entity):
    """Headers as the reader will see them, with merged group labels joined on."""
    style = SYSTEMS[system_name]
    if not style.get("xlsx"):
        return
    groups = style["groups"].get(entity, {})
    for label, members in groups.items():
        idx = [i for i, c in enumerate(columns) if c["key"] in members]
        if len(idx) >= 2 and idx == list(range(idx[0], idx[0] + len(idx))):
            for i in idx:
                if label.lower() not in columns[i]["header"].lower():
                    columns[i]["header"] = f"{label} {columns[i]['header']}"


# ---------------------------------------------------------------- hand-written files

HAND = [
    {
        "file": "hand_salon_clients.csv",
        "system": "hand",
        "entity": "customers",
        "text": (
            "Client list - Bella Salon,,,,,\n"
            ",,,,,\n"
            "Client,Mobile,E-mail,Client Since,VIP?,Stylist\n"
            '"Okafor, Maria",(503) 555-0199 ext 12,maria.okafor@example.com,3/14/2023,Yes,Dee\n'
            '"Nguyen, Chen",503-555-0123,chen.n@example.com,11/2/2022,,Dee\n'
            '"Rossi, Elena",(503) 555-0150,ELENA.ROSSI@EXAMPLE.COM,1/30/2024,Yes,Marco\n'
            '"Haddad, Omar",5035550111,omar@example.com,7/4/2021,,Marco\n'
            '"Smith, Grace",503.555.0188 x4,grace.smith@example.com,12/19/2023,Yes,Dee\n'
            "Client count: 5,,,,,\n"
        ),
        "columns": [
            {
                "source": "Client",
                "target": "full_name",
                "transform": {"op": "split_name", "order": "last_first"},
            },  # noqa: E501
            {"source": "Mobile", "target": "phone", "transform": {"op": "parse_phone"}},
            {"source": "E-mail", "target": "email", "transform": {"op": "parse_email"}},
            {
                "source": "Client Since",
                "target": "created_at",
                "transform": {"op": "parse_date", "format": "%m/%d/%Y"},
            },  # noqa: E501
            {"source": "VIP?", "target": None, "transform": None},
            {"source": "Stylist", "target": None, "transform": None},
        ],
        "records": [
            {
                "first_name": "Maria",
                "last_name": "Okafor",
                "phone": "+15035550199x12",
                "email": "maria.okafor@example.com",
                "created_at": "2023-03-14",
            },  # noqa: E501
            {
                "first_name": "Chen",
                "last_name": "Nguyen",
                "phone": "+15035550123",
                "email": "chen.n@example.com",
                "created_at": "2022-11-02",
            },  # noqa: E501
            {
                "first_name": "Elena",
                "last_name": "Rossi",
                "phone": "+15035550150",
                "email": "elena.rossi@example.com",
                "created_at": "2024-01-30",
            },  # noqa: E501
            {
                "first_name": "Omar",
                "last_name": "Haddad",
                "phone": "+15035550111",
                "email": "omar@example.com",
                "created_at": "2021-07-04",
            },  # noqa: E501
            {
                "first_name": "Grace",
                "last_name": "Smith",
                "phone": "+15035550188x4",
                "email": "grace.smith@example.com",
                "created_at": "2023-12-19",
            },  # noqa: E501
        ],
    },
    {
        "file": "hand_lumber_lines.csv",
        "system": "hand",
        "entity": "line_items",
        "text": (
            "Invoice,Item #,Desc,Qty,Each,Len,Wt (kg),Tax?\n"
            "SO-9001,LUM-2X4,Lumber 2x4 stud,12,$3.98,8',1.8,Y\n"
            "SO-9001,TRM-OAK-08,Oak trim,4,$12.50,96 in,0.9,Y\n"
            "SO-9001,HOSE-50,Garden hose,1,$29.00,50 ft,2.3,N\n"
            'SO-9002,CBL-12-2,Cable 12/2,2,"$1,104.00",250 ft,11.5,Y\n'
            ",,,,,,,\n"
            'TOTAL,,,,"$1,149.48",,,\n'
        ),
        "columns": [
            {"source": "Invoice", "target": "order_id", "transform": {"op": "copy"}},
            {"source": "Item #", "target": "sku", "transform": {"op": "copy"}},
            {"source": "Desc", "target": "product_name", "transform": {"op": "copy"}},
            {
                "source": "Qty",
                "target": "quantity",
                "transform": {"op": "parse_integer", "decimal": "."},
            },  # noqa: E501
            {
                "source": "Each",
                "target": "unit_price",
                "transform": {"op": "parse_number", "decimal": "."},
            },  # noqa: E501
            {
                "source": "Len",
                "target": "length_ft",
                "transform": {"op": "parse_unit", "from": "ft"},
            },  # noqa: E501
            {
                "source": "Wt (kg)",
                "target": "weight_lb",
                "transform": {"op": "parse_unit", "from": "kg"},
            },  # noqa: E501
            {"source": "Tax?", "target": "taxable", "transform": {"op": "parse_bool"}},
        ],
        "records": [
            {
                "order_id": "SO-9001",
                "sku": "LUM-2X4",
                "product_name": "Lumber 2x4 stud",
                "quantity": 12,
                "unit_price": 3.98,
                "length_ft": 8.0,
                "weight_lb": 3.97,
                "taxable": True,
            },  # noqa: E501
            {
                "order_id": "SO-9001",
                "sku": "TRM-OAK-08",
                "product_name": "Oak trim",
                "quantity": 4,
                "unit_price": 12.5,
                "length_ft": 8.0,
                "weight_lb": 1.98,
                "taxable": True,
            },  # noqa: E501
            {
                "order_id": "SO-9001",
                "sku": "HOSE-50",
                "product_name": "Garden hose",
                "quantity": 1,
                "unit_price": 29.0,
                "length_ft": 50.0,
                "weight_lb": 5.07,
                "taxable": False,
            },  # noqa: E501
            {
                "order_id": "SO-9002",
                "sku": "CBL-12-2",
                "product_name": "Cable 12/2",
                "quantity": 2,
                "unit_price": 1104.0,
                "length_ft": 250.0,
                "weight_lb": 25.35,
                "taxable": True,
            },  # noqa: E501
        ],
    },
    {
        "file": "hand_eu_orders.csv",
        "system": "hand",
        "entity": "orders",
        "text": (
            "Order No.;Datum;Kunden-Nr;Betrag;Währung;Status\n"
            "A-1001;03.02.2024;C-20011;1.234,50;EUR;Dispatched\n"
            "A-1002;14.02.2024;C-20019;89,90;EUR;Open\n"
            "A-1003;29.02.2024;C-20011;12.000,00;EUR;Closed\n"
            "A-1004;01.03.2024;C-20044;7,25;EUR;Storniert\n"
        ),
        "columns": [
            {"source": "Order No.", "target": "order_id", "transform": {"op": "copy"}},
            {
                "source": "Datum",
                "target": "order_date",
                "transform": {"op": "parse_date", "format": "%d.%m.%Y"},
            },  # noqa: E501
            {"source": "Kunden-Nr", "target": "customer_id", "transform": {"op": "copy"}},
            {
                "source": "Betrag",
                "target": "total_amount",
                "transform": {"op": "parse_number", "decimal": ","},
            },  # noqa: E501
            {"source": "Währung", "target": "currency", "transform": {"op": "map_enum"}},
            {"source": "Status", "target": "status", "transform": {"op": "map_enum"}},
        ],
        "records": [
            {
                "order_id": "A-1001",
                "order_date": "2024-02-03",
                "customer_id": "C-20011",
                "total_amount": 1234.5,
                "currency": "EUR",
                "status": "shipped",
            },  # noqa: E501
            {
                "order_id": "A-1002",
                "order_date": "2024-02-14",
                "customer_id": "C-20019",
                "total_amount": 89.9,
                "currency": "EUR",
                "status": "pending",
            },  # noqa: E501
            {
                "order_id": "A-1003",
                "order_date": "2024-02-29",
                "customer_id": "C-20011",
                "total_amount": 12000.0,
                "currency": "EUR",
                "status": "delivered",
            },  # noqa: E501
            {
                "order_id": "A-1004",
                "order_date": "2024-03-01",
                "customer_id": "C-20044",
                "total_amount": 7.25,
                "currency": "EUR",
                "status": "cancelled",
            },  # noqa: E501
        ],
    },
    {
        "file": "hand_stacked_header_orders.csv",
        "system": "hand",
        "entity": "orders",
        "text": (
            "Order,Order,Customer,Ship To,Ship To,Ship To,Order\n"
            "Number,Date,Account,City,State,Zip,Total\n"
            "SO-7001,2024-06-01,C-10007,Austin,TX,78701,410.00\n"
            "SO-7002,2024-06-03,C-10012,Boston,MA,2134,95.50\n"
            "SO-7003,2024-06-03,C-10007,Spokane,Wash.,99201,1200.00\n"
            "SO-7004,2024-06-09,C-10101,Savannah,Georgia,31401,18.75\n"
        ),
        "columns": [
            {"source": "Order Number", "target": "order_id", "transform": {"op": "copy"}},
            {
                "source": "Order Date",
                "target": "order_date",
                "transform": {"op": "parse_date", "format": "%Y-%m-%d"},
            },  # noqa: E501
            {"source": "Customer Account", "target": "customer_id", "transform": {"op": "copy"}},
            {"source": "Ship To City", "target": "ship_city", "transform": {"op": "copy"}},
            {"source": "Ship To State", "target": "ship_state", "transform": {"op": "map_enum"}},
            {
                "source": "Ship To Zip",
                "target": "ship_postal_code",
                "transform": {"op": "parse_zip"},
            },  # noqa: E501
            {
                "source": "Order Total",
                "target": "total_amount",
                "transform": {"op": "parse_number", "decimal": "."},
            },  # noqa: E501
        ],
        "records": [
            {
                "order_id": "SO-7001",
                "order_date": "2024-06-01",
                "customer_id": "C-10007",
                "ship_city": "Austin",
                "ship_state": "TX",
                "ship_postal_code": "78701",
                "total_amount": 410.0,
            },  # noqa: E501
            {
                "order_id": "SO-7002",
                "order_date": "2024-06-03",
                "customer_id": "C-10012",
                "ship_city": "Boston",
                "ship_state": "MA",
                "ship_postal_code": "02134",
                "total_amount": 95.5,
            },  # noqa: E501
            {
                "order_id": "SO-7003",
                "order_date": "2024-06-03",
                "customer_id": "C-10007",
                "ship_city": "Spokane",
                "ship_state": "WA",
                "ship_postal_code": "99201",
                "total_amount": 1200.0,
            },  # noqa: E501
            {
                "order_id": "SO-7004",
                "order_date": "2024-06-09",
                "customer_id": "C-10101",
                "ship_city": "Savannah",
                "ship_state": "GA",
                "ship_postal_code": "31401",
                "total_amount": 18.75,
            },  # noqa: E501
        ],
    },
]


# ---------------------------------------------------------------- main


def generate(out: Path, seed: int, n_files: int, hand: bool) -> list[dict]:
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    manifest = []
    systems = list(SYSTEMS)
    entities = ["customers", "orders", "line_items"]
    for i in range(n_files):
        system_name = systems[i % len(systems)]
        entity = entities[(i // len(systems)) % len(entities)]
        n_rows = rng.randrange(18, 60)
        recs, columns = build_file(rng, system_name, entity, n_rows, i)
        for c in columns:
            c["raw_header"] = c["header"]
        group_headers(columns, system_name, entity)
        stem = f"{i + 1:02d}_{system_name}_{entity}"
        path, gold_cols, gold_rows = write_file(out, stem, system_name, entity, recs, columns, rng)
        gold = {"file": path.name, "system": system_name, "entity": entity,
                "columns": gold_cols, "records": gold_rows}  # fmt: skip
        (out / f"{stem}.gold.json").write_text(json.dumps(gold, indent=1, default=str))
        manifest.append({"file": path.name, "gold": f"{stem}.gold.json"})
    if hand:
        for h in HAND:
            (out / h["file"]).write_text(h["text"], encoding="utf-8")
            stem = h["file"].rsplit(".", 1)[0]
            gold = {k: h[k] for k in ("file", "system", "entity", "columns", "records")}
            for c in gold["columns"]:
                c.setdefault("merge_into", None)
            (out / f"{stem}.gold.json").write_text(json.dumps(gold, indent=1))
            manifest.append({"file": h["file"], "gold": f"{stem}.gold.json"})
    (out / "manifest.json").write_text(json.dumps({"seed": seed, "files": manifest}, indent=1))
    return manifest


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--files", type=int, default=32)
    ap.add_argument("--out", default="eval/test")
    ap.add_argument("--hand", action="store_true", help="add the hand-written oddity files")
    args = ap.parse_args()
    out = Path(args.out)
    for old in list(out.glob("*.csv")) + list(out.glob("*.xlsx")) + list(out.glob("*.json")):
        old.unlink()
    manifest = generate(out, args.seed, args.files, args.hand)
    print(f"wrote {len(manifest)} files to {out}")


if __name__ == "__main__":
    main()
