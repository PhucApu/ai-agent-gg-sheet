"""Tính lần nạp kế tiếp của một lịch."""
import datetime as dt
from zoneinfo import ZoneInfo


def next_run(mode: str, interval_minutes: int | None, daily_times: list[dt.time] | None, timezone: str,
             now: dt.datetime) -> dt.datetime:
    """now phải có múi giờ. Kết quả luôn sau now, nên hệ thống ngừng lâu cũng không chạy bù."""
    if mode == "interval":
        return now + dt.timedelta(minutes=interval_minutes)
    zone = ZoneInfo(timezone)
    today = now.astimezone(zone).date()
    runs = [dt.datetime.combine(today + dt.timedelta(days=d), t, zone) for d in (0, 1, 2) for t in daily_times]
    return min(r for r in runs if r > now)
