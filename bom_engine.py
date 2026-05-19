"""
bom_engine.py
-------------
Manufacturing BOM (Bill of Materials) parsing and upward traversal engine.
Handles CSV ingestion, duplicate resolution, and cumulative quantity roll-up.
"""

import csv
import logging
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Column indices (0-based) matching the specification
# ---------------------------------------------------------------------------
COL_LEVEL = 0   # Column A – 'Level'
COL_NUMBER = 1  # Column B – 'Number'
COL_QTY = 19    # Column T – 'BOM.Qty'  (A=0 … T=19)


@dataclass
class BOMRow:
    """Lightweight representation of a single BOM CSV row."""
    row_index: int          # 0-based position in data_rows list (excludes header)
    level: int
    number: str
    qty: float
    raw_qty: str            # original string before cleaning
    raw_row: list[str]      # full raw CSV row for context display


@dataclass
class TraversalStep:
    """One step captured during upward traversal."""
    row_index: int
    level: int
    number: str
    qty: float
    description: str        # human-readable label, e.g. "Target", "Parent L3"


@dataclass
class TraversalResult:
    """Outcome of a single upward traversal run."""
    target_row_index: int
    cumulative_qty: float
    steps: list[TraversalStep] = field(default_factory=list)
    audit_lines: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Helper – quantity string cleaner
# ---------------------------------------------------------------------------

def _parse_qty(raw: str, row_hint: int) -> float:
    """
    Convert a raw BOM.Qty string to a float.
    Strips whitespace and any non-numeric characters (except '.' and '-').
    Defaults to 1.0 on failure and logs a warning.
    """
    if not isinstance(raw, str):
        raw = str(raw)

    cleaned = raw.strip()
    # Keep digits, dot, minus only
    safe = "".join(c for c in cleaned if c.isdigit() or c in (".", "-"))

    if safe == "" or safe == "-":
        logger.warning(
            "Row %d: BOM.Qty value %r is blank/malformed — defaulting to 1",
            row_hint, raw
        )
        return 1.0

    try:
        value = float(safe)
        if value != int(value):
            return value
        return float(int(value))
    except ValueError:
        logger.warning(
            "Row %d: Cannot convert %r → defaulting to 1", row_hint, safe
        )
        return 1.0


# ---------------------------------------------------------------------------
# Core BOM Engine
# ---------------------------------------------------------------------------

class BOMEngine:
    """
    Parses an indented BOM CSV and provides upstream traversal services.

    Attributes
    ----------
    file_path : Path
        Path to the loaded CSV file.
    data_rows : list[BOMRow]
        Parsed rows (header excluded).
    column_count : int
        Number of columns detected.
    """

    def __init__(self) -> None:
        self.file_path: Optional[Path] = None
        self.data_rows: list[BOMRow] = []
        self.column_count: int = 0
        self._header: list[str] = []
        self._converted_xlsx: Optional[Path] = None   # temp file from .xls conversion

    # ------------------------------------------------------------------
    # Public API – file loading
    # ------------------------------------------------------------------

    def load_file(self, path: str) -> tuple[bool, str]:
        """
        Load and parse a BOM file (CSV, TXT, XLS, or XLSX).

        .xls files are automatically converted to .xlsx in a temporary
        location before parsing; the original file is never modified.

        Returns
        -------
        (success: bool, message: str)
        """
        p = Path(path)
        if not p.exists():
            return False, f"File not found: {path}"

        suffix = p.suffix.lower()
        if suffix not in (".csv", ".txt", ".xls", ".xlsx"):
            return False, (
                "Unsupported file type. Please load a .csv, .txt, .xls, or .xlsx file."
            )

        # ── Excel branch ──────────────────────────────────────────────
        if suffix == ".xls":
            ok, result = self._convert_xls_to_xlsx(p)
            if not ok:
                return False, result          # result is error message
            converted_path = Path(result)     # result is temp xlsx path
            self._converted_xlsx: Optional[Path] = converted_path
            logger.info("Auto-converted '%s' → '%s'", p.name, converted_path)
            ok2, msg2 = self._load_excel(converted_path, original_name=p.name)
            return ok2, msg2

        if suffix == ".xlsx":
            self._converted_xlsx = None
            return self._load_excel(p, original_name=p.name)

        # ── CSV / TXT branch ──────────────────────────────────────────
        self._converted_xlsx = None
        rows: list[BOMRow] = []
        try:
            with open(p, newline="", encoding="utf-8-sig") as fh:
                reader = csv.reader(fh)
                header = next(reader, None)
                if header is None:
                    return False, "CSV file appears to be empty."

                self._header = header
                self.column_count = len(header)

                # Validate minimum column count
                if self.column_count <= COL_QTY:
                    return (
                        False,
                        f"CSV must have at least {COL_QTY + 1} columns "
                        f"(found {self.column_count}). "
                        "Please verify Column T (BOM.Qty) is present."
                    )

                for idx, raw_row in enumerate(reader):
                    # Pad short rows to avoid index errors
                    padded = raw_row + [""] * max(0, COL_QTY + 1 - len(raw_row))

                    # --- Level ---
                    raw_level = padded[COL_LEVEL].strip()
                    try:
                        level = int(raw_level)
                    except ValueError:
                        # Skip non-numeric level rows (e.g. section headers)
                        logger.debug("Row %d: Skipping — invalid level %r", idx, raw_level)
                        continue

                    # --- Part Number ---
                    number = padded[COL_NUMBER].strip()

                    # --- Skip completely blank rows ---
                    # If Level is valid but Number is empty, this might be a blank row
                    if not number:
                        logger.debug("Row %d: Skipping — blank row (no number)", idx)
                        continue

                    # --- BOM.Qty ---
                    raw_qty = padded[COL_QTY]
                    qty = _parse_qty(raw_qty, idx)

                    rows.append(BOMRow(
                        row_index=idx,
                        level=level,
                        number=number,
                        qty=qty,
                        raw_qty=raw_qty,
                        raw_row=raw_row,
                    ))

        except UnicodeDecodeError:
            # Retry with latin-1
            return self._load_file_latin(p)
        except Exception as exc:
            return False, f"Unexpected error reading file: {exc}"

        if not rows:
            return False, "No valid data rows found in the CSV."

        self.file_path = p
        self.data_rows = rows
        
        # Debug: show sample part numbers to help with troubleshooting
        sample_numbers = [r.number for r in rows[:10]]
        logger.debug("Sample loaded part numbers: %r", sample_numbers)
        
        logger.info("Loaded %d rows from '%s'", len(rows), p.name)
        return True, f"Loaded {len(rows):,} rows from '{p.name}'"

    # ------------------------------------------------------------------
    # Excel helpers
    # ------------------------------------------------------------------

    def _convert_xls_to_xlsx(self, xls_path: Path) -> tuple[bool, str]:
        """
        Convert a legacy .xls file to .xlsx using xlrd + openpyxl.
        Writes to a system temp file and returns its path on success.

        Returns (True, xlsx_path_str) or (False, error_message).
        """
        try:
            import xlrd                     # reads .xls
            from openpyxl import Workbook   # writes .xlsx
        except ImportError as exc:
            return False, (
                f"Missing library for .xls support: {exc}. "
                "Run:  pip install xlrd openpyxl"
            )

        try:
            wb_xls = xlrd.open_workbook(str(xls_path))
            ws_xls = wb_xls.sheet_by_index(0)
        except Exception as exc:
            return False, f"Cannot read .xls file: {exc}"

        wb_new = Workbook()
        ws_new = wb_new.active

        for row_idx in range(ws_xls.nrows):
            row_data = []
            for col_idx in range(ws_xls.ncols):
                cell = ws_xls.cell(row_idx, col_idx)
                # Column T (BOM.Qty) must be read as text to handle numbers stored as text
                if col_idx == COL_QTY:
                    # For BOM.Qty, always preserve as string to handle numbers stored as text
                    # If it's a text cell, use the value directly
                    # If it's a number cell, convert to string to preserve exact representation
                    if cell.ctype == xlrd.XL_CELL_TEXT:
                        row_data.append(cell.value)
                    elif cell.ctype == xlrd.XL_CELL_NUMBER:
                        # Convert number to string to avoid losing precision
                        row_data.append(str(cell.value))
                    else:
                        row_data.append(cell.value if cell.value else "")
                    # Debug: log first few rows of Column T to see what we're getting
                    if row_idx < 10:
                        logger.debug("XLS row %d, col %d (BOM.Qty): ctype=%d, value=%r, output=%r",
                                   row_idx, col_idx, cell.ctype, cell.value, row_data[-1])
                # xlrd type 2 = number; preserve as int when whole
                elif cell.ctype == xlrd.XL_CELL_NUMBER:
                    v = cell.value
                    row_data.append(int(v) if v == int(v) else v)
                else:
                    row_data.append(cell.value)
            ws_new.append(row_data)

        tmp = tempfile.NamedTemporaryFile(
            suffix=".xlsx", delete=False, prefix="bom_converted_"
        )
        tmp.close()
        try:
            wb_new.save(tmp.name)
        except Exception as exc:
            return False, f"Failed to save converted .xlsx: {exc}"

        return True, tmp.name

    def _load_excel(self, xlsx_path: Path, original_name: str) -> tuple[bool, str]:
        """
        Parse an .xlsx file with openpyxl and populate self.data_rows.
        Cell values are already typed (int/float/str/None); qty cleaning
        still goes through _parse_qty for robustness.
        """
        try:
            from openpyxl import load_workbook
        except ImportError:
            return False, (
                "openpyxl is required for .xlsx support. "
                "Run:  pip install openpyxl"
            )

        try:
            wb = load_workbook(str(xlsx_path), read_only=True, data_only=True)
        except Exception as exc:
            return False, f"Cannot open Excel file: {exc}"

        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)

        # Consume header row
        header = next(rows_iter, None)
        if header is None:
            wb.close()
            return False, "Excel file appears to be empty."

        self._header = [str(c) if c is not None else "" for c in header]
        self.column_count = len(self._header)

        if self.column_count <= COL_QTY:
            wb.close()
            return (
                False,
                f"Excel file must have at least {COL_QTY + 1} columns "
                f"(found {self.column_count}). "
                "Please verify Column T (BOM.Qty) is present."
            )

        rows: list[BOMRow] = []
        # Track last seen Level and Number for merged/spanned rows
        last_level: Optional[int] = None
        last_number: str = ""

        for idx, raw_row in enumerate(rows_iter):
            # Pad tuple to minimum required length
            padded = list(raw_row) + [None] * max(0, COL_QTY + 1 - len(raw_row))

            # --- Level ---
            raw_level = padded[COL_LEVEL]
            has_level = False
            try:
                level = int(raw_level)
                last_level = level  # Update last seen level
                has_level = True
            except (TypeError, ValueError):
                # For merged/spanned rows, carry forward the last seen level
                if last_level is not None:
                    level = last_level
                else:
                    # No level and no prior level to carry forward - skip this row
                    logger.debug("Excel row %d: Skipping — invalid level %r (no prior level)", idx, raw_level)
                    continue

            # --- Part Number ---
            raw_num = padded[COL_NUMBER]
            has_number = False
            if raw_num is not None and str(raw_num).strip():
                number = str(raw_num).strip()
                last_number = number  # Update last seen number
                has_number = True
            else:
                # For merged/spanned rows, carry forward the last seen number
                number = last_number

            # --- Skip completely blank rows ---
            # If both Level and Number are missing (not from merged cells), this is a blank row
            if not has_level and not has_number:
                logger.debug("Excel row %d: Skipping — blank row (no level or number)", idx)
                continue

            # --- BOM.Qty ---
            raw_qty_cell = padded[COL_QTY]
            # Normalise to string so _parse_qty can handle it uniformly
            raw_qty_str = str(raw_qty_cell) if raw_qty_cell is not None else ""
            qty = _parse_qty(raw_qty_str, idx)

            rows.append(BOMRow(
                row_index=idx,
                level=level,
                number=number,
                qty=qty,
                raw_qty=raw_qty_str,
                raw_row=[str(c) if c is not None else "" for c in raw_row],
            ))

        wb.close()

        if not rows:
            return False, "No valid data rows found in the Excel file."

        self.file_path = xlsx_path
        self.data_rows = rows
        
        # Debug: show sample part numbers to help with troubleshooting
        if rows:
            sample_numbers = [r.number for r in rows[:10]]
            logger.debug("Sample loaded part numbers: %r", sample_numbers)
        
        logger.info("Loaded %d rows from Excel '%s'", len(rows), original_name)
        return True, f"Loaded {len(rows):,} rows from '{original_name}'"

    # ------------------------------------------------------------------
    # CSV fallback loader (latin-1)
    # ------------------------------------------------------------------

        """Fallback loader using latin-1 encoding."""
        rows: list[BOMRow] = []
        try:
            with open(p, newline="", encoding="latin-1") as fh:
                reader = csv.reader(fh)
                header = next(reader, None)
                if header is None:
                    return False, "CSV file appears to be empty."
                self._header = header
                self.column_count = len(header)
                if self.column_count <= COL_QTY:
                    return False, "Column T (BOM.Qty) is missing."
                for idx, raw_row in enumerate(reader):
                    padded = raw_row + [""] * max(0, COL_QTY + 1 - len(raw_row))
                    raw_level = padded[COL_LEVEL].strip()
                    try:
                        level = int(raw_level)
                    except ValueError:
                        continue
                    number = padded[COL_NUMBER].strip()
                    # Skip completely blank rows
                    if not number:
                        continue
                    raw_qty = padded[COL_QTY]
                    qty = _parse_qty(raw_qty, idx)
                    rows.append(BOMRow(
                        row_index=idx, level=level, number=number,
                        qty=qty, raw_qty=raw_qty, raw_row=raw_row,
                    ))
        except Exception as exc:
            return False, f"Unexpected error: {exc}"
        if not rows:
            return False, "No valid data rows found."
        self.file_path = p
        self.data_rows = rows
        return True, f"Loaded {len(rows):,} rows (latin-1) from '{p.name}'"

    # ------------------------------------------------------------------
    # Public API – search
    # ------------------------------------------------------------------

    def find_matches(self, part_number: str) -> list[BOMRow]:
        """
        Return all rows whose 'Number' matches *part_number*.
        
        Matching is case-insensitive and ignores leading/trailing whitespace.
        """
        pn = part_number.strip()
        # Try exact match first (case-insensitive)
        exact_matches = [r for r in self.data_rows if r.number.strip().lower() == pn.lower()]
        if exact_matches:
            return exact_matches
        
        # If no exact match, try case-insensitive with internal whitespace normalization
        normalized_pn = ''.join(pn.split()).lower()
        fuzzy_matches = [r for r in self.data_rows 
                       if ''.join(r.number.split()).lower() == normalized_pn]
        
        if fuzzy_matches:
            logger.info("Found fuzzy match for '%s': %d row(s) matched after whitespace normalization",
                       pn, len(fuzzy_matches))
            return fuzzy_matches
        
        # Log the search attempt for debugging
        logger.debug("No match found for '%s'. Searched %d rows.", pn, len(self.data_rows))
        if len(self.data_rows) > 0:
            sample_numbers = [r.number for r in self.data_rows[:5]]
            logger.debug("Sample part numbers in BOM: %r", sample_numbers)
        
        return []

    def find_similar(self, part_number: str, max_results: int = 10) -> list[tuple[BOMRow, str]]:
        """
        Find part numbers similar to *part_number* using simple heuristics.
        
        Returns list of (BOMRow, reason) tuples where reason explains why it's similar.
        Useful for suggesting alternatives when exact match fails.
        """
        pn = part_number.strip().lower()
        normalized_pn = ''.join(pn.split())
        
        similar = []
        
        # Check for partial matches (contains)
        for r in self.data_rows:
            r_norm = ''.join(r.number.split()).lower()
            r_lower = r.number.strip().lower()
            
            # Contains search term
            if normalized_pn in r_norm and r_norm != normalized_pn:
                similar.append((r, f"Contains '{part_number}'"))
            elif r_lower.startswith(pn[:3]):
                similar.append((r, f"Starts with '{pn[:3]}'"))
            elif r_lower.endswith(pn[-3:]):
                similar.append((r, f"Ends with '{pn[-3:]}'"))
        
        # Remove duplicates and limit results
        seen = set()
        unique_similar = []
        for row, reason in similar:
            if row.number not in seen:
                seen.add(row.number)
                unique_similar.append((row, reason))
                if len(unique_similar) >= max_results:
                    break
        
        return unique_similar

    def context_lines(self, bom_row: BOMRow, window: int = 3) -> list[str]:
        """
        Return a human-readable context snippet around *bom_row*
        showing up to *window* rows above it in the data list.
        """
        idx = self.data_rows.index(bom_row)
        start = max(0, idx - window)
        lines: list[str] = []
        for r in self.data_rows[start: idx + 1]:
            marker = "►" if r is bom_row else " "
            lines.append(
                f"  {marker} DataRow {r.row_index:>5} | "
                f"L{r.level} | {r.number:<20} | Qty: {r.qty}"
            )
        return lines

    # ------------------------------------------------------------------
    # Public API – traversal
    # ------------------------------------------------------------------

    def traverse(self, bom_row: BOMRow) -> TraversalResult:
        """
        Perform upward traversal from *bom_row* to Level 1,
        multiplying quantities along the direct parent chain.

        Returns a TraversalResult with full audit trail.
        """
        target_idx = self.data_rows.index(bom_row)
        target_level = bom_row.level

        result = TraversalResult(target_row_index=bom_row.row_index, cumulative_qty=bom_row.qty)

        steps: list[TraversalStep] = [
            TraversalStep(
                row_index=bom_row.row_index,
                level=bom_row.level,
                number=bom_row.number,
                qty=bom_row.qty,
                description=f"Target (Level {bom_row.level})",
            )
        ]

        cumulative = bom_row.qty
        seek_level = target_level - 1   # next parent level to find
        cursor = target_idx - 1          # walk backwards through data_rows

        while seek_level >= 1 and cursor >= 0:
            candidate = self.data_rows[cursor]
            if candidate.level == seek_level:
                steps.append(TraversalStep(
                    row_index=candidate.row_index,
                    level=candidate.level,
                    number=candidate.number,
                    qty=candidate.qty,
                    description=f"Parent Level {candidate.level}",
                ))
                cumulative *= candidate.qty
                seek_level -= 1
            cursor -= 1

        if seek_level >= 1:
            # Could not find all parents — warn in audit trail
            result.audit_lines.append(
                f"⚠  Warning: Traversal could not locate all parent levels. "
                f"Last sought level: {seek_level}. "
                "Result may be incomplete."
            )

        result.steps = steps
        result.cumulative_qty = cumulative

        # Build readable audit trail
        step_strs = []
        for step in steps:
            step_strs.append(
                f"Row {step.row_index}: {step.description} "
                f"[{step.number}] (Qty: {_fmt(step.qty)})"
            )
        result.audit_lines.insert(0, " → ".join(step_strs))
        result.audit_lines.append(
            f"\n✅ Cumulative Rolled-Up Qty = {_fmt(cumulative)}"
        )

        return result


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------

def _fmt(v: float) -> str:
    """Format float: show as int when whole, otherwise 4 decimal places."""
    if v == int(v):
        return str(int(v))
    return f"{v:.4f}".rstrip("0").rstrip(".")
