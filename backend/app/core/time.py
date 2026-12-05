"""Time helpers. Storage is always UTC; business dates use the configured business timezone."""

from datetime import UTC, date, datetime, time, timedelta

from app.core.config import get_settings


def utcnow() -> datetime:
    return datetime.now(UTC)


def business_today() -> date:
    return utcnow().astimezone(get_settings().tz).date()


def business_day_bounds_utc(day: date) -> tuple[datetime, datetime]:
    """Return [start, end) of a business day (in the business timezone) expressed in UTC."""
    tz = get_settings().tz
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = start + timedelta(days=1)
    return start.astimezone(UTC), end.astimezone(UTC)
