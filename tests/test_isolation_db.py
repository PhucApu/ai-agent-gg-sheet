"""Site A không đọc được dữ liệu của site B (mục 3.5)."""
import uuid

import psycopg
import pytest
from psycopg.errors import InsufficientPrivilege
from psycopg.types.json import Jsonb

from support import INFO, ORIGIN, PRICES, FakeEmbed, find, gid, say

SEES_ALL = {"sites", "sources", "schedules", "ingest_jobs"}          # mục 3.5: worker thấy việc của mọi site


def fill(world, site, mark):
    """Ghi thẳng bằng owner một dòng vào MỌI bảng có dữ liệu của site."""
    source = site.sources[site.sheets[0]]
    one = world.one
    v = one("INSERT INTO kb_versions (site_id, status, embedding_model) VALUES (%s, 'active', 'x') RETURNING id", site.id)
    world.rows("UPDATE sites SET active_version_id = %s WHERE id = %s", v, site.id)
    t = one("INSERT INTO kb_tabs (site_id, version_id, source_id, sheet_gid, kind, name, title) VALUES (%s, %s, %s, 1, 'data', 'bang', %s) RETURNING id",
            site.id, v, source, mark)
    r = one("INSERT INTO kb_rows (site_id, version_id, tab_id, row_number, data, display) VALUES (%s, %s, %s, 2, %s, %s) RETURNING id",
            site.id, v, t, Jsonb({"x": mark}), Jsonb({"x": mark}))
    world.rows("INSERT INTO kb_chunks (site_id, version_id, tab_id, row_id, content, content_plain, content_hash, embedding) "
               "VALUES (%s, %s, %s, %s, %s, %s, 'h', %s::vector)", site.id, v, t, r, mark, mark, FakeEmbed.vector(mark))
    world.rows("INSERT INTO kb_rules (site_id, version_id, tab_id, position, content) VALUES (%s, %s, %s, 1, %s)", site.id, v, t, mark)
    world.rows("INSERT INTO tab_settings (source_id, site_id, sheet_gid, kind) VALUES (%s, %s, 1, 'data')", source, site.id)
    site.job = one("INSERT INTO ingest_jobs (site_id, trigger, status) VALUES (%s, 'manual', 'succeeded') RETURNING id", site.id)
    world.rows("INSERT INTO ingest_issues (job_id, site_id, severity, code, message) VALUES (%s, %s, 'warning', 'X', %s)", site.job, site.id, mark)
    world.rows("INSERT INTO schedules (site_id, mode, interval_minutes, next_run_at) VALUES (%s, 'interval', 60, now())", site.id)
    site.conversation = one("INSERT INTO conversations (site_id) VALUES (%s) RETURNING id", site.id)
    world.rows("INSERT INTO messages (site_id, conversation_id, role, content) VALUES (%s, %s, 'user', %s)", site.id, site.conversation, mark)
    return site


@pytest.fixture
def two(world):
    return fill(world, world.site(world.tenant("Chủ A")), "AAA"), fill(world, world.site(world.tenant("Chủ B")), "BBB")


def tables(world) -> dict[str, str]:
    """Mọi bảng có dữ liệu của site -> cột chứa mã site. Lấy từ database để bảng thêm sau này cũng được kiểm tra."""
    return {"sites": "id"} | {r["table_name"]: "site_id" for r in world.rows(
        "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' AND column_name = 'site_id'")}


def seen(db, table, column, **scope):
    with db.scope(**scope) as c:
        return {r["s"] for r in c.execute(f"SELECT {column} AS s FROM {table}").fetchall()}


def test_every_site_table_has_row_level_security(world):
    assert len(tables(world)) == 14
    off = world.rows("SELECT relname FROM pg_class WHERE relname = ANY(%s) AND NOT relrowsecurity", list(tables(world)))
    assert off == []
    owned = world.rows("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tableowner IN ('chatbot_api', 'chatbot_worker')")
    assert owned == []                                                 # chủ bảng thì bỏ qua RLS


def test_api_role_sees_only_the_current_site(world, two):
    a, b = two
    for table, column in tables(world).items():
        assert seen(world.api, table, column, site_id=a.id) == {a.id}, table
        assert seen(world.api, table, column, site_id=b.id) == {b.id}, table


def test_api_role_sees_nothing_without_a_scope(world, two):
    for table, column in tables(world).items():
        assert seen(world.api, table, column) == set(), table


def test_scope_does_not_leak_to_the_next_transaction(world, two):
    from app.db import Database
    db = Database("api", 1)                                            # một kết nối duy nhất, dùng lại nhiều lần
    try:
        assert seen(db, "messages", "site_id", site_id=two[0].id) == {two[0].id}
        assert seen(db, "messages", "site_id") == set()
        with pytest.raises(RuntimeError):
            with db.scope(two[0].id):
                raise RuntimeError
        assert seen(db, "messages", "site_id") == set()
    finally:
        db.close()


def test_tenant_scope_opens_only_the_site_list(world, two):
    a, _ = two
    for table, column in tables(world).items():
        assert seen(world.api, table, column, tenant_id=a.tenant.id) == ({a.id} if table == "sites" else set()), table


def test_worker_role_sees_only_the_current_site(world, two):
    a, b = two
    for table, column in tables(world).items():
        if table == "llm_credentials":
            continue
        assert seen(world.worker, table, column, site_id=a.id) == ({a.id, b.id} if table in SEES_ALL else {a.id}), table
        assert seen(world.worker, table, column) == ({a.id, b.id} if table in SEES_ALL else set()), table


@pytest.mark.parametrize("role, table", [("worker", "llm_credentials"), ("worker", "admin_keys"), ("worker", "tenants"),
                                         ("api", "admin_keys"), ("api", "tenants")])
def test_tables_a_role_may_not_read(world, two, role, table):
    with pytest.raises(InsufficientPrivilege):
        with getattr(world, role).scope(two[0].id) as c:
            c.execute(f"SELECT * FROM {table}")


@pytest.mark.parametrize("function", ["find_admin('x'::bytea)", "find_site('x')"])
def test_worker_may_not_use_the_lookup_functions(world, function):
    with pytest.raises(InsufficientPrivilege):
        with world.worker.scope() as c:
            c.execute(f"SELECT {function}")


def test_api_role_cannot_write_to_another_site(world, two):
    a, b = two
    with world.api.scope(a.id) as c:
        for table in ("messages", "conversations", "sources", "schedules", "llm_credentials", "tab_settings", "kb_versions", "kb_rows"):
            assert c.execute(f"DELETE FROM {table} WHERE site_id = %s", (b.id,)).rowcount == 0, table
        assert c.execute("UPDATE sites SET name = 'x' WHERE id = %s", (b.id,)).rowcount == 0
        assert c.execute("UPDATE ingest_jobs SET force = true WHERE site_id = %s", (b.id,)).rowcount == 0
    for sql in ("INSERT INTO conversations (site_id) VALUES (%s)", "INSERT INTO ingest_jobs (site_id, trigger) VALUES (%s, 'manual')",
                "INSERT INTO sources (site_id, spreadsheet_id, verify_code) VALUES (%s, 's', 'v')"):
        with pytest.raises(InsufficientPrivilege), world.api.scope(a.id) as c:
            c.execute(sql, (b.id,))


def test_worker_cannot_change_the_site_or_data_of_another_site(world, two):
    a, b = two
    with world.worker.scope(a.id) as c:
        for sql in ("UPDATE sites SET name = 'x' WHERE id = %s", "UPDATE sources SET lost_code = 'x' WHERE site_id = %s",
                    "DELETE FROM kb_versions WHERE site_id = %s", "DELETE FROM kb_rows WHERE site_id = %s", "DELETE FROM messages WHERE site_id = %s"):
            assert c.execute(sql, (b.id,)).rowcount == 0, sql


def test_rows_cannot_point_across_sites(world, two):
    """Khóa ngoại kép: dòng của site A không gắn được vào bản tri thức hay cuộc trò chuyện của site B."""
    a, b = two
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        world.rows("UPDATE sites SET active_version_id = %s WHERE id = %s", world.active(b), a.id)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        world.rows("INSERT INTO messages (site_id, conversation_id, role, content) VALUES (%s, %s, 'user', 'x')", a.id, b.conversation)


# --- Qua API ----------------------------------------------------------------------------------

BODIES = {("PATCH", ""): {"name": "x"}, ("PUT", "/llm"): {"provider": "anthropic", "api_key": "sk-test-12345678"},
          ("POST", "/sources"): {"sheet_url": "https://docs.google.com/spreadsheets/d/" + "x" * 30},
          ("PUT", "/tabs/{source_id}/{gid}"): {"kind": "ignore"}, ("PUT", "/schedule"): {"mode": "interval", "interval_minutes": 15}}


def test_admin_key_gets_404_on_every_route_of_another_site(world, two, client):
    a, b = two
    before = world.rows("SELECT * FROM sites WHERE id = %s", b.id)
    routes = [(m, r.path) for r in client.app.routes if "{site_id}" in r.path for m in r.methods]
    assert len(routes) == 16                                            # đủ các đường dẫn quản trị ở mục 6.2
    for method, path in routes:
        body = BODIES.get((method, path.removeprefix("/v1/sites/{site_id}")))
        for target in (b.id, uuid.uuid4()):                             # của người khác hay không tồn tại đều giống nhau
            url = path.format(site_id=target, source_id=b.sources[b.sheets[0]], gid=1, job_id=b.job)
            r = client.request(method, url, json=body, headers={"Authorization": f"Bearer {a.admin}"})
            assert (r.status_code, r.json()["error"]["code"]) == (404, "NOT_FOUND"), (method, path, r.text)
            assert "BBB" not in r.text
    assert world.rows("SELECT * FROM sites WHERE id = %s", b.id) == before
    assert world.one("SELECT count(*) FROM ingest_jobs WHERE status = 'queued'") == 0 and world.llm.checked == 0


def test_ids_of_another_site_are_unknown_inside_my_site(world, two, client):
    a, b = two
    mine, me = f"/v1/sites/{a.id}", {"Authorization": f"Bearer {a.admin}"}
    theirs = b.sources[b.sheets[0]]
    for method, url, body in (("DELETE", f"{mine}/sources/{theirs}", None), ("PUT", f"{mine}/tabs/{theirs}/1", {"kind": "ignore"}),
                              ("GET", f"{mine}/ingest/jobs/{b.job}", None)):
        assert client.request(method, url, json=body, headers=me).status_code == 404, url
    assert world.one("SELECT count(*) FROM sources WHERE id = %s", theirs) == 1


def test_lists_show_only_my_data(world, two, client):
    a, b = two
    me = {"Authorization": f"Bearer {a.admin}"}
    assert [s["id"] for s in client.get("/v1/sites", headers=me).json()["sites"]] == [str(a.id)]
    for part in ("", "/sources", "/tabs", "/ingest/status", "/schedule", "/messages"):
        r = client.get(f"/v1/sites/{a.id}{part}", headers=me)
        assert r.status_code == 200 and "BBB" not in r.text and str(b.id) not in r.text


def test_conversation_of_another_site_is_not_found(world, two, client):
    a, b = two
    r = client.post("/v1/chat", json={"conversation_id": str(b.conversation), "message": "Chào"}, headers={"X-Site-Key": a.key, "Origin": ORIGIN})
    assert (r.status_code, r.json()["error"]["code"]) == (404, "NOT_FOUND")
    assert world.llm.sessions == []


# --- Nạp và tìm khi hệ thống có nhiều site ------------------------------------------------------

def test_loading_a_site_reads_only_its_own_sheets(world):
    a, b = world.site(), world.site()
    world.put(a, {"Bảng giá": PRICES})
    world.put(b, {"Nội bộ của B": INFO})
    job = world.ingest(a)
    assert world.fetched == a.sheets
    assert job.status == "succeeded" and set(world.tabs(a)) == {"Bảng giá"}


def test_two_sites_answer_from_their_own_data(world, client):
    a, b = world.site(), world.site()
    world.load(a, {"Bảng giá": PRICES})
    world.load(b, {"Bảng giá": [PRICES[0], ["Gói riêng của B", "777k", "Ai cũng được"]]})
    for site, own, other in ((a, "Cơ bản", "Gói riêng của B"), (b, "Gói riêng của B", "Cơ bản")):
        world.llm.script(find("gói cơ bản và gói riêng", limit=20), say("Dạ có ạ.", "x", outcome="clarify"))
        r = client.post("/v1/chat", json={"message": "Có gói nào?"}, headers={"X-Site-Key": site.key, "Origin": ORIGIN})
        assert r.status_code == 200
        found = str(world.llm.session.last)
        assert own in found and other not in found
        assert gid("Bảng giá") == world.tabs(site)["Bảng giá"]["sheet_gid"]
