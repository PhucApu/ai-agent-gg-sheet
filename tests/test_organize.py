import datetime as dt


def test_price_table(read):
    tab, codes = read([
        ["BẢNG GIÁ 2026"],
        ["Giá chưa gồm VAT"],
        [],
        ["Tên gói", "Giá", "Dành cho"],
        ["Cơ bản", "299.000đ/tháng", "Người mới"],
        ["Nâng cao", "499k/tháng", "Cửa hàng"],
        ["Doanh nghiệp", "Liên hệ", "Công ty"],
    ])
    assert (tab.kind, tab.header_row, codes) == ("data", 4, [])
    assert tab.columns[1]["type"] == "number" and tab.columns[1]["units"] == ["đ/tháng"]
    assert tab.rows[1].data["gia"] == {"min": 499000, "max": 499000, "unit": "đ/tháng"}
    assert tab.rows[2].data["gia"] is None and tab.rows[2].display["gia"] == "Liên hệ"
    assert any("Giá chưa gồm VAT" in t for t in tab.texts)


def test_two_level_header(read):
    def sheet(ws):
        for row in (["Gói", "Giá", None, "Ghi chú"], [None, "Tháng", "Năm", None],
                    ["Cơ bản", 299000, 2990000, "A"], ["Nâng cao", 499000, 4990000, "B"]):
            ws.append(row)
        ws.merge_cells("B1:C1"); ws.merge_cells("A1:A2"); ws.merge_cells("D1:D2")
        for r in (3, 4):
            for c in "BC":
                ws[f"{c}{r}"].number_format = '#,##0"đ"'
    tab, _ = read(sheet)
    assert [c["label"] for c in tab.columns] == ["Gói", "Giá - Tháng", "Giá - Năm", "Ghi chú"]
    assert tab.rows[0].data["gia_thang"]["unit"] == "đ/tháng"
    assert tab.rows[0].data["gia_nam"] == {"min": 2990000, "max": 2990000, "unit": "đ/năm"}
    assert tab.rows[0].display["gia_nam"] == "2.990.000đ"


def test_number_formats(read):
    def sheet(ws):
        ws.append(["Sản phẩm", "Giá (nghìn đồng)", "Giảm", "Ngày bắt đầu"])
        ws.append(["Trà", 299, 0.2, dt.date(2026, 12, 31)])
        ws.append(["Bánh", 150, 0.05, dt.date(2027, 1, 15)])
        for r in (2, 3):
            ws[f"C{r}"].number_format = "0%"
    row = read(sheet)[0].rows[0]
    assert row.data["gia_nghin_dong"] == {"min": 299000, "max": 299000, "unit": "đ"}
    assert row.display["gia_nghin_dong"] == "299.000đ"
    assert row.data["giam"] == {"min": 20, "max": 20, "unit": "%"} and row.display["giam"] == "20%"
    assert row.data["ngay_bat_dau"] == "2026-12-31" and row.display["ngay_bat_dau"] == "31/12/2026"


def test_plain_numbers_in_price_column_get_a_readable_price(read):
    row = read([["Tên", "Giá", "Số lượng"], ["Trà", 299000, 12], ["Bánh", 150000, 5]])[0].rows[0]
    assert row.display["gia"] == "299.000đ"
    assert row.display["so_luong"] == "12" and row.data["so_luong"]["unit"] is None


def test_private_data_is_dropped(read):
    def sheet(ws):
        ws.append(["Tên", "Giá", "_Giá nhập", "Ghi chú ẩn"])
        ws.append(["Trà", "299k", "120k", "mật"])
        ws.append(["Bánh", "150k", "80k", "mật"])
        ws.append(["Dòng ẩn", "1k", "1k", "mật"])
        ws.column_dimensions["D"].hidden = True
        ws.row_dimensions[4].hidden = True
    tab, codes = read(sheet)
    assert [c["key"] for c in tab.columns] == ["ten", "gia"]
    assert len(tab.rows) == 2 and "HIDDEN_ROWS_SKIPPED" in codes
    assert read([["Tên", "SĐT"], ["A", "09"]], title="_Khách")[0].kind == "ignore"


def test_key_value_list_is_text(read):
    tab, _ = read([["Địa chỉ", "12 Nguyễn Huệ, Quận 1"], ["Hotline", "0901 234 567"], ["Giờ mở cửa", "8:00 - 21:00"]])
    assert tab.kind == "text"
    assert tab.texts[1] == "Tab. Hotline: 0901 234 567"


def test_faq_is_data(read):
    tab, _ = read([["Câu hỏi", "Trả lời"], ["Có giao hàng không?", "Có, giao toàn quốc."]])
    assert tab.kind == "data" and tab.rows[0].display["tra_loi"] == "Có, giao toàn quốc."


def test_rules(read):
    tab, _ = read([["STT", "Quy tắc"], [1, "Luôn xưng em"], [2, "Không hứa giảm giá"]], title="Quy tắc trả lời")
    assert (tab.kind, tab.rules) == ("rules", ["Luôn xưng em", "Không hứa giảm giá"])


def test_two_tables_in_one_tab(read):
    tab, codes = read([["Tên", "Giá"], ["Trà", "299k"], ["Bánh", "150k"], [], ["Tên", "Số điện thoại"],
                       ["Chi nhánh 1", "0901 234 567"]])
    assert len(tab.rows) == 2 and "MULTIPLE_TABLES" in codes
    assert any("0901 234 567" in t for t in tab.texts)


def test_two_tables_side_by_side(read):
    tab, codes = read([["Tên", "Giá", None, "Chi nhánh", "Địa chỉ"], ["Trà", "299k", None, "Quận 1", "12 Lê Lợi"],
                       ["Bánh", "150k", None, "Quận 3", "5 Võ Văn Tần"]])
    assert [c["key"] for c in tab.columns] == ["ten", "gia"] and "MULTIPLE_TABLES" in codes
    assert any("5 Võ Văn Tần" in t for t in tab.texts)


def test_warnings(read):
    _, codes = read([["Tên", "Giá", "Giá"], ["A", "299", "299k/tháng"], ["B", "300.000đ", "2tr/năm"], ["C", "abc", "1tr/năm"]])
    assert {"DUPLICATE_HEADER", "MIXED_UNITS", "SUSPECT_UNIT", "NOT_A_NUMBER"} <= set(codes)


def test_owner_can_override(read):
    rows = [["Địa chỉ", "12 Nguyễn Huệ"], ["Hotline", "0901 234 567"]]
    assert read(rows, {"kind": "data", "header_row": 1})[0].kind == "data"
    assert read(rows, {"kind": "ignore"})[0].kind == "ignore"
