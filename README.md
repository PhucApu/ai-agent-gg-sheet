# Chatbot tư vấn từ Google Sheet

Bạn đưa link một Google Sheet. Hệ thống chép dữ liệu trong sheet về máy, rồi dùng AI (Claude, OpenAI, Gemini hoặc DeepSeek, tùy bạn chọn) để trả lời câu hỏi của khách dựa trên dữ liệu đó. Sheet không có thông tin thì chatbot phải nói là chưa có.

Sản phẩm chính là API để gắn vào website. Trang hỏi thử "Tiệm Trà Mộc An" đi kèm chỉ để bạn thử.

> Bản này là bản chạy thử, **chỉ chạy trên máy của bạn**. Người ngoài không truy cập được.

| Bạn cần | Xem |
|---|---|
| Biết phải cung cấp những gì | [1. Cần chuẩn bị gì](#1-cần-chuẩn-bị-gì) |
| Cài và chạy lần đầu | [2. Cài đặt và chạy](#2-cài-đặt-và-chạy) |
| Đổi API key, đổi hãng AI, đổi khóa | [3. Cập nhật khóa về sau](#3-cập-nhật-khóa-về-sau) |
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

Bạn sẽ được hỏi các khóa này ở Bước 3. **Chỉ API key của hãng AI là bạn phải tự lấy**, còn lại để trống thì hệ thống tự tạo.

| Thông tin | Dùng để làm gì | Lấy ở đâu | Nếu để trống |
|---|---|---|---|
| **API key của hãng AI** | Để chatbot trả lời. Mỗi câu hỏi tính tiền vào key này | Chọn **một** hãng ở bảng bên dưới, tạo key trên trang của hãng đó | Cài đặt vẫn xong, nhưng chatbot **chưa trả lời được** cho tới khi bạn nhập |
| **Khóa quản trị** | Để tạo, sửa, xóa chatbot trên trang API | Tự nghĩ ra, từ 16 ký tự | Tự tạo |
| **Mật khẩu database** | Bảo vệ kho dữ liệu trên máy | Tự nghĩ ra, từ 16 ký tự | Tự tạo |
| **Khóa mã hóa** | Mã hóa API key lưu trong database | Chỉ dán khi chuyển từ máy cũ sang, lấy dòng `MASTER_KEY` trong file `.env` cũ | Tự tạo |
| **Link Google Sheet** | Dữ liệu để chatbot trả lời | Sheet của bạn, chia sẻ ở chế độ **Bất kỳ ai có đường liên kết** | Dùng sheet mẫu ở Bước 5 |

Khuyên dùng: chỉ dán API key của hãng AI, ba khóa còn lại bấm Enter để hệ thống tự tạo. Khóa tự tạo khó đoán hơn khóa tự nghĩ.

### Các hãng AI dùng được

Chỉ cần một hãng là đủ. Sau này bạn thêm hãng khác lúc nào cũng được, và **mỗi website dùng được một hãng, một key riêng**.

| Hãng | Trang lấy key | Tên dùng trong lệnh | Model dùng mặc định | Giá mỗi 1 triệu token (gửi / trả lời) |
|---|---|---|---|---|
| Claude | [platform.claude.com](https://platform.claude.com/keys/api-keys) | `claude` | Haiku 5.5 | 0,10 / 0,50 USD |
| OpenAI (ChatGPT) | [platform.openai.com](https://platform.openai.com/api-keys) | `openai` | GPT-6 Luna | 0,10 / 0,50 USD |
| Google Gemini | [aistudio.google.com](https://aistudio.google.com/apikeys) | `gemini` | Gemini 3.5 Flash-Lite | 0,30 / 2,50 USD |
| DeepSeek | [platform.deepseek.com](https://platform.deepseek.com/api_keys) | `deepseek` | DeepSeek Flash | 0,15 / 0,60 USD, giờ cao điểm gấp đôi |

Đây là model rẻ nhất trong các model hệ thống chọn sẵn của mỗi hãng, giá xem ngày 31/12/2026. Gemini có gói miễn phí, nhưng ở gói đó Google được dùng nội dung để cải thiện sản phẩm của họ, nên không hợp với dữ liệu của khách thật.

Trang Claude: bấm **Create key**, ở mục **Scope** chọn một workspace. Các hãng khác: khi tạo key thì để nguyên quyền mặc định.

> Mới chỉ có Claude được hỏi thử bằng key thật. Ba hãng còn lại được viết theo tài liệu chính thức và kiểm thử với máy chủ giả. Khi dùng, hãy hỏi thử vài câu trước khi mở cho khách.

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

Trước tiên lệnh hỏi bạn dùng hãng AI nào: gõ số của hãng rồi bấm Enter, sau đó dán API key. Tiếp theo là ba khóa còn lại ở bảng trên. Với mỗi khóa, bạn dán vào rồi bấm Enter, hoặc **để trống và bấm Enter** để hệ thống tự tạo (riêng API key thì để trống là nhập sau). Khi dán, màn hình không hiện gì là đúng.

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

Lệnh này lấy dữ liệu từ [Google Sheet mẫu](https://docs.google.com/spreadsheets/d/1svKNwD14Jro86VNS0K5TMgDpHaSrXjvE-mGZvM8fQjA/edit), tạo chatbot với model mặc định của hãng bạn đã nhập key, rồi tự mở trang hỏi thử. Có hai trang mẫu:

| Trang | Để làm gì |
|---|---|
| http://localhost:8102 | Hỏi thử chatbot, có sẵn câu hỏi gợi ý |
| http://localhost:8102/khung-chat.html | Xem khung chat sẽ trông ra sao khi gắn vào website |

Phải dùng đúng chữ `localhost`, gõ `127.0.0.1` thì chatbot không trả lời.

Muốn dùng **sheet của bạn** thì thay bằng lệnh sau. Đọc trước phần [Chuẩn bị Google Sheet](#chuẩn-bị-google-sheet):

```powershell
uv run python -m app.cli add-site "LINK_GOOGLE_SHEET" --name "Tên cửa hàng"
```

Đã nhập key của nhiều hãng thì thêm `--model` để chọn, ví dụ `--model openai`. Không ghi thì hệ thống lấy hãng có key đứng trước theo thứ tự ở bảng [Các hãng AI dùng được](#các-hãng-ai-dùng-được).

Mỗi lần chạy `add-sample` hoặc `add-site` là tạo một chatbot mới, trang thử và các lệnh khác sẽ chuyển sang chatbot mới đó.

---

## 3. Cập nhật khóa về sau

| Muốn đổi | Lệnh | Khi nào chạy |
|---|---|---|
| API key của hãng AI | `uv run python -m app.cli set-key`, rồi chọn hãng | Khi hệ thống **đang chạy** |
| Hãng AI hoặc model | `uv run python -m app.cli set-model openai` | Khi hệ thống **đang chạy** |
| Khóa quản trị | `uv run python -m app.cli set-key admin` | Lúc nào cũng được. Khóa cũ hết tác dụng ngay |
| Mật khẩu database | `uv run python -m app.cli set-key database` | Khi hệ thống **đã tắt** |
| Khóa mã hóa | `uv run python -m app.cli set-key master` | Khi hệ thống **đã tắt**. API key đã lưu được mã hóa lại tự động |

Cách nhập giống Bước 3: dán khóa mới, hoặc để trống để hệ thống tự tạo. Riêng API key của hãng AI, để trống nghĩa là không đổi gì.

### Mỗi website một hãng AI, một key

Xem các chatbot đang có, mỗi chatbot dùng hãng nào:

```powershell
uv run python -m app.cli sites
```

| Bạn muốn | Lệnh |
|---|---|
| Nhập key **dùng chung** của một hãng | `set-key openai` (hoặc `set-key claude`, `set-key gemini`, `set-key deepseek`) |
| Nhập key **riêng** cho một website, và chuyển website đó sang hãng này | `set-key openai --site "Tên website"` |
| Chuyển một website sang hãng đã có key dùng chung | `set-model openai --site "Tên website"` |
| Đổi model trong cùng một hãng | `set-model sonnet --site "Tên website"` |

Trước mỗi lệnh thêm `uv run python -m app.cli`. Key dùng chung áp dụng cho các chatbot đang dùng hãng đó và các chatbot tạo sau này. Chatbot đang dùng hãng khác hoặc có key riêng thì **không bị đổi**.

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

Bấm Execute là thao tác thật: hỏi chatbot thì tốn tiền trả cho hãng AI, xóa chatbot thì không lấy lại được.

## API key và file .env

- Key dùng chung được lưu ở hai nơi: file `.env` (để dùng cho chatbot tạo sau này) và database (đã mã hóa). Key riêng của một website chỉ lưu trong database.
- Câu hỏi của khách và phần dữ liệu liên quan trong sheet được gửi tới hãng AI bạn chọn. Hãy xem chính sách dữ liệu của hãng đó trước khi mở cho khách thật.
- Không dán key vào khung chat, vào sheet, hay gửi cho người khác. Lỡ lộ thì xóa key đó ở trang của hãng AI, tạo key mới rồi chạy lại `set-key`.
- File `.env` là bí mật. **Hãy sao lưu** vào nơi an toàn, ví dụ trình quản lý mật khẩu. Trong đó có mật khẩu database và `MASTER_KEY`: mất file này thì không mở lại được dữ liệu đã nạp và các API key đã lưu, phải cài lại từ đầu.

## Các lệnh

Tất cả bắt đầu bằng `uv run python -m app.cli`. Từ `add-sample` trở xuống, hệ thống phải đang chạy, trừ `set-key database` và `set-key master`. Các lệnh có ghi `--site` ở cột tùy chọn áp dụng cho chatbot tạo gần nhất, muốn chọn chatbot khác thì thêm `--site "Tên website"`.

| Lệnh | Việc làm | Tùy chọn |
|---|---|---|
| `setup` | Nhập các khóa lần đầu, lưu vào `.env`. Không ghi đè file đã có | `--auto`: không hỏi, tự tạo mọi khóa |
| `download` | Tải model tìm kiếm | |
| `add-sample` | Tạo chatbot từ Google Sheet mẫu và mở trang thử | `--model TÊN`: chọn hãng hoặc model. `--no-open`: không mở trình duyệt |
| `add-site "LINK"` | Tạo chatbot từ link sheet của bạn và mở trang thử | `--name "Tên"`: mặc định lấy tên file sheet. `--model TÊN`, `--no-open` |
| `sites` | Xem các chatbot, mỗi chatbot dùng hãng AI và model nào | |
| `set-key`, `set-key openai` | Nhập hoặc đổi API key của hãng AI. Model đang dùng được giữ nguyên | `--site "Tên"`: key riêng cho website đó |
| `set-key admin`, `database`, `master` | Đổi khóa khác, xem [phần 3](#3-cập-nhật-khóa-về-sau) | |
| `copy-admin-key` | Chép khóa quản trị để dán vào trang API, không hiện khóa ra màn hình | |
| `set-model haiku` | Đổi model hoặc đổi hãng, không cần nhập lại key | Tên hãng, tên ngắn ở bảng dưới, hoặc tên đầy đủ của model. `--site` |
| `ingest` | Nạp lại dữ liệu từ sheet | `--force`: chấp nhận cả khi dữ liệu giảm nhiều. `--site` |
| `search "câu hỏi"` | Xem hệ thống tìm được gì trong dữ liệu, không cần API key | `--limit 5`: số kết quả. `--site` |
| `ask "câu hỏi"` | Hỏi chatbot ngay trong cửa sổ lệnh | `--site` |
| `history` | Xem các câu khách đã hỏi, câu trả lời và mã lỗi nếu có | `--limit 10`: số câu. `--site` |

Tên ngắn của model, từ rẻ tới đắt:

| Hãng | Tên ngắn |
|---|---|
| Claude | `haiku`, `sonnet`, `opus` |
| OpenAI | `luna`, `terra`, `sol` |
| Google Gemini | `flash-lite`, `helium`, `neon` |
| DeepSeek | `deepseek-flash`, `deepseek-pro` |

Lệnh khởi động `uv run python -m app.run` cũng nhận `--no-open`.

Chạy bộ kiểm thử của chương trình: `uv run pytest` (cần bật hệ thống ít nhất một lần và Docker đang mở).

## Khác gì so với bản thiết kế

Bản thiết kế đầy đủ nằm ở [docs/thiet-ke-tong-the.md](docs/thiet-ke-tong-the.md). Bản chạy thử này khác ở các điểm sau:

- **Cách đọc sheet:** qua link xuất Excel công khai của Google, nên sheet phải mở cho người có link. Bản thiết kế dùng một tài khoản Google riêng, sheet không cần mở như vậy.
- **Dòng bị ẩn do bộ lọc cũng không được nạp.** Nhớ tắt bộ lọc trước khi nạp.
- **Chưa xác minh chủ sở hữu sheet**, nên chỉ dùng sheet của chính bạn.
- **Chỉ chạy trên máy này.** Muốn gắn vào website thật cần thêm bước đưa lên máy chủ.
