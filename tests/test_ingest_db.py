"""Nạp dữ liệu vào PostgreSQL thật (mục 4)."""
import httpx
import pytest

from app import config
from app.embedding import EmbeddingUnavailable
from app.ingest import sheet
from app.ingest.sheet import IngestError
from support import INFO, PRICES, RULES, gid, products


@pytest.fixture
def site(world):
    return world.site()


# --- Nạp lần đầu và nạp lại -------------------------------------------------------

def test_first_load_activates(world, site):
    world.load(site)
    version = world.active(site)
    assert world.rows("SELECT id, status, activated_at IS NOT NULL AS on, held_reason FROM kb_versions") == \
        [{"id": version, "status": "active", "on": True, "held_reason": None}]
    tabs = world.tabs(site)
    assert {t: (r["kind"], r["name"], r["row_count"]) for t, r in tabs.items()} == {
        "Bảng giá": ("data", "bang_gia", 4), "Thông tin": ("text", "thong_tin", 3), "Quy tắc": ("rules", "quy_tac", 2)}
    row = world.rows("SELECT row_number, data, display FROM kb_rows ORDER BY row_number")[0]
    assert row == {"row_number": 2,
                   "data": {"ten_goi": "Cơ bản", "gia": {"min": 299000, "max": 299000, "unit": "đ/tháng"}, "doi_tuong": "Người mới bắt đầu"},
                   "display": {"ten_goi": "Cơ bản", "gia": "299.000đ/tháng", "doi_tuong": "Người mới bắt đầu"}}
    assert [r["content"] for r in world.rows("SELECT content FROM kb_rules ORDER BY position")] == [r[1] for r in RULES[1:]]
    # Quy tắc không nằm trong đoạn văn bản, dòng dữ liệu thì trỏ về đúng dòng của nó
    assert world.one("SELECT count(*) FROM kb_chunks WHERE row_id IS NULL") == 3
    assert world.one("SELECT count(*) FROM kb_chunks c JOIN kb_rows r ON r.id = c.row_id AND c.content LIKE '%%' || (r.display->>'ten_goi') || '%%'") == 4


def test_job_records_its_version_and_time(world, site):
    world.load(site)
    job = world.rows("SELECT * FROM ingest_jobs")[0]
    assert job["version_id"] == world.active(site) and job["finished_at"] and job["attempts"] == 1 and job["error_code"] is None


def test_site_without_a_name_takes_the_file_name(world):
    site = world.load(world.site(name=""))
    assert world.one("SELECT name FROM sites WHERE id = %s", site.id) == "Sheet mẫu"
    named = world.site(name="Tên riêng")
    assert world.one("SELECT name FROM sites WHERE id = %s", named.id) == "Tên riêng"


def test_reload_replaces_old_rows(world, site):
    world.load(site)
    first = world.active(site)
    world.put(site, {"Bảng giá": [PRICES[0], ["Cơ bản", "199.000đ/tháng", "Người mới bắt đầu"], *PRICES[3:], ["Mới", "50k", "Mọi người"]],
                     "Thông tin": INFO, "Quy tắc": RULES})
    assert world.ingest(site).status == "succeeded"
    assert world.active(site) != first
    assert world.names(site) == ["Cơ bản", "Chuyên nghiệp", "Doanh nghiệp", "Mới"]
    assert "299.000" not in world.everything(site) and "Nâng cao" not in world.everything(site)
    assert world.rows("SELECT id, retired_at IS NOT NULL AS r FROM kb_versions WHERE status = 'retired'") == [{"id": first, "r": True}]


def test_vectors_are_reused_for_unchanged_text(world, site):
    world.load(site)
    assert len(world.embed.texts) == len(set(world.embed.texts)) == 7            # 4 dòng giá và 3 dòng thông tin
    world.embed.batches.clear()
    assert world.ingest(site).status == "succeeded"
    assert world.embed.batches == []                                             # không đổi gì thì không gọi embedding
    world.put(site, {"Bảng giá": [*PRICES[:4], ["Doanh nghiệp", "5tr/tháng", "Công ty lớn"]], "Thông tin": INFO, "Quy tắc": RULES})
    assert world.ingest(site).status == "succeeded"
    assert len(world.embed.texts) == 1 and "5tr/tháng" in world.embed.texts[0]
    # Vector dùng lại phải đúng là vector của nội dung đó
    for r in world.rows("SELECT content, embedding <=> %s::vector AS far FROM kb_chunks WHERE version_id = %s AND content LIKE '%%Cơ bản%%'",
                        world.embed.vector("Bảng giá. Tên gói: Cơ bản. Giá: 299.000đ/tháng. Đối tượng: Người mới bắt đầu."), world.active(site)):
        assert r["far"] < 1e-5


def test_vectors_of_another_model_are_not_reused(world, site):
    world.load(site)
    world.rows("UPDATE kb_versions SET embedding_model = 'model-cu'")
    world.embed.batches.clear()
    world.ingest(site)
    assert len(world.embed.texts) == 7


def test_same_text_is_embedded_once(world, site):
    world.load(site, {"A": [["Tên", "Giá"], ["Trà", "10k"], ["Trà", "10k"], ["Bánh", "20k"]]})
    assert len(world.embed.texts) == 2 and world.one("SELECT count(*) FROM kb_chunks") == 3


def test_same_tab_name_in_two_sheets(world):
    site = world.site(sheets=2)
    world.put(site.sheets[0], {"Bảng giá": PRICES})
    world.put(site.sheets[1], {"Bảng giá": products(3)})
    assert world.ingest(site).status == "succeeded"
    assert {r["name"]: r["row_count"] for r in world.rows("SELECT name, row_count FROM kb_tabs")} == {"bang_gia": 4, "bang_gia_2": 3}


# --- Lỗi giữa chừng -------------------------------------------------------------------

@pytest.mark.parametrize("error, code", [
    (IngestError("SHEET_NOT_SHARED", "x"), "SHEET_NOT_SHARED"),
    (IngestError("SHEET_NOT_FOUND", "x"), "SHEET_NOT_FOUND"),
    (IngestError("GOOGLE_RATE_LIMITED", "x"), "GOOGLE_RATE_LIMITED")])
def test_unreadable_sheet_keeps_the_old_version(world, site, error, code):
    world.load(site)
    before = world.active(site), world.everything(site)
    world.put(site, error=error)
    job = world.ingest(site)
    assert (job.status, job.error_code) == ("failed", code)
    assert [(i["severity"], i["code"]) for i in job.issues] == [("error", code)]
    assert (world.active(site), world.everything(site)) == before
    assert world.one("SELECT count(*) FROM kb_versions") == 1


def test_one_unreadable_sheet_fails_the_whole_load(world):
    site = world.site(sheets=2)
    world.put(site.sheets[0], {"Bảng giá": PRICES})
    world.put(site.sheets[1], error=IngestError("SHEET_NOT_SHARED", "x"))
    assert world.ingest(site).error_code == "SHEET_NOT_SHARED"
    assert world.active(site) is None


def test_embedding_down_keeps_the_old_version(world, site):
    world.load(site)
    before = world.active(site)
    world.put(site, {"Bảng giá": products(5)})
    world.embed.error = EmbeddingUnavailable("tắt")
    job = world.ingest(site)
    assert (job.status, job.error_code) == ("failed", "EMBEDDING_UNAVAILABLE")
    assert world.active(site) == before and world.names(site)[0] == "Cơ bản"


def test_crash_while_writing_leaves_nothing_behind(world, site):
    """Vector hỏng làm lệnh ghi cuối cùng lỗi, sau khi đã ghi tab và dòng: cả transaction phải được hủy."""
    world.load(site)
    before = world.active(site)
    world.put(site, {"Bảng giá": products(5), "Thông tin": INFO, "Quy tắc": RULES})
    with pytest.raises(Exception, match="dimensions"):
        world.ingest(site, embed=lambda texts, timeout=0: ["[1,2,3]"] * len(texts))
    job = world.rows("SELECT status, error_code, version_id FROM ingest_jobs ORDER BY created_at DESC LIMIT 1")[0]
    assert job == {"status": "failed", "error_code": "INTERNAL", "version_id": None}
    assert world.active(site) == before and world.one("SELECT count(*) FROM kb_versions") == 1


XLSX = {"content-type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
HTML = {"content-type": "text/html; charset=utf-8"}


@pytest.fixture
def google(monkeypatch):
    """Thay mạng bằng một hàm trả lời, nhưng vẫn chạy đúng code đọc file của httpx."""
    def install(answer):
        def handler(request):
            assert request.url.scheme == "https" and request.url.host in ("docs.google.com", "accounts.google.com")
            r = answer(request) if callable(answer) else answer
            if isinstance(r, Exception):
                raise r
            return r
        monkeypatch.setattr(sheet.httpx, "stream", httpx.Client(transport=httpx.MockTransport(handler)).stream)
    return install


@pytest.mark.parametrize("answer, code", [
    (httpx.Response(200, headers=HTML, text="Đăng nhập"), "SHEET_NOT_SHARED"),
    (httpx.Response(401, headers=HTML), "SHEET_NOT_SHARED"), (httpx.Response(403, headers=HTML), "SHEET_NOT_SHARED"),
    (httpx.Response(404, headers=HTML), "SHEET_NOT_FOUND"), (httpx.Response(410, headers=HTML), "SHEET_NOT_FOUND"),
    (httpx.Response(429, headers=HTML), "GOOGLE_RATE_LIMITED"), (httpx.Response(500, headers=HTML), "GOOGLE_UNAVAILABLE"),
    (httpx.ConnectTimeout("chậm"), "GOOGLE_UNAVAILABLE")])
def test_error_codes_when_reading_google(world, site, google, answer, code):
    google(answer)
    job = world.ingest(site, fetch=sheet.fetch)
    assert (job.status, job.error_code, world.active(site)) == ("failed", code, None)


def test_private_sheet_redirects_to_the_login_page(world, site, google):
    google(lambda q: httpx.Response(200, headers=HTML, text="Đăng nhập") if q.url.host == "accounts.google.com" else
           httpx.Response(302, headers={"location": "https://accounts.google.com/ServiceLogin"}))
    assert world.ingest(site, fetch=sheet.fetch).error_code == "SHEET_NOT_SHARED"


def test_reading_google_export(world, google):
    site = world.site(name="")
    content = world.build(**{"Bảng giá": PRICES})

    def answer(request):
        assert request.url.path == f"/spreadsheets/d/{site.sheets[0]}/export" and request.url.params["format"] == "xlsx"
        return httpx.Response(200, headers={**XLSX, "content-disposition": "attachment; filename=\"x.xlsx\"; filename*=UTF-8''Gi%C3%A1%202026.xlsx"}, content=content)
    google(answer)
    assert world.ingest(site, fetch=sheet.fetch).status == "succeeded"
    assert world.one("SELECT name FROM sites") == "Giá 2026" and len(world.names(site)) == 4


def test_download_stops_at_the_size_limit(world, site, google, monkeypatch):
    monkeypatch.setattr(config, "MAX_FILE_BYTES", 10_000)
    sent = []

    def endless():
        while True:
            sent.append(1)
            assert len(sent) < 100, "vẫn tải tiếp dù đã quá giới hạn"
            yield b"x" * 1000
    google(lambda q: httpx.Response(200, headers=XLSX, content=endless()))
    assert world.ingest(site, fetch=sheet.fetch).error_code == "SHEET_TOO_LARGE"


def test_a_file_that_unpacks_too_large_is_refused_before_loading(world, site, monkeypatch):
    world.put(site, {"Bảng giá": PRICES})
    monkeypatch.setattr(config, "MAX_XML_BYTES", 1000)
    monkeypatch.setattr(sheet, "load_workbook", lambda *a, **k: pytest.fail("không được mở file"))
    assert world.ingest(site).error_code == "SHEET_TOO_LARGE"


def test_a_huge_merge_is_refused_before_loading(world, site, monkeypatch):
    """Một ô gộp phủ cả triệu dòng làm đầy bộ nhớ khi điền giá trị."""
    def fill(ws):
        for r in PRICES:
            ws.append(r)
        ws.cell(1, 5, "gộp")
    import io, re as regex, zipfile
    source, out = io.BytesIO(world.build(**{"Bảng giá": fill})), io.BytesIO()
    with zipfile.ZipFile(source) as a, zipfile.ZipFile(out, "w") as b:       # sửa thẳng XML, vì openpyxl tạo từng ô gộp sẽ rất chậm
        for name in a.namelist():
            data = a.read(name)
            if name.startswith("xl/worksheets/"):
                data = regex.sub(rb"</sheetData>", rb'</sheetData><mergeCells count="1"><mergeCell ref="E1:Z1000000"/></mergeCells>', data)
            b.writestr(name, data)
    world.books[site.sheets[0]] = out.getvalue()
    monkeypatch.setattr(sheet, "load_workbook", lambda *a, **k: pytest.fail("không được mở file"))
    assert world.ingest(site).error_code == "SHEET_TOO_LARGE"


def test_too_much_text_is_refused_before_embedding(world, site, monkeypatch):
    monkeypatch.setattr(config, "MAX_CONTENT_CHARS", 100)
    world.put(site, {"Bảng giá": PRICES})
    assert world.ingest(site).error_code == "SHEET_TOO_LARGE" and world.embed.batches == []


def test_too_large_and_rules_too_long(world, site, monkeypatch):
    world.put(site, {"Bảng giá": PRICES, "Quy tắc": [["Quy tắc"], *[["Quy tắc dài " + "x" * 989] for _ in range(9)]]})
    assert world.ingest(site).error_code == "RULES_TOO_LONG"
    monkeypatch.setattr(config, "MAX_ROWS", 3)
    world.put(site, {"Bảng giá": PRICES})
    assert world.ingest(site).error_code == "SHEET_TOO_LARGE"
    assert world.active(site) is None and world.embed.batches == []


# --- Cảnh báo -----------------------------------------------------------------------

def test_missing_rules_tab_is_reported(world, site):
    world.put(site, {"Bảng giá": PRICES})
    assert "NO_RULES_TAB" in world.ingest(site).codes
    world.put(site, {"Bảng giá": PRICES, "QUY TẮC trả lời": RULES})
    assert "NO_RULES_TAB" not in world.ingest(site).codes


def test_missing_rules_tab_is_reported_even_with_many_warnings(world, site):
    """Mục 4.4: kết quả nạp LUÔN cảnh báo khi không tìm thấy tab quy tắc."""
    rows = [["Tên", "Giá"], *[["Hàng", "10k"]] * 600, *[["Hàng", "chưa rõ giá"]] * 250]
    world.put(site, {"Bảng giá": rows})
    job = world.ingest(site)
    assert job.status == "succeeded" and "NO_RULES_TAB" in job.codes


def test_issue_points_to_the_cell(world, site):
    world.put(site, {"Bảng giá": [["Tên", "Giá"], ["Trà", "10k"], ["Bánh", "20k"], ["Kẹo", "hỏi sau"]]})
    issue = next(i for i in world.ingest(site).issues if i["code"] == "NOT_A_NUMBER")
    assert (issue["severity"], issue["tab_title"], issue["row_number"], issue["column_name"]) == ("warning", "Bảng giá", 4, "Giá")


# --- Kiểm tra an toàn (mục 4.6) -------------------------------------------------------

def held(job, reason):
    assert (job.status, job.held_reason) == ("held", reason), (job.status, job.held_reason, job.error_code)


@pytest.mark.parametrize("trigger", ["manual", "schedule"])
def test_empty_is_held_until_forced(world, site, trigger):
    world.load(site, {"Bảng giá": PRICES})
    before = world.active(site)
    world.put(site, {"Bảng giá": []})
    held(world.ingest(site, trigger), "EMPTY")
    assert world.active(site) == before and len(world.names(site)) == 4
    assert world.ingest(site, force=True).status == "succeeded"
    assert world.active(site) != before and world.names(site) == []


def test_first_load_of_an_empty_sheet_is_held(world, site):
    world.put(site, {"Trang tính1": []})
    held(world.ingest(site), "EMPTY")
    assert world.active(site) is None


@pytest.mark.parametrize("trigger", ["manual", "schedule"])
def test_rows_dropped_is_held_until_forced(world, site, trigger):
    world.load(site, {"Bảng giá": products(10), "Thông tin": INFO})
    before = world.active(site)
    world.put(site, {"Bảng giá": products(4), "Thông tin": INFO})
    held(world.ingest(site, trigger), "ROWS_DROPPED")
    assert world.active(site) == before
    held(world.ingest(site, "manual"), "ROWS_DROPPED")                  # nạp ngay mà không có force thì vẫn giữ
    assert world.ingest(site, force=True).status == "succeeded"
    assert len(world.names(site, column="ten_san_pham")) == 4


def test_losing_exactly_half_is_accepted(world, site):
    world.load(site, {"Bảng giá": products(10)})
    world.put(site, {"Bảng giá": products(5)})
    assert world.ingest(site).status == "succeeded"


def test_a_tab_that_disappears_or_is_emptied_is_held(world, site):
    world.load(site, {"Bảng giá": PRICES, "Thông tin": INFO})
    world.put(site, {"Bảng giá": PRICES})
    held(world.ingest(site), "ROWS_DROPPED")
    world.put(site, {"Bảng giá": PRICES, "Thông tin": []})
    held(world.ingest(site), "ROWS_DROPPED")


def test_lost_rules_are_held(world, site):
    world.load(site, {"Bảng giá": PRICES, "Quy tắc": [["Quy tắc"], *[[f"Điều cần nhớ {c}"] for c in "ABCDEFGH"]]})
    world.put(site, {"Bảng giá": PRICES, "Quy tắc": [["Quy tắc"], ["Điều cần nhớ A"]]})
    held(world.ingest(site), "ROWS_DROPPED")


def test_deleting_every_row_but_the_header_is_held(world, site):
    """Còn lại mỗi dòng tiêu đề thì tab bị nhận thành 'text', nhưng vẫn là mất 10 dòng."""
    world.load(site, {"Bảng giá": products(10), "Thông tin": INFO})
    world.put(site, {"Bảng giá": products(0), "Thông tin": INFO})
    held(world.ingest(site), "ROWS_DROPPED")
    assert len(world.names(site, column="ten_san_pham")) == 10


NEW_TAB = {"Bảng giá": PRICES, "Đăng ký": [["Tên khách", "Email"], ["An", "an@example.com"]]}
NEW_COLUMN = {"Bảng giá": [[*r, x] for r, x in zip(PRICES, ["Ghi chú", "a", "b", "c", "d"])]}
NEW_KIND = {"Bảng giá": [[" ".join(map(str, r))] for r in PRICES]}


@pytest.mark.parametrize("changed", [NEW_TAB, NEW_COLUMN, NEW_KIND], ids=["tab mới", "cột mới", "đổi loại"])
def test_structure_change_is_held_only_on_schedule(world, site, changed):
    world.load(site, {"Bảng giá": PRICES})
    before = world.active(site)
    world.put(site, changed)
    held(world.ingest(site, "schedule"), "STRUCTURE_CHANGED")
    assert world.active(site) == before and "an@example.com" not in world.everything(site)
    assert world.ingest(site, "manual").status == "succeeded"             # nạp ngay là chấp nhận, không cần force
    assert world.active(site) != before


def test_unhiding_a_tab_is_held_on_schedule(world, site):
    def customers(state):
        def fill(ws):
            for r in NEW_TAB["Đăng ký"]:
                ws.append(r)
            ws.sheet_state = state
        return fill
    world.load(site, {"Bảng giá": PRICES, "Đăng ký": customers("hidden")})
    world.put(site, {"Bảng giá": PRICES, "Đăng ký": customers("visible")})
    held(world.ingest(site, "schedule"), "STRUCTURE_CHANGED")
    assert "an@example.com" not in world.everything(site)


# --- Bớt dữ liệu công khai thì luôn được áp dụng ngay -----------------------------------

def hide(rows, columns="", lines=(), tab=False):
    def fill(ws):
        for r in rows:
            ws.append(r)
        for c in columns:
            ws.column_dimensions[c].hidden = True
        for n in lines:
            ws.row_dimensions[n].hidden = True
        ws.sheet_state = "hidden" if tab else "visible"
    return fill


@pytest.mark.parametrize("trigger", ["manual", "schedule"])
def test_hiding_a_tab_is_applied(world, site, trigger):
    world.load(site, {"Bảng giá": PRICES, "Thông tin": INFO})
    world.put(site, {"Bảng giá": PRICES, "Thông tin": hide(INFO, tab=True)})
    assert world.ingest(site, trigger).status == "succeeded"
    assert "Nguyễn Huệ" not in world.everything(site)
    assert (world.tabs(site)["Thông tin"]["kind"], world.tabs(site)["Thông tin"]["ignore_reason"]) == ("ignore", "Tab đang ẩn")


@pytest.mark.parametrize("trigger", ["manual", "schedule"])
def test_hiding_a_column_is_applied(world, site, trigger):
    world.load(site, {"Bảng giá": PRICES})
    world.put(site, {"Bảng giá": hide(PRICES, columns="C")})
    assert world.ingest(site, trigger).status == "succeeded"
    assert "Công ty lớn" not in world.everything(site) and len(world.names(site)) == 4


@pytest.mark.parametrize("trigger", ["manual", "schedule"])
def test_marking_a_column_private_is_applied(world, site, trigger):
    world.load(site, {"Bảng giá": PRICES})
    world.put(site, {"Bảng giá": [["Tên gói", "Giá", "_Đối tượng"], *PRICES[1:]]})
    assert world.ingest(site, trigger).status == "succeeded"
    assert "Công ty lớn" not in world.everything(site)


CONTACTS = [["Tên nhân viên", "Số điện thoại"], ["An", "0901 111 222"], ["Bình", "0902 333 444"], ["Chi", "0903 555 666"]]


@pytest.mark.parametrize("trigger", ["manual", "schedule"])
def test_hiding_one_of_two_columns_is_applied(world, site, trigger):
    """Chỉ còn một cột thì tab thành 'text', nhưng đây vẫn là bớt dữ liệu công khai (mục 4.6)."""
    world.load(site, {"Bảng giá": PRICES, "Nhân viên": CONTACTS})
    assert "0902 333 444" in world.everything(site)
    world.put(site, {"Bảng giá": PRICES, "Nhân viên": hide(CONTACTS, columns="B")})
    assert world.ingest(site, trigger).status == "succeeded"
    assert "0902 333 444" not in world.everything(site)


@pytest.mark.parametrize("trigger", ["manual", "schedule"])
def test_renaming_a_tab_to_private_is_applied(world, site, trigger):
    """Thêm _ vào đầu tên tab là cách đánh dấu dữ liệu nội bộ ở mục 4.3."""
    world.load(site, {"Bảng giá": PRICES, "Nhân viên": CONTACTS})
    world.put(site, {"Bảng giá": PRICES, "_Nhân viên": CONTACTS})
    assert world.ingest(site, trigger).status == "succeeded"
    assert "0902 333 444" not in world.everything(site)


def test_a_private_backup_tab_does_not_disable_the_check(world, site):
    """Có thêm tab '_Bảng giá' để sao lưu thì mất dòng ở tab 'Bảng giá' vẫn phải bị giữ lại."""
    world.load(site, {"Bảng giá": products(10), "_Bảng giá": products(10), "Thông tin": INFO})
    for left in (products(2), products(0), []):
        world.put(site, {"Bảng giá": left, "_Bảng giá": products(10), "Thông tin": INFO})
        held(world.ingest(site), "ROWS_DROPPED")


@pytest.mark.parametrize("trigger", ["manual", "schedule"])
def test_ignoring_a_tab_is_applied(world, site, trigger):
    world.load(site, {"Bảng giá": PRICES, "Thông tin": INFO})
    setting(world, site, "Thông tin", "ignore")
    assert world.ingest(site, trigger).status == "succeeded"
    assert "Nguyễn Huệ" not in world.everything(site)


# --- Tab đã chọn bỏ qua bị đổi tên -----------------------------------------------------

@pytest.mark.parametrize("trigger", ["manual", "schedule"])
def test_renaming_an_ignored_tab_does_not_publish_it(world, site, trigger):
    """Mã tab lấy theo tên, nên đổi tên là mất cài đặt 'ignore'. Không được vì thế mà công khai tab đó."""
    world.put(site, {"Bảng giá": PRICES, "Nhân viên": CONTACTS})
    setting(world, site, "Nhân viên", "ignore")
    assert world.ingest(site).status == "succeeded"
    world.put(site, {"Bảng giá": PRICES, "Nhân viên 2026": CONTACTS})
    job = world.ingest(site, trigger)
    held(job, "STRUCTURE_CHANGED")
    issue = next(i for i in job.issues if i["code"] == "TAB_SETTING_LOST")
    assert "Nhân viên 2026" in issue["message"] and "0902 333 444" not in world.everything(site)
    assert world.ingest(site, force=True).status == "succeeded" and "0902 333 444" in world.everything(site)


def test_deleting_an_ignored_tab_changes_nothing(world, site):
    world.put(site, {"Bảng giá": PRICES, "Nhân viên": CONTACTS})
    setting(world, site, "Nhân viên", "ignore")
    world.ingest(site)
    world.put(site, {"Bảng giá": PRICES})
    job = world.ingest(site)
    assert job.status == "succeeded" and "TAB_SETTING_LOST" not in job.codes


# --- Lịch nạp bỏ qua khi không đổi ------------------------------------------------------

def test_schedule_without_change_is_skipped(world, site):
    world.load(site)
    before = world.active(site)
    job = world.ingest(site, "schedule")
    assert (job.status, job.version_id, job.error_code) == ("skipped", None, None)
    assert world.active(site) == before and world.one("SELECT count(*) FROM kb_versions") == 1


def test_manual_without_change_reads_again(world, site):
    world.load(site)
    before = world.active(site)
    assert world.ingest(site, "manual").status == "succeeded" and world.active(site) != before


def test_schedule_with_new_prices_is_applied(world, site):
    world.load(site, {"Bảng giá": PRICES})
    world.put(site, {"Bảng giá": [*PRICES[:4], ["Doanh nghiệp", "3tr/tháng", "Công ty lớn"]]})
    assert world.ingest(site, "schedule").status == "succeeded"
    assert "3tr/tháng" in world.everything(site)


def test_schedule_skips_a_change_that_is_already_held(world, site):
    world.load(site, {"Bảng giá": PRICES})
    world.put(site, NEW_TAB)
    held(world.ingest(site, "schedule"), "STRUCTURE_CHANGED")
    assert world.ingest(site, "schedule").status == "skipped"
    assert world.one("SELECT count(*) FROM kb_versions WHERE status = 'held'") == 1


def test_schedule_reloads_when_only_a_tab_setting_changed(world, site):
    world.load(site, {"Bảng giá": PRICES, "Thông tin": INFO})
    setting(world, site, "Thông tin", "ignore")
    assert world.ingest(site, "schedule").status == "succeeded"


# --- Chủ website sửa loại tab --------------------------------------------------------------

def setting(world, site, title, kind, header_row=None):
    world.rows("INSERT INTO tab_settings (source_id, site_id, sheet_gid, kind, header_row) VALUES (%s, %s, %s, %s, %s)",
               site.sources[site.sheets[0]], site.id, gid(title), kind, header_row)


def test_tab_settings_change_the_kind(world, site):
    tabs = {"Bảng giá": PRICES, "Thông tin": INFO, "Lưu ý": [["Không hứa giảm giá"], ["Luôn chào khách"]]}
    world.load(site, tabs)
    assert {t: r["kind"] for t, r in world.tabs(site).items()} == {"Bảng giá": "data", "Thông tin": "text", "Lưu ý": "text"}
    setting(world, site, "Bảng giá", "text")
    setting(world, site, "Thông tin", "data", 1)
    setting(world, site, "Lưu ý", "rules")
    assert world.ingest(site).status == "succeeded"
    assert {t: (r["kind"], r["header_row"]) for t, r in world.tabs(site).items()} == {
        "Bảng giá": ("text", None), "Thông tin": ("data", 1), "Lưu ý": ("rules", None)}
    assert [r["content"] for r in world.rows("SELECT content FROM kb_rules WHERE version_id = %s ORDER BY position", world.active(site))] == \
        ["Không hứa giảm giá", "Luôn chào khách"]
    assert world.names(site) == []


def test_header_row_setting(world, site):
    rows = [["Khuyến mãi", "Tháng này"], ["Cột A", "Cột B"], ["Trà", "10k"], ["Bánh", "20k"]]
    world.put(site, {"Hàng hóa": rows})
    setting(world, site, "Hàng hóa", "data", 2)
    assert world.ingest(site).status == "succeeded"
    assert [c["label"] for c in world.tabs(site)["Hàng hóa"]["columns"]] == ["Cột A", "Cột B"]
    assert world.names(site, "Hàng hóa", "cot_a") == ["Trà", "Bánh"]


@pytest.mark.parametrize("kind", ["data", "text", "rules"])
def test_settings_cannot_publish_a_hidden_tab(world, site, kind):
    world.put(site, {"Bảng giá": PRICES, "_Khách": CONTACTS, "Lương": hide(CONTACTS, tab=True)})
    for title in ("_Khách", "Lương"):
        setting(world, site, title, kind)
    assert world.ingest(site).status == "succeeded"
    assert "0902 333 444" not in world.everything(site)


# --- Dữ liệu nội bộ (mục 4.3) ----------------------------------------------------------------

def test_private_data_never_reaches_the_database(world, site):
    def prices(ws):
        for r in (["Tên gói", "Giá", "_Giá nhập", "Nhà cung cấp"], ["Cơ bản", "299k", "BIMAT-1", "BIMAT-2"],
                  ["Nâng cao", "499k", "BIMAT-3", "BIMAT-4"], ["BIMAT-5", "1k", "BIMAT-6", "BIMAT-7"]):
            ws.append(r)
        ws.column_dimensions["D"].hidden = True
        ws.row_dimensions[4].hidden = True

    def rules(ws):
        for r in (["Luôn xưng em", "_BIMAT-8"], ["BIMAT-9: giảm tối đa 15%", None], ["Không hứa giao trong ngày", None]):
            ws.append(r)
        ws.row_dimensions[2].hidden = True

    def info(ws):
        for r in (["Địa chỉ", "12 Lê Lợi", "BIMAT-10"], ["Mật khẩu két", "BIMAT-11", None], ["Hotline", "1900 1234", None]):
            ws.append(r)
        ws.column_dimensions["C"].hidden = True
        ws.row_dimensions[2].hidden = True

    world.load(site, {"Bảng giá": prices, "Quy tắc": rules, "Thông tin": info, "_Khách": [["Tên", "SĐT"], ["BIMAT-12", "0901"]],
                      "Lương": hide([["Tên", "Lương"], ["BIMAT-13", "20tr"]], tab=True),
                      "_Quy tắc nội bộ": [["BIMAT-14"]]})
    stored = world.everything(site)
    assert "BIMAT" not in stored.upper() and "Giá nhập" not in stored and "Mật khẩu" not in stored
    assert "299k" in stored and "12 Lê Lợi" in stored and "Không hứa giao trong ngày" in stored
    assert "BIMAT" not in "".join(world.embed.texts)
    tabs = world.tabs(site)
    assert {t for t, r in tabs.items() if r["kind"] == "ignore"} == {"_Khách", "Lương", "_Quy tắc nội bộ"}
    assert all(r["ignore_reason"] and r["columns"] == [] and r["row_count"] == 0 for r in tabs.values() if r["kind"] == "ignore")
    assert [c["key"] for c in tabs["Bảng giá"]["columns"]] == ["ten_goi", "gia"]


def test_private_mark_under_a_merged_header(world, site):
    """Tiêu đề gộp '_Nội bộ' phủ hai cột thì bỏ cả hai cột."""
    def fill(ws):
        for r in (["Tên gói", "Giá", "_Nội bộ", None], ["Cơ bản", "299k", "BIMAT-1", "BIMAT-2"], ["Nâng cao", "499k", "BIMAT-3", "BIMAT-4"]):
            ws.append(r)
        ws.merge_cells("C1:D1")
    world.load(site, {"Bảng giá": fill})
    assert "BIMAT" not in world.everything(site)


def test_hiding_one_column_of_a_two_level_header(world, site):
    """Tiêu đề 'Giá' gộp trên 'Tháng' và 'Năm', ẩn cột 'Năm' thì cột còn lại vẫn là giá tháng."""
    def fill(hidden):
        def f(ws):
            for r in (["Gói", "Giá", None, "Ghi chú"], [None, "Tháng", "Năm", None], ["Cơ bản", "299k", "2990k", "A"], ["Nâng cao", "499k", "4990k", "B"]):
                ws.append(r)
            ws.merge_cells("B1:C1"); ws.merge_cells("A1:A2"); ws.merge_cells("D1:D2")
            ws.column_dimensions["C"].hidden = hidden
        return f
    world.load(site, {"Bảng giá": fill(False)})
    world.put(site, {"Bảng giá": fill(True)})
    assert world.ingest(site, "schedule").status == "succeeded"
    assert world.names(site, column="goi") == ["Cơ bản", "Nâng cao"]
    assert world.tabs(site)["Bảng giá"]["columns"][1]["units"] == ["đ/tháng"]


# --- Gỡ sheet khi đang nạp -----------------------------------------------------------------

def test_source_removed_while_loading_does_not_come_back(world, client):
    site = world.load(world.site(sheets=1))
    extra = world.source(site)
    world.put(extra, {"Khác": CONTACTS})

    def fetch(sheet_id):
        book = world.fetch(sheet_id)
        if sheet_id == extra:
            r = client.delete(f"/v1/sites/{site.id}/sources/{site.sources[extra]}", headers={"Authorization": f"Bearer {site.admin}"})
            assert r.status_code == 204
        return book
    job = world.ingest(site, fetch=fetch)                 # đọc lại danh sách sheet rồi nạp tiếp phần còn lại
    assert (job.status, job.codes) == ("succeeded", []) and world.fetched.count(site.sheets[0]) == 3
    assert world.one("SELECT count(*) FROM kb_tabs WHERE source_id = %s", site.sources[extra]) == 0
    assert world.names(site)[0] == "Cơ bản"
    assert world.ingest(site).status == "succeeded"
