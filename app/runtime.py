from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4


def utc_now() -> datetime:
    return datetime.now(UTC)


def new_id() -> UUID:
    return uuid4()


@dataclass(frozen=True)
class Turn:
    id: str
    text: str


@dataclass(frozen=True)
class ExtractionRequest:
    turns: tuple[Turn, ...]
    prompt_version: str
    system: str = ""
    data_json: str = ""
    timeout_seconds: float = 5.0
    repair: bool = False


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class ModelResponse:
    text: str
    model: str
    usage: TokenUsage | None = None


@dataclass(frozen=True)
class Slot:
    id: str
    starts_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class BookingRequest:
    slot: Slot
    action_key: str


@dataclass(frozen=True)
class MessageRequest:
    destination_ref: str
    text: str
    action_key: str


class ModelPort(Protocol):
    def extract(self, request: ExtractionRequest) -> str | ModelResponse: ...


class CalendarPort(Protocol):
    def availability(self, after: datetime) -> tuple[Slot, ...]: ...

    def book(self, request: BookingRequest) -> str: ...


class MessengerPort(Protocol):
    def send(self, request: MessageRequest) -> str: ...


class FakeProviderError(RuntimeError):
    pass


@dataclass
class FakeModel:
    calls: list[ExtractionRequest] = field(default_factory=list)
    outcomes: deque[str | ModelResponse | Exception] = field(default_factory=deque)

    def extract(self, request: ExtractionRequest) -> str | ModelResponse:
        self.calls.append(request)
        if not self.outcomes:
            raise FakeProviderError("No synthetic model response configured")
        response = self.outcomes.popleft()
        if isinstance(response, Exception):
            raise response
        return response


@dataclass
class FakeCalendar:
    slots: tuple[Slot, ...] = ()
    availability_calls: list[datetime] = field(default_factory=list)
    booking_calls: list[BookingRequest] = field(default_factory=list)
    bookings: dict[str, str] = field(default_factory=dict)
    fail_booking: bool = False

    def availability(self, after: datetime) -> tuple[Slot, ...]:
        self.availability_calls.append(after)
        return tuple(
            slot
            for slot in self.slots
            if slot.starts_at >= after and slot.expires_at > after
        )

    def book(self, request: BookingRequest) -> str:
        self.booking_calls.append(request)
        if request.action_key in self.bookings:
            return self.bookings[request.action_key]
        if self.fail_booking or request.slot not in self.slots:
            raise FakeProviderError("Synthetic booking failed")
        reference = f"simulated-booking-{len(self.bookings) + 1}"
        self.bookings[request.action_key] = reference
        return reference


@dataclass
class FakeMessenger:
    calls: list[MessageRequest] = field(default_factory=list)
    deliveries: dict[str, str] = field(default_factory=dict)
    fail_send: bool = False

    def send(self, request: MessageRequest) -> str:
        self.calls.append(request)
        if request.action_key in self.deliveries:
            return self.deliveries[request.action_key]
        if self.fail_send:
            raise FakeProviderError("Synthetic delivery failed")
        reference = f"simulated-message-{len(self.deliveries) + 1}"
        self.deliveries[request.action_key] = reference
        return reference
