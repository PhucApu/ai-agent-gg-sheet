"""Giới hạn lượt hỏi và token (mục 7.3), đếm trong bảng rate_counters."""
import datetime as dt

IP_LIMITS = (("minute", 10), ("day", 60))
SITE_PER_HOUR = 75
INGEST_PER_HOUR = 10


def hit(db, bucket: str, period: str, amount: int = 1) -> tuple[int, int]:
    """Cộng vào bộ đếm. Trả về (tổng trong kỳ, số giây còn lại của kỳ)."""
    with db.scope() as c:
        r = c.execute(
            "INSERT INTO rate_counters (bucket, window_start, hits) VALUES (%s, date_trunc(%s, now(), 'Asia/Ho_Chi_Minh'), %s) "
            "ON CONFLICT (bucket, window_start) DO UPDATE SET hits = rate_counters.hits + EXCLUDED.hits "
            "RETURNING hits, window_start, now() AS now", (f"{bucket}:{period}", period, amount)).fetchone()
    length = {"minute": dt.timedelta(minutes=1), "hour": dt.timedelta(hours=1), "day": dt.timedelta(days=1)}[period]
    return r["hits"], max(1, int((r["window_start"] + length - r["now"]).total_seconds()))


def used(db, bucket: str, period: str) -> int:
    return hit(db, bucket, period, 0)[0]
