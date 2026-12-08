from openpyxl import Workbook

from sheetmapper.reader import build_sheet, detect_header, read_csv_grid, read_sheet


def test_header_after_title_and_notes_rows(sheet_from):
    sheet = sheet_from(
        """
Customer export,,,
Notes: exported by admin; do not edit,,,
,,,
Cust Nm,PHONE#,Zip/Postal,Created (MM/DD)
Maria Okafor,512-555-0142,78701,03/14/2024
James Smith,503-555-0101,97205,11/02/2023
"""
    )
    assert sheet.header_row == 4
    assert sheet.headers == ["Cust Nm", "PHONE#", "Zip/Postal", "Created (MM/DD)"]
    assert [line for line, _ in sheet.skipped_above] == [1, 2]
    assert len(sheet.rows) == 2


def test_numeric_row_is_never_the_header():
    rows = [["1", "2", "3"], ["Name", "Amount", "Date"], ["A", "1.5", "2024-01-01"]]
    assert detect_header(rows)[0] == 1


def test_drops_blank_totals_repeated_header_and_note_rows(sheet_from):
    sheet = sheet_from(
        """
Order #,Customer,Total,Status
SO-1,C-1,10.00,paid
,,,
Order #,Customer,Total,Status
SO-2,C-2,20.00,shipped
TOTAL,,30.00,
*** END OF REPORT ***,,,
"""
    )
    assert [r[0] for r in sheet.rows] == ["SO-1", "SO-2"]
    reasons = [why for _, why, _ in sheet.dropped]
    assert reasons[0] == "blank row"
    assert reasons[1] == "repeated header row"
    assert reasons[2] == "totals row"
    assert reasons[3].startswith("only 1 of 4 cells filled")


def test_totals_label_in_a_later_column(sheet_from):
    sheet = sheet_from(
        """
Order #,Customer,Notes,Total
SO-1,C-1,,10.00
,,Grand Total,10.00
"""
    )
    assert len(sheet.rows) == 1
    assert sheet.dropped[0][1] == "totals row"


def test_stacked_two_row_header_is_joined(sheet_from):
    sheet = sheet_from(
        """
Order,Order,Ship To,Ship To
Number,Date,City,State
SO-1,2024-01-02,Austin,TX
"""
    )
    assert sheet.headers == ["Order Number", "Order Date", "Ship To City", "Ship To State"]


def test_merged_group_row_in_xlsx(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["Monthly report"])
    ws.append([None, "Billing Address", None, None])
    ws.merge_cells("B2:D2")
    ws.append(["Account #", "Street", "City", "Zip"])
    ws.append(["A-1", "1 Elm St", "Boston", 2134])
    ws.append(["Total", None, None, None])
    path = tmp_path / "x.xlsx"
    wb.save(path)
    sheet = read_sheet(path)
    assert sheet.headers == ["Account #", "Billing Address Street", "Billing Address City",
                             "Billing Address Zip"]  # fmt: skip
    assert sheet.rows == [["A-1", "1 Elm St", "Boston", "2134"]]


def test_xlsx_dates_and_numbers_become_text(tmp_path):
    from datetime import datetime

    wb = Workbook()
    ws = wb.active
    ws.append(["When", "Amount", "Flag"])
    ws.append([datetime(2024, 3, 5), 12.5, True])
    ws.append([datetime(2024, 3, 6, 14, 30), 7.0, False])
    path = tmp_path / "d.xlsx"
    wb.save(path)
    sheet = read_sheet(path)
    assert sheet.rows == [["2024-03-05", "12.5", "TRUE"], ["2024-03-06 14:30:00", "7", "FALSE"]]


def test_semicolon_csv_and_cp1252():
    data = "Kunde;Betrag;Währung\nC-1;1.234,50;EUR\nC-2;9,99;EUR\n".encode("cp1252")
    grid = read_csv_grid(data)
    assert grid[0] == ["Kunde", "Betrag", "Währung"]
    assert grid[1][1] == "1.234,50"


def test_duplicate_headers_are_numbered():
    sheet = build_sheet([["Phone", "Phone", "Name"], ["1", "2", "x"]], "t.csv")
    assert sheet.headers == ["Phone", "Phone (2)", "Name"]
