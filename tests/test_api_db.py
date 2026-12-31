"""API quản trị và các quy tắc của /chat trên PostgreSQL thật (mục 6 và 7.3)."""
import asyncio
import json
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from app import config, security, worker
from app.llm.base import LLMError
from app.main import BodyLimit, create_app, mask, mask_repeated
from support import BUSY, INFO, LLM_KEY, ORIGIN, PRICES, find, query, say

SHEET = "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/edit#gid=0"
HELLO = say("Dạ em chào anh/chị ạ.", outcome="smalltalk")


@pytest.fixture
def site(world):
    return world.site()


@pytest.fixture
def ready(world):
    return world.load(world.site())


def admin(site_or_tenant):
    return {"Authorization": f"Bearer {getattr(site_or_tenant, 'admin', None) or site_or_tenant.key}"}


def ask(client, site, message="Chào em", conversation=None, origin=ORIGIN, **headers):
    h = {"X-Site-Key": site.key, **({"Origin": origin} if origin else {}), **headers}
    return client.post("/v1/chat", json={"conversation_id": conversation, "message": message}, headers=h)


def error(r):
    body = r.json()
    assert set(body) == {"error"} and set(body["error"]) == {"code", "message"} and body["error"]["message"], body
    return r.status_code, body["error"]["code"]


def same_minute(world, seconds=8):
    """Bộ đếm tính theo phút tròn, nên chờ sang phút mới nếu phút này sắp hết."""
    left = 60 - float(world.one("SELECT extract(second FROM clock_timestamp())"))
    if left < seconds:
        time.sleep(left + 0.05)


# --- Tạo và sửa site --------------------------------------------------------------------

def test_create_site_with_llm(world, client):
    t = world.tenant()
    r = client.post("/v1/sites", headers=admin(t), json={"sheet_url": SHEET, "llm": {"provider": "anthropic", "api_key": LLM_KEY}})
    body = r.json()
    assert r.status_code == 201
    assert body["site_key"].startswith("site_") and body["llm"] == {"provider": "anthropic", "model": "claude-opus-5-6", "key_last4": "x7Qa"}
    assert body["ingest"]["status"] == "queued" and uuid.UUID(body["ingest"]["job_id"]) and uuid.UUID(body["source"]["id"])
    assert (world.llm.checked, world.llm.made) == (1, [("anthropic", LLM_KEY, "claude-opus-5-6")])
    assert world.one("SELECT spreadsheet_id FROM sources") == "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
    saved = world.rows("SELECT * FROM llm_credentials")[0]
    assert LLM_KEY.encode() not in bytes(saved["key_encrypted"]) and security.decrypt(saved["key_encrypted"], body["id"]) == LLM_KEY
    with pytest.raises(Exception):
        security.decrypt(saved["key_encrypted"], uuid.uuid4())            # mã hóa gắn với site_id
    site = world.rows("SELECT daily_limit, daily_token_limit, log_retention_days, allowed_origins FROM sites")[0]
    assert site == {"daily_limit": 300, "daily_token_limit": 3_000_000, "log_retention_days": 90, "allowed_origins": []}


def test_create_site_without_llm_then_add_it(world, client):
    t = world.tenant()
    r = client.post("/v1/sites", headers=admin(t), json={"sheet_url": SHEET, "name": "Shop", "allowed_origins": [ORIGIN], "daily_limit": 5})
    site = r.json()
    assert r.status_code == 201 and site["llm"] is None and world.llm.checked == 0
    world.books["1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"] = world.build(**{"Bảng giá": PRICES})
    assert worker.work(world.worker, worker.claim(world.worker), fetch=world.fetch, embed=world.embed) == "succeeded"
    chat = lambda: client.post("/v1/chat", json={"message": "Chào"}, headers={"X-Site-Key": site["site_key"], "Origin": ORIGIN})
    assert chat().status_code == 409                                      # chưa có API key thì chưa trả lời được
    r = client.put(f"/v1/sites/{site['id']}/llm", headers=admin(t), json={"provider": "anthropic", "api_key": LLM_KEY, "model": "claude-x"})
    assert r.status_code == 200 and r.json() == {"provider": "anthropic", "model": "claude-x", "key_last4": "x7Qa"}
    world.llm.script(HELLO)
    assert chat().status_code == 200 and world.llm.made[-1] == ("anthropic", LLM_KEY, "claude-x")


@pytest.mark.parametrize("body, expected", [
    ({"llm": {"provider": "anthropic", "api_key": LLM_KEY}}, (400, "INVALID_REQUEST")),
    ({"sheet_url": SHEET, "llm": {"provider": "anthropic"}}, (400, "INVALID_REQUEST")),
    ({"sheet_url": SHEET, "daily_limit": 0}, (400, "INVALID_REQUEST")),
    ({"sheet_url": SHEET, "la": 1}, (400, "INVALID_REQUEST")),
    ({"sheet_url": SHEET, "allowed_origins": ["landing.example.vn"]}, (400, "INVALID_REQUEST")),
    ({"sheet_url": SHEET, "allowed_origins": ["https://*.example.vn"]}, (400, "INVALID_REQUEST")),
    ({"sheet_url": SHEET, "allowed_origins": ["https://landing.example.vn/trang"]}, (400, "INVALID_REQUEST")),
    ({"sheet_url": "https://example.com/a"}, (400, "INVALID_SHEET_URL")),
    ({"sheet_url": "http://169.254.169.254/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWx"}, (400, "INVALID_SHEET_URL")),
    ({"sheet_url": "https://docs.google.com.evil.vn/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWx"}, (400, "INVALID_SHEET_URL")),
    ({"sheet_url": "https://docs.google.com/spreadsheets/d/../../x"}, (400, "INVALID_SHEET_URL")),
    ({"sheet_url": SHEET, "llm": {"provider": "nhà khác", "api_key": LLM_KEY}}, (422, "LLM_PROVIDER_NOT_SUPPORTED"))])
def test_create_site_rejects(world, client, body, expected):
    assert error(client.post("/v1/sites", headers=admin(world.tenant()), json=body)) == expected
    assert world.one("SELECT count(*) FROM sites") == 0


def test_create_site_with_a_rejected_key(world, client):
    world.llm.check_error = LLMError("LLM_KEY_INVALID")
    r = client.post("/v1/sites", headers=admin(world.tenant()), json={"sheet_url": SHEET, "llm": {"provider": "anthropic", "api_key": LLM_KEY}})
    assert error(r) == (422, "INVALID_LLM_KEY") and world.one("SELECT count(*) FROM sites") == 0


@pytest.mark.parametrize("code, expected", [("LLM_MODEL_NOT_SUPPORTED", (422, "INVALID_LLM_MODEL")), ("LLM_MODEL_NOT_FOUND", (422, "INVALID_LLM_MODEL")),
                                            ("LLM_UNAVAILABLE", (503, "LLM_UNAVAILABLE"))])
def test_llm_check_errors(world, client, site, code, expected):
    world.llm.check_error = LLMError(code)
    r = client.put(f"/v1/sites/{site.id}/llm", headers=admin(site), json={"provider": "anthropic", "model": "claude-cu"})
    assert error(r) == expected and world.one("SELECT model FROM llm_credentials") == "fake-model"


def test_changing_the_model_keeps_the_key(world, client, site):
    url = f"/v1/sites/{site.id}/llm"
    r = client.put(url, headers=admin(site), json={"provider": "anthropic", "model": "claude-re-hon"})
    assert r.json() == {"provider": "anthropic", "model": "claude-re-hon", "key_last4": "x7Qa"}
    assert world.llm.made[-1] == ("anthropic", LLM_KEY, "claude-re-hon")
    assert error(client.put(url, headers=admin(site), json={"provider": "nhà khác"})) == (400, "INVALID_REQUEST")
    world.llm.check_error = LLMError("LLM_KEY_INVALID")
    assert error(client.put(url, headers=admin(site), json={"provider": "anthropic", "api_key": "sk-sai-12345"})) == (422, "INVALID_LLM_KEY")
    assert security.decrypt(world.one("SELECT key_encrypted FROM llm_credentials"), site.id) == LLM_KEY        # key cũ còn nguyên


def test_changing_only_the_key_keeps_the_model(world, client, site):
    """Không tự nhảy về model mặc định, vì model đó có thể đắt hơn model chủ website đã chọn."""
    url = f"/v1/sites/{site.id}/llm"
    client.put(url, headers=admin(site), json={"provider": "anthropic", "model": "claude-re-hon"})
    new = "sk-ant-api03-KEY-MOI-9999"
    for body in ({"provider": "anthropic", "api_key": new}, {"provider": "anthropic", "api_key": new, "model": None}):
        r = client.put(url, headers=admin(site), json=body)
        assert r.json() == {"provider": "anthropic", "model": "claude-re-hon", "key_last4": "9999"}
        assert world.llm.made[-1] == ("anthropic", new, "claude-re-hon")
    saved = world.one("SELECT model FROM llm_credentials"), security.decrypt(world.one("SELECT key_encrypted FROM llm_credentials"), site.id)
    assert saved == ("claude-re-hon", new)


def test_changing_the_company_needs_its_own_key(world, client, site):
    """Key của hãng này không bao giờ được gửi sang hãng khác."""
    url = f"/v1/sites/{site.id}/llm"
    for body in ({"provider": "openai"}, {"provider": "openai", "model": "gpt-6-luna"}):
        assert error(client.put(url, headers=admin(site), json=body)) == (400, "INVALID_REQUEST")
    assert not world.llm.made
    r = client.put(url, headers=admin(site), json={"provider": "openai", "api_key": "sk-proj-moi-5555"})
    assert r.json() == {"provider": "openai", "model": "gpt-6-luna", "key_last4": "5555"}                # không giữ tên model của hãng cũ
    assert world.llm.made == [("openai", "sk-proj-moi-5555", "gpt-6-luna")]
    assert client.get(f"/v1/sites/{site.id}", headers=admin(site)).json()["llm"]["provider"] == "openai"
    assert client.put(url, headers=admin(site), json={"provider": "openai", "api_key": "có dấu và khoảng trắng"}).status_code in (400, 422)


def test_update_site(world, client, site):
    r = client.patch(f"/v1/sites/{site.id}", headers=admin(site), json={"allowed_origins": ["http://localhost:8102"], "fallback_message": "Gọi em nhé"})
    assert r.status_code == 200 and r.json()["allowed_origins"] == ["http://localhost:8102"] and r.json()["fallback_message"] == "Gọi em nhé"
    assert r.json()["busy_message"] == BUSY
    assert client.patch(f"/v1/sites/{site.id}", headers=admin(site), json={"allowed_origins": []}).json()["allowed_origins"] == []
    for bad in ({"status": "x"}, {"site_key": "site_moi"}, {"tenant_id": str(uuid.uuid4())}, {"daily_token_limit": -1}):
        assert error(client.patch(f"/v1/sites/{site.id}", headers=admin(site), json=bad)) == (400, "INVALID_REQUEST")


def test_delete_site_removes_everything(world, client, ready):
    other = world.site()
    world.llm.script(HELLO)
    assert ask(client, ready).status_code == 200
    assert client.delete(f"/v1/sites/{ready.id}", headers=admin(ready)).status_code == 204
    for table in ("sources", "llm_credentials", "kb_versions", "kb_rows", "kb_chunks", "kb_rules", "ingest_jobs", "conversations", "messages"):
        assert world.one(f"SELECT count(*) FROM {table} WHERE site_id = %s", ready.id) == 0, table
    assert error(client.get(f"/v1/sites/{ready.id}", headers=admin(ready))) == (404, "NOT_FOUND")
    assert error(ask(client, ready)) == (401, "INVALID_KEY")
    assert world.one("SELECT count(*) FROM sites WHERE id = %s", other.id) == 1


# --- Khóa quản trị --------------------------------------------------------------------------

def test_admin_key_is_required(world, client, site):
    for headers in ({}, {"Authorization": "Bearer sai"}, {"Authorization": f"Basic {site.admin}"}, {"Authorization": f"Bearer {site.key}"},
                    {"Authorization": "Bearer "}):
        assert error(client.get("/v1/sites", headers=headers)) == (401, "INVALID_KEY")
        assert error(client.post(f"/v1/sites/{site.id}/ingest", headers=headers)) == (401, "INVALID_KEY")


def test_revoked_key_and_suspended_owner(world, client, site):
    assert client.get("/v1/sites", headers=admin(site)).status_code == 200
    world.rows("UPDATE tenants SET status = 'suspended'")
    assert error(client.get("/v1/sites", headers=admin(site))) == (401, "INVALID_KEY")
    world.rows("UPDATE tenants SET status = 'active'")
    world.rows("UPDATE admin_keys SET revoked_at = now()")
    assert error(client.get("/v1/sites", headers=admin(site))) == (401, "INVALID_KEY")


# --- API key của LLM không bao giờ lộ -----------------------------------------------------------

def test_api_key_never_appears_in_any_response(world):
    """Đi qua mọi API quản trị, kể cả các lỗi đầu vào và lỗi hệ thống, rồi tìm API key trong mọi phản hồi."""
    seen = []

    def keep(r):
        r.read()
        seen.append(r)
        assert LLM_KEY not in r.text and LLM_KEY not in str(r.headers), r.request.url
        assert LLM_KEY[:12] not in r.text
    app = create_app(db=world.api, make_provider=world.llm.make, embed=world.embed)
    c = TestClient(app, client=("203.0.113.5", 1), raise_server_exceptions=False)
    c.event_hooks = {"response": [keep]}
    t = world.tenant()
    h, llm = admin(t), {"provider": "anthropic", "api_key": LLM_KEY}
    post = lambda body, **kw: c.post("/v1/sites", headers=h, json=body, **kw)

    post({"llm": llm})                                                     # thiếu sheet_url
    post({"sheet_url": SHEET, "llm": {**llm, "model": 5}})
    post({"sheet_url": SHEET, "llm": {**llm, "la": LLM_KEY}})
    post({"sheet_url": SHEET, "llm": {"provider": "anthropic", "apikey": LLM_KEY}})
    post({"sheet_url": SHEET, "llm": LLM_KEY})
    post({"sheet_url": SHEET, "llm": {"provider": LLM_KEY, "api_key": LLM_KEY}})
    post({"sheet_url": SHEET, "llm": {"provider": "anthropic", "api_key": LLM_KEY * 20}})
    post({"sheet_url": SHEET, "llm": {"provider": "anthropic", "api_key": [LLM_KEY]}})
    post({"sheet_url": SHEET, "api_key": LLM_KEY})
    post({"sheet_url": LLM_KEY})
    c.post("/v1/sites", headers=h, content='{"llm": {"api_key": "%s", }' % LLM_KEY)
    c.post("/v1/sites", headers=h, content=LLM_KEY)
    c.post("/v1/sites", headers=h, data={"api_key": LLM_KEY})
    assert {r.status_code for r in seen} <= {400, 422}
    for e, status in ((LLMError("LLM_KEY_INVALID"), 422), (LLMError("LLM_MODEL_NOT_FOUND"), 422), (LLMError("LLM_UNAVAILABLE", True), 503),
                      (RuntimeError(f"key {LLM_KEY}"), 500)):
        world.llm.check_error = e
        assert post({"sheet_url": SHEET, "llm": llm}).status_code == status
    world.llm.check_error = None

    r = post({"sheet_url": SHEET, "llm": llm, "allowed_origins": [ORIGIN]})
    assert r.status_code == 201
    site, key = f"/v1/sites/{r.json()['id']}", r.json()["site_key"]
    world.books["1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"] = world.build(**{"Bảng giá": PRICES})
    worker.work(world.worker, worker.claim(world.worker), fetch=world.fetch, embed=world.embed)
    for e in (LLMError("LLM_KEY_INVALID"), RuntimeError(LLM_KEY)):
        world.llm.script(e)
        c.post("/v1/chat", json={"message": "Chào"}, headers={"X-Site-Key": key, "Origin": ORIGIN})
    assert (seen[-2].status_code, seen[-1].status_code) == (200, 500)
    c.put(site + "/llm", headers=h, json=llm)
    c.put(site + "/llm", headers=h, json={"provider": "anthropic"})
    c.put(site + "/llm", headers=h, json={**llm, "x": 1})
    for path in ("/v1/sites", site, site + "/sources", site + "/tabs", site + "/ingest/status", site + "/schedule", site + "/messages"):
        c.get(path, headers=h)
    assert c.get(site, headers=h).json()["llm"]["key_last4"] == "x7Qa"
    for table in ("sites", "sources", "messages", "ingest_jobs", "llm_credentials"):
        assert LLM_KEY not in str(world.rows(f"SELECT * FROM {table}")), table


# --- Ai được gọi /chat (mục 6.4) ------------------------------------------------------------------

def test_allowed_origin(world, client, ready):
    world.llm.script(HELLO)
    r = ask(client, ready)
    assert r.status_code == 200 and set(r.json()) == {"conversation_id", "answer", "outcome"}
    assert r.headers["access-control-allow-origin"] == ORIGIN and "Origin" in r.headers["vary"]


@pytest.mark.parametrize("origin", ["https://evil.example", "http://landing.example.vn", "https://landing.example.vn:8443",
                                    "https://landing.example.vn.evil.vn", "null", None])
def test_other_origins_are_refused(world, client, ready, origin):
    assert error(ask(client, ready, origin=origin)) == (403, "ORIGIN_NOT_ALLOWED")
    assert world.llm.sessions == [] and world.one("SELECT count(*) FROM rate_counters") == 0


@pytest.mark.parametrize("typed, sent", [
    ("HTTPS://Landing.Example.VN", "https://landing.example.vn"), ("https://landing.example.vn:443", "https://landing.example.vn"),
    ("http://landing.example.vn:80", "http://landing.example.vn"), ("http://localhost:8080", "http://localhost:8080"),
    ("https://landing.example.vn:80", "https://landing.example.vn:80")])
def test_origins_are_stored_the_way_browsers_send_them(world, client, ready, typed, sent):
    r = client.patch(f"/v1/sites/{ready.id}", headers=admin(ready), json={"allowed_origins": [typed]})
    assert r.json()["allowed_origins"] == [sent]
    world.llm.script(HELLO)
    assert ask(client, ready, origin=sent).status_code == 200


def test_empty_origin_list_refuses_every_browser(world, client):
    site = world.load(world.site(origins=()))
    assert error(ask(client, site)) == (403, "ORIGIN_NOT_ALLOWED")


def test_server_call_with_an_admin_key(world, client, ready):
    world.llm.script(HELLO)
    r = ask(client, ready, origin=None, **admin(ready))
    assert r.status_code == 200
    assert world.rows("SELECT bucket FROM rate_counters WHERE bucket LIKE 'ip:%%'") == []         # chỉ tính giới hạn theo site
    stranger = world.tenant("Chủ khác")
    assert error(ask(client, ready, origin=None, **admin(stranger))) == (403, "ORIGIN_NOT_ALLOWED")
    assert error(ask(client, ready, origin=None, Authorization="Bearer sai")) == (403, "ORIGIN_NOT_ALLOWED")


@pytest.mark.parametrize("origin", [ORIGIN, "https://evil.example"])
def test_preflight_always_passes(client, origin):
    r = client.options("/v1/chat", headers={"Origin": origin, "Access-Control-Request-Method": "POST",
                                            "Access-Control-Request-Headers": "content-type,x-site-key"})
    assert r.status_code in (200, 204) and r.headers["access-control-allow-origin"] in (origin, "*")
    assert "POST" in r.headers["access-control-allow-methods"] and "x-site-key" in r.headers["access-control-allow-headers"].lower()


def test_admin_api_has_no_cors(client, site):
    r = client.get("/v1/sites", headers={**admin(site), "Origin": ORIGIN})
    assert "access-control-allow-origin" not in r.headers


def test_every_page_can_read_why_it_was_refused(world, client, ready):
    """Trang bị từ chối vẫn đọc được mã lỗi, nhưng không nhận được gì về site."""
    evil = "https://evil.example"
    for r in (ask(client, ready, origin=evil), ask(client, ready, "x" * 501), ask(client, ready, conversation="abc"),
              client.post("/v1/chat", json={"message": "a"}, headers={"Origin": evil, "X-Site-Key": "sai"}),
              client.post("/v1/chat", content="{", headers={"Origin": evil, "X-Site-Key": ready.key})):
        assert r.status_code >= 400 and r.headers["access-control-allow-origin"] == r.request.headers["origin"]
        assert error(r) and "Bảng giá" not in r.text and "access-control-allow-credentials" not in r.headers


def test_browser_can_read_the_error_code(world, client, site):
    r = ask(client, site)
    assert error(r) == (409, "KNOWLEDGE_NOT_READY") and r.headers["access-control-allow-origin"] == ORIGIN


# --- Mã lỗi của /chat (mục 6.5) ----------------------------------------------------------------------

def test_chat_errors(world, client, ready):
    assert error(client.post("/v1/chat", json={"message": "a"}, headers={"Origin": ORIGIN})) == (401, "INVALID_KEY")
    assert error(client.post("/v1/chat", json={"message": "a"}, headers={"Origin": ORIGIN, "X-Site-Key": "site_sai"})) == (401, "INVALID_KEY")
    assert error(ask(client, ready, "x" * 501)) == (400, "MESSAGE_TOO_LONG")
    assert error(ask(client, ready, "   ")) == (400, "INVALID_REQUEST")
    assert error(ask(client, ready, conversation="abc")) == (400, "INVALID_REQUEST")
    assert error(ask(client, ready, conversation=str(uuid.uuid4()))) == (404, "NOT_FOUND")
    assert world.llm.sessions == [] and world.one("SELECT count(*) FROM messages") == 0
    world.llm.script(HELLO)
    assert ask(client, ready, "ế" * 500).status_code == 200                # đúng 500 ký tự thì được


@pytest.mark.parametrize("sql", ["UPDATE sites SET status = 'paused'", "UPDATE tenants SET status = 'suspended'"])
def test_paused_site(world, client, ready, sql):
    world.rows(sql)
    assert error(ask(client, ready)) == (403, "SITE_PAUSED")
    assert world.llm.sessions == []


def test_pausing_through_the_api(world, client, ready):
    assert client.patch(f"/v1/sites/{ready.id}", headers=admin(ready), json={"status": "paused"}).json()["status"] == "paused"
    assert error(ask(client, ready)) == (403, "SITE_PAUSED")
    client.patch(f"/v1/sites/{ready.id}", headers=admin(ready), json={"status": "active"})
    world.llm.script(HELLO)
    assert ask(client, ready).status_code == 200


def test_unknown_path_and_method(client):
    assert error(client.get("/v1/khong-co")) == (404, "NOT_FOUND")
    assert client.get("/v1/chat").status_code == 405 and "error" in client.get("/v1/chat").json()


def test_health(client):
    assert client.get("/v1/health").json() == {"status": "ok"}


@pytest.mark.parametrize("message", ["Giá bao nhiêu\0", "\ud800"], ids=["ký tự NUL", "nửa ký tự unicode"])
def test_unstorable_characters_do_not_crash_the_chat(world, ready, message):
    """PostgreSQL không lưu được các ký tự này. Phải từ chối hoặc bỏ đi TRƯỚC khi tốn tiền LLM, không được trả 500."""
    client = TestClient(create_app(db=world.api, make_provider=world.llm.make, embed=world.embed),
                        client=("203.0.113.5", 1), raise_server_exceptions=False)
    world.llm.script(HELLO)
    r = client.post("/v1/chat", content=json.dumps({"message": message}), headers={"X-Site-Key": ready.key, "Origin": ORIGIN, "Content-Type": "application/json"})
    assert r.status_code in (200, 400), r.text
    assert r.status_code == 200 or world.llm.sessions == []


def test_nul_is_refused_in_every_text_field(world, client, ready):
    site, h, bad = f"/v1/sites/{ready.id}", admin(ready), "a\0b"
    for method, url, body in (
            ("POST", "/v1/sites", {"sheet_url": SHEET, "name": bad}), ("POST", "/v1/sites", {"sheet_url": SHEET + bad}),
            ("POST", "/v1/sites", {"sheet_url": SHEET, "allowed_origins": ["https://a.vn\0"]}),
            ("PATCH", site, {"fallback_message": bad}), ("PATCH", site, {"busy_message": "\ud800"}), ("PATCH", site, {"name": bad}),
            ("PUT", site + "/llm", {"provider": "anthropic", "api_key": LLM_KEY + "\0"}), ("PUT", site + "/llm", {"provider": "anthropic", "model": bad}),
            ("PUT", site + "/schedule", {"mode": "interval", "interval_minutes": 60, "timezone": bad})):
        r = client.request(method, url, headers={**h, "Content-Type": "application/json"}, content=json.dumps(body))
        assert error(r) == (400, "INVALID_REQUEST"), (url, body)
    assert client.patch(site, headers=h, json={"name": "Trà 🍵\nMộc An"}).json()["name"] == "Trà 🍵\nMộc An"          # chữ bình thường vẫn được


def test_odd_text_from_the_llm_does_not_break_the_page(world, client, ready):
    """LLM đưa ký tự NUL vào tham số hoặc câu trả lời thì khách vẫn phải nhận được phản hồi."""
    world.llm.script(find("trà\0"), say("Dạ em chưa có thông tin ạ.\0", outcome="no_info"), repeat=True)
    r = ask(client, ready)
    assert r.status_code == 200 and "\0" not in r.json()["answer"]


# --- Yêu cầu quá lớn ---------------------------------------------------------------------------------

def test_large_requests_are_refused(world, client, ready):
    for url, headers in (("/v1/chat", {"X-Site-Key": ready.key, "Origin": ORIGIN}), ("/v1/sites", admin(ready)), ("/v1/khong-co", {})):
        r = client.post(url, content=b"x" * (config.MAX_BODY_BYTES + 1), headers=headers)
        assert error(r) == (413, "REQUEST_TOO_LARGE")
        assert r.headers.get("access-control-allow-origin") == headers.get("Origin")
    assert error(ask(client, ready, "x" * (config.MAX_BODY_BYTES - 200))) == (400, "MESSAGE_TOO_LONG")        # chưa tới giới hạn thì xử lý như thường


def test_reading_stops_at_the_body_limit():
    """Người gửi không ngừng thì cũng chỉ đọc tới giới hạn."""
    read, sent = [], []

    async def receive():
        read.append(1)
        assert len(read) < 200
        return {"type": "http.request", "body": b"x" * 1000, "more_body": True}

    async def send(message):
        sent.append(message)

    async def app(*a):
        raise AssertionError("không được chuyển tiếp")
    asyncio.run(BodyLimit(app)({"type": "http", "method": "POST", "path": "/v1/chat", "headers": []}, receive, send))
    assert sent[0]["status"] == 413 and len(read) == config.MAX_BODY_BYTES // 1000 + 1


def test_a_body_in_many_pieces_arrives_whole():
    pieces, got = [b'{"a"', b": ", b"1}"], []

    async def receive():
        return {"type": "http.request", "body": pieces.pop(0), "more_body": bool(pieces)}

    async def app(scope, receive, send):
        got.append(await receive())
    asyncio.run(BodyLimit(app)({"type": "http", "headers": []}, receive, None))
    assert got == [{"type": "http.request", "body": b'{"a": 1}', "more_body": False}]


# --- Giới hạn (mục 7.3) ---------------------------------------------------------------------------------

def limited(r, at_most):
    assert error(r) == (429, "RATE_LIMITED")
    assert 1 <= int(r.headers["retry-after"]) <= at_most
    return r


def test_ip_limit_per_minute(world, client, ready):
    world.llm.script(HELLO, repeat=True)
    same_minute(world)
    assert [ask(client, ready).status_code for _ in range(10)] == [200] * 10
    r = limited(ask(client, ready), 60)
    assert r.headers["access-control-allow-origin"] == ORIGIN and "Retry-After" in r.headers["access-control-expose-headers"]
    other = TestClient(client.app, client=("203.0.113.6", 1))
    assert ask(other, ready).status_code == 200                            # IP khác không bị ảnh hưởng
    assert ask(client, ready, origin=None, **admin(ready)).status_code == 200
    assert "203.0.113" not in str(world.rows("SELECT bucket FROM rate_counters"))                 # chỉ lưu IP dạng băm


def test_ip_limit_per_day(world, client, ready):
    world.llm.script(HELLO, repeat=True)
    assert ask(client, ready).status_code == 200
    world.rows("UPDATE rate_counters SET hits = 59 WHERE bucket LIKE 'ip:%%:day'")
    assert ask(client, ready).status_code == 200
    limited(ask(client, ready), 86400)


def test_ipv6_is_counted_by_network(world, client, ready):
    world.llm.script(HELLO, repeat=True)
    same_minute(world)
    from_ip = lambda ip: ask(TestClient(client.app, client=(ip, 1)), ready)
    assert [from_ip(f"2001:db8:1:1::{i}").status_code for i in range(1, 11)] == [200] * 10
    limited(from_ip("2001:db8:1:1::ffff"), 60)
    assert from_ip("2001:db8:1:2::1").status_code == 200


def test_forwarded_header_is_not_trusted(world, client, ready):
    world.llm.script(HELLO, repeat=True)
    same_minute(world)
    codes = [ask(client, ready, **{"X-Forwarded-For": f"198.51.100.{i}"}).status_code for i in range(11)]
    assert codes == [200] * 10 + [429]


def test_site_limit_per_hour(world, client, ready):
    world.llm.script(HELLO, repeat=True)
    same_minute(world, 15)
    call = lambda: ask(client, ready, origin=None, **admin(ready))
    assert {call().status_code for _ in range(75)} == {200}
    limited(call(), 3600)
    assert len(world.llm.sessions) == 75


def test_site_limit_per_day_is_configurable(world, client):
    site = world.load(world.site(daily_limit=2))
    world.llm.script(HELLO, repeat=True)
    same_minute(world)
    assert [ask(client, site).status_code for _ in range(2)] == [200, 200]
    limited(ask(client, site), 86400)
    limited(ask(client, site, origin=None, **admin(site)), 86400)          # khóa quản trị cũng chịu giới hạn theo site


def test_token_limit_per_day(world, client):
    site = world.load(world.site(daily_token_limit=200))
    world.llm.script(HELLO, repeat=True)                                   # mỗi lần 120 token
    same_minute(world)
    assert ask(client, site).json()["outcome"] == "smalltalk"
    assert ask(client, site).status_code == 200
    r = limited(ask(client, site), 86400)
    midnight = world.one("SELECT extract(epoch FROM date_trunc('day', now(), 'Asia/Ho_Chi_Minh') + interval '1 day' - now())::int")
    assert abs(int(r.headers["retry-after"]) - midnight) <= 5              # đúng tới nửa đêm giờ Việt Nam
    assert len(world.llm.sessions) == 2


def test_tokens_of_a_failed_call_count_towards_the_limit(world, client):
    site = world.load(world.site(daily_token_limit=200))
    world.llm.script(LLMError("LLM_BAD_OUTPUT", input_tokens=190, output_tokens=60))
    same_minute(world)
    assert ask(client, site).json()["outcome"] == "error"
    assert world.rows("SELECT input_tokens, output_tokens FROM messages WHERE role = 'assistant'") == [{"input_tokens": 190, "output_tokens": 60}]
    limited(ask(client, site), 86400)


def test_token_limit_reached_in_the_middle_of_a_turn(world, client):
    site = world.load(world.site(daily_token_limit=200))
    world.llm.script(query(tokens=(180, 40)), say("không tới bước này", "x"))
    r = ask(client, site)
    assert r.status_code == 200 and (r.json()["outcome"], r.json()["answer"]) == ("error", BUSY)
    assert len(world.llm.session.steps) == 1
    assert world.one("SELECT error_code FROM messages WHERE role = 'assistant'") == "DAILY_TOKENS_USED"


def test_ingest_limit_per_hour(world, client, site):
    same_minute(world)
    call = lambda: client.post(f"/v1/sites/{site.id}/ingest", headers=admin(site), json={})
    assert {call().status_code for _ in range(10)} == {202}
    limited(call(), 3600)


# --- Nạp ngay và trạng thái ------------------------------------------------------------------------------

def test_ingest_requests_are_merged(world, client, site):
    world.rows("INSERT INTO ingest_jobs (site_id, trigger) VALUES (%s, 'schedule')", site.id)
    url = f"/v1/sites/{site.id}/ingest"
    first = client.post(url, headers=admin(site))
    assert first.status_code == 202 and first.json()["status"] == "queued"
    assert client.post(url, headers=admin(site), json={"force": True}).json() == first.json()
    assert client.post(url, headers=admin(site), json={"force": False}).json() == first.json()
    assert world.rows("SELECT trigger, force, status FROM ingest_jobs") == [{"trigger": "manual", "force": True, "status": "queued"}]
    assert error(client.post(url, headers=admin(site), json={"force": "có"})) == (400, "INVALID_REQUEST")
    worker.claim(world.worker)
    assert client.post(url, headers=admin(site)).json()["job_id"] != first.json()["job_id"]       # job đang chạy thì xếp thêm một job chờ


def test_ingest_status_and_job_details(world, client, site):
    status = lambda: client.get(f"/v1/sites/{site.id}/ingest/status", headers=admin(site)).json()
    assert status()["active"] is None and status()["last_job"] is None
    world.load(site)
    s = status()
    assert s["last_job"]["status"] == "succeeded" and s["active"]["row_count"] == 9 and s["active"]["id"] == str(world.active(site))
    assert s["usage"]["daily_limit"] == 300 and s["usage"]["near_limit"] is False
    world.put(site, {"Bảng giá": PRICES[:2]})
    job = world.ingest(site)
    s = status()
    assert (s["last_job"]["status"], s["last_job"]["held_reason"]) == ("held", "ROWS_DROPPED")
    assert s["active"]["id"] == str(world.active(site)) and "NO_RULES_TAB" in [i["code"] for i in s["issues"]]
    detail = client.get(f"/v1/sites/{site.id}/ingest/jobs/{job.id}", headers=admin(site)).json()
    assert detail["issues"] == s["issues"] and detail["held_reason"] == "ROWS_DROPPED"
    assert error(client.get(f"/v1/sites/{site.id}/ingest/jobs/{uuid.uuid4()}", headers=admin(site))) == (404, "NOT_FOUND")


def test_status_warns_at_80_percent(world, client):
    site = world.load(world.site(daily_limit=5))
    world.llm.script(HELLO, repeat=True)
    near = lambda: client.get(f"/v1/sites/{site.id}/ingest/status", headers=admin(site)).json()["usage"]["near_limit"]
    same_minute(world)
    [ask(client, site) for _ in range(3)]
    assert near() is False
    ask(client, site)
    assert near() is True


def test_tabs_and_changing_a_kind(world, client, ready):
    url = f"/v1/sites/{ready.id}/tabs"
    tabs = {t["title"]: t for t in client.get(url, headers=admin(ready)).json()["tabs"]}
    assert {t: (r["kind"], r["row_count"]) for t, r in tabs.items()} == {"Bảng giá": ("data", 4), "Thông tin": ("text", 3), "Quy tắc": ("rules", 2)}
    t = tabs["Thông tin"]
    r = client.put(f"{url}/{t['source_id']}/{t['gid']}", headers=admin(ready), json={"kind": "ignore"})
    assert r.status_code == 200 and "Nguyễn Huệ" in world.everything(ready)                       # chỉ có hiệu lực từ lần nạp sau
    assert world.ingest(ready).status == "succeeded" and "Nguyễn Huệ" not in world.everything(ready)
    after = {t["title"]: t for t in client.get(url, headers=admin(ready)).json()["tabs"]}
    assert after["Thông tin"]["kind"] == "ignore" and after["Thông tin"]["ignore_reason"]
    assert error(client.put(f"{url}/{t['source_id']}/12345", headers=admin(ready), json={"kind": "ignore"})) == (404, "NOT_FOUND")
    for bad in ({"kind": "x"}, {"kind": "data", "header_row": 0}, {}):
        assert error(client.put(f"{url}/{t['source_id']}/{t['gid']}", headers=admin(ready), json=bad)) == (400, "INVALID_REQUEST")


# --- Lịch ------------------------------------------------------------------------------------------------

def test_schedule_crud(world, client, site):
    url, h = f"/v1/sites/{site.id}/schedule", admin(site)
    assert error(client.get(url, headers=h)) == (404, "NOT_FOUND")
    r = client.put(url, headers=h, json={"enabled": True, "mode": "daily", "daily_times": ["12:00", "06:00", "06:00"], "timezone": "Asia/Ho_Chi_Minh"})
    assert r.status_code == 200 and r.json()["daily_times"] == ["06:00", "12:00"] and r.json()["interval_minutes"] is None
    assert world.one("SELECT next_run_at > now() AND next_run_at <= now() + interval '1 day' AND "
                     "to_char(next_run_at AT TIME ZONE 'Asia/Ho_Chi_Minh', 'HH24:MI') IN ('06:00', '12:00') FROM schedules")
    r = client.put(url, headers=h, json={"mode": "interval", "interval_minutes": 15})
    assert r.json() == client.get(url, headers=h).json() and r.json()["daily_times"] is None and r.json()["interval_minutes"] == 15
    assert world.one("SELECT next_run_at BETWEEN now() + interval '14 minutes' AND now() + interval '16 minutes' FROM schedules")
    assert client.put(url, headers=h, json={"enabled": False, "mode": "interval", "interval_minutes": 60}).json()["enabled"] is False
    assert client.delete(url, headers=h).status_code == 204 and client.get(url, headers=h).status_code == 404


@pytest.mark.parametrize("body", [
    {"mode": "interval", "interval_minutes": 14}, {"mode": "interval", "interval_minutes": 10081}, {"mode": "interval"},
    {"mode": "daily"}, {"mode": "daily", "daily_times": []}, {"mode": "daily", "daily_times": ["25:00"]}, {"mode": "daily", "daily_times": ["sáng"]},
    {"mode": "daily", "interval_minutes": 60}, {"mode": "weekly"}, {"mode": "interval", "interval_minutes": 60, "timezone": "Sao/Hoa"}, {}])
def test_schedule_validation(world, client, site, body):
    assert error(client.put(f"/v1/sites/{site.id}/schedule", headers=admin(site), json=body)) == (400, "INVALID_REQUEST")
    assert world.one("SELECT count(*) FROM schedules") == 0


# --- Thêm, gỡ sheet ----------------------------------------------------------------------------------------

def test_add_a_sheet(world, client, ready):
    url, h = f"/v1/sites/{ready.id}/sources", admin(ready)
    r = client.post(url, headers=h, json={"sheet_url": SHEET})
    assert r.status_code == 201 and r.json()["ingest"]["status"] == "queued"
    assert client.post(url, headers=h, json={"sheet_url": SHEET}).status_code == 409
    assert error(client.post(url, headers=h, json={"sheet_url": "https://example.com"})) == (400, "INVALID_SHEET_URL")
    listed = client.get(url, headers=h).json()["sources"]
    assert len(listed) == 2 and listed[1]["id"] == r.json()["id"]
    world.books["1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"] = world.build(**{"Chi nhánh": INFO})
    assert worker.work(world.worker, worker.claim(world.worker), fetch=world.fetch, embed=world.embed) == "succeeded"
    assert set(world.tabs(ready)) == {"Bảng giá", "Thông tin", "Quy tắc", "Chi nhánh"}


def test_removing_the_only_sheet(world, client, ready):
    source = ready.sources[ready.sheets[0]]
    assert client.delete(f"/v1/sites/{ready.id}/sources/{source}", headers=admin(ready)).status_code == 204
    for table in ("sources", "kb_tabs", "kb_rows", "kb_chunks", "kb_rules"):
        assert world.one(f"SELECT count(*) FROM {table}") == 0, table        # xóa ngay, không chờ lần nạp sau
    assert error(ask(client, ready)) == (409, "KNOWLEDGE_NOT_READY")
    assert world.one("SELECT count(*) FROM kb_versions WHERE status = 'active'") == 0
    assert error(client.delete(f"/v1/sites/{ready.id}/sources/{source}", headers=admin(ready))) == (404, "NOT_FOUND")


def test_removing_one_of_two_sheets(world, client):
    site = world.site(sheets=2)
    world.put(site.sheets[0], {"Bảng giá": PRICES})
    world.put(site.sheets[1], {"Thông tin": INFO})
    assert world.ingest(site).status == "succeeded"
    assert client.delete(f"/v1/sites/{site.id}/sources/{site.sources[site.sheets[1]]}", headers=admin(site)).status_code == 204
    assert "Nguyễn Huệ" not in world.everything(site) and len(world.names(site)) == 4
    world.llm.script(find("địa chỉ", limit=20), say("Dạ em chưa có thông tin ạ.", outcome="no_info"))
    assert ask(client, site).json()["outcome"] == "no_info"
    assert "Nguyễn Huệ" not in str(world.llm.session.last)
    assert world.ingest(site).status == "succeeded"                          # sheet đã gỡ không bị tính là 'mất dòng'


def test_removing_the_last_sheet_with_data_leaves_only_rules(world, client):
    """Còn mỗi tab quy tắc thì cũng là chưa có tri thức."""
    site = world.site(sheets=2)
    world.put(site.sheets[0], {"Bảng giá": PRICES})
    world.put(site.sheets[1], {"Quy tắc": [["Luôn xưng em"]]})
    world.ingest(site)
    client.delete(f"/v1/sites/{site.id}/sources/{site.sources[site.sheets[0]]}", headers=admin(site))
    assert error(ask(client, site)) == (409, "KNOWLEDGE_NOT_READY")


# --- Lưu tin nhắn --------------------------------------------------------------------------------------------

def test_messages_are_saved_and_filtered(world, client, ready):
    world.llm.script(find("giá"), say("Dạ em chưa có thông tin ạ.", outcome="no_info"), HELLO)
    first = ask(client, ready, "Có ship đi Huế không?").json()
    assert ask(client, ready, "Cảm ơn em", first["conversation_id"]).json()["conversation_id"] == first["conversation_id"]
    url = f"/v1/sites/{ready.id}/messages"
    rows = client.get(url, headers=admin(ready)).json()["messages"]
    assert [(m["question"], m["answer"], m["outcome"]) for m in rows] == [
        ("Cảm ơn em", "Dạ em chào anh/chị ạ.", "smalltalk"), ("Có ship đi Huế không?", "Dạ em chưa có thông tin ạ.", "no_info")]
    assert rows[1]["input_tokens"] == 200 and rows[1]["output_tokens"] == 40 and rows[1]["latency_ms"] >= 0
    assert rows[1]["trace"][0]["tool"] == "search_knowledge" and rows[1]["trace"][0]["ids"]
    assert [m["outcome"] for m in client.get(url, headers=admin(ready), params={"outcome": "no_info"}).json()["messages"]] == ["no_info"]
    assert len(client.get(url, headers=admin(ready), params={"limit": 1}).json()["messages"]) == 1
    assert error(client.get(url, headers=admin(ready), params={"limit": "x"})) == (400, "INVALID_REQUEST")
    assert error(client.get(url, headers=admin(ready), params={"outcome": "khong_co"})) == (400, "INVALID_REQUEST")
    for outcome in ("answered", "clarify", "off_topic", "smalltalk", "check_failed", "error"):
        assert client.get(url, headers=admin(ready), params={"outcome": outcome}).status_code == 200


def test_history_is_the_last_six_pairs(world, client, ready):
    conversation = world.one("INSERT INTO conversations (site_id) VALUES (%s) RETURNING id", ready.id)
    for i in range(8):
        for role in ("user", "assistant"):
            world.rows("INSERT INTO messages (site_id, conversation_id, role, content) VALUES (%s, %s, %s, %s)", ready.id, conversation, role, f"{role} {i}")
    world.llm.script(HELLO)
    ask(client, ready, "Câu mới", str(conversation))
    history = [dict(m) for m in world.llm.session.history]
    assert history == [{"role": r, "content": f"{r} {i}"} for i in range(2, 8) for r in ("user", "assistant")] + [{"role": "user", "content": "Câu mới"}]


@pytest.mark.parametrize("phone", ["0901234567", "0901 234 567", "0901.234.567", "0901-234-567", "+84901234567", "+84 901 234 567", "02838221234",
                                   "84901234567"])
def test_customer_contacts_are_masked_before_saving(world, client, ready, phone):
    world.llm.script(find(f"gọi lại {phone} hoặc an.nguyen+1@gmail.com"), say("Dạ em chưa có thông tin ạ.", outcome="no_info"))
    ask(client, ready, f"Gọi lại cho anh số {phone} hoặc an.nguyen+1@gmail.com nhé, gói 299.000đ")
    saved = str(world.rows("SELECT * FROM messages"))
    assert phone not in saved and "gmail" not in saved
    assert "299.000đ" in world.one("SELECT content FROM messages WHERE role = 'user'")            # giá tiền thì giữ nguyên
    assert phone in world.llm.session.history[-1]["content"]                 # LLM vẫn nhận đúng câu của khách


def test_customer_email_repeated_by_the_bot_is_masked(world, client, ready):
    """Lược đồ ghi messages.content 'đã che số điện thoại và email', nên câu trả lời nhắc lại email của khách cũng phải che."""
    world.llm.script(say("Dạ em đã nhận email an.nguyen@gmail.com của anh ạ.", outcome="smalltalk"))
    assert "an.nguyen@gmail.com" in ask(client, ready, "Email của anh là an.nguyen@gmail.com").json()["answer"]
    assert "an.nguyen@gmail.com" not in str(world.rows("SELECT * FROM messages"))


@pytest.mark.parametrize("text", ["(+84) 901 234 567", "(84) 901234567", "0084901234567", "(028) 3822 1234", "(0901) 234 567", "0901  234  567"])
def test_more_ways_to_write_a_phone_number(text):
    assert mask(f"Gọi {text} nhé") == "Gọi [số điện thoại] nhé"


@pytest.mark.parametrize("text", ["Gói 299.000đ - 1.200.000đ", "Từ 8:00 đến 21:00 ngày 31/12/2026", "Tối đa 2.990.000đ/năm", "Mã 12345", "Dưới 10 triệu"])
def test_prices_and_dates_are_not_masked(text):
    assert mask(text) == text


def test_the_shop_hotline_stays_in_the_saved_answer():
    answer = "Dạ em gọi lại số 0901.234.567 và an@gmail.com, hoặc anh gọi 0909 888 777, shop@tra.vn ạ."
    assert mask_repeated("Số anh là 0901 234 567, An@gmail.com", answer) == \
        "Dạ em gọi lại số [số điện thoại] và [email], hoặc anh gọi 0909 888 777, shop@tra.vn ạ."


def test_a_phone_sent_as_a_number_is_masked_in_the_trace(world, client, ready):
    world.llm.script(query(filters=[{"column": "gia", "op": "eq", "value": 901234567, "unit": None}]), HELLO)
    ask(client, ready, "Số anh là 0901234567")
    assert "901234567" not in str(world.rows("SELECT * FROM messages"))


def test_the_api_recovers_after_the_database_drops_its_connections(world, client):
    assert client.get("/v1/health").status_code == 200
    for _ in range(2):
        assert world.one("SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE usename = 'chatbot_api' AND datname = current_database()") > 0
        assert client.get("/v1/health").status_code == 200


def test_llm_errors_do_not_break_the_page(world, client, ready):
    world.llm.script(LLMError("LLM_KEY_INVALID"))
    r = ask(client, ready)
    assert r.status_code == 200 and (r.json()["outcome"], r.json()["answer"]) == ("error", BUSY)
    saved = client.get(f"/v1/sites/{ready.id}/messages", headers=admin(ready), params={"outcome": "error"}).json()["messages"]
    assert [m["error_code"] for m in saved] == ["LLM_KEY_INVALID"]
    llm = client.get(f"/v1/sites/{ready.id}", headers=admin(ready)).json()["llm"]
    assert llm["last_error_code"] == "LLM_KEY_INVALID" and llm["last_error_at"]
    client.put(f"/v1/sites/{ready.id}/llm", headers=admin(ready), json={"provider": "anthropic", "api_key": "sk-moi-12345678"})
    assert client.get(f"/v1/sites/{ready.id}", headers=admin(ready)).json()["llm"]["last_error_code"] is None


def test_full_conversation_through_the_api(world, client, ready):
    row = lambda s: s.last["rows"][0]["id"]
    world.llm.script(query(filters=[{"column": "gia", "op": "lt", "value": 400000, "unit": "đ/tháng"}]),
                     lambda s: say("Dạ có gói Cơ bản, giá 299.000đ/tháng ạ.", row(s)))
    r = ask(client, ready, "Gói nào dưới 400k?").json()
    assert (r["outcome"], r["answer"]) == ("answered", "Dạ có gói Cơ bản, giá 299.000đ/tháng ạ.")
    system = world.llm.session.system
    assert "Luôn xưng em với khách" in system and "bang_gia" in system and "Thông tin" in system
