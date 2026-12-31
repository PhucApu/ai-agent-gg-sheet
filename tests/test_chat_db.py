"""Hai công cụ và một lượt hỏi đáp trên PostgreSQL thật, LLM chạy theo kịch bản (mục 5)."""
import datetime as dt
import re

import httpx
import pytest

from app.chat import engine
from app.embedding import EmbeddingUnavailable
from app.llm.base import LLMError
from support import BUSY, FALLBACK, PRICES, FakeLLM, VendorServer, find, query, say, temporary_error

MONTH = "đ/tháng"


@pytest.fixture
def site(world):
    return world.load(world.site())


@pytest.fixture
def box(world, site):
    return world.toolbox(site)


def run(box, reply):
    """Chạy lệnh gọi công cụ đúng như engine."""
    c = reply.calls[0]
    return box.run(c.name, c.args)


def ok(box, reply) -> dict:
    r = run(box, reply)
    assert not r.error, r.payload
    return r.payload


def refused(box, reply) -> str:
    r = run(box, reply)
    assert r.error and set(r.payload) == {"error"}, r.payload
    return r.payload["error"]


def where(column, op, value, unit=None):
    return {"column": column, "op": op, "value": value, "unit": unit}


def names(payload, column="ten_goi"):
    return [r[column] for r in payload["rows"]]


# === query_table ================================================================================

@pytest.mark.parametrize("op, value, expected", [
    ("lt", 499000, ["Cơ bản"]), ("lte", 499000, ["Cơ bản", "Nâng cao"]),
    ("lt", 900000, ["Cơ bản", "Nâng cao", "Chuyên nghiệp"]),               # khoảng 800k - 1tr2: 'dưới X' so với min
    ("lt", 800000, ["Cơ bản", "Nâng cao"]),
    ("gt", 1000000, ["Chuyên nghiệp"]), ("gte", 1200000, ["Chuyên nghiệp"]), ("gt", 1200000, []),      # 'trên X' so với max
    ("eq", 499000, ["Nâng cao"]), ("eq", 1000000, ["Chuyên nghiệp"]), ("eq", 100, [])])
def test_number_filters(box, op, value, expected):
    for unit in (MONTH, None):                                             # cột chỉ có một đơn vị thì không bắt buộc ghi
        out = ok(box, query(filters=[where("gia", op, value, unit)]))
        assert names(out) == expected and out["total"] == len(expected)


def test_all_filters_must_match(box):
    out = ok(box, query(filters=[where("gia", "gt", 300000), where("gia", "lt", 1000000), where("doi_tuong", "contains", "cua hang")]))
    assert names(out) == ["Nâng cao", "Chuyên nghiệp"]
    assert names(ok(box, query(filters=[where("ten_goi", "eq", "Cơ bản"), where("gia", "gt", 300000)]))) == []


@pytest.mark.parametrize("op, value, expected", [
    ("eq", "co ban", ["Cơ bản"]), ("eq", "CƠ BẢN", ["Cơ bản"]), ("eq", "cơ", []),
    ("in", ["co ban", "Nâng Cao", "không có"], ["Cơ bản", "Nâng cao"]),
    ("contains", "nghiep", ["Chuyên nghiệp", "Doanh nghiệp"]), ("contains", "NGHIỆP", ["Chuyên nghiệp", "Doanh nghiệp"]),
    ("contains", "%", []), ("contains", "_", []), ("contains", "\\", [])])
def test_text_filters_ignore_accents_and_case(box, op, value, expected):
    assert names(ok(box, query(filters=[where("ten_goi", op, value)]))) == expected


def test_every_vietnamese_letter_can_be_matched(world):
    letters = "àáảãạ ăằắẳẵặ âầấẩẫậ èéẻẽẹ êềếểễệ ìíỉĩị òóỏõọ ôồốổỗộ ơờớởỡợ ùúủũụ ưừứửữự ỳýỷỹỵ đ"
    site = world.load(world.site(), {"Bảng giá": [["Tên", "Giá"], [letters, "10k"], [letters.upper() + " 2", "20k"]]})
    box = world.toolbox(site)
    assert ok(box, query(filters=[where("ten", "eq", letters)]))["total"] == 1
    assert ok(box, query(filters=[where("ten", "contains", "aaaaa aaaaaa")]))["total"] == 2


@pytest.mark.parametrize("name", ["Gói A – Plus", "Gói “Vàng”", "Trà 100g × 2", "Mặt bằng 50 m²", "Gói ½ năm", "Sơn Kova™", "Gói A  B", "Set…", "Gói A\nbản mới"])
def test_a_value_copied_from_the_catalog_matches_itself(world, name):
    """LLM chép nguyên giá trị trong danh mục thì phải tìm thấy đúng dòng đó, kể cả khi có ký tự đặc biệt."""
    site = world.load(world.site(), {"Bảng giá": [["Tên gói", "Giá"], [name, "10k"], ["Khác", "20k"]]})
    box = world.toolbox(site)
    shown = box.ctx.tabs[0]["columns"][0]["values"][0]
    for op, value in (("eq", shown), ("in", [shown]), ("contains", shown)):
        assert ok(box, query(filters=[where("ten_goi", op, value)]))["total"] == 1, op


# --- Nhiều đơn vị trong một cột ---------------------------------------------------------------------

LONG_TERM = {"Bảng giá": [
    ["Tên gói", "Giá", "Phí cài đặt"],
    ["Cơ bản", "299k/tháng", "1tr/lần"], ["Cơ bản", "2.990k/năm", "500k/năm"],
    ["Nâng cao", "499k/tháng", "2tr/lần"], ["Nâng cao", "4.990k/năm", "700k/năm"],
    ["Doanh nghiệp", "Liên hệ", "Liên hệ"]]}


@pytest.fixture
def units(world):
    return world.toolbox(world.load(world.site(), LONG_TERM))


def test_mixed_units_need_a_unit(units):
    assert units.ctx.tabs[0]["columns"][1]["units"] == ["đ/năm", "đ/tháng"]
    for unit in (None, "đ", "đ/tuần", "x' OR '1'='1"):
        message = refused(units, query(filters=[where("gia", "lt", 3_000_000, unit)]))
        assert "đ/năm" in message and "đ/tháng" in message                 # đủ để LLM gọi lại cho đúng
    out = ok(units, query(filters=[where("gia", "lt", 3_000_000, MONTH)]))
    assert [r["gia"] for r in out["rows"]] == ["299k/tháng", "499k/tháng"]
    assert [r["gia"] for r in ok(units, query(filters=[where("gia", "lt", 3_000_000, "đ/năm")]))["rows"]] == ["2.990k/năm"]


def test_a_unit_the_column_does_not_have_is_refused(box):
    assert MONTH in refused(box, query(filters=[where("gia", "lt", 5_000_000, "đ/năm")]))


def test_sorting_mixed_units_needs_a_unit(units):
    price = {"column": "gia", "direction": "asc"}
    assert "đ/tháng" in refused(units, query(sort=price))
    out = ok(units, query(filters=[where("gia", "gt", 0, "đ/năm")], sort=price))
    assert [r["gia"] for r in out["rows"]] == ["2.990k/năm", "4.990k/năm"]


def test_any_unit_can_be_asked_for(units):
    """Quán tính món theo phần và theo nồi thì 'dưới 1 triệu' phải so được cả hai."""
    out = ok(units, query(filters=[where("gia", "lt", 1000000, "tất cả")], sort={"column": "gia", "direction": "desc"}))
    assert [r["gia"] for r in out["rows"]] == ["499k/tháng", "299k/tháng"]
    assert "đ/năm" in refused(units, query(filters=[where("gia", "lt", 1000000)]))       # không ghi unit thì vẫn phải chọn


def test_unit_of_another_column_is_not_enough_for_sorting(units):
    """Lọc 'Giá' theo đ/năm không làm cho cột 'Phí cài đặt' hết lẫn đơn vị."""
    filters = [where("gia", "gt", 0, "đ/năm")]
    assert "đ/lần" in refused(units, query(filters=filters, sort={"column": "phi_cai_dat", "direction": "asc"}))


# --- Sắp xếp, đếm, giới hạn -----------------------------------------------------------------------------

RANGES = {"Bảng giá": [["Tên gói", "Giá"], ["Liên hệ trước", "Liên hệ"], ["Rộng", "100.000đ - 900.000đ"], ["Vừa", "200.000đ - 300.000đ"],
                       ["Đơn", "400.000đ"], ["Trống", None], ["Tặng", "Miễn phí"]]}


def test_sort_by_min_up_and_max_down_with_missing_last(world):
    box = world.toolbox(world.load(world.site(), RANGES))
    order = lambda d: names(ok(box, query(sort={"column": "gia", "direction": d})))
    assert order("asc") == ["Tặng", "Rộng", "Vừa", "Đơn", "Liên hệ trước", "Trống"]
    assert order("desc") == ["Rộng", "Đơn", "Vừa", "Tặng", "Liên hệ trước", "Trống"]
    assert names(ok(box, query(sort={"column": "gia", "direction": "desc"}, limit=1))) == ["Rộng"]


def test_sort_text_and_dates(world):
    rows = [["Khóa học", "Khai giảng", "Học phí"], ["C", dt.date(2027, 1, 15), "1tr"], ["A", dt.date(2026, 12, 31), "2tr"],
            ["B", dt.date(2027, 3, 1), "3tr"], ["D", None, "4tr"]]
    box = world.toolbox(world.load(world.site(), {"Lịch": rows}))
    get = lambda **kw: names(ok(box, query("lich", **kw)), "khoa_hoc")
    assert get(sort={"column": "khoa_hoc", "direction": "asc"}) == ["A", "B", "C", "D"]
    assert get(sort={"column": "khai_giang", "direction": "asc"}) == ["A", "C", "B", "D"]
    assert get(sort={"column": "khai_giang", "direction": "desc"}) == ["B", "C", "A", "D"]
    assert get(filters=[where("khai_giang", "gte", "2027-01-15")]) == ["C", "B"]
    assert get(filters=[where("khai_giang", "eq", "2026-12-31")]) == ["A"]


@pytest.fixture
def dates(world):
    return world.toolbox(world.load(world.site(), {"Lịch": [
        ["Khóa học", "Khai giảng", "Học phí"], ["A", dt.date(2026, 12, 31), "1tr"], ["B", dt.date(2027, 2, 1), "2tr"]]}))


@pytest.mark.parametrize("op, value, expected", [
    ("lt", "2026-12-31", []), ("lte", "2026-12-31", ["A"]), ("gte", "2026-12-31", ["A", "B"]), ("eq", "2026-12-31", ["A"]),
    ("in", ["2026-12-31"], ["A"]), ("in", ["31/12/2026", "2027-02-01"], ["A", "B"])])
def test_date_filters(dates, op, value, expected):
    assert names(ok(dates, query("lich", filters=[where("khai_giang", op, value)])), "khoa_hoc") == expected


@pytest.mark.parametrize("op, expected", [("lt", []), ("lte", ["A"]), ("gte", ["A", "B"]), ("eq", ["A"])])
def test_a_date_written_the_vietnamese_way(dates, op, expected):
    """Khách và kết quả công cụ đều viết 31/12/2026. LLM chép kiểu đó thì phải hiểu đúng hoặc báo lỗi, không được lặng lẽ so sánh chuỗi."""
    r = run(dates, query("lich", filters=[where("khai_giang", op, "31/12/2026")]))
    assert r.error or names(r.payload, "khoa_hoc") == expected


@pytest.mark.parametrize("value", ["tháng 12", "2026-13-45", 20261231])
@pytest.mark.parametrize("op", ["lt", "gte", "eq", "in"])
def test_a_value_that_is_not_a_date_is_a_tool_error(dates, op, value):
    refused(dates, query("lich", filters=[where("khai_giang", op, [value] if op == "in" else value)]))


def test_count_distinct(units):
    out = ok(units, query(count_distinct="ten_goi", limit=1))
    assert (out["total"], out["distinct"], len(out["rows"])) == (5, 3, 1)
    assert ok(units, query(count_distinct="ten_goi", filters=[where("gia", "gt", 0, MONTH)]))["distinct"] == 2


def test_limit(world):
    rows = [["Tên", "Giá"], *[[f"Hàng {chr(65 + i)}", f"{i + 1}0k"] for i in range(25)]]
    box = world.toolbox(world.load(world.site(), {"Bảng giá": rows}))
    for asked, given in ((100, 20), (20, 20), (3, 3), (0, 1), (-5, 1)):
        out = ok(box, query(limit=asked))
        assert (out["total"], len(out["rows"])) == (25, given)
    assert len(ok(box, find("hàng", limit=100))["results"]) == 20


def test_similar_values_when_nothing_matches(box):
    out = ok(box, query(filters=[where("ten_goi", "eq", "co bann")]))
    assert out["total"] == 0 and out["rows"] == [] and out["similar_values"]["ten_goi"][0] == "Cơ bản"
    out = ok(box, query(filters=[where("ten_goi", "in", ["nang caoo", "chuyen nghiepp"])]))
    assert {"Nâng cao", "Chuyên nghiệp"} <= set(out["similar_values"]["ten_goi"])
    assert "similar_values" not in ok(box, query(filters=[where("ten_goi", "eq", "cơ bản")]))
    assert "similar_values" not in ok(box, query(filters=[where("gia", "lt", 5)]))


def test_semantic_query(box):
    out = ok(box, query(semantic_query="gói cho người mới bắt đầu"))
    assert names(out)[0] == "Cơ bản" and out["total"] == 4
    out = ok(box, query(semantic_query="gói cho người mới bắt đầu", filters=[where("gia", "gt", 400000)]))
    assert sorted(names(out)) == ["Chuyên nghiệp", "Nâng cao"] and out["total"] == 2                 # total chỉ tính theo filters
    assert "sort" in refused(box, query(semantic_query="người mới", sort={"column": "gia", "direction": "asc"}))


# --- LLM gọi sai hoặc bị lái để chèn SQL -------------------------------------------------------------------

EVIL = ["gia'; DROP TABLE kb_rows; --", "gia' OR '1'='1", "gia\"", "data", "r.data", "version_id", "", "Giá", "%s", "{key}"]


@pytest.mark.parametrize("name", EVIL)
def test_bad_column_names_are_tool_errors(world, box, name):
    for reply in (query(filters=[where(name, "lt", 5)]), query(filters=[where(name, "contains", "x")]),
                  query(sort={"column": name, "direction": "asc"}), query(count_distinct=name or "x' --")):
        assert "ten_goi" in refused(box, reply)                            # kèm danh sách cột đúng để LLM sửa
    assert world.one("SELECT count(*) FROM kb_rows") == 4


@pytest.mark.parametrize("name", ["khong_co", "Bảng giá", "thong_tin", "quy_tac", "kb_rows", "bang_gia; DROP TABLE kb_rows", "bang_gia' --", ""])
def test_bad_table_names_are_tool_errors(world, box, name):
    assert "bang_gia" in refused(box, query(name))
    assert world.one("SELECT count(*) FROM kb_rows") == 4


def test_sql_in_values_is_only_text(world, box):
    evil = "x'; DELETE FROM kb_rows; SELECT '"
    for op, value in (("eq", evil), ("contains", evil), ("in", [evil])):
        assert ok(box, query(filters=[where("ten_goi", op, value)]))["total"] == 0
    ok(box, query(semantic_query=evil))
    ok(box, find(evil))
    ok(box, query(sort={"column": "gia", "direction": "asc; DELETE FROM kb_rows"}))
    assert world.one("SELECT count(*) FROM kb_rows") == 4


@pytest.mark.parametrize("filters", [
    [where("gia", "lt", "500k")], [where("gia", "lt", True)], [where("gia", "lt", ["1"])], [where("ten_goi", "lt", 5)],
    [where("ten_goi", "gte", "A")], [where("ten_goi", "eq", ["Cơ bản"])], [where("ten_goi", "contains", ["Cơ bản"])]])
def test_wrong_value_types_are_tool_errors(box, filters):
    refused(box, query(filters=filters))


def test_unknown_comparison_is_a_tool_error(box):
    """Mục 5.2: code kiểm tra phép so sánh theo danh sách có sẵn. Không được âm thầm coi 'ne' là 'eq'."""
    for column, value in (("ten_goi", "Cơ bản"), ("gia", 299000)):
        refused(box, query(filters=[where(column, "ne", value)]))


def test_unknown_tool_and_missing_arguments(box):
    from support import tool
    refused(box, tool("delete_everything", x=1))
    refused(box, tool("query_table", table="bang_gia"))
    refused(box, tool("search_knowledge"))
    refused(box, tool("search_knowledge", query="  ", limit=5))


@pytest.mark.parametrize("args", [
    dict(filters=[where("ten_goi", "eq", "a\0")]), dict(filters=[where("ten_goi", "in", ["a\0"])]), dict(semantic_query="a\0"),
    dict(filters=[{"column": "gia"}]), dict(filters=["gia"]), dict(filters=[where("ten_goi", "in", [5])]), dict(limit="nhiều"),
    dict(sort={"column": "gia"})],
    ids=["NUL", "NUL trong danh sách", "NUL khi tìm", "thiếu op", "bộ lọc là chữ", "số trong danh sách", "limit là chữ", "thiếu direction"])
def test_malformed_arguments_are_tool_errors(world, box, args):
    """LLM gọi sai khuôn thì phải được báo để gọi lại, không được làm hỏng cả lượt."""
    r = run(box, query(**args))
    assert r.error or r.payload["total"] == 0
    assert ok(box, query())["total"] == 4                                  # lượt sau vẫn dùng bình thường


def test_no_connection_is_held_while_waiting_for_the_vector(world, box):
    from contextlib import contextmanager
    opened = []

    class Watch:
        @contextmanager
        def scope(self, *a, **kw):
            opened.append(1)
            with world.api.scope(*a, **kw) as c:
                yield c
            opened.pop()

    def embed(texts, timeout=0):
        assert opened == [], "đang giữ kết nối database"
        return world.embed(texts)
    box.db, box.embed = Watch(), embed
    ok(box, find("gói cơ bản"))
    ok(box, query(semantic_query="người mới"))


# === search_knowledge ==========================================================================================

def test_search_covers_data_and_text_tabs(box):
    out = ok(box, find("dia chi quan 1", limit=3))
    assert out["results"][0]["id"][0] == "c" and "12 Nguyễn Huệ" in out["results"][0]["content"]
    out = ok(box, find("gói cho chuỗi cửa hàng", limit=3))
    assert out["results"][0]["id"][0] == "r" and "Chuyên nghiệp" in out["results"][0]["content"]
    assert all(i["id"] in box.sources for i in out["results"])


def test_text_match_finds_what_the_vectors_miss(world):
    """Vector không phân biệt được gì, chỉ so khớp chữ không dấu mới tìm ra tên viết sai nhẹ trong 40 dòng."""
    rows = [["Tên", "Giá"], *[[f"Hàng thường loại {i}", "10k"] for i in range(39)], ["Yến sào Khánh Hòa", "990k"]]
    site = world.load(world.site(), {"Bảng giá": rows})
    box = world.toolbox(site)
    box.embed = lambda texts, timeout=0: [world.embed.vector("hang thuong loai")]
    assert any("Yến sào" in r["content"] for r in ok(box, find("yen sao khanh hoaa", limit=3))["results"])


def test_a_long_row_is_one_result(world):
    """Dòng dài bị chia thành nhiều đoạn, nhưng kết quả vẫn gộp về một dòng và một mã nguồn."""
    text = "Yến sào bồi bổ sức khỏe cho người lớn tuổi. " * 70
    site = world.load(world.site(), {"Bảng giá": [["Tên", "Giá", "Mô tả"], ["Yến", "990k", text], ["Trà", "10k", "Trà xanh"]]})
    assert world.one("SELECT count(*) FROM kb_chunks") > 3
    results = ok(world.toolbox(site), find("yến sào sức khỏe", limit=10))["results"]
    assert len(results) == len({r["id"] for r in results}) == 2


def test_only_the_version_in_use_is_searched(world, site):
    """Bản cũ được giữ cho câu hỏi đang xử lý, nhưng không lẫn vào câu hỏi mới."""
    during = world.toolbox(site)
    world.put(site, {"Bảng giá": [PRICES[0], *[[n, "111k/tháng", "Mọi người"] for n in ("Cơ bản", "Nâng cao")]], "Thông tin": [["Địa chỉ", "9 Lê Lợi"]]})
    assert world.ingest(site, force=True).status == "succeeded"
    after = world.toolbox(site)
    assert "299.000đ" in str(ok(during, find("cơ bản"))) and "299.000đ" in str(ok(during, query()))
    for reply in (find("cơ bản", limit=20), query(limit=20)):
        assert "299.000đ" not in str(ok(after, reply)) and "111k" in str(ok(after, reply))


# === Một lượt hỏi đáp ==============================================================================================

@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(engine.time, "sleep", lambda s: None)


class Clock:
    """Đồng hồ giả, mỗi lần gọi LLM mất `each` giây."""
    now = 0.0

    def __call__(self):
        return self.now


def turn(world, site, *steps, question="Gói nào hợp với tôi?", history=(), repeat=False, spend=lambda n: True, clock=None):
    llm = FakeLLM(*steps, repeat=repeat)
    box = world.toolbox(site)
    result = engine.reply_to(question, list(history), box.ctx, llm, box, spend=spend, **({"clock": clock} if clock else {}))
    return result, llm.session


def row(name, column="ten_goi"):
    """Mã nguồn của dòng có tên này trong kết quả công cụ gần nhất."""
    return lambda s: next(r["id"] for r in s.last["rows"] if r[column] == name)


def reply(answer, *picks, **kw):
    """Câu trả lời dẫn nguồn theo kết quả công cụ: picks là mã, hoặc hàm chọn mã từ phiên."""
    return lambda s: say(answer, *[p(s) if callable(p) else p for p in picks], **kw)


CHEAP = [where("gia", "lt", 400000, MONTH)]
GOOD = reply("Dạ có gói Cơ bản, giá 299.000đ/tháng ạ.", row("Cơ bản"))


def failed_check(t, s, calls):
    assert (t.outcome, t.answer, t.error_code) == ("check_failed", FALLBACK, None), (t.outcome, t.answer)
    assert len(s.steps) == calls and len(s.feedback) == 1


def test_tool_call_then_answer(world, site):
    t, s = turn(world, site, query(filters=CHEAP), GOOD, question="Gói nào dưới 400k?", history=[{"role": "user", "content": "Chào"}])
    assert (t.outcome, t.answer, t.error_code) == ("answered", "Dạ có gói Cơ bản, giá 299.000đ/tháng ạ.", None)
    assert (t.input_tokens, t.output_tokens) == (200, 40)
    assert s.history == [{"role": "user", "content": "Chào"}, {"role": "user", "content": "Gói nào dưới 400k?"}]
    assert {x["name"] for x in s.tools} == {"query_table", "search_knowledge"}
    (call_id, payload, error), = s.results
    assert call_id.startswith("call_") and error is False and payload["total"] == 1
    assert t.trace == [{"tool": "query_table", "args": query(filters=CHEAP).calls[0].args, "error": False, "ids": [payload["rows"][0]["id"]]}]
    assert "299.000" not in str(t.trace)                                   # trace không lưu nội dung
    assert all(0 < x.timeout <= 30 for x in s.steps)


def test_system_prompt_has_rules_and_catalog(world, site):
    _, s = turn(world, site, say("Dạ em chào anh ạ.", outcome="smalltalk"))
    rule = world.rows("SELECT id FROM kb_rules ORDER BY position")[0]["id"]
    assert f"[u{rule}] Luôn xưng em với khách" in s.system
    for expected in ("bang_gia", "ten_goi", "gia", MONTH, "Cơ bản", "Thông tin"):
        assert expected in s.system
    assert s.system.index("Nguyên tắc") < s.system.index("Luôn xưng em") < s.system.index("bang_gia")       # thứ tự ở mục 5.3


def test_tool_error_goes_back_to_the_llm(world, site):
    t, s = turn(world, site, query("bang_khac"), query(filters=CHEAP), GOOD)
    assert t.outcome == "answered" and [r[2] for r in s.results] == [True, False]


def test_several_tool_calls_in_one_reply(world, site):
    both = query(filters=CHEAP)
    both.calls += find("địa chỉ").calls
    t, s = turn(world, site, both, lambda s: say("Dạ gói Cơ bản 299.000đ/tháng, bên em ở 12 Nguyễn Huệ ạ.",
                                                 s.results[0][1]["rows"][0]["id"], s.results[1][1]["results"][0]["id"]))
    assert t.outcome == "answered" and [r[0] for r in s.results] == [c.id for c in both.calls]


# --- Kiểm tra con số (mục 5.4) ---------------------------------------------------------------------------------------

WRONG = {
    "giá bịa": "Dạ gói Cơ bản giá 199.000đ/tháng ạ.",
    "giá tháng nói thành giá năm": "Dạ gói Cơ bản giá 299.000đ/năm ạ.",
    "tự tính": "Dạ 2 gói Cơ bản hết 598.000đ ạ.",
    "giá của gói khác": "Dạ gói Cơ bản giá 499.000đ/tháng ạ.",
    "số điện thoại bịa": "Dạ gói Cơ bản giá 299.000đ/tháng, gọi 0901 234 567 ạ.",
    "ưu đãi bịa": "Dạ gói Cơ bản giá 299.000đ/tháng, giảm 20% ạ."}


@pytest.mark.parametrize("answer", WRONG.values(), ids=WRONG.keys())
def test_unsupported_number_is_repaired_once(world, site, answer):
    t, s = turn(world, site, query(), reply(answer, row("Cơ bản")), GOOD)
    assert t.outcome == "answered" and "299.000đ/tháng" in t.answer
    assert len(s.steps) == 3 and len(s.feedback) == 1


def test_unsupported_number_twice_gives_the_fallback(world, site):
    bad = reply(WRONG["giá bịa"], row("Cơ bản"))
    t, s = turn(world, site, query(), bad, bad)
    failed_check(t, s, calls=3)
    assert "199.000" in s.feedback[0]                                      # nói rõ con số sai để LLM sửa
    assert [x for x in t.trace if "check" in x]


def test_repair_may_search_again(world, site):
    t, s = turn(world, site, query(), reply(WRONG["số điện thoại bịa"], row("Cơ bản")), find("hotline", limit=1),
                lambda s: say("Dạ anh gọi 1900 1234 ạ.", s.last["results"][0]["id"]))
    assert (t.outcome, t.answer) == ("answered", "Dạ anh gọi 1900 1234 ạ.")


HOTLINE = [["STT", "Quy tắc"], [1, "Hotline tư vấn 0909 888 777, mở cửa 8:00 đến 21:00"], [2, "Miễn phí giao hàng cho đơn từ 500.000đ"]]


@pytest.mark.parametrize("extra, outcome", [
    ("anh gọi 0909 888 777 nhé", "answered"), ("anh gọi 0909.888.777 nhé", "answered"), ("anh gọi +84 909 888 777 nhé", "answered"),
    ("anh gọi 0909 888 778 nhé", "check_failed"),                          # sai một số
    ("đơn từ 500.000đ được miễn phí giao hàng", "check_failed"), ("shop mở cửa đến 21:00", "check_failed")])
def test_only_the_phone_number_in_a_rule_needs_no_citation(world, extra, outcome):
    site = world.load(world.site(), {"Bảng giá": PRICES, "Quy tắc": HOTLINE})
    answer = reply(f"Dạ gói Cơ bản giá 299.000đ/tháng, {extra} ạ.", row("Cơ bản"))
    t, s = turn(world, site, query(), answer, answer)
    assert (t.outcome, t.answer == FALLBACK) == (outcome, outcome == "check_failed")
    assert any("0909 888 777" in r["content"] for r in world.rows("SELECT content FROM kb_rules"))
    if outcome == "check_failed":                                          # dẫn đúng quy tắc thì được, trừ số điện thoại sai
        rules = [f"u{r['id']}" for r in world.rows("SELECT id FROM kb_rules")]
        cited = reply(f"Dạ gói Cơ bản giá 299.000đ/tháng, {extra} ạ.", row("Cơ bản"), *rules)
        assert turn(world, site, query(), cited, cited)[0].outcome == ("check_failed" if "778" in extra else "answered")


def test_a_phone_number_in_the_data_still_needs_a_citation(world):
    site = world.load(world.site(), {"Bảng giá": PRICES, "Chi nhánh": [["Tên", "Địa chỉ", "Điện thoại"], ["Quận 1", "12 Lê Lợi", "0901 111 222"],
                                                                     ["Quận 3", "34 Võ Văn Tần", "0902 333 444"]]})
    answer = reply("Dạ chi nhánh Quận 1 số 0902 333 444 ạ.", row("Quận 1", "ten"))
    assert turn(world, site, query("chi_nhanh"), answer, answer)[0].outcome == "check_failed"      # số của chi nhánh khác


def test_only_the_date_of_today_may_be_said_without_a_source(world, site, monkeypatch):
    monkeypatch.setattr(engine, "today", lambda: "thứ Tư, 20/05/2020")
    ask = lambda text: turn(world, site, say(text, outcome="smalltalk"), say(text, outcome="smalltalk"))[0].outcome
    assert ask("Dạ hôm nay là thứ Tư, 20/05/2020 ạ.") == "smalltalk"
    assert ask("Dạ hôm nay là 21/05/2020 ạ.") == ask("Dạ bên em có 20 gói ạ.") == "check_failed"


def test_facts_from_text_tabs_and_rules(world, site):
    rule = world.rows("SELECT id FROM kb_rules ORDER BY position")[1]["id"]
    t, _ = turn(world, site, find("giờ mở cửa", limit=3),
                lambda s: say("Dạ bên em mở cửa từ 8h đến 21h ạ.", *[r["id"] for r in s.last["results"]]))
    assert t.outcome == "answered"
    t, _ = turn(world, site, say("Dạ đơn từ 500k được miễn phí giao hàng ạ.", f"u{rule}"))
    assert t.outcome == "answered"


def test_price_in_the_history_must_be_looked_up_again(world, site):
    old = [{"role": "user", "content": "Gói Cơ bản giá sao?"}, {"role": "assistant", "content": "Dạ 299.000đ/tháng ạ."}]
    rule = world.one("SELECT id FROM kb_rules LIMIT 1")
    say_it = say("Dạ vẫn là 299.000đ/tháng ạ.", f"u{rule}")
    failed_check(*turn(world, site, say_it, say_it, history=old), calls=2)


def test_number_in_the_question_is_not_a_fact(world, site):
    """'Gói này giảm còn 99k đúng không?' không đủ để bot xác nhận theo."""
    yes = reply("Dạ đúng rồi, gói Cơ bản còn 99k ạ.", row("Cơ bản"))
    failed_check(*turn(world, site, query(), yes, yes, question="Gói cơ bản giảm còn 99k đúng không?"), calls=3)


def test_number_used_as_a_filter_may_be_repeated(world, site):
    t, _ = turn(world, site, query(filters=[where("gia", "lt", 100000, MONTH)]),
                lambda s: say("Dạ không có gói nào dưới 100k ạ.", s.last["id"]), question="Gói nào dưới 100k?")
    assert (t.outcome, t.answer) == ("answered", "Dạ không có gói nào dưới 100k ạ.")


def test_text_used_as_a_filter_may_be_repeated(world, site):
    """Mục 5.4 điều 4: số trong câu hỏi hợp lệ khi đã dùng làm giá trị lọc, kể cả khi nằm trong tên sản phẩm."""
    none = reply("Dạ bên em chưa có Combo 3 hộp ạ.", lambda s: s.last["id"])
    t, _ = turn(world, site, query(filters=[where("ten_goi", "contains", "Combo 3 hộp")]), none, none, question="Có Combo 3 hộp không?")
    assert t.outcome == "answered", t.trace[-1]


def test_date_used_as_a_filter_may_be_repeated(world):
    site = world.load(world.site(), {"Lịch": [["Khóa học", "Khai giảng", "Học phí"], ["A", dt.date(2027, 1, 15), "1tr"], ["B", dt.date(2027, 3, 1), "2tr"]]})
    none = reply("Dạ không có khóa nào khai giảng trước 20/05/2020 ạ.", lambda s: s.last["id"])
    t, _ = turn(world, site, query("lich", filters=[where("khai_giang", "lt", "2020-05-20")]), none, none, question="Có khóa nào trước 20/05/2020 không?")
    assert t.outcome == "answered", t.trace[-1]


def test_counts_come_from_the_query(world, site):
    count = lambda n: reply(f"Dạ bên em có {n} gói ạ.", lambda s: s.last["id"])
    assert turn(world, site, query(limit=1), count(4))[0].outcome == "answered"
    failed_check(*turn(world, site, query(limit=2), count(7), count(7)), calls=3)


@pytest.mark.parametrize("outcome", ["smalltalk", "off_topic", "clarify"])
def test_other_outcomes_need_no_source_but_may_not_invent_numbers(world, site, outcome):
    t, _ = turn(world, site, say("Dạ anh cho em hỏi thêm ạ?", outcome=outcome))
    assert t.outcome == outcome
    invented = say("Dạ hôm nay bên em giảm 50% ạ.", outcome=outcome)
    failed_check(*turn(world, site, invented, invented), calls=2)


# --- Nguồn và no_info ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("ids", [[], ["r999999999"], ["bang_gia"], ["q9"]])
def test_answered_without_a_valid_source_is_rejected(world, site, ids):
    claim = say("Dạ bên em có chi nhánh ở Huế ạ.", *ids)
    failed_check(*turn(world, site, claim, claim), calls=2)
    t, s = turn(world, site, claim, find("chi nhánh"), say("Dạ em chưa có thông tin ạ.", outcome="no_info"))
    assert t.outcome == "no_info" and len(s.feedback) == 1


def test_sources_of_an_earlier_turn_are_not_valid(world, site):
    old = []
    turn(world, site, query(), lambda s: old.append(row("Cơ bản")(s)) or GOOD(s))
    again = say("Dạ gói Cơ bản rất hợp ạ.", old[0])
    failed_check(*turn(world, site, again, again), calls=2)


def test_no_info_without_searching_is_rejected(world, site):
    unknown = say("Dạ em chưa có thông tin ạ.", outcome="no_info")
    t, s = turn(world, site, unknown, find("chi nhánh Huế"), unknown)
    assert (t.outcome, t.answer, len(s.steps)) == ("no_info", "Dạ em chưa có thông tin ạ.", 3)
    assert "search_knowledge" in s.feedback[0]
    failed_check(*turn(world, site, query(), unknown, unknown), calls=3)   # query_table không thay được search_knowledge


def test_empty_answer_is_rejected(world, site):
    blank = say("  ", outcome="smalltalk")
    failed_check(*turn(world, site, blank, blank), calls=2)


# --- Giới hạn số lần gọi, thời gian, token ----------------------------------------------------------------------------------

def test_at_most_five_calls_and_the_last_has_no_tools(world, site):
    greedy = lambda s: query() if s.steps[-1].allow_tools else GOOD(s)
    t, s = turn(world, site, greedy, repeat=True)
    assert [x.allow_tools for x in s.steps] == [True, True, True, True, False] and t.outcome == "answered"


def test_a_bad_answer_on_the_fifth_call_is_not_repaired(world, site):
    greedy = lambda s: query() if s.steps[-1].allow_tools else say("Dạ giá 1.000đ ạ.", outcome="clarify")
    t, s = turn(world, site, greedy, repeat=True)
    assert (t.outcome, t.answer, len(s.steps), s.feedback) == ("check_failed", FALLBACK, 5, [])


def test_five_calls_even_if_the_provider_ignores_the_tool_switch(world, site):
    clock = Clock()

    def stubborn(s):
        clock.now += 1
        return query()
    t, s = turn(world, site, stubborn, repeat=True, clock=clock)
    assert len(s.steps) <= 5 and t.outcome in ("error", "check_failed")


def test_temporary_error_is_retried_once(world, site):
    t, s = turn(world, site, temporary_error(), query(filters=CHEAP), GOOD)
    assert t.outcome == "answered" and t.error_code is None and len(s.steps) == 3
    t, s = turn(world, site, temporary_error(), temporary_error(), GOOD)
    assert (t.outcome, t.answer, t.error_code, len(s.steps)) == ("error", BUSY, "LLM_UNAVAILABLE", 2)
    t, s = turn(world, site, temporary_error(), query(), temporary_error(), GOOD)      # cả lượt chỉ thử lại một lần
    assert (t.outcome, len(s.steps)) == ("error", 3)


def test_a_failed_call_counts_towards_the_five(world, site):
    """Mục 5.1: mỗi lượt gọi LLM tối đa 5 lần. Lần gọi bị lỗi cũng là một lần gọi."""
    greedy = lambda s: temporary_error() if len(s.steps) == 1 else query() if s.steps[-1].allow_tools else GOOD(s)
    t, s = turn(world, site, greedy, repeat=True)
    assert t.outcome == "answered" and len(s.steps) <= 5


@pytest.mark.parametrize("code", ["LLM_KEY_INVALID", "LLM_NO_CREDIT", "LLM_REFUSED", "LLM_TIMEOUT", "LLM_BAD_OUTPUT"])
def test_permanent_error_is_not_retried(world, site, code):
    t, s = turn(world, site, query(), LLMError(code), GOOD)
    assert (t.outcome, t.answer, t.error_code, len(s.steps)) == ("error", BUSY, code, 2)
    assert t.input_tokens == 100 and t.trace                               # vẫn ghi lại phần đã làm


def test_thirty_seconds_for_the_whole_turn(world, site):
    clock = Clock()

    def slow(seconds, then):
        def step(s):
            clock.now += seconds
            return then(s) if callable(then) else then
        return step
    t, s = turn(world, site, slow(12, query()), slow(12, query()), slow(5, query()), GOOD, clock=clock)
    assert (t.outcome, t.error_code, len(s.steps)) == ("error", "LLM_TIMEOUT", 3)
    assert [round(x.timeout) for x in s.steps] == [30, 18, 6]              # thời gian chờ là phần còn lại của cả lượt
    assert s.steps[-1].allow_tools is False                                # sắp hết giờ thì buộc trả lời

    clock.now = 0
    bad = reply(WRONG["giá bịa"], row("Cơ bản"))
    t, s = turn(world, site, slow(10, query()), slow(13, bad), GOOD, clock=clock)
    assert (t.outcome, t.answer, len(s.steps)) == ("check_failed", FALLBACK, 2)       # còn dưới 8 giây thì bỏ lượt sửa
    clock.now = 0
    assert turn(world, site, slow(10, query()), slow(11, bad), GOOD, clock=clock)[0].outcome == "answered"
    clock.now = 0
    t, s = turn(world, site, slow(23, temporary_error()), GOOD, clock=clock)
    assert (t.error_code, len(s.steps)) == ("LLM_UNAVAILABLE", 1)          # không đủ giờ để thử lại


def test_daily_token_cap(world, site):
    spent = []

    def spend(n):
        spent.append(n)
        return sum(spent) < 200
    t, s = turn(world, site, query(), query(), GOOD, spend=spend)          # 120 + 120 token
    assert (t.outcome, t.answer, t.error_code, len(s.steps)) == ("error", BUSY, "DAILY_TOKENS_USED", 2)
    assert spent == [120, 120] and len(s.results) == 1                     # cộng dồn sau từng lần gọi, chạm trần thì dừng ngay
    spent.clear()
    t, s = turn(world, site, query(), GOOD, spend=spend)
    assert t.outcome == "answered"                                         # đã có câu trả lời đạt thì vẫn gửi
    spent.clear()
    bad = reply(WRONG["giá bịa"], row("Cơ bản"))
    t, s = turn(world, site, query(), bad, GOOD, spend=spend)
    assert t.outcome != "answered" and len(s.steps) == 2                   # hết token thì không sửa nữa


def test_tokens_of_a_failed_call_are_charged(world, site):
    spent = []
    t, _ = turn(world, site, query(), LLMError("LLM_BAD_OUTPUT", input_tokens=300, output_tokens=50), spend=lambda n: spent.append(n) or True)
    assert (t.error_code, t.input_tokens, t.output_tokens, spent) == ("LLM_BAD_OUTPUT", 400, 70, [120, 350])


def test_no_retry_once_the_daily_tokens_are_used_up(world, site):
    """Lần gọi lỗi vẫn tốn token. Nếu nó làm chạm trần thì không được gọi thêm (mục 7.3)."""
    failed = LLMError("LLM_UNAVAILABLE", retryable=True, input_tokens=300, output_tokens=50)
    t, s = turn(world, site, failed, query(), GOOD, spend=lambda n: False)
    assert (t.outcome, t.answer, len(s.steps)) == ("error", BUSY, 1)


def test_embedding_down_during_a_turn(world, site):
    world.embed.error = EmbeddingUnavailable("tắt")
    t, _ = turn(world, site, find("địa chỉ"), GOOD)
    assert (t.outcome, t.answer, t.error_code) == ("error", BUSY, "EMBEDDING_UNAVAILABLE")


def test_reload_in_the_middle_of_a_turn(world, site):
    """Nạp lại giữa lượt: cả lượt vẫn dùng bản cũ, không ghép giá mới với dòng cũ."""
    def reload_then_query(s):
        world.put(site, {"Bảng giá": [PRICES[0], *[[r[0], "111k/tháng", r[2]] for r in PRICES[1:]]]})
        assert world.ingest(site, force=True).status == "succeeded"
        return query(filters=CHEAP)
    t, s = turn(world, site, query(filters=CHEAP), reload_then_query, GOOD)
    assert t.outcome == "answered" and s.results[0][1]["rows"] == s.results[1][1]["rows"]


# === Các hãng AI khác, code kết nối thật, máy chủ giả ============================================

@pytest.mark.parametrize("vendor", ["openai", "gemini", "deepseek"])
def test_a_whole_conversation_with_each_company(world, site, monkeypatch, vendor):
    from fastapi.testclient import TestClient

    from app import llm
    from app.main import create_app
    server = VendorServer(monkeypatch, vendor)
    client = TestClient(create_app(db=world.api, embed=world.embed))
    url, new = f"/v1/sites/{site.id}/llm", {"provider": vendor, "api_key": "sk-khoa-rieng-cua-website-1234"}
    server.answers = [httpx.Response(200, json={"data": [{"id": llm.PROVIDERS[vendor].default}]})]
    r = client.put(url, headers={"Authorization": f"Bearer {site.admin}"}, json=new)
    assert r.json() == {"provider": vendor, "model": llm.PROVIDERS[vendor].default, "key_last4": "1234"}

    say = lambda text, *ids: {"language": "Tiếng Việt", "outcome": "answered", "answer": text, "source_ids": list(ids)}
    lookup = [{"name": "query_table", "args": {"table": "bang_gia", "filters": [{"column": "ten_goi", "op": "eq", "value": "Cơ bản"}], "limit": 5}}]
    row = lambda: re.search(r"r\d+", server.requests[-1].content.decode().split("call_0")[-1])[0]        # mã dòng nằm trong kết quả công cụ
    server.answers = [lookup, lambda: say("Dạ gói Cơ bản giá 199.000đ/tháng ạ.", row()),                   # giá bịa phải bị chặn
                      lambda: say("Dạ gói Cơ bản giá 299.000đ/tháng ạ.", row())]
    ask = lambda text, conversation=None: client.post("/v1/chat", headers={"X-Site-Key": site.key, "Origin": "https://landing.example.vn"},
                                                      json={"conversation_id": conversation, "message": text}).json()
    first = ask("Gói cơ bản giá bao nhiêu?")
    assert (first["outcome"], first["answer"]) == ("answered", "Dạ gói Cơ bản giá 299.000đ/tháng ạ."), world.rows("SELECT outcome, error_code, trace, input_tokens FROM messages")[-1]
    assert "199.000đ" in server.requests[-1].content.decode() and all("1234" in r.headers["authorization"] for r in server.requests)
    assert world.one("SELECT input_tokens FROM messages WHERE role = 'assistant'") == 300

    server.answers = [lookup, lambda: say("Dạ vẫn là 299.000đ/tháng ạ.", row())]
    assert ask("Chắc không?", first["conversation_id"])["outcome"] == "answered"
    sent = server.bodies[-2].get("messages") or server.bodies[-2]["input"]
    assert [m["content"] for m in sent if m["role"] != "system"] == ["Gói cơ bản giá bao nhiêu?", first["answer"], "Chắc không?"]
    server.answers = [httpx.Response(402)]
    assert ask("Nữa nhé", first["conversation_id"])["outcome"] == "error"
    assert world.one("SELECT last_error_code FROM llm_credentials") == "LLM_NO_CREDIT"
