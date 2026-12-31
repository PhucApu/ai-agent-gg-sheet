"""Đồ giả dùng trong kiểm thử tích hợp: embedding, LLM, Google Sheet và các thao tác lên database thử."""
import functools
import json
import math
import uuid
import zlib
from types import SimpleNamespace

import httpx

from app import security, worker
from app.chat.context import load_context
from app.chat.tools import Toolbox
from app.ingest.sheet import IngestError, parse
from app.llm.base import LLMError, Reply, ToolCall
from app.text import plain

DIMS = 1024
LLM_KEY = "sk-test-THIS-IS-A-SECRET-KEY-x7Qa"
ORIGIN = "https://landing.example.vn"
FALLBACK, BUSY = "FALLBACK: chưa có thông tin.", "BUSY: hệ thống đang bận."


class FakeEmbed:
    """Túi từ băm vào 1024 chiều: cùng chữ thì cùng vector, càng nhiều từ chung càng gần nhau."""

    def __init__(self):
        self.batches: list[list[str]] = []
        self.error: Exception | None = None

    def __call__(self, texts, timeout=120):
        if self.error:
            raise self.error
        self.batches.append(list(texts))
        return [self.vector(t) for t in texts]

    @property
    def texts(self) -> list[str]:
        return [t for b in self.batches for t in b]

    @staticmethod
    def vector(text: str) -> str:
        v = [0.0] * DIMS
        for word in plain(text).replace(".", " ").replace(":", " ").split() or ["?"]:
            v[zlib.crc32(word.encode()) % DIMS] += 1
        size = math.sqrt(sum(x * x for x in v))
        return "[" + ",".join(f"{x / size:.6g}" for x in v) + "]"


# --- LLM giả --------------------------------------------------------------------

def tool(name: str, tokens=(100, 20), **args) -> Reply:
    return Reply(calls=[ToolCall(f"call_{uuid.uuid4().hex[:8]}", name, args)], input_tokens=tokens[0], output_tokens=tokens[1])


def find(text: str, limit=5, **kw) -> Reply:
    return tool("search_knowledge", query=text, limit=limit, **kw)


def query(table="bang_gia", filters=(), semantic_query=None, sort=None, count_distinct=None, limit=10, **kw) -> Reply:
    return tool("query_table", table=table, filters=list(filters), semantic_query=semantic_query, sort=sort,
                count_distinct=count_distinct, limit=limit, **kw)


def say(answer: str, *ids: str, outcome="answered", tokens=(100, 20)) -> Reply:
    return Reply(answer={"outcome": outcome, "answer": answer, "source_ids": list(ids)},
                 input_tokens=tokens[0], output_tokens=tokens[1])


class FakeLLM:
    """Chạy theo kịch bản. Mỗi bước là Reply, một lỗi, hoặc hàm nhận phiên hiện tại và trả về Reply.

    repeat: dùng mãi bước cuối thay vì báo lỗi khi hết kịch bản.
    """

    def __init__(self, *steps, repeat=False):
        self.steps, self.repeat = list(steps), repeat
        self.check_error: Exception | None = None
        self.made: list[tuple] = []                 # (provider, api_key, model) mỗi lần được tạo
        self.checked = 0
        self.sessions: list["FakeSession"] = []

    def script(self, *steps, repeat=False):
        self.steps, self.repeat = list(steps), repeat
        return self

    def make(self, provider, api_key, model=None):
        self.made.append((provider, api_key, model))
        return self

    def check(self):
        self.checked += 1
        if self.check_error:
            raise self.check_error

    def start(self, system, tools, answer_schema, history):
        self.sessions.append(FakeSession(self, system, tools, answer_schema, history))
        return self.sessions[-1]

    @property
    def session(self) -> "FakeSession":
        return self.sessions[-1]


class FakeSession:
    def __init__(self, llm: FakeLLM, system, tools, schema, history):
        self.llm, self.system, self.tools, self.schema, self.history = llm, system, tools, schema, history
        self.steps: list[SimpleNamespace] = []      # allow_tools, timeout của từng lần gọi
        self.results: list[tuple[str, dict, bool]] = []
        self.feedback: list[str] = []

    @property
    def last(self) -> dict:
        return self.results[-1][1]

    def step(self, allow_tools, timeout):
        self.steps.append(SimpleNamespace(allow_tools=allow_tools, timeout=timeout))
        if not self.llm.steps:
            raise AssertionError(f"LLM bị gọi thêm ngoài kịch bản, lần thứ {len(self.steps)}")
        s = self.llm.steps[0] if self.llm.repeat and len(self.llm.steps) == 1 else self.llm.steps.pop(0)
        if callable(s):
            s = s(self)
        if isinstance(s, Exception):
            raise s
        return s

    def add_tool_results(self, results):
        self.results += [(i, json.loads(text), error) for i, text, error in results]

    def add_feedback(self, text):
        self.feedback.append(text)


def temporary_error():
    return LLMError("LLM_UNAVAILABLE", retryable=True)


# --- Máy chủ giả của OpenAI, Gemini, DeepSeek -----------------------------------------

class VendorServer:
    """Trả lời lần lượt theo danh sách, đúng dạng dữ liệu trong tài liệu của từng hãng. Ghi lại mọi yêu cầu.

    Mỗi câu trả lời là: dict (trả lời khách), list (gọi công cụ), str (chữ thô), Exception, httpx.Response hoặc hàm trả về các loại đó.
    """

    def __init__(self, monkeypatch, provider: str, *answers):
        from app.llm import others
        self.provider, self.answers, self.requests = provider, list(answers), []
        monkeypatch.setattr(others.httpx, "Client", functools.partial(httpx.Client, transport=httpx.MockTransport(self._reply)))

    def _reply(self, request):
        self.requests.append(request)
        a = self.answers.pop(0)
        a = a() if callable(a) and not isinstance(a, Exception) else a
        if isinstance(a, Exception):
            raise a
        return a if isinstance(a, httpx.Response) else httpx.Response(200, json=self.wire(a))

    @property
    def bodies(self) -> list[dict]:
        return [json.loads(r.content) for r in self.requests if r.content]

    def wire(self, a, stop=None, tokens=(100, 20)) -> dict:
        calls = [(f"call_{i}", c["name"], json.dumps(c["args"], ensure_ascii=False)) for i, c in enumerate(a)] if isinstance(a, list) else []
        text = a if isinstance(a, str) else json.dumps(a, ensure_ascii=False)
        if self.provider == "openai":
            items = [{"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "gAAAA"}]
            items += [{"type": "function_call", "id": "fc_" + i, "call_id": i, "name": n, "arguments": t, "status": "completed"} for i, n, t in calls]
            if not calls:
                items.append({"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
                              "content": [{"type": "output_text", "text": text, "annotations": []}]})
            return {"id": "resp_1", "object": "response", "status": "incomplete" if stop else "completed", "output": items,
                    "incomplete_details": {"reason": stop} if stop else None,
                    "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1], "total_tokens": sum(tokens)}}
        message = {"role": "assistant", "content": None if calls else text}
        if calls:
            message["tool_calls"] = [{"id": i, "type": "function", "function": {"name": n, "arguments": t}} for i, n, t in calls]
            if self.provider == "gemini":
                message["tool_calls"][0]["extra_content"] = {"google": {"thought_signature": "chu-ky-A"}}
        return {"id": "x", "object": "chat.completion", "choices": [
                    {"index": 0, "message": message, "finish_reason": stop or ("tool_calls" if calls else "stop")}],
                "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1], "total_tokens": sum(tokens)}}


# --- Dữ liệu mẫu -------------------------------------------------------------------

PRICES = [
    ["Tên gói", "Giá", "Đối tượng"],
    ["Cơ bản", "299.000đ/tháng", "Người mới bắt đầu"],
    ["Nâng cao", "499.000đ/tháng", "Cửa hàng nhỏ"],
    ["Chuyên nghiệp", "800.000đ - 1.200.000đ/tháng", "Chuỗi cửa hàng"],
    ["Doanh nghiệp", "Liên hệ", "Công ty lớn"],
]
INFO = [["Địa chỉ", "12 Nguyễn Huệ, Quận 1"], ["Giờ mở cửa", "8:00 - 21:00"], ["Hotline", "1900 1234"]]
RULES = [["STT", "Quy tắc"], [1, "Luôn xưng em với khách"], [2, "Miễn phí giao hàng cho đơn từ 500.000đ"]]


def products(n: int, start=1) -> list[list]:
    return [["Tên sản phẩm", "Giá"], *([f"Sản phẩm mã {chr(64 + i)}", f"{i}00.000đ"] for i in range(start, start + n))]


def gid(title: str) -> int:
    return zlib.crc32(title.encode())


class Site(SimpleNamespace):
    """id, key (mã website), tenant, admin (khóa quản trị), sheets (mã sheet), sources (mã sheet -> source_id)"""


class World:
    """Database thử cùng các đồ giả. Thao tác chuẩn bị chạy bằng tài khoản owner, code được thử chạy bằng api và worker."""

    def __init__(self, owner, api, work, build):
        self.owner, self.api, self.worker, self.build = owner, api, work, build
        self.embed, self.llm = FakeEmbed(), FakeLLM()
        self.books: dict[str, object] = {}
        self.fetched: list[str] = []

    # Chuẩn bị
    def rows(self, sql, *params) -> list[dict]:
        cur = self.owner.execute(sql, params)
        return cur.fetchall() if cur.description else []

    def one(self, sql, *params):
        """Giá trị duy nhất của dòng đầu tiên."""
        r = self.owner.execute(sql, params).fetchone()
        return next(iter(r.values())) if r else None

    def tenant(self, name="Chủ A") -> SimpleNamespace:
        key = security.new_admin_key()
        tid = self.one("INSERT INTO tenants (name) VALUES (%s) RETURNING id", name)
        self.rows("INSERT INTO admin_keys (tenant_id, key_hash, key_prefix) VALUES (%s, %s, %s)", tid, security.hash_key(key), key[:8])
        return SimpleNamespace(id=tid, key=key)

    def site(self, tenant=None, llm=True, origins=(ORIGIN,), sheets=1, **cols) -> Site:
        tenant = tenant or self.tenant()
        key = security.new_site_key()
        cols = {"name": "Web thử", "fallback_message": FALLBACK, "busy_message": BUSY, **cols}
        sid = self.one(f"INSERT INTO sites (tenant_id, site_key, allowed_origins, {', '.join(cols)}) "
                       f"VALUES (%s, %s, %s{', %s' * len(cols)}) RETURNING id", tenant.id, key, list(origins), *cols.values())
        site = Site(id=sid, key=key, tenant=tenant, admin=tenant.key, sheets=[], sources={})
        for _ in range(sheets):
            self.source(site)
        if llm:
            self.rows("INSERT INTO llm_credentials (site_id, provider, model, key_encrypted, key_version, key_last4) "
                      "VALUES (%s, 'anthropic', 'fake-model', %s, 'v1', %s)", sid, security.encrypt(LLM_KEY, sid), LLM_KEY[-4:])
        return site

    def source(self, site: Site) -> str:
        sheet = "sheet_" + uuid.uuid4().hex
        site.sheets.append(sheet)
        site.sources[sheet] = self.one("INSERT INTO sources (site_id, spreadsheet_id, verify_code) VALUES (%s, %s, 'x') RETURNING id",
                                       site.id, sheet)
        return sheet

    def put(self, site_or_sheet, tabs: dict | None = None, error: Exception | None = None, **kw) -> None:
        """Đặt nội dung cho sheet. Tên tab có dấu cách thì truyền bằng dict."""
        sheet = site_or_sheet.sheets[0] if isinstance(site_or_sheet, Site) else site_or_sheet
        self.books[sheet] = error or self.build(**(tabs or {}), **kw)

    # Google Sheet giả
    def fetch(self, sheet_id):
        self.fetched.append(sheet_id)
        book = self.books.get(sheet_id, IngestError("SHEET_NOT_FOUND", "Không tìm thấy sheet này."))
        if isinstance(book, Exception):
            raise book
        return parse(book, "Sheet mẫu")

    # Chạy nạp
    def enqueue(self, site, trigger="manual", force=False):
        return self.one("INSERT INTO ingest_jobs (site_id, trigger, force) VALUES (%s, %s, %s) RETURNING id", site.id, trigger, force)

    def ingest(self, site, trigger="manual", force=False, fetch=None, embed=None) -> SimpleNamespace:
        """Xếp hàng rồi chạy một lần nạp đúng như worker, trả về kết quả đã lưu."""
        job_id = self.enqueue(site, trigger, force)
        job = worker.claim(self.worker)
        assert job and job["id"] == job_id, "worker lấy nhầm việc"
        returned = worker.work(self.worker, job, fetch=fetch or self.fetch, embed=embed or self.embed)
        out = self.job(job_id)
        assert returned == out.status
        return out

    def job(self, job_id) -> SimpleNamespace:
        r = self.rows("SELECT j.*, v.held_reason FROM ingest_jobs j LEFT JOIN kb_versions v ON v.id = j.version_id WHERE j.id = %s", job_id)[0]
        issues = self.rows("SELECT * FROM ingest_issues WHERE job_id = %s ORDER BY id", job_id)
        return SimpleNamespace(**r, issues=issues, codes=[i["code"] for i in issues])

    def load(self, site, tabs: dict | None = None) -> Site:
        """Nạp lần đầu, phải thành công."""
        self.put(site, tabs or {"Bảng giá": PRICES, "Thông tin": INFO, "Quy tắc": RULES})
        job = self.ingest(site)
        assert job.status == "succeeded", (job.status, job.error_code, job.held_reason, job.issues)
        return site

    # Đọc kết quả
    def active(self, site):
        return self.one("SELECT active_version_id FROM sites WHERE id = %s", site.id)

    def tabs(self, site) -> dict[str, dict]:
        return {t["title"]: t for t in self.rows("SELECT * FROM kb_tabs WHERE version_id = %s", self.active(site))}

    def names(self, site, title="Bảng giá", column="ten_goi") -> list[str]:
        """Một cột của tab dữ liệu trong bản đang chạy."""
        return [r["v"] for r in self.rows("SELECT r.display->>%s AS v FROM kb_rows r JOIN kb_tabs t ON t.id = r.tab_id "
                                          "WHERE r.version_id = %s AND t.title = %s ORDER BY r.row_number", column, self.active(site), title)]

    def everything(self, site, version=None) -> str:
        """Mọi chữ đã lưu của một bản tri thức, để tìm dữ liệu bị lộ."""
        version = version or self.active(site)
        found = [self.rows(f"SELECT {cols} FROM {t} WHERE version_id = %s", version) for t, cols in (
            ("kb_tabs", "columns"), ("kb_rows", "data, display"), ("kb_chunks", "content, content_plain"), ("kb_rules", "content"))]
        return json.dumps(found, ensure_ascii=False)

    def toolbox(self, site) -> Toolbox:
        return Toolbox(self.api, load_context(self.api, site.id), embed=self.embed)
