"""Kết nối database. Mọi truy vấn dữ liệu của site phải đi qua scope()."""
from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import config


class Database:
    def __init__(self, user: str, max_size: int = 10):
        self.pool = ConnectionPool(
            config.dsn(user), min_size=1, max_size=max_size, open=True, kwargs={"row_factory": dict_row},
            check=ConnectionPool.check_connection,       # bỏ kết nối đã chết sau khi database khởi động lại
        )

    @contextmanager
    def scope(self, site_id=None, tenant_id=None):
        """Mở một transaction chỉ thấy dữ liệu của site hoặc chủ website này."""
        with self.pool.connection() as conn, conn.transaction():
            conn.execute(
                "SELECT set_config('app.site_id', %s, true), set_config('app.tenant_id', %s, true)",
                (str(site_id or ""), str(tenant_id or "")),
            )
            yield conn

    def close(self):
        self.pool.close()
