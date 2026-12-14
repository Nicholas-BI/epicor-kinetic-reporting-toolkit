import pytest

from mock_server.server import FilterError, parse_filter

ROWS = [
    {"Part": "A", "Qty": 5, "Date": "2026-03-01T00:00:00", "Name": "O'Brien", "Open": True},
    {"Part": "B", "Qty": 10, "Date": "2026-06-15T00:00:00", "Name": "Lee", "Open": False},
    {"Part": "C", "Qty": 15, "Date": "2026-09-30T00:00:00", "Name": "Ng", "Open": True},
]


def pick(expr):
    pred = parse_filter(expr)
    return [r["Part"] for r in ROWS if pred(r)]


def test_comparisons():
    assert pick("Qty gt 5") == ["B", "C"]
    assert pick("Qty le 10") == ["A", "B"]
    assert pick("Part ne 'B'") == ["A", "C"]
    assert pick("Open eq true") == ["A", "C"]


def test_dates_and_quotes():
    assert pick("Date ge 2026-06-01T00:00:00Z") == ["B", "C"]
    assert pick("Date lt 2026-06-15") == ["A"]
    assert pick("Name eq 'O''Brien'") == ["A"]


def test_and_binds_tighter_than_or():
    assert pick("Part eq 'A' or Qty gt 5 and Open eq true") == ["A", "C"]


@pytest.mark.parametrize("bad", ["Qty", "Qty gt", "Qty like 5", "Qty gt 5 xor Qty lt 9"])
def test_bad_filters(bad):
    with pytest.raises(FilterError):
        parse_filter(bad)
