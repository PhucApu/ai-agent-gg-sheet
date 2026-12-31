"""API công khai: quản trị (khóa quản trị) và hỏi đáp (mã website). Xem mục 6 của bản thiết kế."""
import datetime as dt
import ipaddress
import logging
import re
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import available_timezones

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator
from starlette.exceptions import HTTPException

from . import config, docs, limits, llm, security
from .chat.context import load_context
from .chat.engine import reply_to
from .chat.tools import Toolbox
from .db import Database
from .ingest.sheet import spreadsheet_id
from .llm.base import LLMError
from .schedule import next_run
from .text import storable

log = logging.getLogger("api")
FALLBACK = "Dạ hiện em chưa có thông tin chính xác về câu hỏi này. Anh/chị vui lòng liên hệ trực tiếp để được hỗ trợ ạ."
BUSY = "Dạ hệ thống đang bận, anh/chị vui lòng thử lại sau ít phút ạ."


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict | None = None):
        self.status, self.code, self.message, self.headers = status, code, message, headers


NOT_FOUND = lambda: ApiError(404, "NOT_FOUND", "Không tìm thấy.")


# --- Dữ liệu đầu vào ------------------------------------------------------------

class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("*", mode="before")
    @classmethod
    def _storable(cls, value):
        """Database không lưu được ký tự NUL và ký tự Unicode vỡ."""
        if isinstance(value, str) and ("\0" in value or not value.isprintable() and value != value.encode("utf-8", "ignore").decode()):
            raise ValueError("ký tự không hợp lệ")
        return value


class LLMConfig(Body):
    provider: str
    api_key: str | None = Field(None, min_length=8, max_length=500, pattern=r"^[!-~]+$")      # không dấu, không khoảng trắng
    model: str | None = Field(None, max_length=100)


def _origin(value: str) -> str:
    """Viết lại giống cách trình duyệt gửi: chữ thường, bỏ cổng mặc định."""
    value = value.lower()
    return value.removesuffix(":443" if value.startswith("https:") else ":80")


Origin = Annotated[str, Field(pattern=r"^[Hh][Tt][Tt][Pp][Ss]?://[A-Za-z0-9.-]+(:\d+)?$"), AfterValidator(_origin)]
Origins = Annotated[list[Origin], Field(max_length=20)]


class SiteSettings(Body):
    name: str | None = Field(None, min_length=1, max_length=200)
    allowed_origins: Origins | None = None
    fallback_message: str | None = Field(None, min_length=1, max_length=500)
    busy_message: str | None = Field(None, min_length=1, max_length=500)
    daily_limit: int | None = Field(None, gt=0, le=100_000)
    daily_token_limit: int | None = Field(None, gt=0, le=1_000_000_000)


class NewSite(SiteSettings):
    sheet_url: str
    llm: LLMConfig | None = None        # có thể thêm sau bằng PUT /sites/{id}/llm


class SitePatch(SiteSettings):
    status: Literal["active", "paused"] | None = None


class NewSource(Body):
    sheet_url: str


class TabSetting(Body):
    kind: Literal["data", "text", "rules", "ignore"]
    header_row: int | None = Field(None, ge=1, le=1_048_576)


class IngestRequest(Body):
    force: bool = False


class ScheduleBody(Body):
    enabled: bool = True
    mode: Literal["interval", "daily"]
    interval_minutes: int | None = Field(None, ge=15, le=10080)
    daily_times: list[dt.time] | None = Field(None, min_length=1, max_length=24)
    timezone: str = "Asia/Ho_Chi_Minh"


Outcome = Literal["answered", "no_info", "clarify", "off_topic", "smalltalk", "check_failed", "error"]


class Question(Body):
    conversation_id: UUID | None = None
    message: str


# --- Khởi tạo -------------------------------------------------------------------

def create_app(db: Database | None = None, make_provider=llm.make, embed=None) -> FastAPI:
    app = FastAPI(title="AI Agent tư vấn từ Google Sheet", docs_url=None, redoc_url=None)
    docs.install(app)
    app.add_middleware(BodyLimit)
    db = db or Database("api")

    def error(req: Request, status: int, code: str, message: str, headers=None) -> JSONResponse:
        # Trang web nào cũng đọc được mã lỗi của /v1/chat, để hiện đúng lý do. Lỗi không chứa dữ liệu của site.
        cors = {"Access-Control-Allow-Origin": req.headers["origin"], "Access-Control-Expose-Headers": "Retry-After",
                "Vary": "Origin"} if req.url.path == "/v1/chat" and "origin" in req.headers else {}
        return JSONResponse({"error": {"code": code, "message": message}}, status, {**cors, **(headers or {})})

    @app.exception_handler(ApiError)
    def on_api_error(req: Request, e: ApiError):
        return error(req, e.status, e.code, e.message, e.headers)

    @app.exception_handler(RequestValidationError)
    def on_invalid(req: Request, e: RequestValidationError):
        # Chỉ nêu tên trường, không trả lại nội dung đã gửi vì có thể chứa API key.
        fields = ", ".join(".".join(str(p) for p in x["loc"][1:]) or "body" for x in e.errors()[:5])
        return error(req, 400, "INVALID_REQUEST", f"Dữ liệu gửi lên không đúng ở: {fields}.")

    @app.exception_handler(HTTPException)
    def on_http(req: Request, e: HTTPException):
        return error(req, e.status_code, "NOT_FOUND" if e.status_code == 404 else "INVALID_REQUEST", "Yêu cầu không hợp lệ.")

    @app.exception_handler(Exception)
    def on_crash(req: Request, e: Exception):
        log.exception("lỗi không lường trước", exc_info=e)
        return error(req, 500, "INTERNAL", "Lỗi hệ thống.")

    def tenant_of(authorization: str | None) -> UUID | None:
        if not authorization or not authorization.startswith("Bearer "):
            return None
        with db.scope() as c:
            return c.execute("SELECT find_admin(%s) AS t", (security.hash_key(authorization[7:].strip()),)).fetchone()["t"]

    def admin(authorization: Annotated[str | None, Header()] = None) -> UUID:
        tenant = tenant_of(authorization)
        if not tenant:
            raise ApiError(401, "INVALID_KEY", "Khóa quản trị không đúng.")
        return tenant

    def own_site(site_id: UUID, tenant: Annotated[UUID, Depends(admin)]) -> UUID:
        with db.scope(tenant_id=tenant) as c:
            if not c.execute("SELECT 1 FROM sites WHERE id = %s", (site_id,)).fetchone():
                raise NOT_FOUND()
        return site_id

    Tenant, Site = Annotated[UUID, Depends(admin)], Annotated[UUID, Depends(own_site)]

    def sheet_id(url: str) -> str:
        found = spreadsheet_id(url)
        if not found:
            raise ApiError(400, "INVALID_SHEET_URL", "Link phải có dạng https://docs.google.com/spreadsheets/d/...")
        return found

    def check_llm(cfg: LLMConfig, api_key: str) -> str:
        if cfg.provider not in llm.PROVIDERS:
            raise ApiError(422, "LLM_PROVIDER_NOT_SUPPORTED", f"Đang hỗ trợ: {', '.join(llm.PROVIDERS)}.")
        model = cfg.model or llm.PROVIDERS[cfg.provider].default
        try:
            make_provider(cfg.provider, api_key, model).check()
        except LLMError as e:
            if e.code in ("LLM_MODEL_NOT_FOUND", "LLM_MODEL_NOT_SUPPORTED"):
                raise ApiError(422, "INVALID_LLM_MODEL", f"Không dùng được model {model} cho chatbot này.") from None
            if e.code == "LLM_KEY_INVALID":
                raise ApiError(422, "INVALID_LLM_KEY", "Nhà cung cấp LLM từ chối API key này.") from None
            raise ApiError(503, "LLM_UNAVAILABLE", "Chưa kiểm tra được API key, vui lòng thử lại.") from None
        return model

    def save_llm(c, site_id, cfg: LLMConfig, api_key: str, model: str) -> dict:
        c.execute(
            "INSERT INTO llm_credentials (site_id, provider, model, key_encrypted, key_version, key_last4) VALUES (%s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (site_id) DO UPDATE SET provider = EXCLUDED.provider, model = EXCLUDED.model, key_encrypted = EXCLUDED.key_encrypted, "
            "key_version = EXCLUDED.key_version, key_last4 = EXCLUDED.key_last4, last_error_code = NULL, last_error_at = NULL",
            (site_id, cfg.provider, model, security.encrypt(api_key, site_id), security.KEY_VERSION, api_key[-4:]))
        return {"provider": cfg.provider, "model": model, "key_last4": api_key[-4:]}

    def enqueue(c, site_id, force=False) -> dict:
        r = c.execute(
            "INSERT INTO ingest_jobs (site_id, trigger, force) VALUES (%s, 'manual', %s) ON CONFLICT (site_id) WHERE status = 'queued' "
            "DO UPDATE SET trigger = 'manual', force = ingest_jobs.force OR EXCLUDED.force RETURNING id, status", (site_id, force)).fetchone()
        return {"job_id": r["id"], "status": r["status"]}

    # --- Site ---------------------------------------------------------------------

    @app.post("/v1/sites", status_code=201)
    def create_site(body: NewSite, tenant: Tenant):
        sheet = sheet_id(body.sheet_url)
        if body.llm and not body.llm.api_key:
            raise ApiError(400, "INVALID_REQUEST", "Thiếu llm.api_key.")
        model = check_llm(body.llm, body.llm.api_key) if body.llm else None
        key = security.new_site_key()
        with db.scope(tenant_id=tenant) as c:
            site = c.execute(
                "INSERT INTO sites (tenant_id, name, site_key, allowed_origins, fallback_message, busy_message, daily_limit, daily_token_limit) "
                "VALUES (%s, %s, %s, %s, %s, %s, coalesce(%s, 300), coalesce(%s, 3000000)) RETURNING id",
                (tenant, body.name or "", key, body.allowed_origins or [], body.fallback_message or FALLBACK,
                 body.busy_message or BUSY, body.daily_limit, body.daily_token_limit)).fetchone()["id"]
            c.execute("SELECT set_config('app.site_id', %s, true)", (str(site),))
            source = c.execute("INSERT INTO sources (site_id, spreadsheet_id, verify_code) VALUES (%s, %s, %s) RETURNING id",
                               (site, sheet, security.secrets.token_hex(16))).fetchone()["id"]
            saved = save_llm(c, site, body.llm, body.llm.api_key, model) if body.llm else None
            job = enqueue(c, site)
        return {"id": site, "site_key": key, "llm": saved, "source": {"id": source}, "ingest": job}

    SITE_FIELDS = ("id, name, site_key, allowed_origins, status, fallback_message, busy_message, daily_limit, daily_token_limit, "
                   "log_retention_days, created_at, updated_at")

    @app.get("/v1/sites")
    def list_sites(tenant: Tenant):
        with db.scope(tenant_id=tenant) as c:
            return {"sites": c.execute(f"SELECT {SITE_FIELDS} FROM sites ORDER BY created_at DESC").fetchall()}

    @app.get("/v1/sites/{site_id}")
    def get_site(site: Site):
        with db.scope(site) as c:
            out = c.execute(f"SELECT {SITE_FIELDS} FROM sites WHERE id = %s", (site,)).fetchone()
            out["llm"] = c.execute("SELECT provider, model, key_last4, last_error_code, last_error_at FROM llm_credentials").fetchone()
        return out

    @app.patch("/v1/sites/{site_id}")
    def update_site(body: SitePatch, site: Site):
        changes = body.model_dump(exclude_none=True)
        if changes:
            with db.scope(site) as c:
                c.execute(f"UPDATE sites SET {', '.join(f'{k} = %s' for k in changes)}, updated_at = now() WHERE id = %s",
                          (*changes.values(), site))
        return get_site(site)

    @app.delete("/v1/sites/{site_id}", status_code=204)
    def delete_site(site: Site):
        with db.scope(site) as c:
            c.execute("UPDATE sites SET active_version_id = NULL WHERE id = %s", (site,))
            c.execute("DELETE FROM sites WHERE id = %s", (site,))

    @app.put("/v1/sites/{site_id}/llm")
    def set_llm(body: LLMConfig, site: Site):
        with db.scope(site) as c:
            old = c.execute("SELECT provider, model, key_encrypted FROM llm_credentials").fetchone()
        if old and old["provider"] == body.provider and not body.model:
            body.model = old["model"]                     # chỉ đổi key thì giữ model đang dùng, tránh tự nhảy sang model đắt hơn
        api_key = body.api_key
        if not api_key:
            if not old or old["provider"] != body.provider:
                raise ApiError(400, "INVALID_REQUEST", "Phải nhập api_key khi thêm mới hoặc đổi nhà cung cấp.")
            api_key = security.decrypt(old["key_encrypted"], site)
        model = check_llm(body, api_key)
        with db.scope(site) as c:
            return save_llm(c, site, body, api_key, model)

    # --- Sheet và tab ---------------------------------------------------------------

    @app.get("/v1/sites/{site_id}/sources")
    def list_sources(site: Site):
        with db.scope(site) as c:
            return {"sources": c.execute("SELECT id, spreadsheet_id, created_at FROM sources ORDER BY created_at").fetchall()}

    @app.post("/v1/sites/{site_id}/sources", status_code=201)
    def add_source(body: NewSource, site: Site):
        with db.scope(site) as c:
            r = c.execute("INSERT INTO sources (site_id, spreadsheet_id, verify_code) VALUES (%s, %s, %s) "
                          "ON CONFLICT (site_id, spreadsheet_id) DO NOTHING RETURNING id",
                          (site, sheet_id(body.sheet_url), security.secrets.token_hex(16))).fetchone()
            if not r:
                raise ApiError(409, "SOURCE_EXISTS", "Sheet này đã được thêm.")
            return {"id": r["id"], "ingest": enqueue(c, site)}

    @app.delete("/v1/sites/{site_id}/sources/{source_id}", status_code=204)
    def remove_source(source_id: UUID, site: Site):
        with db.scope(site) as c:
            if not c.execute("DELETE FROM sources WHERE id = %s", (source_id,)).rowcount:
                raise NOT_FOUND()
            c.execute("UPDATE sites SET active_version_id = NULL WHERE id = %s AND NOT EXISTS (SELECT 1 FROM kb_tabs t "
                      "WHERE t.version_id = sites.active_version_id AND t.kind IN ('data','text'))", (site,))
            c.execute("UPDATE kb_versions SET status = 'retired', retired_at = now() WHERE status = 'active' "
                      "AND NOT EXISTS (SELECT 1 FROM sites s WHERE s.active_version_id = kb_versions.id)")

    @app.get("/v1/sites/{site_id}/tabs")
    def list_tabs(site: Site):
        with db.scope(site) as c:
            return {"tabs": c.execute(
                "SELECT t.source_id, t.sheet_gid AS gid, t.title, t.kind, t.ignore_reason, t.header_row, t.row_count, t.columns "
                "FROM kb_tabs t WHERE t.version_id = (SELECT id FROM kb_versions WHERE status IN ('active', 'held') "
                "ORDER BY created_at DESC LIMIT 1) ORDER BY t.title").fetchall()}

    @app.put("/v1/sites/{site_id}/tabs/{source_id}/{gid}")
    def set_tab(source_id: UUID, gid: int, body: TabSetting, site: Site):
        with db.scope(site) as c:
            if not c.execute("SELECT 1 FROM kb_tabs WHERE source_id = %s AND sheet_gid = %s", (source_id, gid)).fetchone():
                raise NOT_FOUND()
            c.execute("INSERT INTO tab_settings (source_id, site_id, sheet_gid, kind, header_row) VALUES (%s, %s, %s, %s, %s) "
                      "ON CONFLICT (source_id, sheet_gid) DO UPDATE SET kind = EXCLUDED.kind, header_row = EXCLUDED.header_row",
                      (source_id, site, gid, body.kind, body.header_row))
        return {"source_id": source_id, "gid": gid, **body.model_dump(), "note": "Có hiệu lực từ lần nạp sau."}

    # --- Nạp dữ liệu và lịch ----------------------------------------------------------

    @app.post("/v1/sites/{site_id}/ingest", status_code=202)
    def start_ingest(site: Site, body: IngestRequest | None = None):
        count, wait = limits.hit(db, f"site:{site}:ingest", "hour")
        if count > limits.INGEST_PER_HOUR:
            raise ApiError(429, "RATE_LIMITED", "Đã nạp quá nhiều lần trong giờ này.", {"Retry-After": str(wait)})
        with db.scope(site) as c:
            return enqueue(c, site, bool(body and body.force))

    JOB = ("SELECT j.id, j.trigger, j.force, j.status, j.error_code, v.held_reason, j.created_at, j.finished_at "
           "FROM ingest_jobs j LEFT JOIN kb_versions v ON v.id = j.version_id ")

    def issues_of(c, job_id):
        return c.execute("SELECT severity, code, tab_title, row_number, column_name, message FROM ingest_issues "
                         "WHERE job_id = %s ORDER BY severity, id", (job_id,)).fetchall()

    @app.get("/v1/sites/{site_id}/ingest/status")
    def ingest_status(site: Site):
        with db.scope(site) as c:
            active = c.execute("SELECT id, activated_at, (SELECT coalesce(sum(row_count), 0) FROM kb_tabs t WHERE t.version_id = v.id "
                               "AND t.kind <> 'ignore') AS row_count FROM kb_versions v WHERE status = 'active'").fetchone()
            last = c.execute(JOB + "ORDER BY j.created_at DESC LIMIT 1").fetchone()
            issues = issues_of(c, last["id"]) if last else []
            limit = c.execute("SELECT daily_limit, daily_token_limit FROM sites WHERE id = %s", (site,)).fetchone()
            schedule = c.execute("SELECT enabled, next_run_at FROM schedules").fetchone()
        usage = {"questions_today": limits.used(db, f"site:{site}", "day"), "daily_limit": limit["daily_limit"],
                 "tokens_today": limits.used(db, f"site:{site}:tokens", "day"), "daily_token_limit": limit["daily_token_limit"]}
        usage["near_limit"] = (usage["questions_today"] >= 0.8 * usage["daily_limit"]
                               or usage["tokens_today"] >= 0.8 * usage["daily_token_limit"])
        return {"active": active, "last_job": last, "issues": issues, "schedule": schedule, "usage": usage}

    @app.get("/v1/sites/{site_id}/ingest/jobs/{job_id}")
    def get_job(job_id: UUID, site: Site):
        with db.scope(site) as c:
            job = c.execute(JOB + "WHERE j.id = %s", (job_id,)).fetchone()
            if not job:
                raise NOT_FOUND()
            job["issues"] = issues_of(c, job_id)
        return job

    @app.get("/v1/sites/{site_id}/schedule")
    def get_schedule(site: Site):
        with db.scope(site) as c:
            r = c.execute("SELECT enabled, mode, interval_minutes, daily_times, timezone, next_run_at FROM schedules").fetchone()
        if not r:
            raise NOT_FOUND()
        r["daily_times"] = [t.strftime("%H:%M") for t in r["daily_times"]] if r["daily_times"] else None
        return r

    @app.put("/v1/sites/{site_id}/schedule")
    def set_schedule(body: ScheduleBody, site: Site):
        if (body.interval_minutes if body.mode == "interval" else body.daily_times) is None:
            raise ApiError(400, "INVALID_REQUEST", "Kiểu interval cần interval_minutes (từ 15), kiểu daily cần daily_times.")
        if body.timezone not in available_timezones():
            raise ApiError(400, "INVALID_REQUEST", "Múi giờ không đúng, ví dụ Asia/Ho_Chi_Minh.")
        every = body.interval_minutes if body.mode == "interval" else None
        times = sorted({t.replace(tzinfo=None, second=0, microsecond=0) for t in body.daily_times}) if body.mode == "daily" else None
        when = next_run(body.mode, every, times, body.timezone, dt.datetime.now(dt.UTC))
        with db.scope(site) as c:
            c.execute("INSERT INTO schedules (site_id, enabled, mode, interval_minutes, daily_times, timezone, next_run_at) "
                      "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (site_id) DO UPDATE SET enabled = EXCLUDED.enabled, mode = EXCLUDED.mode, "
                      "interval_minutes = EXCLUDED.interval_minutes, daily_times = EXCLUDED.daily_times, timezone = EXCLUDED.timezone, "
                      "next_run_at = EXCLUDED.next_run_at", (site, body.enabled, body.mode, every, times, body.timezone, when))
        return get_schedule(site)

    @app.delete("/v1/sites/{site_id}/schedule", status_code=204)
    def delete_schedule(site: Site):
        with db.scope(site) as c:
            c.execute("DELETE FROM schedules")

    @app.get("/v1/sites/{site_id}/messages")
    def list_messages(site: Site, outcome: Outcome | None = None, limit: int = 50):
        with db.scope(site) as c:
            rows = c.execute(
                "SELECT m.id, m.conversation_id, q.content AS question, m.content AS answer, m.outcome, m.error_code, m.trace, "
                "m.input_tokens, m.output_tokens, m.latency_ms, m.created_at FROM messages m "
                "LEFT JOIN LATERAL (SELECT content FROM messages u WHERE u.conversation_id = m.conversation_id AND u.id < m.id "
                "AND u.role = 'user' ORDER BY u.id DESC LIMIT 1) q ON true "
                "WHERE m.role = 'assistant' AND (%s::text IS NULL OR m.outcome = %s) ORDER BY m.id DESC LIMIT %s",
                (outcome, outcome, max(1, min(limit, 200)))).fetchall()
        return {"messages": rows}

    # --- Hỏi đáp ------------------------------------------------------------------------

    @app.options("/v1/chat")
    def preflight(origin: Annotated[str | None, Header()] = None):
        return Response(status_code=204, headers={
            "Access-Control-Allow-Origin": origin or "*", "Access-Control-Allow-Methods": "POST",
            "Access-Control-Allow-Headers": "Content-Type, X-Site-Key", "Access-Control-Max-Age": "600", "Vary": "Origin"})

    @app.post("/v1/chat")
    def chat(body: Question, request: Request, response: Response, x_site_key: Annotated[str | None, Header()] = None,
             origin: Annotated[str | None, Header()] = None, authorization: Annotated[str | None, Header()] = None):
        with db.scope() as c:
            site = c.execute("SELECT * FROM find_site(%s)", (x_site_key or "",)).fetchone()
        if not site:
            raise ApiError(401, "INVALID_KEY", "Mã website không đúng.")
        from_page = bool(origin) and origin in site["allowed_origins"]
        if from_page:
            response.headers.update({"Access-Control-Allow-Origin": origin, "Vary": "Origin"})
        elif tenant_of(authorization) != site["tenant_id"]:
            raise ApiError(403, "ORIGIN_NOT_ALLOWED", "Tên miền này chưa được phép gọi chatbot.")
        return _chat(site["site_id"], site["is_open"], body, _client_ip(request) if from_page else None)

    def _chat(site_id, is_open: bool, body: Question, ip: str | None) -> dict:
        started = dt.datetime.now(dt.UTC)
        question = body.message.strip()
        if not question:
            raise ApiError(400, "INVALID_REQUEST", "Câu hỏi đang trống.")
        if len(question) > config.MAX_QUESTION_CHARS:
            raise ApiError(400, "MESSAGE_TOO_LONG", f"Câu hỏi dài quá {config.MAX_QUESTION_CHARS} ký tự.")
        if not is_open:
            raise ApiError(403, "SITE_PAUSED", "Chatbot đang tạm dừng.")
        with db.scope(site_id) as c:
            site = c.execute("SELECT active_version_id, daily_limit, daily_token_limit FROM sites WHERE id = %s", (site_id,)).fetchone()
            cred = c.execute("SELECT provider, model, key_encrypted FROM llm_credentials").fetchone()
            if body.conversation_id and not c.execute("SELECT 1 FROM conversations WHERE id = %s", (body.conversation_id,)).fetchone():
                raise NOT_FOUND()
            history = c.execute("SELECT role, content FROM messages WHERE conversation_id = %s ORDER BY id DESC LIMIT 12",
                                (body.conversation_id,)).fetchall()[::-1]
        if not site["active_version_id"]:
            raise ApiError(409, "KNOWLEDGE_NOT_READY", "Chatbot chưa có dữ liệu.")
        if not cred:
            raise ApiError(409, "LLM_NOT_CONFIGURED", "Chatbot chưa có API key của LLM.")

        checks = [(f"ip:{site_id}:{security.hash_ip(ip)}", *l) for l in limits.IP_LIMITS] if ip else []
        checks += [(f"site:{site_id}", "hour", limits.SITE_PER_HOUR), (f"site:{site_id}", "day", site["daily_limit"])]
        for bucket, period, limit in checks:
            count, wait = limits.hit(db, bucket, period)
            if count > limit:
                raise ApiError(429, "RATE_LIMITED", "Đã hỏi quá nhiều, vui lòng quay lại sau.", {"Retry-After": str(wait)})
        tokens = f"site:{site_id}:tokens"
        spent, wait = limits.hit(db, tokens, "day", 0)
        if spent >= site["daily_token_limit"]:
            raise ApiError(429, "RATE_LIMITED", "Chatbot đã hết hạn mức hôm nay.", {"Retry-After": str(wait)})

        ctx = load_context(db, site_id)
        provider = make_provider(cred["provider"], security.decrypt(cred["key_encrypted"], site_id), cred["model"])
        turn = reply_to(question, history, ctx, provider, Toolbox(db, ctx, **({"embed": embed} if embed else {})),
                        spend=lambda n: limits.hit(db, tokens, "day", n)[0] < site["daily_token_limit"])

        turn.answer = storable(turn.answer)
        latency = int((dt.datetime.now(dt.UTC) - started).total_seconds() * 1000)
        with db.scope(site_id) as c:
            conversation = body.conversation_id or c.execute(
                "INSERT INTO conversations (site_id) VALUES (%s) RETURNING id", (site_id,)).fetchone()["id"]
            c.execute("UPDATE conversations SET last_message_at = now() WHERE id = %s", (conversation,))
            c.execute("INSERT INTO messages (site_id, conversation_id, role, content) VALUES (%s, %s, 'user', %s)",
                      (site_id, conversation, mask(question)))
            c.execute("INSERT INTO messages (site_id, conversation_id, role, content, outcome, error_code, trace, input_tokens, output_tokens, "
                      "latency_ms) VALUES (%s, %s, 'assistant', %s, %s, %s, %s, %s, %s, %s)",
                      (site_id, conversation, mask_repeated(question, turn.answer), turn.outcome, turn.error_code, _json(mask_trace(turn.trace)),
                       turn.input_tokens, turn.output_tokens, latency))
            if (turn.error_code or "").startswith("LLM_"):
                c.execute("UPDATE llm_credentials SET last_error_code = %s, last_error_at = now()", (turn.error_code,))
        return {"conversation_id": conversation, "answer": turn.answer, "outcome": turn.outcome}

    @app.get("/v1/health")
    def health():
        with db.scope() as c:
            c.execute("SELECT 1")
        return {"status": "ok"}

    return app


class BodyLimit:
    """Từ chối yêu cầu quá lớn trước khi đọc hết vào bộ nhớ."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        body, more = b"", True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                return
            body, more = body + message.get("body", b""), message.get("more_body", False)
            if len(body) > config.MAX_BODY_BYTES:
                origin = dict(scope["headers"]).get(b"origin")
                headers = {"Access-Control-Allow-Origin": origin.decode("latin-1")} if origin else None
                return await JSONResponse({"error": {"code": "REQUEST_TOO_LARGE", "message": "Yêu cầu quá lớn."}}, 413, headers)(
                    scope, receive, send)
        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)


# --- Hàm phụ -------------------------------------------------------------------------

_PHONE = re.compile(r"(?<!\d)\(?(?:\+?84|0084|0)(?:[ .()-]{0,3}\d){8,10}(?!\d)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def mask(text: str) -> str:
    """Che số điện thoại và email của khách trước khi lưu."""
    return _EMAIL.sub("[email]", _PHONE.sub("[số điện thoại]", storable(text)))


def mask_repeated(question: str, answer: str) -> str:
    """Che trong câu trả lời những số điện thoại, email khách vừa đưa. Hotline của cửa hàng thì giữ nguyên."""
    same = lambda s: re.sub(r"\D", "", s)[-9:]
    phones, emails = {same(p) for p in _PHONE.findall(question)}, {e.lower() for e in _EMAIL.findall(question)}
    answer = _PHONE.sub(lambda m: "[số điện thoại]" if same(m[0]) in phones else m[0], answer)
    return _EMAIL.sub(lambda m: "[email]" if m[0].lower() in emails else m[0], answer)


def mask_trace(value):
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, (int, float)) and abs(value) >= 1e8:      # có thể là số điện thoại viết dạng số
        return "[số dài]"
    if isinstance(value, dict):
        return {k: mask_trace(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [mask_trace(v) for v in value]
    return value


def _json(value):
    from psycopg.types.json import Jsonb
    return Jsonb(value)


def _client_ip(request: Request) -> str:
    try:
        ip = ipaddress.ip_address(request.client.host)
    except ValueError:
        return request.client.host
    # Một nhà mạng IPv6 cấp cả dải /64 cho một khách, nên đếm theo dải.
    return str(ipaddress.ip_network(f"{ip}/64", strict=False)) if ip.version == 6 else str(ip)


if __name__ == "__main__":
    import uvicorn
    logging.basicConfig(level=logging.INFO)
    uvicorn.run(create_app(), host="127.0.0.1", port=config.API_PORT, log_level="warning",
                proxy_headers=False)     # không tin X-Forwarded-For cho tới khi có cấu hình proxy rõ ràng
