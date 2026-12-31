"""Tạo file samples/du-lieu-mau.xlsx: dữ liệu của một tiệm trà KHÔNG CÓ THẬT, dùng để chạy thử.

uv run python samples/tao_du_lieu_mau.py
"""
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

HEAD = dict(font=Font(bold=True, color="FFFFFF"), fill=PatternFill("solid", fgColor="3F6B4F"),
            alignment=Alignment(horizontal="center", vertical="center", wrap_text=True))
VND = '#,##0"đ"'
wb = Workbook()


def sheet(title, widths, first=False):
    ws = wb.active if first else wb.create_sheet()
    ws.title = title
    for i, w in enumerate(widths):
        ws.column_dimensions["ABCDEFGHIJ"[i]].width = w
    return ws


def header(ws, *rows):
    for r in rows:
        for c in ws[r]:
            for k, v in HEAD.items():
                setattr(c, k, v)


ws = sheet("Bảng giá", [30, 14, 26, 14, 20, 30, 14, 12], first=True)
ws.append(["BẢNG GIÁ TRÀ MỘC AN (dữ liệu mẫu)"])
ws.append(["Giá đã gồm VAT, chưa gồm phí giao hàng"])
ws.append([])
ws.append(["Tên sản phẩm", "Loại", "Hương vị", "Quy cách", "Giá", "Phù hợp với", "Tình trạng", "_Giá nhập"])
for row in [
    ["Trà sen Tây Hồ", "Trà ướp hoa", "Thơm sen, hậu ngọt", "Hộp 100g", 420000, "Biếu người lớn tuổi", "Còn hàng", 260000],
    ["Trà lài sớm mai", "Trà ướp hoa", "Thơm hoa lài, vị nhẹ", "Hộp 100g", 165000, "Người mới uống trà", "Còn hàng", 80000],
    ["Trà lài túi lọc", "Trà túi lọc", "Thơm hoa lài, dễ uống", "Hộp 20 gói", 89000, "Dân văn phòng", "Còn hàng", 41000],
    ["Trà ô long núi cao", "Ô long", "Thơm sữa, vị tròn", "Hộp 150g", 310000, "Người sành trà", "Còn hàng", 185000],
    ["Trà ô long gạo rang", "Ô long", "Thơm gạo rang, ấm bụng", "Hộp 150g", 235000, "Uống sau bữa ăn", "Hết hàng", 130000],
    ["Trà gừng mật ong", "Thảo mộc", "Cay ấm, ngọt dịu", "Hộp 15 gói", 95000, "Người hay lạnh bụng", "Còn hàng", 45000],
    ["Trà hoa cúc táo đỏ", "Thảo mộc", "Ngọt thanh, không caffeine", "Hộp 15 gói", 128000, "Người khó ngủ", "Còn hàng", 62000],
    ["Trà atiso Đà Lạt", "Thảo mộc", "Vị thanh, hơi đắng", "Hộp 20 gói", 78000, "Người thích thanh mát", "Còn hàng", 35000],
    ["Hộp quà An Nhiên", "Quà tặng", "3 loại trà ướp hoa", "Hộp 3 lon", 590000, "Quà Tết, quà đối tác", "Còn hàng", 340000],
    ["Hộp quà Đoàn Viên", "Quà tặng", "5 loại trà và ấm sứ", "Hộp lớn", 1250000, "Quà biếu sang trọng", "Đặt trước 3 ngày", 760000],
    ["Set quà doanh nghiệp in logo", "Quà tặng", "Tự chọn loại trà", "Từ 50 hộp", "Liên hệ", "Công ty", "Đặt trước 10 ngày", None],
]:
    ws.append(row)
ws.append([])
ws.append(["Mua từ 3 hộp trà bất kỳ được giảm 5%, không áp dụng cho hộp quà"])
ws.merge_cells("A1:G1")
ws["A1"].font = Font(bold=True, size=14)
header(ws, 4)
for r in range(5, 16):
    ws[f"E{r}"].number_format = ws[f"H{r}"].number_format = VND

ws = sheet("Gói định kỳ", [16, 14, 16, 16, 44])
ws.append(["Tên gói", "Số hộp mỗi tháng", "Giá", None, "Quyền lợi"])
ws.append([None, None, "Tháng", "Năm", None])
ws.append(["Gói Thử", 1, 149000, 1490000, "1 hộp trà ngẫu nhiên, miễn phí giao hàng"])
ws.append(["Gói Quen", 2, 279000, 2790000, "2 hộp trà tự chọn, miễn phí giao hàng, giảm 5% khi mua thêm"])
ws.append(["Gói Tri Kỷ", 4, 499000, 4990000, "4 hộp trà tự chọn, miễn phí giao hàng, giảm 10% khi mua thêm, tặng 1 ấm sứ mỗi năm"])
for m in ("C1:D1", "A1:A2", "B1:B2", "E1:E2"):
    ws.merge_cells(m)
header(ws, 1, 2)
for r in (3, 4, 5):
    ws[f"C{r}"].number_format = ws[f"D{r}"].number_format = VND

ws = sheet("Câu hỏi thường gặp", [44, 90])
for row in [
    ["Câu hỏi", "Trả lời"],
    ["Phí giao hàng bao nhiêu?", "Nội thành TP.HCM 25.000đ, tỉnh thành khác 35.000đ. Miễn phí giao hàng cho đơn từ 500.000đ."],
    ["Giao hàng mất bao lâu?", "Nội thành TP.HCM giao trong 24 giờ, tỉnh thành khác từ 2 đến 4 ngày làm việc."],
    ["Có được đổi trả không?", "Được đổi trong 7 ngày nếu hộp chưa mở hoặc hàng bị lỗi, móp méo do vận chuyển. Không nhận đổi trả khi hộp đã mở, trừ trường hợp hàng lỗi."],
    ["Thanh toán bằng cách nào?", "Tiền mặt khi nhận hàng, chuyển khoản hoặc ví điện tử."],
    ["Trà để được bao lâu?", "Trà gói kín dùng tốt trong 12 tháng. Sau khi mở nên dùng trong 60 ngày, để nơi khô ráo, tránh nắng."],
    ["Có được uống thử không?", "Khách đến cửa hàng được uống thử miễn phí tối đa 3 loại trà."],
    ["Muốn dừng gói định kỳ thì làm sao?", "Báo trước ngày 25 hằng tháng là dừng từ tháng kế tiếp. Gói năm được hoàn tiền các tháng chưa dùng."],
    ["Bà bầu uống trà được không?", "Cửa hàng không tư vấn y tế. Mẹ bầu nên hỏi bác sĩ trước khi dùng, và có thể tham khảo các loại không có caffeine."],
]:
    ws.append(row)
header(ws, 1)

ws = sheet("Thông tin chung", [24, 80])
for row in [
    ["Tên cửa hàng", "Tiệm Trà Mộc An (cửa hàng mẫu, không có thật)"],
    ["Địa chỉ", "Số 12 Đường Mẫu, Phường Thử Nghiệm, TP.HCM"],
    ["Giờ mở cửa", "8:00 - 21:00 từ thứ Hai đến thứ Bảy, Chủ nhật 9:00 - 18:00"],
    ["Hotline", "0900 000 123"],
    ["Email", "xinchao@mocan.example"],
    ["Chỗ đậu xe", "Có chỗ để xe máy miễn phí, chưa có chỗ đậu ô tô"],
    ["Lịch nghỉ Tết", "Nghỉ từ 05/02/2027 đến hết 10/02/2027"],
    ["Giới thiệu", "Tiệm trà nhỏ chuyên trà ướp hoa và trà thảo mộc, chọn nguyên liệu từ các vườn trà tại Thái Nguyên và Lâm Đồng."],
]:
    ws.append(row)

ws = sheet("Quy tắc trả lời", [8, 100])
for row in [
    ["STT", "Quy tắc"],
    [1, "Xưng \"em\", gọi khách là \"anh/chị\", mở đầu bằng \"Dạ\"."],
    [2, "Trả lời ngắn gọn, thân thiện. Khi khách phân vân thì gợi ý tối đa 3 sản phẩm phù hợp."],
    [3, "Sản phẩm hết hàng thì phải nói rõ là hết hàng và gợi ý loại tương tự còn hàng."],
    [4, "Không hứa giảm giá ngoài các ưu đãi có trong dữ liệu."],
    [5, "Không khẳng định trà chữa được bệnh. Khách hỏi về bệnh thì khuyên hỏi bác sĩ."],
    [6, "Khi chưa có thông tin, mời khách gọi hotline 0900 000 123."],
]:
    ws.append(row)
header(ws, 1)

ws = sheet("_Khách đăng ký", [22, 18, 40])
for row in [["Họ tên", "Số điện thoại", "Ghi chú nội bộ"],
            ["Khách Mẫu Một", "0900 111 222", "MẬT: khách VIP, được giảm 30%"],
            ["Khách Mẫu Hai", "0900 333 444", "MẬT: đang nợ tiền hàng"]]:
    ws.append(row)
header(ws, 1)

for ws in wb:
    for row in ws.iter_rows():
        for c in row:
            if not c.alignment.wrap_text:
                c.alignment = Alignment(wrap_text=c.row > 1, vertical="center", horizontal=c.alignment.horizontal)
out = Path(__file__).with_name("du-lieu-mau.xlsx")
wb.save(out)
print("Đã tạo", out)
