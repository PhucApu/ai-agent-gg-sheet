"""Trang xem và gọi thử API ở /docs (Swagger). Phần mô tả nằm riêng ở đây để main.py gọn."""
from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse

from .llm import PROVIDERS

INTRO = """Trang này gọi thẳng vào chatbot đang chạy trên máy bạn. **Bấm Execute là thao tác thật**, dữ liệu sẽ thay đổi thật.

**Bắt đầu trong 3 bước**

1. Chạy lệnh `uv run python -m app.cli copy-admin-key` để chép khóa quản trị. Bấm nút **Authorize** bên dưới, dán vào ô **KhoaQuanTri** rồi bấm Authorize.
2. Mở **GET /v1/sites**, bấm Execute. Kết quả có `id` (dùng cho ô `site_id` ở các API khác) và `site_key` (mã website).
3. Bấm **Authorize** lần nữa, dán `site_key` vào ô **MaWebsite**. Giờ bạn hỏi thử được ở **POST /v1/chat**.

Tải lại trang thì phải nhập khóa lại. Khóa quản trị có toàn quyền với chatbot, không gửi cho người khác."""

GROUPS = {
    "Hỏi đáp": "API mà website của bạn gọi khi khách đặt câu hỏi.",
    "Chatbot": "Tạo, xem, sửa chatbot, chọn hãng AI và model.",
    "Nạp dữ liệu": "Đọc lại Google Sheet và xem kết quả nạp.",
    "Lịch nạp": "Tự động nạp lại dữ liệu theo giờ.",
    "Sheet và tab": "Thêm sheet, xem và chỉnh cách đọc từng tab.",
    "Hệ thống": "Kiểm tra hệ thống còn chạy không.",
}

ERRORS = {
    "INVALID_REQUEST": (400, "Dữ liệu gửi lên sai"),
    "INVALID_SHEET_URL": (400, "Link không phải Google Sheet"),
    "MESSAGE_TOO_LONG": (400, "Câu hỏi quá dài"),
    "INVALID_KEY": (401, "Khóa quản trị hoặc mã website sai"),
    "ORIGIN_NOT_ALLOWED": (403, "Tên miền chưa được phép, và cũng không có khóa quản trị"),
    "SITE_PAUSED": (403, "Chatbot đang tạm dừng"),
    "NOT_FOUND": (404, "Không tồn tại hoặc không thuộc về bạn"),
    "KNOWLEDGE_NOT_READY": (409, "Chatbot chưa có dữ liệu"),
    "LLM_NOT_CONFIGURED": (409, "Chưa nhập API key của hãng AI"),
    "SOURCE_EXISTS": (409, "Sheet này đã được thêm"),
    "INVALID_LLM_KEY": (422, "Hãng AI từ chối API key"),
    "INVALID_LLM_MODEL": (422, "Không dùng được model này"),
    "LLM_PROVIDER_NOT_SUPPORTED": (422, "Chưa hỗ trợ hãng AI này"),
    "RATE_LIMITED": (429, "Vượt giới hạn, xem Retry-After để biết số giây cần chờ"),
    "LLM_UNAVAILABLE": (503, "Chưa kiểm tra được API key, thử lại sau"),
}
LLM_ERRORS = ("INVALID_LLM_KEY", "INVALID_LLM_MODEL", "LLM_PROVIDER_NOT_SUPPORTED", "LLM_UNAVAILABLE")

VENDORS = "\n".join(f"| {v.name} | `{p}` | {', '.join(f'`{m}`' for m in v.models.values())} |" for p, v in PROVIDERS.items())

ID = "0f8b1c1e-0000-4000-8000-000000000001"
QUEUED = {"job_id": ID, "status": "queued"}
DAILY = {"enabled": True, "mode": "daily", "interval_minutes": None, "daily_times": ["06:00", "12:00"], "timezone": "Asia/Ho_Chi_Minh"}

# (phương thức, đường dẫn): nhóm, tên, mô tả, nội dung mẫu để gửi, kết quả mẫu, các lỗi riêng.
# Nội dung mẫu phải vô hại, vì người xem hay bấm Execute mà không sửa gì.
S = "/v1/sites/{site_id}"
ROUTES = {
    ("post", "/v1/chat"): (
        "Hỏi đáp", "Hỏi chatbot",
        "Mỗi lần gọi là một câu hỏi thật và **tốn tiền Claude** (Haiku khoảng 0,0014 USD).\n\n"
        "- Muốn hỏi nối tiếp thì gửi kèm `conversation_id` nhận được ở lần trước.\n"
        "- Website của khách chỉ cần mã website, vì tên miền đã nằm trong `allowed_origins`. Gọi ở trang này thì cần nhập **cả hai khóa**.\n"
        "- `outcome`: `answered` trả lời được, `no_info` chưa có thông tin, `clarify` cần hỏi lại, `off_topic` lạc đề, `smalltalk` chào hỏi, "
        "`check_failed` câu trả lời không qua kiểm tra, `error` hệ thống bận.\n- `answer` là chữ thuần, website không được chèn vào trang dưới dạng HTML.",
        {"message": "Có loại trà nào dưới 200k không ạ?"},
        {"conversation_id": ID, "answer": "Dạ có ạ, bên em có Trà atiso Đà Lạt giá 78.000đ...", "outcome": "answered"},
        ("INVALID_REQUEST", "MESSAGE_TOO_LONG", "INVALID_KEY", "ORIGIN_NOT_ALLOWED", "SITE_PAUSED", "NOT_FOUND", "KNOWLEDGE_NOT_READY",
         "LLM_NOT_CONFIGURED", "RATE_LIMITED")),
    ("get", S + "/messages"): (
        "Hỏi đáp", "Xem các câu khách đã hỏi", "Mới nhất ở trên. Có câu trả lời, số token, thời gian và các bước chatbot đã tra cứu (`trace`). "
        "Số điện thoại và email của khách đã được che.", None, {"messages": [{
            "id": 1, "conversation_id": ID, "question": "sđt shop", "answer": "Dạ, hotline là 0900 000 123 ạ.", "outcome": "answered", "error_code": None,
            "trace": [], "input_tokens": 11000, "output_tokens": 500, "latency_ms": 3900, "created_at": "2026-12-31T07:00:00Z"}]}, ()),

    ("get", "/v1/sites"): ("Chatbot", "Danh sách chatbot", "Bắt đầu từ đây để lấy `id` và `site_key`.", None, {"sites": [{
        "id": ID, "name": "Tiệm Trà Mộc An", "site_key": "site_...", "status": "active", "allowed_origins": ["http://localhost:8102"]}]}, ()),
    ("get", S): ("Chatbot", "Xem một chatbot", "Gồm cả model đang dùng và lỗi gần nhất của API key. API key không bao giờ hiện lại, chỉ còn 4 ký tự cuối.",
                 None, {"id": ID, "name": "Tiệm Trà Mộc An", "llm": {"provider": "anthropic", "model": "claude-haiku-5-5", "key_last4": "x7Qa"}}, ()),
    ("post", "/v1/sites"): (
        "Chatbot", "Tạo chatbot mới", "Chỉ `sheet_url` là bắt buộc. Sheet phải mở ở chế độ bất kỳ ai có đường liên kết. Hệ thống tự nạp dữ liệu lần đầu.\n\n"
        "Không nên gõ API key của hãng AI ở trang này vì chữ hiện rõ trên màn hình. Hãy dùng lệnh `set-key`.",
        {"sheet_url": "https://docs.google.com/spreadsheets/d/DAN_ID_VAO_DAY/edit", "name": "Chatbot mới"},
        {"id": ID, "site_key": "site_...", "llm": None, "source": {"id": ID}, "ingest": QUEUED}, ("INVALID_SHEET_URL", *LLM_ERRORS)),
    ("patch", S): (
        "Chatbot", "Sửa chatbot", "Chỉ gửi những trường muốn đổi. Ví dụ `{\"status\": \"paused\"}` để tạm dừng, `{\"status\": \"active\"}` để mở lại.\n\n"
        "`allowed_origins` thay **toàn bộ** danh sách cũ, nhớ ghi lại cả tên miền đang dùng.", {"daily_limit": 300}, None, ()),
    ("put", S + "/llm"): (
        "Chatbot", "Đổi hãng AI, model hoặc API key", "Mỗi chatbot dùng một hãng và một key riêng. Đổi sang hãng khác thì phải gửi kèm `api_key` của hãng đó. "
        "Vẫn dùng hãng cũ thì bỏ trống `api_key` là dùng lại key đã lưu, bỏ trống `model` là giữ model đang dùng.\n\n"
        "| Hãng | `provider` | `model`, rẻ nhất đứng đầu |\n|---|---|---|\n" + VENDORS,
        {"provider": "anthropic", "model": "claude-haiku-5-5"}, {"provider": "anthropic", "model": "claude-haiku-5-5", "key_last4": "x7Qa"}, LLM_ERRORS),
    ("delete", S): ("Chatbot", "Xóa chatbot", "**Không khôi phục được.** Xóa luôn dữ liệu đã nạp, API key và toàn bộ lịch sử hỏi đáp. Google Sheet của bạn không bị ảnh hưởng.",
                    None, None, ()),

    ("post", S + "/ingest"): (
        "Nạp dữ liệu", "Nạp lại dữ liệu ngay", "Dùng sau khi sửa sheet. Việc nạp chạy ngầm, xem kết quả ở **GET ingest/status**.\n\n"
        "`force: true` là chấp nhận cả khi dữ liệu giảm nhiều. Chỉ dùng khi lần nạp trước bị `held` và bạn chắc chắn sheet đúng.",
        {"force": False}, QUEUED, ("RATE_LIMITED",)),
    ("get", S + "/ingest/status"): (
        "Nạp dữ liệu", "Xem tình trạng dữ liệu", "Dữ liệu đang dùng, lần nạp gần nhất, các cảnh báo về sheet, và số câu hỏi, số token đã dùng hôm nay.", None, {
            "active": {"id": ID, "activated_at": "2026-12-31T06:00:00Z", "row_count": 22}, "last_job": {"id": ID, "status": "succeeded", "error_code": None},
            "issues": [], "schedule": None, "usage": {"questions_today": 12, "daily_limit": 300, "tokens_today": 130000, "daily_token_limit": 3000000,
                                                      "near_limit": False}}, ()),
    ("get", S + "/ingest/jobs/{job_id}"): (
        "Nạp dữ liệu", "Xem một lần nạp", "`succeeded` đã dùng dữ liệu mới, `held` bị giữ lại chờ bạn xem, `failed` không nạp được.", None,
        {"id": ID, "status": "succeeded", "error_code": None, "held_reason": None, "issues": []}, ()),

    ("get", S + "/schedule"): ("Lịch nạp", "Xem lịch nạp", "Báo `NOT_FOUND` nếu chưa đặt lịch.", None, {**DAILY, "next_run_at": "2027-01-01T05:00:00Z"}, ()),
    ("put", S + "/schedule"): (
        "Lịch nạp", "Đặt lịch nạp", "`daily`: nạp vào các giờ trong `daily_times`. `interval`: nạp cách nhau `interval_minutes` phút, ít nhất 15.\n\n"
        "**Bấm Execute là lịch chạy ngay** với giờ trong ô bên dưới.", {k: v for k, v in DAILY.items() if v is not None},
        {**DAILY, "next_run_at": "2027-01-01T05:00:00Z"}, ()),
    ("delete", S + "/schedule"): ("Lịch nạp", "Xóa lịch nạp", "Sau đó dữ liệu chỉ được nạp khi bạn tự gọi.", None, None, ()),

    ("get", S + "/tabs"): ("Sheet và tab", "Xem các tab đã đọc", "Cho biết hệ thống hiểu mỗi tab là gì, tab nào bị bỏ qua và vì sao.", None, {"tabs": [{
        "source_id": ID, "gid": 123, "title": "Bảng giá", "kind": "data", "ignore_reason": None, "header_row": 4, "row_count": 11, "columns": []}]}, ()),
    ("put", S + "/tabs/{source_id}/{gid}"): (
        "Sheet và tab", "Chỉnh cách đọc một tab", "Dùng khi hệ thống nhận sai. `data` là bảng, `text` là nội dung chữ, `rules` là quy tắc trả lời, `ignore` là bỏ qua. "
        "Có hiệu lực từ lần nạp sau.", {"kind": "data"}, {"source_id": ID, "gid": 123, "kind": "data", "header_row": None, "note": "Có hiệu lực từ lần nạp sau."}, ()),
    ("get", S + "/sources"): ("Sheet và tab", "Xem các sheet", "Một chatbot có thể dùng nhiều Google Sheet.", None,
                              {"sources": [{"id": ID, "spreadsheet_id": "1svK...", "created_at": "2026-12-31T06:00:00Z"}]}, ()),
    ("post", S + "/sources"): ("Sheet và tab", "Thêm một sheet", "Thêm xong hệ thống tự nạp lại.",
                               {"sheet_url": "https://docs.google.com/spreadsheets/d/DAN_ID_VAO_DAY/edit"}, {"id": ID, "ingest": QUEUED},
                               ("INVALID_SHEET_URL", "SOURCE_EXISTS")),
    ("delete", S + "/sources/{source_id}"): ("Sheet và tab", "Gỡ một sheet", "Chatbot ngừng dùng dữ liệu của sheet này ngay. File trên Google không bị xóa.", None, None, ()),

    ("get", "/v1/health"): ("Hệ thống", "Kiểm tra hệ thống", "Không cần khóa.", None, {"status": "ok"}, ()),
}

FIELDS = {
    "site_id": "Mã chatbot, lấy trường id ở GET /v1/sites", "source_id": "Mã sheet, lấy ở GET sources hoặc GET tabs", "gid": "Mã tab, lấy ở GET tabs",
    "job_id": "Mã lần nạp, nhận được khi gọi POST ingest", "outcome": "Chỉ xem một loại kết quả", "limit": "Số câu muốn xem, tối đa 200",
    "message": "Câu hỏi, tối đa 500 ký tự", "conversation_id": "Bỏ trống ở câu đầu tiên", "sheet_url": "Link Google Sheet", "name": "Tên chatbot",
    "allowed_origins": "Tên miền được phép gọi, ví dụ https://tiemtra.vn", "fallback_message": "Câu trả lời khi không đủ dữ liệu",
    "busy_message": "Câu trả lời khi hệ thống lỗi", "daily_limit": "Số câu hỏi tối đa mỗi ngày", "daily_token_limit": "Số token tối đa mỗi ngày",
    "status": "active đang mở, paused tạm dừng", "llm": "Có thể bỏ trống và nhập sau", "provider": f"Mã hãng AI: {', '.join(PROVIDERS)}", "api_key": "API key của hãng AI đó",
    "model": "Tên đầy đủ của model", "kind": "Loại tab", "header_row": "Dòng tiêu đề, bỏ trống thì tự tìm", "force": "Chấp nhận cả khi dữ liệu giảm nhiều",
    "enabled": "Bật hoặc tắt lịch", "mode": "daily theo giờ, interval theo khoảng cách", "interval_minutes": "Từ 15 đến 10080 phút",
    "daily_times": "Các giờ trong ngày, ví dụ 06:00", "timezone": "Múi giờ",
}

# Khóa quản trị được dán vào trang này, nên file của Swagger được ghim đúng phiên bản kèm mã kiểm tra: nội dung bị đổi thì trình duyệt không chạy.
CDN = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.36.0"
PAGE = f"""<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>API chatbot tư vấn</title>
<link rel="stylesheet" href="{CDN}/swagger-ui.css" crossorigin="anonymous"
      integrity="sha384-z/AtSaOHGn5MJ5auAHXUypohywlIWLBZo1jeGmhdpVIbCnFhxAH92cwdV41oyINc">
<style>body {{ margin: 0 }} .swagger-ui .info {{ margin: 28px 0 }} #loi {{ font: 16px/1.5 system-ui; padding: 24px }}</style>
</head>
<body>
<div id="swagger"><p id="loi">Đang tải. Nếu trang đứng yên ở đây thì hãy kiểm tra mạng, vì giao diện Swagger được tải từ internet.</p></div>
<script src="{CDN}/swagger-ui-bundle.js" crossorigin="anonymous"
        integrity="sha384-fUpRgC19yPykTqzdrUbdAg8NTiu16NEKf9U12J+IJWCg8/1mEI8f2+PEIz60Wyd+"></script>
<script>
SwaggerUIBundle({{ url: "/openapi.json", dom_id: "#swagger", tryItOutEnabled: true, displayRequestDuration: true, defaultModelsExpandDepth: -1 }})
</script>
</body>
</html>"""


def install(app: FastAPI) -> None:
    @app.get("/docs", include_in_schema=False)
    def docs():
        return HTMLResponse(PAGE)

    def openapi() -> dict:
        if not app.openapi_schema:
            app.openapi_schema = _describe(get_openapi(
                title=app.title, version="1.2", description=INTRO, routes=app.routes,
                tags=[{"name": name, "description": text} for name, text in GROUPS.items()]))
        return app.openapi_schema

    app.openapi = openapi


def _describe(schema: dict) -> dict:
    parts = schema["components"]
    parts["securitySchemes"] = {
        "KhoaQuanTri": {"type": "http", "scheme": "bearer", "description": "Khóa quản trị. Chép bằng lệnh `uv run python -m app.cli copy-admin-key`"},
        "MaWebsite": {"type": "apiKey", "in": "header", "name": "X-Site-Key", "description": "Mã website, là `site_key` ở GET /v1/sites. Chỉ cần khi hỏi chatbot"}}
    parts["schemas"] = {k: v for k, v in parts["schemas"].items() if "ValidationError" not in k}
    for model in parts["schemas"].values():
        for name, field in model.get("properties", {}).items():
            if name in FIELDS:
                field["description"] = FIELDS[name]

    paths: dict = {}
    for (method, path), (group, title, text, body, result, errors) in ROUTES.items():       # hiện theo đúng thứ tự khai báo ở trên
        op = schema["paths"][path][method]
        op |= {"tags": [group], "summary": title, "description": text}
        op["parameters"] = [p for p in op.get("parameters", []) if p["in"] != "header"]     # khóa được nhập ở nút Authorize
        for p in op["parameters"]:
            p["description"] = FIELDS[p["name"]]
        if path == "/v1/chat":
            op["security"] = [{"MaWebsite": [], "KhoaQuanTri": []}]
        elif path != "/v1/health":
            op["security"] = [{"KhoaQuanTri": []}]
            errors = ("INVALID_KEY", *(["NOT_FOUND"] if "{" in path else []), *(["INVALID_REQUEST"] if op["parameters"] or body else []), *errors)
        if body is not None:
            op["requestBody"]["content"]["application/json"]["example"] = body
        responses = {code: r for code, r in op["responses"].items() if code.startswith("2")}
        for r in responses.values():
            r["description"] = "Thành công"
            if result is not None:
                r["content"] = {"application/json": {"example": result}}
        for code in errors:
            status, meaning = ERRORS[code]
            r = responses.setdefault(str(status), {"description": "", "content": {"application/json": {
                "example": {"error": {"code": code, "message": f"{meaning}."}}}}})
            r["description"] += f"{'; ' if r['description'] else ''}`{code}`: {meaning}"
        op["responses"] = dict(sorted(responses.items()))
        paths.setdefault(path, {})[method] = op
    schema["paths"] = paths
    return schema
