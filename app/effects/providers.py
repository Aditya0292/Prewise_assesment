from dataclasses import dataclass
from datetime import datetime, time, timedelta
from hashlib import sha256
from typing import Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.runtime import BookingRequest, MessageRequest, Slot

DEFAULT_ZONE = "Asia/Kolkata"
SLOT_LENGTH = timedelta(minutes=30)


@dataclass(frozen=True)
class Receipt:
    reference: str
    join_url: str | None = None


class ProviderError(RuntimeError):
    def __init__(self, code: str, disposition: str):
        self.code = code
        self.disposition = disposition
        super().__init__(code)


class DeliveryPort(Protocol):
    def send(self, request: MessageRequest) -> Receipt: ...

    def lookup(self, key: str) -> Receipt | None: ...


class CalendarEffects(Protocol):
    def availability(self, after: datetime, zone: str) -> tuple[Slot, ...]: ...

    def is_available(self, slot: Slot, now: datetime) -> bool: ...

    def book(self, request: BookingRequest) -> Receipt: ...

    def cancel(self, reference: str, key: str) -> Receipt: ...

    def lookup(
        self, key: str, *, cancellation_of: str | None = None
    ) -> Receipt | None: ...


def candidate_slots(after: datetime, zone: str) -> tuple[Slot, ...]:
    local = ZoneInfo(zone)
    first_day = after.astimezone(local).date() + timedelta(days=1)
    return tuple(
        Slot(starts.isoformat(), starts, starts)
        for offset in range(3)
        for hour in (11, 15)
        for starts in (
            datetime.combine(first_day + timedelta(days=offset), time(hour), local),
        )
    )


class SimulatedProvider:
    """A local provider ledger, committed separately from the outbox acknowledgement."""

    def __init__(self, engine: Engine):
        self.engine = engine
        self.fail_booking = False

    def lookup(self, key: str, *, cancellation_of: str | None = None) -> Receipt | None:
        with self.engine.connect() as connection:
            ref = connection.scalar(
                text("SELECT reference FROM simulated_effects WHERE action_key = :key"),
                {"key": key},
            )
        return Receipt(ref) if ref else None

    def availability(self, after: datetime, zone: str) -> tuple[Slot, ...]:
        with self.engine.connect() as connection:
            busy = set(
                connection.execute(
                    text("""
                SELECT starts_at FROM simulated_effects WHERE kind = 'BOOK' AND NOT cancelled
            """)
                ).scalars()
            )
        return tuple(
            slot for slot in candidate_slots(after, zone) if slot.starts_at not in busy
        )

    def send(self, request: MessageRequest) -> Receipt:
        return self._commit(request.action_key, "SEND", message=request.text)

    def is_available(self, slot: Slot, now: datetime) -> bool:
        with self.engine.connect() as connection:
            busy = connection.scalar(
                text("""
                SELECT EXISTS (SELECT FROM simulated_effects WHERE kind = 'BOOK'
                               AND NOT cancelled AND starts_at = :start)
            """),
                {"start": slot.starts_at},
            )
        return now < slot.expires_at and not busy

    def book(self, request: BookingRequest) -> Receipt:
        if self.fail_booking:
            raise ProviderError("calendar_rejected", "permanent")
        return self._commit(request.action_key, "BOOK", starts=request.slot.starts_at)

    def cancel(self, reference: str, key: str) -> Receipt:
        return self._commit(key, "CANCEL", cancelled_reference=reference)

    def _commit(
        self,
        key: str,
        kind: str,
        *,
        starts=None,
        message=None,
        cancelled_reference=None,
    ) -> Receipt:
        reference = f"simulated-{kind.lower()}-{sha256(key.encode()).hexdigest()[:32]}"
        with self.engine.begin() as connection:
            result = connection.scalar(
                text("""
                INSERT INTO simulated_effects (action_key, kind, reference, starts_at, message)
                VALUES (:key, :kind, :ref, :starts, :message) ON CONFLICT DO NOTHING RETURNING reference
            """),
                {
                    "key": key,
                    "kind": kind,
                    "ref": reference,
                    "starts": starts,
                    "message": message,
                },
            )
            if result is None:
                result = connection.scalar(
                    text(
                        "SELECT reference FROM simulated_effects WHERE action_key = :key"
                    ),
                    {"key": key},
                )
            if result is None:
                raise ProviderError("slot_unavailable", "permanent")
            if cancelled_reference:
                changed = connection.scalar(
                    text("""
                    UPDATE simulated_effects SET cancelled = TRUE WHERE reference = :ref AND kind = 'BOOK'
                    RETURNING reference
                """),
                    {"ref": cancelled_reference},
                )
                if changed is None:
                    raise ProviderError("calendar_rejected", "permanent")
        return Receipt(result)
