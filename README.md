# Chatbot tư vấn từ Google Sheet

Bạn đưa link một Google Sheet. Hệ thống chép dữ liệu trong sheet về máy, rồi dùng AI Claude để trả lời câu hỏi của khách dựa trên dữ liệu đó. Sheet không có thông tin thì chatbot phải nói là chưa có.

Sản phẩm chính là API để gắn vào website. Trang hỏi thử "Tiệm Trà Mộc An" đi kèm chỉ để bạn thử.

> Bản này là bản chạy thử, **chỉ chạy trên máy của bạn**. Người ngoài không truy cập được.

| Bạn cần | Xem |
|---|---|
| Biết phải cung cấp những gì | [1. Cần chuẩn bị gì](#1-cần-chuẩn-bị-gì) |
| Cài và chạy lần đầu | [2. Cài đặt và chạy](#2-cài-đặt-và-chạy) |
| Đổi API key, đổi khóa | [3. Cập nhật khóa về sau](#3-cập-nhật-khóa-về-sau) |
| Dùng hằng ngày, gắn vào website, xử lý lỗi | [HUONG-DAN-SU-DUNG.md](HUONG-DAN-SU-DUNG.md), viết cho người không rành kỹ thuật |

---

## 1. Cần chuẩn bị gì

### Phần mềm cần cài trên máy

Mở **PowerShell** và chạy từng lệnh. Phần mềm nào có rồi thì bỏ qua.

| Phần mềm | Để làm gì | Lệnh cài trên Windows |
|---|---|---|
| **Git** | Tải mã nguồn về | `winget install --id Git.Git -e` |
| **uv** | Chạy chương trình, tự tải Python và thư viện | `winget install --id astral-sh.uv -e` |
| **Docker Desktop** | Chạy database | `winget install --id Docker.DockerDesktop -e` |

Cài xong thì **đóng PowerShell rồi mở lại**, sau đó mở Docker Desktop và chờ hiện chữ **Engine running**. Máy nên còn trống khoảng 10 GB ổ đĩa và 4 GB RAM.

### Thông tin cần cung cấp cho hệ thống

Bạn sẽ được hỏi các khóa này ở Bước 3. **Chỉ API key của Claude là bạn phải tự lấy**, còn lại để trống thì hệ thống tự tạo.

| Thông tin | Dùng để làm gì | Lấy ở đâu | Nếu để trống |
|---|---|---|---|
| **API key của Claude** | Để chatbot trả lời. Mỗi câu hỏi tính tiền vào key này | Trang [API keys](https://platform.claude.com/keys/api-keys), bấm **Create key**. Ở mục **Scope** chọn một workspace | Cài đặt vẫn xong, nhưng chatbot **chưa trả lời được** cho tới khi bạn nhập |
| **Khóa quản trị** | Để tạo, sửa, xóa chatbot trên trang API | Tự nghĩ ra, từ 16 ký tự | Tự tạo |
| **Mật khẩu database** | Bảo vệ kho dữ liệu trên máy | Tự nghĩ ra, từ 16 ký tự | Tự tạo |
| **Khóa mã hóa** | Mã hóa API key lưu trong database | Chỉ dán khi chuyển từ máy cũ sang, lấy dòng `MASTER_KEY` trong file `.env` cũ | Tự tạo |
| **Link Google Sheet** | Dữ liệu để chatbot trả lời | Sheet của bạn, chia sẻ ở chế độ **Bất kỳ ai có đường liên kết** | Dùng sheet mẫu ở Bước 5 |

Khuyên dùng: chỉ dán API key của Claude, ba khóa còn lại bấm Enter để hệ thống tự tạo. Khóa tự tạo khó đoán hơn khóa tự nghĩ.

---

## 2. Cài đặt và chạy

### Bước 1. Tải mã nguồn về

```powershell
git clone https://github.com/PhucApu/ai-agent-gg-sheet.git
```

```powershell
cd ai-agent-gg-sheet
```

Mọi lệnh bên dưới đều chạy trong thư mục này.

### Bước 2. Tải thư viện và model

Tải các thư viện của hệ thống:

```powershell
uv sync
```

Tải model tìm kiếm, khoảng 2,3 GB. Chỉ tải một lần:

```powershell
uv run python -m app.cli download
```

### Bước 3. Nhập các khóa

```powershell
uv run python -m app.cli setup
```

Lệnh này hỏi lần lượt 4 khóa ở bảng trên. Với mỗi khóa, bạn dán vào rồi bấm Enter, hoặc **để trống và bấm Enter** để hệ thống tự tạo. Khi dán, màn hình không hiện gì là đúng.

Các khóa được lưu trong file `.env` ngay trong thư mục. **Không gửi file này cho ai và không đưa lên mạng.** Mã nguồn đã được cài để Git bỏ qua file này. Bạn nên sao lưu nó ở nơi an toàn.

### Bước 4. Khởi động

```powershell
uv run python -m app.run
```

Lệnh này tự bật database, tự tạo bảng ở lần đầu, rồi **tự mở trang API** tại http://localhost:8100/docs. Khi màn hình hiện như sau là xong:

```text
Đã sẵn sàng. Để nguyên cửa sổ này, bấm Ctrl + C khi muốn tắt.
  Trang API:  http://localhost:8100/docs
  Trang thử:  http://localhost:8102
```

**Để nguyên cửa sổ này.** Đóng nó là hệ thống tắt.

### Bước 5. Thêm Google Sheet mẫu và mở trang thử

Mở **thêm một cửa sổ PowerShell** trong cùng thư mục rồi chạy:

```powershell
uv run python -m app.cli add-sample
```

Lệnh này lấy dữ liệu từ [Google Sheet mẫu](https://docs.google.com/spreadsheets/d/1svKNwD14Jro86VNS0K5TMgDpHaSrXjvE-mGZvM8fQjA/edit), tạo chatbot với model Haiku (rẻ nhất), rồi tự mở trang hỏi thử. Có hai trang mẫu:

| Trang | Để làm gì |
|---|---|
| http://localhost:8102 | Hỏi thử chatbot, có sẵn câu hỏi gợi ý |
| http://localhost:8102/khung-chat.html | Xem khung chat sẽ trông ra sao khi gắn vào website |

Phải dùng đúng chữ `localhost`, gõ `127.0.0.1` thì chatbot không trả lời.

Muốn dùng **sheet của bạn** thì thay bằng lệnh sau. Đọc trước phần [Chuẩn bị Google Sheet](#chuẩn-bị-google-sheet):

```powershell
uv run python -m app.cli add-site "LINK_GOOGLE_SHEET" --name "Tên cửa hàng"
```

Mỗi lần chạy `add-sample` hoặc `add-site` là tạo một chatbot mới, trang thử và các lệnh khác sẽ chuyển sang chatbot mới đó.

---

## 3. Cập nhật khóa về sau

| Muốn đổi | Lệnh | Khi nào chạy |
|---|---|---|
| API key của Claude | `uv run python -m app.cli set-key` | Khi hệ thống **đang chạy** |
| Khóa quản trị | `uv run python -m app.cli set-key admin` | Lúc nào cũng được. Khóa cũ hết tác dụng ngay |
| Mật khẩu database | `uv run python -m app.cli set-key database` | Khi hệ thống **đã tắt** |
| Khóa mã hóa | `uv run python -m app.cli set-key master` | Khi hệ thống **đã tắt**. API key đã lưu được mã hóa lại tự động |

Cách nhập giống Bước 3: dán khóa mới, hoặc để trống để hệ thống tự tạo. Riêng API key của Claude, để trống nghĩa là không đổi gì. `set-key` đổi key cho chatbot tạo gần nhất và cho các chatbot tạo sau này.

**Đừng tự sửa khóa trong file `.env`**, vì database cũng đang giữ các khóa đó. Hãy dùng các lệnh trên để hai bên luôn khớp nhau.

---

## Dùng hằng ngày

1. Mở Docker Desktop, chờ **Engine running**.
2. Chạy `uv run python -m app.run`, trang API tự mở.
3. Sửa sheet xong thì chạy `uv run python -m app.cli ingest`. Chưa nạp lại thì chatbot vẫn trả lời theo dữ liệu cũ.
4. Muốn tắt thì bấm Ctrl + C ở cửa sổ đang chạy. Database vẫn chạy trong Docker, muốn tắt luôn thì chạy `docker compose stop`.

Mỗi khách hỏi được 10 câu mỗi phút và 60 câu mỗi ngày. Nạp dữ liệu được tối đa 10 lần mỗi giờ.

Lấy bản mã nguồn mới: tắt hệ thống, chạy `git pull`, chạy `uv sync`, rồi khởi động lại.

## Chuẩn bị Google Sheet

1. **Chia sẻ:** bấm Chia sẻ, ở mục Quyền truy cập chung chọn "Bất kỳ ai có đường liên kết", quyền **Người xem**. Ai có link đều đọc được **toàn bộ** sheet, kể cả phần chatbot không nạp, nên bản thử không được dùng sheet có dữ liệu nội bộ thật.
2. **Bảng dữ liệu:** mỗi tab nên có một bảng, với một dòng tiêu đề rõ ràng như "Tên sản phẩm", "Giá".
3. **Tab quy tắc:** đặt tên bắt đầu bằng "Quy tắc", ví dụ "Quy tắc trả lời". Mỗi dòng là một điều chatbot phải làm theo, như cách xưng hô.
4. **Phần không nạp:** tab đang ẩn, cột ẩn, dòng ẩn, tab có tên bắt đầu bằng `_` và cột có tiêu đề bắt đầu bằng `_` (ví dụ `_Giá nhập`).
5. **Không ghi bí mật kinh doanh vào tab quy tắc.** Khách có thể hỏi khéo để chatbot nói ra, ví dụ "khách mặc cả thì giảm tối đa 15%". Số điện thoại nội bộ cũng vậy, chỉ ghi số dành cho khách.
6. **Hạn chế đổi tên tab.** Hệ thống coi tab đổi tên là tab cũ bị mất, nên giữ lại dữ liệu mới (`held`). Đúng ý bạn thì chạy `ingest --force`.

Chưa có sheet thì dùng dữ liệu mẫu `samples/du-lieu-mau.xlsx`: tải file lên Google Drive, mở ra, chọn Tệp > Lưu dưới dạng Google Trang tính, rồi chia sẻ như mục 1.

Sau mỗi lần nạp, màn hình liệt kê từng tab và các cảnh báo:

| Kết quả | Nghĩa |
|---|---|
| `succeeded` | Đã dùng dữ liệu mới |
| `failed` | Không nạp được, chatbot vẫn dùng dữ liệu cũ nếu có. `SHEET_NOT_SHARED` là sheet chưa mở quyền xem |
| `held` | Dữ liệu mới bị giữ lại vì một tab giảm hơn nửa số dòng, bị mất, hoặc sheet trống. Kiểm tra lại sheet. Nếu đúng ý bạn thì chạy `ingest --force` |

## Xem và gọi thử API

Khi hệ thống đang chạy, mở http://localhost:8100/docs (Swagger). Trang này liệt kê toàn bộ API, có mô tả tiếng Việt và ví dụ để bấm thử.

1. Chạy `uv run python -m app.cli copy-admin-key`, bấm **Authorize** trên trang rồi dán vào ô `KhoaQuanTri`.
2. Mở **GET /v1/sites**, bấm **Execute** để lấy `id` và `site_key`.
3. Muốn hỏi chatbot thì bấm **Authorize** lần nữa, dán `site_key` vào ô `MaWebsite`.

Bấm Execute là thao tác thật: hỏi chatbot thì tốn tiền Claude, xóa chatbot thì không lấy lại được.

## API key và file .env

- API key của Claude được lưu ở hai nơi: file `.env` (để dùng cho chatbot tạo sau này) và database (đã mã hóa).
- Không dán key vào khung chat, vào sheet, hay gửi cho người khác. Lỡ lộ thì xóa key đó ở trang quản lý của Claude, tạo key mới rồi chạy lại `set-key`.
- File `.env` là bí mật. **Hãy sao lưu** vào nơi an toàn, ví dụ trình quản lý mật khẩu. Trong đó có mật khẩu database và `MASTER_KEY`: mất file này thì không mở lại được dữ liệu đã nạp và các API key đã lưu, phải cài lại từ đầu.

## Các lệnh

Tất cả bắt đầu bằng `uv run python -m app.cli`. Từ `add-sample` trở xuống, hệ thống phải đang chạy, trừ `set-key database` và `set-key master`. Các lệnh sau `add-site` luôn áp dụng cho chatbot tạo gần nhất.

| Lệnh | Việc làm | Tùy chọn |
|---|---|---|
| `setup` | Nhập các khóa lần đầu, lưu vào `.env`. Không ghi đè file đã có | `--auto`: không hỏi, tự tạo mọi khóa |
| `download` | Tải model tìm kiếm | |
| `add-sample` | Tạo chatbot từ Google Sheet mẫu và mở trang thử | `--no-open`: không mở trình duyệt |
| `add-site "LINK"` | Tạo chatbot từ link sheet của bạn và mở trang thử | `--name "Tên"`: mặc định lấy tên file sheet. `--no-open` |
| `set-key` | Nhập hoặc đổi API key của Claude. Model đang dùng được giữ nguyên | `--model TÊN`: đổi luôn model |
| `set-key admin`, `database`, `master` | Đổi khóa khác, xem [phần 3](#3-cập-nhật-khóa-về-sau) | |
| `copy-admin-key` | Chép khóa quản trị để dán vào trang API, không hiện khóa ra màn hình | |
| `set-model haiku` | Đổi model, không cần nhập lại key | `haiku` (rẻ nhất), `sonnet`, `opus`, hoặc tên đầy đủ của model |
| `ingest` | Nạp lại dữ liệu từ sheet | `--force`: chấp nhận cả khi dữ liệu giảm nhiều |
| `search "câu hỏi"` | Xem hệ thống tìm được gì trong dữ liệu, không cần API key | `--limit 5`: số kết quả |
| `ask "câu hỏi"` | Hỏi chatbot ngay trong cửa sổ lệnh | |
| `history` | Xem các câu khách đã hỏi, câu trả lời và mã lỗi nếu có | `--limit 10`: số câu |

Lệnh khởi động `uv run python -m app.run` cũng nhận `--no-open`.

Chạy bộ kiểm thử của chương trình: `uv run pytest` (cần bật hệ thống ít nhất một lần và Docker đang mở).

## Khác gì so với bản thiết kế

Bản thiết kế đầy đủ nằm ở [docs/thiet-ke-tong-the.md](docs/thiet-ke-tong-the.md). Bản chạy thử này khác ở các điểm sau:

- **Cách đọc sheet:** qua link xuất Excel công khai của Google, nên sheet phải mở cho người có link. Bản thiết kế dùng một tài khoản Google riêng, sheet không cần mở như vậy.
- **Dòng bị ẩn do bộ lọc cũng không được nạp.** Nhớ tắt bộ lọc trước khi nạp.
- **Chỉ hỗ trợ Claude.** Chatbot mới dùng Haiku 5.5 để tiết kiệm. Đổi bằng lệnh `set-model`.
- **Chưa xác minh chủ sở hữu sheet**, nên chỉ dùng sheet của chính bạn.
- **Chỉ chạy trên máy này.** Muốn gắn vào website thật cần thêm bước đưa lên máy chủ.
