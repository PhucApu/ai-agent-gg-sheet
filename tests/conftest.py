import io

import psycopg
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from psycopg.rows import dict_row

from app import config
from app.db import Database
from app.ingest.organize import organize
from app.ingest.sheet import parse
from support import World

# Đặt ngay khi nạp file này để không kiểm thử nào chạm được vào database thật.
config.DB_NAME = TEST_DB = "chatbot_test"


def build(**tabs) -> bytes:
    """tabs: tên tab -> hàm nhận worksheet, hoặc danh sách các dòng."""
    wb = Workbook()
    wb.remove(wb.active)
    for name, content in tabs.items():
        ws = wb.create_sheet(name)
        if callable(content):
            content(ws)
        else:
            for row in content:
                ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
def read():
    def _read(content, override=None, title="Tab"):
        issues = []
        book = parse(build(**{title: content}), "Test")
        return organize(book.tabs[0], issues, override), [i.code for i in issues]
    return _read


# --- Kiểm thử tích hợp với PostgreSQL thật ---------------------------------------

@pytest.fixture(scope="session")
def server():
    """Tạo database thử rồi xóa đi. Khóa ở mức máy chủ để hai lần chạy cùng lúc phải chờ nhau."""
    admin = psycopg.connect(config.dsn("owner").replace(f"dbname={TEST_DB}", "dbname=postgres"),
                            autocommit=True, connect_timeout=5)
    admin.execute("SET lock_timeout = '180s'")
    admin.execute("SELECT pg_advisory_lock(hashtext(%s))", (TEST_DB,))
    admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    admin.execute(f"CREATE DATABASE {TEST_DB}")
    admin.execute(f"ALTER DATABASE {TEST_DB} SET synchronous_commit = off")          # chạy nhanh hơn, không đổi kết quả
    try:
        with psycopg.connect(config.dsn("owner"), autocommit=True, row_factory=dict_row) as owner:
            assert owner.info.dbname == TEST_DB
            owner.execute((config.ROOT / "db" / "schema.sql").read_text("utf-8"))
            api, work = Database("api"), Database("worker", 4)
            yield owner, api, work
            api.close()
            work.close()
    finally:
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        admin.close()


@pytest.fixture
def world(server):
    """Database trống và các đồ giả cho một kiểm thử."""
    owner, api, work = server
    owner.execute("UPDATE sites SET active_version_id = NULL")
    owner.execute("DELETE FROM tenants")                  # xóa theo mọi dữ liệu của site, nhanh hơn TRUNCATE khi ít dòng
    owner.execute("DELETE FROM rate_counters")
    return World(owner, api, work, build)


@pytest.fixture
def client(world):
    """Trình duyệt giả của khách, địa chỉ IP cố định."""
    from app.main import create_app
    app = create_app(db=world.api, make_provider=world.llm.make, embed=world.embed)
    with TestClient(app, client=("203.0.113.5", 50000)) as c:
        yield c
