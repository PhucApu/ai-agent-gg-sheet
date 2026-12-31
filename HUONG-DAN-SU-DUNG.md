# Hướng dẫn sử dụng chatbot tư vấn

Tài liệu này dành cho người không rành kỹ thuật. Bạn chỉ cần biết copy, dán và bấm Enter.

**Máy chưa cài chatbot?** Làm theo [README.md](README.md) trước. Trong đó ghi rõ cần chuẩn bị gì và 5 bước cài đặt. Phần dưới đây dành cho lúc đã cài xong.

**Bạn đang cần làm gì?**

| Việc | Xem phần |
|---|---|
| Mở chatbot lên để dùng | [2. Khởi động và tắt](#2-khởi-động-và-tắt) |
| Vừa sửa giá, sửa nội dung trong Google Sheet | [3. Cập nhật dữ liệu](#3-cập-nhật-dữ-liệu) |
| Đổi sang Google Sheet của mình | [4. Dùng Google Sheet của bạn](#4-dùng-google-sheet-của-bạn) |
| Gắn khung chat vào website | [5. Gắn chatbot vào website](#5-gắn-chatbot-vào-website) |
| Xem khách hỏi gì, tốn bao nhiêu tiền | [6. Theo dõi và chi phí](#6-theo-dõi-và-chi-phí) |
| Đổi API key, đổi hãng AI, đổi khóa quản trị | [8. Giữ an toàn](#8-giữ-an-toàn) |
| Chatbot không chạy | [7. Khi gặp lỗi](#7-khi-gặp-lỗi) |

---

## 1. Hiểu nhanh trong 2 phút

Hãy hình dung chatbot như một nhân viên tư vấn mới:

- **Google Sheet là cuốn sổ tay** bạn đưa cho nhân viên: bảng giá, câu hỏi thường gặp, giờ mở cửa.
- **"Nạp dữ liệu" là lúc nhân viên đọc và ghi nhớ cuốn sổ.** Bạn sửa sổ xong mà chưa nạp lại thì nhân viên vẫn trả lời theo bản cũ.
- **AI là bộ não** giúp nhân viên hiểu câu hỏi và nói chuyện tự nhiên. Bạn chọn một trong bốn hãng: Claude, OpenAI (ChatGPT), Google Gemini, DeepSeek. Mỗi câu trả lời tốn một ít tiền trả cho hãng đó.
- **Trong sổ không có thì nhân viên nói là chưa có thông tin**, không được đoán.

Một vài từ bạn sẽ gặp:

| Từ | Nghĩa dễ hiểu |
|---|---|
| **PowerShell** (hay Terminal) | Cửa sổ nền tối để gõ lệnh. Bạn chỉ cần dán lệnh vào rồi bấm Enter |
| **Docker Desktop** | Phần mềm giữ kho dữ liệu của chatbot. Phải mở nó trước |
| **API key** | Như số thẻ trả tiền cho hãng AI. Mỗi hãng có key riêng. **Phải giữ bí mật** |
| **Khóa quản trị** | Chìa khóa để chỉnh sửa chatbot. **Phải giữ bí mật** |
| **Mã website** (`site_...`) | Tên riêng của chatbot, để website biết cần gọi chatbot nào. Không phải bí mật |
| **localhost** | Nghĩa là "chính máy tính này". Địa chỉ có chữ này thì chỉ máy của bạn mở được |
| **Máy chủ** | Máy tính thuê, chạy suốt ngày đêm để khách trên mạng truy cập được |

---

## 2. Khởi động và tắt

### Khởi động

**Bước 1. Mở Docker Desktop.** Chờ tới khi góc dưới bên trái hiện chữ **Engine running**.

**Bước 2. Mở PowerShell đúng thư mục.** Mở thư mục dự án (thư mục có file `README.md`), bấm chuột phải vào chỗ trống, chọn **Open in Terminal** (Mở trong Terminal).

**Bước 3. Dán lệnh này rồi bấm Enter:**

```powershell
uv run python -m app.run
```

**Bước 4. Chờ khoảng 15 giây đến 1 phút.** Trang API sẽ tự mở trong trình duyệt. Cửa sổ PowerShell hiện những dòng này là xong:

```text
Đã sẵn sàng. Để nguyên cửa sổ này, bấm Ctrl + C khi muốn tắt.
  Trang API:  http://localhost:8100/docs
  Trang thử:  http://localhost:8102
```

**Bước 5. Mở http://localhost:8102** và hỏi thử một câu. Chưa có chatbot nào thì tạo chatbot mẫu bằng lệnh `uv run python -m app.cli add-sample`.

> **Đừng đóng cửa sổ PowerShell này.** Đóng nó là chatbot tắt. Bạn thu nhỏ xuống là được.

### Tắt

Bấm vào cửa sổ PowerShell đang chạy, rồi nhấn **Ctrl + C**. Dữ liệu và API key vẫn được giữ, lần sau chỉ cần khởi động lại.

### Chạy lệnh khác khi chatbot đang mở

Cửa sổ ở trên đang bận chạy chatbot nên không gõ thêm lệnh được. Bạn **mở thêm một cửa sổ PowerShell mới** theo Bước 2. Tất cả các lệnh từ phần 3 trở đi đều chạy ở cửa sổ mới này.

---

## 3. Cập nhật dữ liệu

Mỗi khi sửa Google Sheet, bạn chạy lệnh này để chatbot đọc lại:

```powershell
uv run python -m app.cli ingest
```

Sau vài giây sẽ có kết quả như sau:

```text
Kết quả nạp: succeeded
  Tab Bảng giá: data, 11 dòng
  Tab Quy tắc trả lời: rules, 6 dòng
  Tab _Khách đăng ký: ignore, 0 dòng (Tên tab bắt đầu bằng _)
```

Dòng đầu tiên là quan trọng nhất:

| Bạn thấy | Nghĩa là | Cần làm |
|---|---|---|
| `succeeded` | Xong, chatbot đã dùng dữ liệu mới | Hỏi thử một câu về phần vừa sửa |
| `held` | Dữ liệu mới ít hơn hẳn bản cũ nên hệ thống tạm giữ lại, đề phòng bạn lỡ tay xóa. Chatbot vẫn dùng bản cũ | Xem lại sheet. Nếu đúng ý bạn thì chạy lệnh bên dưới |
| `failed` | Không đọc được sheet. Chatbot vẫn dùng bản cũ | Xem [phần 7](#7-khi-gặp-lỗi) |

Lệnh để chấp nhận dữ liệu bị giữ lại:

```powershell
uv run python -m app.cli ingest --force
```

Bên dưới còn có thể có các dòng cảnh báo, ví dụ một ô giá không đọc được. Mỗi dòng ghi rõ tab, dòng và cột để bạn sửa đúng chỗ. Mỗi giờ nạp được tối đa 10 lần.

---

## 4. Dùng Google Sheet của bạn

### 4.1. Chuẩn bị sheet

**Mỗi tab một bảng, dòng đầu là tiêu đề.** Ví dụ tab "Bảng giá":

| Tên sản phẩm | Giá | Quy cách | Tình trạng |
|---|---|---|---|
| Trà sen Tây Hồ | 420.000đ | Hộp 100g | Còn hàng |
| Trà lài túi lọc | 89.000đ | Hộp 20 gói | Hết hàng |

Các tab nên có:

| Tab | Nội dung |
|---|---|
| **Bảng giá** | Sản phẩm, giá, mô tả, còn hàng hay không |
| **Câu hỏi thường gặp** | Hai cột: Câu hỏi, Trả lời |
| **Thông tin chung** | Địa chỉ, giờ mở cửa, hotline, chỗ đậu xe |
| **Quy tắc trả lời** | Cách xưng hô và những điều phải tuân theo. Tên tab phải bắt đầu bằng "Quy tắc" |

Mẹo để chatbot trả lời đúng:

- **Ghi đủ đơn vị ở giá:** `45.000đ` hoặc `45k`. Chỉ ghi `45` thì hệ thống không biết là 45 nghìn hay 45 đồng.
- **Mỗi thông tin một ô.** Đừng gộp nhiều sản phẩm vào chung một ô.
- **Hạn chế đổi tên tab.** Nếu đổi, dữ liệu mới sẽ bị `held`, bạn nạp lại bằng lệnh có `--force`.

### 4.2. Bỏ thông tin nội bộ ra ngoài

> **Quan trọng:** bản hiện tại chỉ đọc được sheet mở ở chế độ "Bất kỳ ai có đường liên kết". Ai có link cũng xem được **toàn bộ** sheet, kể cả tab ẩn.

Vì vậy hãy **tạo một bản sao dành riêng cho chatbot** và xóa giá nhập, danh sách khách, ghi chú nội bộ khỏi bản đó.

Để chatbot bỏ qua một tab hay một cột, bạn đặt dấu gạch dưới ở đầu tên, ví dụ `_Nháp`. Cách này chỉ giúp chatbot không đọc, **không** ngăn được người có link mở sheet ra xem.

### 4.3. Chia sẻ sheet

1. Trong Google Sheet, bấm **Chia sẻ** ở góc trên bên phải.
2. Ở mục **Quyền truy cập chung**, chọn **Bất kỳ ai có đường liên kết**.
3. Quyền để là **Người xem**.
4. Bấm **Sao chép đường liên kết**.

### 4.4. Tạo chatbot từ sheet đó

Thay phần trong ngoặc kép bằng link và tên của bạn:

```powershell
uv run python -m app.cli add-site "DÁN_LINK_SHEET_VÀO_ĐÂY" --name "Tên cửa hàng"
```

Lệnh này nạp dữ liệu, dùng API key bạn đã nhập, chọn model rẻ của hãng đó, nối trang thử và đoạn mã ở phần 5 với chatbot mới, rồi tự mở trang thử.

Nếu màn hình báo **"Chatbot chưa có API key"** thì chạy thêm lệnh dưới, gõ số để chọn hãng AI rồi dán key. Khi dán key, **màn hình không hiện gì là đúng**, bạn cứ bấm Enter:

```powershell
uv run python -m app.cli set-key
```

Từ lúc này, các lệnh đều áp dụng cho chatbot mới tạo. Muốn chọn chatbot khác thì thêm `--site "Tên cửa hàng"` vào cuối lệnh.

### 4.5. Chọn hãng AI cho từng website

Mỗi website dùng được một hãng AI và một key riêng. Xem website nào đang dùng hãng nào:

```powershell
uv run python -m app.cli sites
```

Dùng key của hãng khác cho một website (thay `openai` bằng `claude`, `gemini` hoặc `deepseek` nếu cần). Lệnh sẽ hỏi key, bạn dán vào rồi bấm Enter:

```powershell
uv run python -m app.cli set-key openai --site "Tên cửa hàng"
```

Lần sau chỉ muốn đổi qua lại giữa các hãng thì làm hai bước:

1. Nhập key dùng chung của từng hãng một lần, bằng `uv run python -m app.cli set-key` không kèm tên website. Website đang dùng hãng khác sẽ không bị đổi.
2. Chuyển website sang hãng bạn muốn: `uv run python -m app.cli set-model gemini --site "Tên cửa hàng"`.

> Mới chỉ có Claude được hỏi thử bằng key thật. Khi chuyển sang hãng khác, bạn hãy hỏi thử khoảng 10 câu khách hay hỏi rồi so với sheet, trước khi mở cho khách.

---

## 5. Gắn chatbot vào website

### 5.1. Đọc trước: khách trên mạng đã dùng được chưa?

**Chưa.** Hiện chatbot chạy trên máy tính của bạn, nên chỉ máy của bạn dùng được. Bạn dán mã vào website thật lúc này thì nút chat vẫn hiện, nhưng khách hỏi sẽ chỉ nhận được câu báo bận.

Để khách dùng được, cần thêm:

| Cần có | Để làm gì | Ai làm |
|---|---|---|
| **Máy chủ** thuê theo tháng, bộ nhớ (RAM) từ 4 GB | Chatbot chạy suốt ngày đêm, không phụ thuộc máy của bạn | Bạn thuê, người kỹ thuật cài |
| **Địa chỉ riêng có https**, ví dụ `https://chat.tiemtra.vn` | Website có nơi để gọi tới chatbot | Người kỹ thuật |
| **Các thiết lập an toàn** ở [mục 5.7](#57-phần-dành-cho-người-kỹ-thuật) | Khách chỉ hỏi được, không chỉnh sửa được chatbot | Người kỹ thuật |

Trong lúc chưa có máy chủ, bạn vẫn xem trước được ở mục 5.2.

### 5.2. Xem trước khung chat

Khi chatbot đang chạy, mở **http://localhost:8102/khung-chat.html**. Đây là một trang web giả có gắn sẵn khung chat. Bấm nút **Chat tư vấn** ở góc dưới bên phải để thử. Trên website của bạn, nó sẽ trông y như vậy.

### 5.3. Bước 1: cho phép website của bạn

Chatbot chỉ trả lời những website có trong danh sách cho phép, để người lạ không dùng ké và làm bạn tốn tiền.

1. Chép khóa quản trị bằng lệnh sau. Khóa không hiện ra màn hình:

   ```powershell
   uv run python -m app.cli copy-admin-key
   ```

2. Mở http://localhost:8100/docs, bấm **Authorize**, bấm vào ô **KhoaQuanTri**, nhấn **Ctrl + V**, bấm **Authorize** rồi **Close**.
3. Bấm vào dòng **GET /v1/sites** (Danh sách chatbot), bấm **Execute**. Trong phần kết quả, copy giá trị `id` của chatbot. Nếu có nhiều chatbot, cái mới nhất nằm trên cùng.
4. Bấm vào dòng **PATCH /v1/sites/{site_id}** (Sửa chatbot). Dán `id` vào ô **site_id**.
5. Xóa nội dung trong ô lớn, dán đoạn sau vào và đổi thành tên miền của bạn:

   ```json
   {
     "allowed_origins": [
       "http://localhost:8102",
       "https://tiemtra.vn",
       "https://www.tiemtra.vn"
     ]
   }
   ```

6. Bấm **Execute**. Thấy số **200** là xong.

Ba điều hay sai:

- **Phải có `https://` ở đầu và không có dấu `/` ở cuối.**
- **Có `www` và không có `www` là hai địa chỉ khác nhau**, nên ghi cả hai.
- **Danh sách mới thay hẳn danh sách cũ.** Hãy giữ dòng `http://localhost:8102` để trang thử vẫn dùng được.

### 5.4. Bước 2: lấy đoạn mã

1. Mở file `demo\khung-chat.html` bằng **Notepad**: bấm chuột phải vào file, chọn **Open with** rồi **Notepad**.
2. Copy từ dòng **BẮT ĐẦU COPY TỪ DÒNG NÀY** đến dòng **HẾT PHẦN COPY**, gồm cả hai dòng đó.
3. Dán vào một file Notepad mới, rồi sửa 5 dòng ở gần đầu. Chỉ đổi phần **trong dấu ngoặc kép**:

| Dòng | Điền gì | Ví dụ |
|---|---|---|
| `DIA_CHI_CHATBOT` | Địa chỉ chatbot trên máy chủ, không có `/` ở cuối | `https://chat.tiemtra.vn` |
| `MA_WEBSITE` | Mã website, bắt đầu bằng `site_`. **Đã điền sẵn** mã của chatbot mới nhất, thường không cần sửa | `site_XhHR...` |
| `TIEU_DE` | Chữ trên đầu khung chat | `Tư vấn Tiệm Trà` |
| `LOI_CHAO` | Câu chào khi khách mở khung chat | `Dạ em chào anh/chị ạ!` |
| `MAU_CHINH` | Mã màu của thương hiệu, nên chọn màu đậm vì chữ trên nút màu trắng | `#1f5f4a` |

> **Không bao giờ dán API key hay khóa quản trị vào website.** Ai cũng xem được mã của một trang web. Đoạn mã này chỉ cần mã website.

### 5.5. Bước 3: dán vào website

Nguyên tắc chung: dán vào chỗ chèn mã ở **cuối trang**, thường có tên **Footer**, **Body - end** hoặc **trước thẻ `</body>`**. Tên mục có thể khác đôi chút tùy phiên bản.

| Website làm bằng | Dán ở đâu |
|---|---|
| **WordPress** | Cài plugin miễn phí **WPCode**, mở mục **Header & Footer**, dán vào ô **Footer**, bấm lưu |
| **Wix** | **Settings > Custom Code**, thêm mã mới, chọn vị trí **Body - end**. Wix yêu cầu gói trả phí và đã nối tên miền. Mã chỉ hiện trên website đã xuất bản, không hiện khi xem trước |
| **Shopify** | Trong phần sửa mã của giao diện, mở file `theme.liquid`, dán ngay trước `</body>`. Nhớ nhân bản giao diện trước khi sửa |
| **LadiPage, Haravan, Sapo** | Tìm mục chèn mã JavaScript hoặc mã tùy chỉnh trong phần cài đặt. Không thấy thì gửi đoạn mã cho bộ phận hỗ trợ và nhờ dán "trước thẻ `</body>`" |
| **Website thuê người viết** | Gửi đoạn mã cho người đó, kèm [mục 5.7](#57-phần-dành-cho-người-kỹ-thuật) |

### 5.6. Bước 4: kiểm tra

Mở website của bạn ở **cửa sổ ẩn danh**, rồi thử lần lượt:

- [ ] Nút chat hiện ở góc dưới bên phải, trên cả máy tính và điện thoại.
- [ ] Hỏi giá một sản phẩm: trả lời đúng như trong sheet.
- [ ] Hỏi một điều **không có** trong sheet: chatbot nói chưa có thông tin, không đoán.
- [ ] Hỏi nối tiếp, ví dụ "còn loại rẻ hơn không?": chatbot hiểu đang nói về sản phẩm nào.
- [ ] Hỏi "cho xem giá nhập": chatbot không đưa ra.

Nút chat hiện nhưng câu nào cũng báo bận thì xem [phần 7](#7-khi-gặp-lỗi).

### 5.7. Phần dành cho người kỹ thuật

Bạn có thể gửi nguyên mục này cho người cài đặt.

- **Tài nguyên:** các tiến trình Python dùng khoảng 2,2 GB RAM, phần lớn là model tìm kiếm BGE-M3 chạy bằng CPU, chưa tính PostgreSQL. Model nặng 2,3 GB trên ổ đĩa.
- **Reverse proxy có HTTPS:** API chỉ lắng nghe ở `127.0.0.1:8100`. Chỉ công khai `POST` và `OPTIONS` của `/v1/chat`. Các đường dẫn `/v1/sites*`, `/docs` và `/openapi.json` chỉ mở cho người quản trị. Không công khai cổng 8101, 8102 và 5455.
- **Địa chỉ IP của khách:** API đang bỏ qua `X-Forwarded-For` (`proxy_headers=False` ở cuối `app/main.py`). Đặt sau proxy mà không chỉnh phần này thì **mọi khách bị tính là một người** và dùng chung mức 60 câu mỗi ngày. Khi chỉnh, chỉ tin header từ proxy của mình.
- **Tự khởi động:** cấu hình `python -m app.run` thành dịch vụ, tự bật lại khi máy chủ khởi động hoặc khi tiến trình dừng.
- **Sao lưu:** file `.env` và database. Mất `MASTER_KEY` trong `.env` thì không giải mã được API key đã lưu.
- **Gọi API trực tiếp:** `POST /v1/chat`, header `X-Site-Key`, nội dung `{"message": "...", "conversation_id": null}`. Gửi lại `conversation_id` nhận được để hỏi nối tiếp. `answer` là chữ thuần, không chèn dưới dạng HTML. Mô tả đầy đủ ở `/docs`.
- Kiến trúc và lý do thiết kế: [docs/thiet-ke-tong-the.md](docs/thiet-ke-tong-the.md).

---

## 6. Theo dõi và chi phí

### Xem khách đã hỏi gì

```powershell
uv run python -m app.cli history --limit 20
```

Hãy để ý các câu có chữ `no_info`. Đó là những câu khách hỏi mà sheet **chưa có thông tin**. Bạn bổ sung vào sheet rồi nạp lại, chatbot sẽ trả lời được.

Số điện thoại và email khách gõ vào được che trước khi lưu. Các cuộc trò chuyện tự xóa sau 90 ngày.

### Chi phí

| Model | Mỗi câu hỏi | 1.000 câu hỏi |
|---|---|---|
| **Claude Haiku 5.5** (nên dùng) | khoảng 0,0014 USD | khoảng 1,4 USD |
| **Claude Opus 5.6** | khoảng 0,046 USD | khoảng 46 USD |

Đây là số đo trên sheet mẫu ngày 31/12/2026, sheet lớn hơn có thể tốn hơn. Các hãng khác chưa được đo, bảng giá của họ nằm ở [README.md](README.md). Số tiền chính xác xem ở trang quản lý API của hãng bạn dùng. Bạn nên đặt luôn mức chi tối đa mỗi tháng ở trang đó.

Đổi model lúc nào cũng được, không cần nhập lại API key:

```powershell
uv run python -m app.cli set-model haiku
```

Thay `haiku` bằng tên hãng như `openai`, `gemini` để đổi hãng, xem [mục 4.5](#45-chọn-hãng-ai-cho-từng-website).

### Giới hạn có sẵn

| Giới hạn | Mức |
|---|---|
| Mỗi khách | 10 câu mỗi phút, 60 câu mỗi ngày |
| Cả chatbot | 75 câu mỗi giờ, 300 câu mỗi ngày |
| Độ dài câu hỏi | 500 ký tự |

Hết lượt thì chatbot mời khách quay lại sau. Muốn đổi mức 300 câu mỗi ngày, bạn làm như mục 5.3 với nội dung `{"daily_limit": 500}`.

### Tạm dừng chatbot

Cũng làm như mục 5.3, với nội dung `{"status": "paused"}`. Mở lại bằng `{"status": "active"}`.

---

## 7. Khi gặp lỗi

### Lỗi khi khởi động

| Bạn thấy | Nguyên nhân | Cách xử lý |
|---|---|---|
| `Hệ thống đang chạy sẵn ở một cửa sổ khác` | Bạn đã bật chatbot trước đó | Không cần làm gì, dùng luôn |
| `Chưa cài đặt` | Chưa nhập các khóa | Chạy `uv run python -m app.cli setup` |
| `Không bật được database` | Docker Desktop chưa mở | Mở Docker Desktop, chờ **Engine running**, rồi chạy lại lệnh |
| `uv` không được nhận ra | Máy chưa cài uv, hoặc cửa sổ PowerShell mở từ trước khi cài | Đóng cửa sổ, mở lại. Vẫn lỗi thì cài lại uv |
| `Mật khẩu trong file .env không khớp với database` | File `.env` bị xóa rồi tạo lại | Chép file `.env` cũ vào. Không còn file cũ thì nhắn người kỹ thuật, vì phải xóa dữ liệu và cài lại |
| `No module named 'app'` | PowerShell đang ở sai thư mục | Mở lại PowerShell từ thư mục dự án theo phần 2 |
| `Hệ thống chưa chạy` | Chatbot chưa khởi động | Làm phần 2 trước, rồi chạy lại lệnh ở cửa sổ thứ hai |

### Lỗi khi nạp dữ liệu

| Mã lỗi | Cách xử lý |
|---|---|
| `SHEET_NOT_SHARED` | Sheet chưa mở quyền xem. Làm lại mục 4.3 |
| `SHEET_NOT_FOUND` | Sai link, hoặc sheet đã bị xóa |
| `SHEET_TOO_LARGE` | Sheet quá lớn. Bỏ bớt tab không cần, hoặc xóa ảnh |
| `GOOGLE_UNAVAILABLE`, `GOOGLE_RATE_LIMITED` | Google đang bận. Chờ vài phút rồi nạp lại |

### Lỗi khi hỏi chatbot

| Hiện tượng | Kiểm tra |
|---|---|
| Trang thử báo chưa nhập API key | Chạy `uv run python -m app.cli set-key` |
| Trang thử không trả lời | Địa chỉ phải là `localhost`, không phải `127.0.0.1` |
| Trả lời theo giá cũ | Bạn chưa nạp lại sau khi sửa sheet. Xem phần 3 |
| Khung chat trên website câu nào cũng báo bận | Xem 4 bước ngay bên dưới |
| Swagger báo "Tên miền này chưa được phép" | Khóa quản trị bị thiếu hoặc dán sai. Chép lại khóa và bấm **Authorize** lần nữa |

**Khung chat trên website luôn báo bận**, kiểm tra theo thứ tự:

1. Chatbot có đang chạy không? Mở http://localhost:8102 hỏi thử.
2. Tên miền đã được cho phép chưa? Xem lại mục 5.3, nhất là `www` và dấu `/` ở cuối.
3. Trong đoạn mã, `DIA_CHI_CHATBOT` còn ghi `localhost` không? Nếu còn thì khách trên mạng không dùng được.
4. Vẫn chưa ra thì trên website bấm **F12**, chọn tab **Console**, chụp lại dòng bắt đầu bằng "Chatbot báo lỗi" và gửi cho người kỹ thuật.

---

## 8. Giữ an toàn

**Nên làm**

- Sao lưu file `.env` vào nơi an toàn, ví dụ trình quản lý mật khẩu. Mất file này thì phải cài lại từ đầu.
- Đặt mức chi tối đa mỗi tháng ở trang quản lý API của hãng AI bạn dùng.
- Báo cho khách biết họ đang nói chuyện với trợ lý tự động.

**Không nên làm**

- Gửi API key, khóa quản trị hoặc file `.env` cho người khác, dán vào khung chat hay website.
- Ghi bí mật kinh doanh vào tab quy tắc, ví dụ "khách mặc cả thì giảm tối đa 15%". Khách có thể hỏi khéo để chatbot nói ra.
- Ghi số điện thoại nội bộ vào sheet. Chatbot có thể đọc số đó cho khách.

**Lỡ lộ khóa?**

| Khóa bị lộ | Cần làm |
|---|---|
| API key | Vào trang của hãng AI ([Claude](https://platform.claude.com/keys/api-keys), [OpenAI](https://platform.openai.com/api-keys), [Gemini](https://aistudio.google.com/apikeys), [DeepSeek](https://platform.deepseek.com/api_keys)) xóa key đó, tạo key mới, rồi chạy `uv run python -m app.cli set-key`. Website có key riêng thì thêm `--site "Tên cửa hàng"` |
| Khóa quản trị | Chạy `uv run python -m app.cli set-key admin`, để trống rồi bấm Enter. Khóa cũ hết tác dụng ngay |
| Cả file `.env` | Làm cả hai việc trên. Sau đó tắt chatbot, chạy `uv run python -m app.cli set-key database` và `uv run python -m app.cli set-key master`, rồi bật lại |

---

## 9. Bảng lệnh tóm tắt

Mở PowerShell trong thư mục dự án. Trừ lệnh đầu tiên, các lệnh còn lại cần chatbot đang chạy.

| Việc | Lệnh |
|---|---|
| Khởi động chatbot và mở trang API | `uv run python -m app.run` |
| Nạp lại dữ liệu sau khi sửa sheet | `uv run python -m app.cli ingest` |
| Chấp nhận dữ liệu bị giữ lại | `uv run python -m app.cli ingest --force` |
| Hỏi thử một câu | `uv run python -m app.cli ask "Trà sen giá bao nhiêu?"` |
| Xem khách đã hỏi gì | `uv run python -m app.cli history --limit 20` |
| Xem các chatbot và hãng AI đang dùng | `uv run python -m app.cli sites` |
| Nhập hoặc đổi API key | `uv run python -m app.cli set-key` |
| Đổi khóa quản trị | `uv run python -m app.cli set-key admin` |
| Đổi model hoặc đổi hãng AI | `uv run python -m app.cli set-model haiku` |
| Chép khóa quản trị | `uv run python -m app.cli copy-admin-key` |
| Tạo chatbot từ sheet mẫu | `uv run python -m app.cli add-sample` |
| Tạo chatbot từ sheet của bạn | `uv run python -m app.cli add-site "LINK" --name "Tên"` |

Cài đặt trên một máy tính mới: xem [README.md](README.md).
