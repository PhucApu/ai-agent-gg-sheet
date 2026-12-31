import pytest

from app.text import parse_cell, plain, slug, to_number, vn_number


@pytest.mark.parametrize("text, expected", [
    ("500k", (500000, 500000, "đ")),
    ("500.000đ", (500000, 500000, "đ")),
    ("500,000", (500000, 500000, None)),
    ("1tr5", (1500000, 1500000, "đ")),
    ("1tr250", (1250000, 1250000, "đ")),
    ("1,5 triệu", (1500000, 1500000, "đ")),
    ("300-500k", (300000, 500000, "đ")),
    ("300.000đ - 500.000đ/người", (300000, 500000, "đ/người")),
    ("299k/tháng", (299000, 299000, "đ/tháng")),
    ("2tr/năm", (2000000, 2000000, "đ/năm")),
    ("1.200.000đ một tháng", (1200000, 1200000, "đ/tháng")),
    ("2.990.000 VNĐ", (2990000, 2990000, "đ")),
    ("20%", (20, 20, "%")),
    ("1,5", (1.5, 1.5, None)),
    ("Miễn phí", (0, 0, None)),
])
def test_parse_cell(text, expected):
    assert tuple(parse_cell(text).values()) == expected


@pytest.mark.parametrize("text", ["Liên hệ", "0901 234 567", "1900 1234", "8:00 - 21:00", "31/12/2026", "24/7",
                                  "Áp dụng 2 gói", "3 tháng", "dưới 500k", ""])
def test_parse_cell_rejects(text):
    assert parse_cell(text) is None


def test_numbers():
    assert to_number("1.234.567,8") == 1234567.8
    assert to_number("0.250") == 0.25
    assert vn_number(1234567.5) == "1.234.567,5"
    assert plain("Gói  Đặc Biệt") == "goi dac biet"
    assert slug("Giá - Tháng (VNĐ)") == "gia_thang_vnd"
