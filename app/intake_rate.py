from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.engine import Engine


def take_intake_slot(
    engine: Engine, source: str, now: datetime, limit: int, window: int
) -> int:
    """Return zero on admission, or seconds until the next fixed window."""
    timestamp = int(now.timestamp())
    start = datetime.fromtimestamp(timestamp - timestamp % window, tz=UTC)
    with engine.begin() as connection:
        accepted = connection.execute(
            text("""
                INSERT INTO intake_rate_limits (source, window_start, requests)
                VALUES (:source, :start, 1)
                ON CONFLICT (source) DO UPDATE SET window_start = EXCLUDED.window_start,
                    requests = CASE WHEN intake_rate_limits.window_start = EXCLUDED.window_start
                                    THEN intake_rate_limits.requests + 1 ELSE 1 END
                WHERE intake_rate_limits.window_start < EXCLUDED.window_start
                    OR (intake_rate_limits.window_start = EXCLUDED.window_start
                        AND intake_rate_limits.requests < :limit)
                RETURNING requests
            """),
            {"source": source, "start": start, "limit": limit},
        ).scalar_one_or_none()
    return 0 if accepted else window - timestamp % window
