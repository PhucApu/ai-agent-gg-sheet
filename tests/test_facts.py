import pytest

from app.chat.facts import row_facts, text_facts, unsupported

ROW = row_facts({"gia_thang": {"min": 299000, "max": 299000, "unit": "đ/tháng"},
                 "gia_nam": {"min": 2990000, "max": 2990000, "unit": "đ/năm"},
                 "giam": {"min": 20, "max": 20, "unit": "%"}},
                {"ten": "Combo 3 hộp", "gia_thang": "299.000đ", "gia_nam": "2.990.000đ", "giam": "20%"})
INFO = text_facts("Mở cửa 8:00 - 21:00 từ thứ 2 đến thứ 7. Hotline: 0901 234 567 hoặc 1900 1234. Khuyến mãi đến 31/12/2026.")


@pytest.mark.parametrize("answer", [
    "Gói này giá 299.000đ/tháng ạ.", "Chỉ 299k mỗi tháng", "299 nghìn đồng một tháng", "Giá 2.990.000đ/năm", "2,99 triệu/năm",
    "Giảm 20% ạ", "Combo 3 hộp", "Có 1 gói phù hợp ạ"])
def test_supported_prices(answer):
    assert unsupported(answer, ROW) == []


@pytest.mark.parametrize("answer", ["Giá 299.000đ/năm", "Giá 2.990.000đ mỗi tháng", "Giá 199.000đ", "Giảm 30%", "Giảm 3%",
                                    "Cả năm hết 3.588.000đ", "Có 5 gói"])
def test_unsupported_prices(answer):
    assert unsupported(answer, ROW)


@pytest.mark.parametrize("answer", ["Bên em mở cửa từ 8h đến 21h", "8 giờ sáng đến 21 giờ", "Gọi 0901234567 nhé", "Gọi 19001234",
                                    "Gọi +84 901 234 567", "Đến 31/12 ạ", "1. Mở từ 8:00\n2. Hotline 0901.234.567"])
def test_supported_info(answer):
    assert unsupported(answer, INFO) == []


@pytest.mark.parametrize("answer", ["Mở đến 22h", "Mở từ 8:30", "Gọi 0901 234 568", "Đến 30/12", "Đến 31/12/2027"])
def test_unsupported_info(answer):
    assert unsupported(answer, INFO)
