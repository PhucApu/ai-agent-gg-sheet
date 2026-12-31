"""Hàng đợi, khôi phục, lịch và dọn dẹp trên PostgreSQL thật (mục 4.7, 4.8)."""
import datetime as dt
import threading
import time
from types import SimpleNamespace

import psycopg
import pytest

from app import worker
from app.ingest import pipeline
from support import PRICES, products

UTC = dt.UTC


def jobs(world, site, *cols):
    return [tuple(r.values()) for r in world.rows(f"SELECT {', '.join(cols)} FROM ingest_jobs WHERE site_id = %s ORDER BY created_at, id", site.id)]


def kill(world, job, minutes=6):
    """Worker chết: job vẫn 'running' nhưng không còn tín hiệu."""
    world.rows("UPDATE ingest_jobs SET heartbeat_at = now() - make_interval(mins => %s) WHERE id = %s", minutes, job["id"])


# --- Hàng đợi ------------------------------------------------------------------------

def test_claim_takes_the_oldest_job_first(world):
    a, b = world.site(), world.site()
    first, second = world.enqueue(b), world.enqueue(a)
    job = worker.claim(world.worker)
    assert (job["id"], job["status"], job["attempts"]) == (first, "running", 1) and job["heartbeat_at"]
    assert worker.claim(world.worker)["id"] == second
    assert worker.claim(world.worker) is None


def test_one_running_job_per_site(world):
    a, b = world.site(), world.site()
    world.enqueue(a)
    running = worker.claim(world.worker)
    waiting = world.enqueue(a)
    assert worker.claim(world.worker) is None                       # site A đang có job chạy
    other = world.enqueue(b)
    assert worker.claim(world.worker)["id"] == other                # site B không bị vướng
    world.rows("UPDATE ingest_jobs SET status = 'succeeded' WHERE id = %s", running["id"])
    assert worker.claim(world.worker)["id"] == waiting


def test_two_workers_never_take_the_same_job(world):
    sites = [world.site() for _ in range(6)]
    wanted = {world.enqueue(s) for s in sites}
    taken, start = [], threading.Barrier(4)

    def loop():
        start.wait()
        while job := worker.claim(world.worker):
            taken.append(job["id"])
    threads = [threading.Thread(target=loop) for _ in range(4)]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    assert len(taken) == 6 and set(taken) == wanted


# --- Khôi phục ------------------------------------------------------------------------

def test_dead_job_is_retried_at_most_three_times(world):
    site = world.site()
    world.enqueue(site, "manual", True)
    for attempt in (1, 2, 3):
        job = worker.claim(world.worker)
        assert (job["attempts"], job["force"], job["trigger"]) == (attempt, True, "manual")
        kill(world, job)
        worker.recover(world.worker)
    assert worker.claim(world.worker) is None
    assert jobs(world, site, "status", "error_code", "attempts") == [("failed", "WORKER_LOST", n) for n in (1, 2, 3)]


def test_live_job_is_not_recovered(world):
    site = world.site()
    world.enqueue(site)
    kill(world, worker.claim(world.worker), minutes=4)
    worker.recover(world.worker)
    assert jobs(world, site, "status") == [("running",)]


def test_dead_job_merges_into_the_waiting_one(world):
    site = world.site()
    world.enqueue(site, "manual", True)
    dead = worker.claim(world.worker)
    waiting = world.enqueue(site, "schedule")
    kill(world, dead)
    worker.recover(world.worker)
    assert jobs(world, site, "id", "status", "trigger", "force") == [
        (dead["id"], "failed", "manual", True), (waiting, "queued", "manual", True)]


def test_recovered_job_loads_the_data(world):
    site = world.site()
    world.put(site, {"Bảng giá": PRICES})
    world.enqueue(site)
    kill(world, worker.claim(world.worker))
    worker.recover(world.worker)
    assert worker.work(world.worker, worker.claim(world.worker), fetch=world.fetch, embed=world.embed) == "succeeded"
    assert len(world.names(site)) == 4


@pytest.mark.parametrize("replaced", [True, False], ids=["đã có bản mới hơn", "job mới chưa chạy"])
def test_zombie_cannot_overwrite_a_newer_version(world, replaced):
    """Worker cũ bị treo lúc tính vector, tỉnh lại sau khi job của nó đã bị coi là chết."""
    site = world.load(world.site(), {"Bảng giá": PRICES})
    world.put(site, {"Bảng giá": products(5)})                      # dữ liệu cũ mà worker treo đang cầm
    world.enqueue(site)
    zombie = worker.claim(world.worker)

    def slow_embed(texts, timeout=120):
        kill(world, zombie)
        worker.recover(world.worker)
        if replaced:
            world.put(site, {"Bảng giá": products(9)})
            job = worker.claim(world.worker)
            assert pipeline.run(world.worker, {**job, "force": True}, fetch=world.fetch, embed=world.embed) == "succeeded"
        return world.embed(texts)

    assert worker.work(world.worker, zombie, fetch=world.fetch, embed=slow_embed) == "failed"
    if replaced:
        assert len(world.names(site, column="ten_san_pham")) == 9
    else:
        assert world.names(site)[0] == "Cơ bản"
    assert world.one("SELECT status FROM ingest_jobs WHERE id = %s", zombie["id"]) == "failed"
    assert world.one("SELECT error_code FROM ingest_jobs WHERE id = %s", zombie["id"]) == "WORKER_LOST"
    assert world.one("SELECT count(*) FROM kb_versions WHERE status = 'active'") == 1


def test_zombie_cannot_report_a_failure_over_the_recovery(world):
    site = world.site()
    world.enqueue(site)
    zombie = worker.claim(world.worker)
    kill(world, zombie)
    worker.recover(world.worker)
    worker.work(world.worker, zombie, fetch=world.fetch, embed=world.embed)          # sheet không tồn tại
    assert jobs(world, site, "status", "error_code") == [("failed", "WORKER_LOST"), ("queued", None)]


def fast_heartbeat(monkeypatch):
    """Rút 30 giây chờ giữa hai lần báo tín hiệu xuống 20 ms."""
    class Fast(threading.Event):
        def wait(self, timeout=None):
            assert timeout == 30                                   # mục 4.1: cập nhật mỗi 30 giây
            return super().wait(0.02)
    monkeypatch.setattr(worker, "threading", SimpleNamespace(Event=Fast, Thread=threading.Thread))


def fetch_after_heartbeat(world, job):
    """Đọc sheet lâu tới khi thấy tín hiệu mới."""
    def fetch(sheet_id):
        for _ in range(60):
            if world.one("SELECT heartbeat_at > now() - interval '1 minute' FROM ingest_jobs WHERE id = %s", job["id"]):
                return world.fetch(sheet_id)
            time.sleep(0.02)
        raise AssertionError("không thấy tín hiệu")
    return fetch


def test_heartbeat_while_working(world, monkeypatch):
    site = world.site()
    world.put(site, {"Bảng giá": PRICES})
    world.enqueue(site)
    job = worker.claim(world.worker)
    kill(world, job, minutes=4)
    fast_heartbeat(monkeypatch)
    assert worker.work(world.worker, job, fetch=fetch_after_heartbeat(world, job), embed=world.embed) == "succeeded"


def test_heartbeat_survives_a_brief_database_error(world, monkeypatch):
    """Một lần báo tín hiệu bị lỗi không được làm mất hẳn tín hiệu, nếu không job đang chạy tốt sẽ bị coi là chết sau 5 phút."""
    site = world.site()
    world.put(site, {"Bảng giá": PRICES})
    world.enqueue(site)
    job = worker.claim(world.worker)
    kill(world, job, minutes=4)
    fast_heartbeat(monkeypatch)
    monkeypatch.setattr(threading, "excepthook", lambda args: None)

    class Flaky:
        failed = False

        def scope(self, site_id=None, tenant_id=None):
            if threading.current_thread() is not threading.main_thread() and not self.failed:
                self.failed = True
                raise psycopg.OperationalError("mất kết nối trong chốc lát")
            return world.worker.scope(site_id, tenant_id)
    assert worker.work(Flaky(), job, fetch=fetch_after_heartbeat(world, job), embed=world.embed) == "succeeded"


# --- Lịch ------------------------------------------------------------------------------

def schedule(world, site, due, mode="interval", every=60, times=None, enabled=True):
    world.rows("INSERT INTO schedules (site_id, enabled, mode, interval_minutes, daily_times, next_run_at) VALUES (%s, %s, %s, %s, %s, %s)",
               site.id, enabled, mode, every, times, due)


def next_at(world, site):
    return world.one("SELECT next_run_at FROM schedules WHERE site_id = %s", site.id)


NOW = dt.datetime(2026, 12, 31, 3, 0, tzinfo=UTC)                   # 10:00 giờ Việt Nam


def test_schedule_creates_one_job_after_a_long_outage(world):
    site = world.site()
    schedule(world, site, NOW - dt.timedelta(days=3))
    assert worker.run_schedules(world.worker, NOW) == 1
    assert jobs(world, site, "trigger", "status", "force") == [("schedule", "queued", False)]
    assert next_at(world, site) == NOW + dt.timedelta(minutes=60)
    assert worker.run_schedules(world.worker, NOW) == 0


def test_schedule_not_due_or_disabled(world):
    early, off = world.site(), world.site()
    schedule(world, early, NOW + dt.timedelta(minutes=1))
    schedule(world, off, NOW - dt.timedelta(days=1), enabled=False)
    assert worker.run_schedules(world.worker, NOW) == 0
    assert world.one("SELECT count(*) FROM ingest_jobs") == 0


def test_schedule_leaves_a_waiting_job_alone(world):
    site = world.site()
    manual = world.enqueue(site, "manual", True)
    schedule(world, site, NOW)
    worker.run_schedules(world.worker, NOW)
    assert jobs(world, site, "id", "trigger", "force") == [(manual, "manual", True)]
    assert next_at(world, site) > NOW


def test_schedule_may_wait_behind_a_running_job(world):
    site = world.site()
    world.enqueue(site)
    worker.claim(world.worker)
    schedule(world, site, NOW)
    worker.run_schedules(world.worker, NOW)
    assert jobs(world, site, "trigger", "status") == [("manual", "running"), ("schedule", "queued")]


def test_daily_schedule_uses_the_local_time_zone(world):
    site = world.site()
    schedule(world, site, NOW, "daily", None, [dt.time(6), dt.time(12)])
    worker.run_schedules(world.worker, NOW)
    assert next_at(world, site) == dt.datetime(2026, 12, 31, 5, 0, tzinfo=UTC)          # 12:00 hôm nay
    worker.run_schedules(world.worker, NOW + dt.timedelta(hours=2))
    assert next_at(world, site) == dt.datetime(2026, 12, 31, 23, 0, tzinfo=UTC)         # 06:00 ngày mai


def test_scheduled_job_runs_end_to_end(world):
    site = world.load(world.site(), {"Bảng giá": PRICES})
    schedule(world, site, NOW)
    worker.run_schedules(world.worker, NOW)
    assert worker.work(world.worker, worker.claim(world.worker), fetch=world.fetch, embed=world.embed) == "skipped"


# --- Dọn dẹp ---------------------------------------------------------------------------

def statuses(world, site):
    return sorted(r["status"] for r in world.rows("SELECT status FROM kb_versions WHERE site_id = %s", site.id))


def test_retired_version_is_kept_for_an_hour(world):
    site = world.load(world.site(), {"Bảng giá": PRICES})
    world.ingest(site)
    worker.clean(world.worker)
    assert statuses(world, site) == ["active", "retired"]
    world.rows("UPDATE kb_versions SET retired_at = now() - interval '61 minutes' WHERE status = 'retired'")
    worker.clean(world.worker)
    assert statuses(world, site) == ["active"]
    assert world.one("SELECT count(*) FROM kb_rows") == 4 and world.one("SELECT count(*) FROM kb_chunks") == 4
    assert world.one("SELECT count(*) FROM ingest_jobs") == 2                  # lịch sử nạp vẫn còn


def test_only_an_outdated_held_version_is_deleted(world):
    site = world.load(world.site(), {"Bảng giá": products(10)})
    world.put(site, {"Bảng giá": products(2)})
    assert world.ingest(site).status == "held"
    worker.clean(world.worker)
    assert statuses(world, site) == ["active", "held"]
    assert world.ingest(site, force=True).status == "succeeded"
    worker.clean(world.worker)
    assert statuses(world, site) == ["active", "retired"]


def test_failed_versions_are_deleted(world):
    site = world.site()
    world.rows("INSERT INTO kb_versions (site_id, status, embedding_model) VALUES (%s, 'failed', 'x')", site.id)
    worker.clean(world.worker)
    assert statuses(world, site) == []


def test_old_conversations_and_counters_are_deleted_for_every_site(world):
    short, long = world.site(log_retention_days=7), world.site(log_retention_days=90)
    for site in (short, long):
        for days in (1, 8, 91):
            c = world.one("INSERT INTO conversations (site_id, last_message_at) VALUES (%s, now() - make_interval(days => %s)) RETURNING id", site.id, days)
            world.rows("INSERT INTO messages (site_id, conversation_id, role, content) VALUES (%s, %s, 'user', %s)", site.id, c, f"{days} ngày")
    world.rows("INSERT INTO rate_counters VALUES ('cũ', now() - interval '3 days', 1), ('mới', now(), 1)")
    worker.clean(world.worker)
    left = lambda s: {r["content"] for r in world.rows("SELECT content FROM messages WHERE site_id = %s", s.id)}
    assert left(short) == {"1 ngày"} and left(long) == {"1 ngày", "8 ngày"}
    assert [r["bucket"] for r in world.rows("SELECT bucket FROM rate_counters")] == ["mới"]
