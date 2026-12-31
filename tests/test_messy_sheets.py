"""Các kiểu sheet lộn xộn hay gặp ở cửa hàng nhỏ. Mỗi ca từng làm chatbot nói sai giá hoặc mất dữ liệu."""
import datetime as dt

import pytest

from app.chat.facts import row_facts, text_facts, unsupported
from app.ingest.organize import _header_unit, row_texts
from app.text import parse_cell


@pytest.mark.parametrize("label, expected", [
    ("Giá", (1, "đ", None)), ("Giá (k)", (1e3, "đ", None)), ("Giá (nghìn đồng)", (1e3, "đ", None)), ("Giá (x1000đ)", (1e3, "đ", None)),
    ("Giá (1.000đ)", (1e3, "đ", None)), ("Học phí (triệu đồng)", (1e6, "đ", None)), ("Giá (1000 VNĐ/tháng)", (1e3, "đ", "tháng")),
    ("Giá tháng", (1, "đ", "tháng")), ("Giá năm", (1, "đ", "năm")), ("Giá 1 tháng", (1, "đ", "tháng")), ("Giá/người", (1, "đ", "người")),
    ("Giá (USD)", (1, "USD", None)), ("Đơn giá (VNĐ)", (1, "đ", None)), ("Mức giá", (1, "đ", None)),
    ("Giá (từ 1000 cái)", (1, "đ", None)), ("Giá (k gồm VAT)", (1, "đ", None)), ("Giá ngày thường", (1, "đ", None)),
    ("Giá - Ngày lễ", (1, "đ", None)), ("Giá năm 2026", (1, "đ", None)),
    ("Thời hạn hợp đồng (tháng)", (1, None, None)), ("Số lao động", (1, None, None)), ("Gia hạn (tháng)", (1, None, None)),
    ("Tiến độ", (1, None, None)), ("Giá trị", (1, None, None)), ("Size (D)", (1, None, None)), ("Gia dinh", (1, None, None))])
def test_unit_from_header(label, expected):
    assert _header_unit(label) == expected


@pytest.mark.parametrize("text, low, unit", [
    ("299k/nồi", 299000, "đ/nồi"), ("350k/60 phút", 350000, "đ/60 phút"), ("299.000đ/1 tháng", 299000, "đ/tháng"),
    ("500k/người/đêm", 500000, "đ/người/đêm"), ("99k/khách", 99000, "đ/người"), ("$299", 299, "USD"), ("49 USD", 49, "USD"),
    ("1 triệu rưỡi", 1500000, "đ"), ("299k (đã giảm)", 299000, "đ"), ("30.000", 30000, None)])
def test_price_cells(text, low, unit):
    value = parse_cell(text)
    assert (value["min"], value["unit"]) == (low, unit)


@pytest.mark.parametrize("text", ["24/7", "1/2 bánh", "31/12/2026", "Thứ 2 / Thứ 4", "0901 234 567 (Zalo)", "3/4", "12/5 Lê Lợi"])
def test_not_price_cells(text):
    assert parse_cell(text) is None


def test_headings_stay_with_their_rows(read):
    tab, _ = read([["Dịch vụ", "Giá", "Ghi chú"], ["CHI NHÁNH QUẬN 1"], ["Cắt tóc nam", "120k", "Có gội"],
                   ["CHI NHÁNH QUẬN 3"], ["Cắt tóc nam", "90k", "Có gội"], [], ["(*) Áp dụng tới hết tháng"]])
    assert [(r.data["gia"]["min"], r.display["nhom"]) for r in tab.rows] == [(120000, "CHI NHÁNH QUẬN 1"), (90000, "CHI NHÁNH QUẬN 3")]
    assert "Nhóm: CHI NHÁNH QUẬN 3" in row_texts(tab, tab.rows[1])[0]
    assert any("Áp dụng tới hết tháng" in t for t in tab.texts)


def test_headings_in_a_two_column_menu(read):
    tab, _ = read([["Món", "Giá"], ["CÀ PHÊ"], ["Cà phê đen", "25k"], ["Bạc xỉu", "35k"], ["TRÀ"], ["Trà đào", "45k"]])
    assert [(r.display["mon"], r.display["nhom"]) for r in tab.rows] == [("Cà phê đen", "CÀ PHÊ"), ("Bạc xỉu", "CÀ PHÊ"), ("Trà đào", "TRÀ")]


def test_product_without_price_is_still_a_product(read):
    tab, _ = read([["Món", "Giá", "Mô tả"], ["Trà đào", "45k", "Mát"], ["Trà đá"], ["Trà vải", "49k", "Ngọt"]])
    assert [r.display["mon"] for r in tab.rows] == ["Trà đào", "Trà đá", "Trà vải"] and "nhom" not in tab.rows[2].display


def test_second_table_keeps_its_own_columns(read):
    tab, codes = read([["Tên gói", "Giá tháng", "Giá năm"], ["A", "299k", "2990k"], ["B", "499k", "4990k"], [], ["BẢNG GIÁ PHỤ KIỆN"],
                       ["Tên", "Số lượng còn", "Giá bán"], ["Dây sạc", 5, 99000]])
    assert len(tab.rows) == 2 and "MULTIPLE_TABLES" in codes
    assert any("BẢNG GIÁ PHỤ KIỆN. Tên: Dây sạc. Số lượng còn: 5. Giá bán: 99.000đ" in t for t in tab.texts)


def test_market_price_row_does_not_cut_the_table(read):
    tab, codes = read([["Món", "Giá", "Ghi chú"], ["Tôm sú", "450k", "Theo kg"], ["Mực", "300k", "Theo kg"], [],
                       ["Tôm hùm", "Thời giá", "Gọi trước"], ["Cua", "550k", "Theo kg"]])
    assert [r.display["mon"] for r in tab.rows] == ["Tôm sú", "Mực", "Tôm hùm", "Cua"] and "MULTIPLE_TABLES" not in codes


def test_side_by_side_tables_under_one_title(read):
    def sheet(ws):
        for row in (["THÔNG TIN CỬA HÀNG"], ["Tên", "Giá", None, "Chi nhánh", "Địa chỉ"], ["Trà", "299k", None, "Quận 1", "12 Lê Lợi"],
                    ["Bánh", "150k", None, "Quận 3", "5 Võ Văn Tần"]):
            ws.append(row)
        ws.merge_cells("A1:E1")
    tab, codes = read(sheet)
    assert [c["key"] for c in tab.columns] == ["ten", "gia"] and "MULTIPLE_TABLES" in codes
    assert any("Chi nhánh: Quận 1. Địa chỉ: 12 Lê Lợi" in t for t in tab.texts)


@pytest.mark.parametrize("header", [["Mẫu", 38, 39, 40], ["Mẫu", "38", "39", "40"], ["Mẫu", 2024, 2025, 2026]])
def test_numbers_as_headers(read, header):
    tab, _ = read([header, ["Giày A", 299000, 299000, 350000], ["Giày B", 199000, 219000, 239000]])
    assert tab.kind == "data" and [c["label"] for c in tab.columns] == [str(h) for h in header]
    assert list(tab.rows[0].data.values())[3]["min"] == 350000


def test_first_data_row_is_not_a_sizes_header(read):
    tab, _ = read([["Giày A", 299000, 319000, 350000], ["Giày B", 199000, 219000, 239000]])
    assert tab.kind == "text" and "299000 | 319000 | 350000" in tab.texts[0]


def test_equal_prices_do_not_shift_columns(read):
    tab, _ = read([["Giày A", 299000, 299000, 350000], ["Giày B", 1, 2, 3]])
    assert "299000 | 299000 | 350000" in tab.texts[0]


@pytest.mark.parametrize("title", [["SPA HOA SEN", None, "Hotline: 0901 234 567"], ["SPA HOA SEN", "Hotline: 0901 234 567", "Mở cửa 8h"]])
def test_shop_name_above_the_table(read, title):
    tab, _ = read([title, ["Dịch vụ", "Giá", "Thời gian"], ["Gội đầu", "99k", "30 phút"], ["Massage", "299k", "60 phút"]])
    assert (tab.kind, tab.header_row, len(tab.rows)) == ("data", 2, 2)


def test_branch_list_without_header_is_text(read):
    tab, _ = read([["Quận 1", "12 Lê Lợi", "0901 234 567"], ["Quận 3", "5 Võ Văn Tần", "0902 234 567"]])
    assert tab.kind == "text" and "Quận 1: 12 Lê Lợi | 0901 234 567" in tab.texts[0]


def test_small_prices_are_not_shown_as_dong(read):
    tab, codes = read([["Món", "Giá"], ["Phở", 45], ["Bún", 50]])
    assert tab.rows[0].display["gia"] == "45" and "SUSPECT_UNIT" in codes


def test_unit_note_above_the_table(read):
    tab, _ = read([["ĐVT: 1.000đ"], ["Món", "Giá"], ["Phở", 45], ["Bún", 50]])
    assert tab.rows[0].display["gia"] == "45.000đ" and tab.rows[0].data["gia"]["min"] == 45000


def test_dollar_prices_stay_in_dollars(read):
    def sheet(ws):
        ws.append(["Gói", "Giá"]); ws.append(["Quốc tế", 49]); ws.append(["Trong nước", "299.000đ"])
        ws["B2"].number_format = '"$"#,##0.00'
    tab, codes = read(sheet)
    assert tab.rows[0].data["gia"] == {"min": 49, "max": 49, "unit": "USD"} and tab.columns[1]["units"] == ["USD", "đ"]
    assert "MIXED_UNITS" in codes


@pytest.mark.parametrize("fmt, value, shown", [
    ("0000000000", 901234567, "0901234567"), ("0000 000 000", 901234567, "0901 234 567"), ("0000.000.000", 901234567, "0901.234.567"),
    ("0### ### ###", 901234567, "0901 234 567"), ('#,##0,"k"', 299000, "299k"), ("#,##0", 299000, "299.000"), ("0.00", 1.5, "1,50"),
    ("[h]:mm:ss", dt.timedelta(hours=24), "24:00"), ("h:mm", dt.time(8, 30), "08:30"), ('#,##0"đ"', 299000, "299.000đ")])
def test_displayed_text_follows_the_format(read, fmt, value, shown):
    def sheet(ws):
        ws.append(["Ghi chú", "Loại hàng", "Mô tả"]); ws.append(["a", value, "x"]); ws.append(["b", "chữ", "y"]); ws.append(["c", "chữ", "z"])
        ws["B2"].number_format = fmt
    assert read(sheet)[0].rows[0].display["loai_hang"] == shown


def test_rules_keep_numbers_and_first_line(read):
    assert read([["Phí ship nội thành", 30000], ["Số ngày đổi trả", 7]], title="Quy tắc")[0].rules == ["Phí ship nội thành: 30000", "Số ngày đổi trả: 7"]
    assert read([["Hỏi tên khách trước"], ["Xưng em"]], title="Quy tắc")[0].rules == ["Hỏi tên khách trước", "Xưng em"]
    assert read([["Quy tắc"], ["Xưng em"]], title="Quy tắc")[0].rules == ["Xưng em"]


def test_long_cells_stay_searchable(read):
    policy = "Khách được đổi trả trong 7 ngày. " * 50 + "Phí đổi trả là 25.000đ."
    tab, _ = read([["Nội dung", "Ghi chú"], [policy, "Áp dụng toàn quốc"], ["Ngắn", "x"]])
    assert any("Phí đổi trả là 25.000đ" in t for t in row_texts(tab, tab.rows[0]))
    tab, _ = read([["STT", "Tên khóa", "Mô tả"], [1, "Khóa SEO", "Học viên được thực hành. " * 80], [2, "Khóa Ads", "Ngắn"]])
    assert all("Khóa SEO" in t for t in row_texts(tab, tab.rows[0]))


def test_dates_mixed_with_text(read):
    tab, _ = read([["Khóa", "Khai giảng", "Giá"], ["A", dt.date(2027, 1, 15), "2tr"], ["B", dt.date(2027, 2, 1), "2tr"], ["C", "Đang cập nhật", "2tr"]])
    assert tab.rows[2].data["khai_giang"] is None and tab.rows[2].display["khai_giang"] == "Đang cập nhật"


@pytest.mark.parametrize("source, answer", [
    ("Combo 1: 45.000đ", "- Combo 1: 45.000đ"), ("Chi nhánh 2: 35 Lê Lợi", "Chi nhánh 2 ở 35 Lê Lợi"), ("Mở cửa T2 - T7", "Mở cửa thứ 2 đến thứ 7"),
    ("12 Lê Lợi, P.5, Q.7", "12 Lê Lợi, Phường 5, Quận 7"), ("8:00 - 21:30", "8 giờ đến 21 giờ 30"), ("Khai giảng 15/01/2027", "Khai giảng ngày 15 tháng 1 năm 2027"),
    ("Phí 20-30k", "Phí từ 20k đến 30k"), ("Giảm 30-50%", "Giảm từ 30% đến 50%"), ("(028) 3822 1234", "Gọi 028 3822 1234"), ("99k/người", "99k mỗi khách"),
    ("1 triệu rưỡi", "1.500.000đ")])
def test_right_answers_are_accepted(source, answer):
    assert unsupported(answer, text_facts(source)) == []


@pytest.mark.parametrize("source, answer", [
    ("Combo 1: 45.000đ", "Combo 1: 54.000đ"), ("Phí 20-30k", "Phí 40k"), ("Khai giảng 15/01/2027", "ngày 16 tháng 1 năm 2027"), ("8:00 - 21:30", "đến 22 giờ"),
    ("Mở cửa T2 - T6", "Mở cửa thứ 2 đến thứ 7")])
def test_wrong_answers_are_refused(source, answer):
    assert unsupported(answer, text_facts(source))


def test_wrong_period_is_refused(read):
    row = read([["Gói", "Giá tháng", "Giá năm"], ["A", 299000, 2990000], ["B", 499000, 4990000]])[0].rows[0]
    facts = row_facts(row.data, row.display)
    assert unsupported("Gói A giá 299.000đ/tháng, 2.990.000đ/năm", facts) == []
    assert unsupported("Gói A giá 299.000đ/năm", facts) and unsupported("2.990.000đ/tháng", facts)
