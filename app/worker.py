"""Tiến trình chạy nền: lấy việc nạp trong hàng đợi, chạy lịch, khôi phục và dọn dẹp (mục 4.7, 4.8)."""
import datetime as dt
import logging
import threading
import time

from .db import Database
from .ingest import pipeline
from .schedule import next_run

log = logging.getLogger("worker")

CLAIM = """
UPDATE ingest_jobs SET status = 'running', attempts = attempts + 1, heartbeat_at = now()
WHERE id = (
  SELECT j.id FROM ingest_jobs j
  WHERE j.status = 'queued'
    AND NOT EXISTS (SELECT 1 FROM ingest_jobs r WHERE r.site_id = j.site_id AND r.status = 'running')
  ORDER BY j.created_at LIMIT 1 FOR UPDATE OF j SKIP LOCKED)
RETURNING *
"""

RECOVER = """
WITH dead AS (
  UPDATE ingest_jobs SET status = 'failed', finished_at = now(), error_code = 'WORKER_LOST'
  WHERE status = 'running' AND heartbeat_at < now() - interval '5 minutes'
  RETURNING site_id, trigger, force, attempts
)
INSERT INTO ingest_jobs (site_id, trigger, force, attempts)
SELECT site_id, trigger, force, attempts FROM dead WHERE attempts < 3
ON CONFLICT (site_id) WHERE status = 'queued'
DO UPDATE SET force = ingest_jobs.force OR EXCLUDED.force,
  trigger = CASE WHEN EXCLUDED.trigger = 'manual' THEN 'manual' ELSE ingest_jobs.trigger END
"""


def claim(db: Database) -> dict | None:
    with db.scope() as c:
        return c.execute(CLAIM).fetchone()


def recover(db: Database) -> None:
    with db.scope() as c:
        c.execute(RECOVER)


def work(db: Database, job: dict, **kw) -> str:
    stop = threading.Event()

    def beat():
        while not stop.wait(30):
            try:
                with db.scope() as c:
                    c.execute("UPDATE ingest_jobs SET heartbeat_at = now() WHERE id = %s AND status = 'running'", (job["id"],))
            except Exception:                             # mất kết nối trong chốc lát thì thử lại ở nhịp sau
                log.warning("không ghi được tín hiệu của job %s", job["id"])

    threading.Thread(target=beat, daemon=True).start()
    try:
        return pipeline.run(db, job, **kw)
    finally:
        stop.set()


def run_schedules(db: Database, now: dt.datetime | None = None) -> int:
    now = now or dt.datetime.now(dt.UTC)
    with db.scope() as c:
        due = c.execute("SELECT * FROM schedules WHERE enabled AND next_run_at <= %s FOR UPDATE SKIP LOCKED", (now,)).fetchall()
        for s in due:
            c.execute("INSERT INTO ingest_jobs (site_id, trigger) VALUES (%s, 'schedule') "
                      "ON CONFLICT (site_id) WHERE status = 'queued' DO NOTHING", (s["site_id"],))
            c.execute("UPDATE schedules SET next_run_at = %s WHERE site_id = %s",
                      (next_run(s["mode"], s["interval_minutes"], s["daily_times"], s["timezone"], now), s["site_id"]))
    return len(due)


def clean(db: Database) -> None:
    with db.scope() as c:
        sites = c.execute("SELECT id, log_retention_days FROM sites").fetchall()
        c.execute("DELETE FROM rate_counters WHERE window_start < now() - interval '2 days'")
    for s in sites:                                       # RLS bắt buộc dọn lần lượt từng site
        with db.scope(s["id"]) as c:
            c.execute("DELETE FROM kb_versions WHERE (status = 'retired' AND retired_at < now() - interval '1 hour') OR status = 'failed'")
            c.execute("DELETE FROM kb_versions v WHERE status = 'held' AND EXISTS "
                      "(SELECT 1 FROM kb_versions n WHERE n.created_at > v.created_at)")
            c.execute("DELETE FROM conversations WHERE last_message_at < now() - make_interval(days => %s)", (s["log_retention_days"],))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    db, minute, hour = Database("worker", 4), 0.0, 0.0
    log.info("sẵn sàng")
    while True:
        try:
            if time.monotonic() - minute > 60:
                minute = time.monotonic()
                recover(db)
                run_schedules(db)
            if time.monotonic() - hour > 3600:
                hour = time.monotonic()
                clean(db)
            if job := claim(db):
                log.info("nạp site %s: %s", job["site_id"], work(db, job))
                continue
        except Exception:
            log.exception("lỗi trong vòng lặp")
            time.sleep(5)
        time.sleep(1)


if __name__ == "__main__":
    main()
