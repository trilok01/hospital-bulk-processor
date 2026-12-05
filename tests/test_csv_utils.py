import pytest
from app.csv_utils import parse_csv, CSVValidationError

def test_valid_csv_with_optional_phone():
    rows = parse_csv(b"name,address,phone\nA,1 St,555\nB,2 St,\n")
    assert [r.name for r in rows] == ["A", "B"]
    assert rows[1].phone is None

def test_missing_column():
    with pytest.raises(CSVValidationError, match="address"):
        parse_csv(b"name,phone\nA,1\n")

def test_too_many_rows():
    data = "name,address\n" + "\n".join(f"H{i},A" for i in range(21))
    with pytest.raises(CSVValidationError, match="maximum"):
        parse_csv(data.encode())

def test_blank_name_reports_all_errors():
    with pytest.raises(CSVValidationError) as e:
        parse_csv(b"name,address\n,x\nB,\n")
    assert len(e.value.errors) == 2