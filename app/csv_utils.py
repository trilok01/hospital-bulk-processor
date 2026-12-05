import csv
import io
from dataclasses import dataclass
from typing import List, Optional

from . import config

REQUIRED_COLUMNS = ("name", "address")


@dataclass
class ParsedRow:
    row: int  # 1-based data row number (header excluded)
    name: str
    address: str
    phone: Optional[str]


class CSVValidationError(Exception):
    def __init__(self, errors: List[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def parse_csv(content: bytes) -> List[ParsedRow]:
    """Parse and validate. Raises CSVValidationError with *all* problems found."""
    if not content or not content.strip():
        raise CSVValidationError(["File is empty"])
    if len(content) > config.MAX_FILE_BYTES:
        raise CSVValidationError([f"File exceeds {config.MAX_FILE_BYTES} bytes"])
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CSVValidationError(["File must be UTF-8 encoded"])

    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise CSVValidationError(["Missing header row"])
    reader.fieldnames = [(h or "").strip().lower() for h in reader.fieldnames]
    missing = [c for c in REQUIRED_COLUMNS if c not in reader.fieldnames]
    if missing:
        raise CSVValidationError([f"Missing required column(s): {', '.join(missing)}"])

    rows: List[ParsedRow] = []
    errors: List[str] = []
    for raw in reader:
        if not any((v or "").strip() for v in raw.values() if isinstance(v, str)):
            continue  # skip blank lines
        n = len(rows) + 1
        name = (raw.get("name") or "").strip()
        address = (raw.get("address") or "").strip()
        phone = (raw.get("phone") or "").strip() or None
        if not name:
            errors.append(f"Row {n}: 'name' is required")
        if not address:
            errors.append(f"Row {n}: 'address' is required")
        rows.append(ParsedRow(n, name, address, phone))

    if not rows:
        errors.append("CSV contains no data rows")
    if len(rows) > config.MAX_CSV_ROWS:
        errors.append(f"CSV has {len(rows)} rows; maximum is {config.MAX_CSV_ROWS}")
    if errors:
        raise CSVValidationError(errors)
    return rows
