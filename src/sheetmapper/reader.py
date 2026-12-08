"""Read CSV or XLSX exports into a clean table.

Finds the header row (skipping title and notes rows above it), joins group labels from a
merged row above the header ('Shipping' over 'City | State'), and drops blank rows,
totals rows, repeated header rows and one-cell note rows. Everything dropped is recorded
with a reason so the review screen can show it.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path

TOTAL_RE = re.compile(
    r"^\s*(grand\s+|sub\s*|page\s+)?totals?\b|^\s*sum\b|^\s*record count\b|^\s*count\b",
    re.IGNORECASE,
)
NUMERIC_RE = re.compile(r"^[\s$€£(+\-]*[\d.,\s]+[)%]?\s*$")


@dataclass
class Sheet:
    source: str
    headers: list[str]
    rows: list[list[str]]
    row_numbers: list[int]
    header_row: int
    skipped_above: list[tuple[int, str]] = field(default_factory=list)
    dropped: list[tuple[int, str, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def column(self, index: int) -> list[str]:
        return [row[index] for row in self.rows]

    @property
    def width(self) -> int:
        return len(self.headers)


def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        if value.time() == time(0, 0):
            return value.date().isoformat()
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return repr(value)
    return " ".join(str(value).replace("\r", " ").replace("\n", " ").split())


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def read_csv_grid(data: bytes) -> list[list[str]]:
    text = _decode(data)
    sample = "\n".join(text.splitlines()[:40])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    return [[_cell_text(c) for c in row] for row in reader]


def read_xlsx_grid(data: bytes, sheet: str | None = None):
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), data_only=True, read_only=False)
    ws = wb[sheet] if sheet else wb.worksheets[0]
    grid = [[_cell_text(c) for c in row] for row in ws.iter_rows(values_only=True)]
    merges = []
    for rng in ws.merged_cells.ranges:
        if rng.min_row == rng.max_row and rng.max_col > rng.min_col:
            merges.append((rng.min_row - 1, rng.min_col - 1, rng.max_col - 1))
    return grid, merges


def _nonempty(row: list[str]) -> list[str]:
    return [c for c in row if c.strip()]


def _is_texty(cell: str) -> bool:
    if NUMERIC_RE.match(cell):
        return False
    if re.match(r"^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}", cell):
        return False
    return len(cell) <= 60


def detect_header(grid: list[list[str]], scan: int = 25) -> tuple[int, str]:
    """Index of the header row, and the evidence for choosing it."""
    counts = [len(_nonempty(r)) for r in grid if _nonempty(r)]
    if not counts:
        raise ValueError("the sheet is empty")
    width = Counter(counts).most_common(1)[0][0]
    if width < 2:
        width = max(counts)
    # First look for a row of distinct labels; a stacked group row ('Order', 'Order', ...)
    # repeats labels and is skipped. Fall back to allowing repeats.
    for distinct in (True, False):
        for i, row in enumerate(grid[:scan]):
            cells = _nonempty(row)
            if len(cells) < max(2, 0.6 * width):
                continue
            texty = sum(_is_texty(c) for c in cells) / len(cells)
            if texty < 0.8:
                continue
            if distinct and len({c.lower() for c in cells}) < 0.8 * len(cells):
                continue
            reason = (
                f"{len(cells)} filled cells, {texty:.0%} text, typical row has {width} filled cells"
            )
            return i, reason
    raise ValueError("no header row found in the first rows (need a row of text labels)")


def _group_labels(above: list[str], merges: list[tuple[int, int, int]], row_index: int, width):
    labels = [""] * width
    spans = [(c0, c1) for r, c0, c1 in merges if r == row_index]
    if spans:
        for c0, c1 in spans:
            label = above[c0] if c0 < len(above) else ""
            for c in range(c0, min(c1, width - 1) + 1):
                labels[c] = label
        return labels
    current = ""
    for c in range(width):
        cell = above[c] if c < len(above) else ""
        if cell.strip():
            current = cell.strip()
        labels[c] = current
    return labels


def build_sheet(grid: list[list[str]], source: str, merges=None) -> Sheet:
    merges = merges or []
    grid = [list(r) for r in grid]
    h, reason = detect_header(grid)
    width = max(len(r) for r in grid)
    grid = [r + [""] * (width - len(r)) for r in grid]
    header_cells = [c.strip() for c in grid[h]]
    notes = [f"header is row {h + 1}: {reason}"]
    skipped = [(i + 1, " | ".join(_nonempty(grid[i]))[:80]) for i in range(h) if _nonempty(grid[i])]

    # group row: a sparse row of labels directly above the header
    if h > 0:
        above = grid[h - 1]
        filled = _nonempty(above)
        sparse = len(filled) <= len(_nonempty(header_cells)) / 2
        repeats = len({c.lower() for c in filled}) < len(filled)  # 'Order','Order','Ship To',...
        is_group = len(filled) >= 2 and (sparse or repeats)
        merged_here = any(r == h - 1 for r, _, _ in merges)
        if (is_group or merged_here) and all(_is_texty(c) for c in filled):
            labels = _group_labels(above, merges, h - 1, width)
            header_cells = [
                f"{g} {c}".strip() if g and c and g.lower() not in c.lower() else c
                for g, c in zip(labels, header_cells, strict=True)
            ]
            notes.append(f"row {h}: group labels {filled} joined onto the headers below them")
            skipped = [s for s in skipped if s[0] != h]

    data = grid[h + 1 :]
    keep_cols = [c for c in range(width) if header_cells[c] or any(row[c].strip() for row in data)]
    headers, seen = [], Counter()
    for c in keep_cols:
        name = header_cells[c] or f"column {c + 1}"
        seen[name.lower()] += 1
        headers.append(name if seen[name.lower()] == 1 else f"{name} ({seen[name.lower()]})")

    rows, numbers, dropped = [], [], []
    header_lower = [header_cells[c].lower() for c in keep_cols]
    for offset, raw_row in enumerate(data):
        line = h + 2 + offset
        row = [raw_row[c].strip() for c in keep_cols]
        filled = _nonempty(row)
        preview = " | ".join(filled)[:80]
        if not filled:
            dropped.append((line, "blank row", ""))
            continue
        if [c.lower() for c in row] == header_lower:
            dropped.append((line, "repeated header row", preview))
            continue
        first_text = next((c for c in row[:3] if c.strip()), "")
        label_cells = [c for c in filled if TOTAL_RE.match(c) and len(c) <= 20]
        sparse = len(filled) <= max(2, len(row) // 2)
        if TOTAL_RE.match(first_text) or (label_cells and sparse):
            dropped.append((line, "totals row", preview))
            continue
        if len(filled) == 1 and len(row) >= 4 and _is_texty(filled[0]):
            dropped.append((line, f"only 1 of {len(row)} cells filled, looks like a note", preview))
            continue
        rows.append(row)
        numbers.append(line)
    if dropped:
        reasons = Counter(r for _, r, _ in dropped)
        notes.append("dropped rows: " + ", ".join(f"{n} {r}" for r, n in reasons.items()))
    return Sheet(source, headers, rows, numbers, h + 1, skipped, dropped, notes)


def read_sheet(path: str | Path, data: bytes | None = None, sheet: str | None = None) -> Sheet:
    path = Path(path)
    data = path.read_bytes() if data is None else data
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        grid, merges = read_xlsx_grid(data, sheet)
        return build_sheet(grid, path.name, merges)
    return build_sheet(read_csv_grid(data), path.name)
