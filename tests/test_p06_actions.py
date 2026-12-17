from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError

from app.decisions.workflow import ConversationWorkflow
from app.effects.google_calendar import GoogleCalendar
from app.effects.providers import ProviderError, SimulatedProvider, candidate_slots
from app.effects.store import claim, replay_failed
from app.effects.worker import DeliveryWorker, safe_join_url
from app.intake import Intake
from app.qualification.provider import OfflineModel
from app.qualification.service import Qualifier
from app.runtime import BookingRequest
from app.settings import Settings
from app.webhooks import normalize_event

HOT = "I own the shop. I want to buy an ERP to track inventory. Budget INR 200000. Start in 20 days."
WARM = (
    "I am exploring a website to take shop orders. Budget INR 30000. Start in 120 days."
)


class Case:
    def __init__(self, engine, now):
        self.engine = engine
        self.now = now
        self.settings = Settings(_env_file=None)
        self.provider = SimulatedProvider(engine)
        self.workflow = ConversationWorkflow(
            engine, self.settings, Qualifier(OfflineModel()), clock=self.clock
        )

    def clock(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)

    def turn(self, message, source="website"):
        event_id = str(uuid4())
        if source == "website":
            payload = {
                "visitor_id": "visitor-42",
                "submission_id": event_id,
                "message": message,
            }
        else:
            payload = {
                "sender_id": "ig-user-42",
                "message_id": event_id,
                "text": message,
            }
        Intake(self.engine, self.clock).accept(
            normalize_event(
                source,
                payload,
                {
                    ("website", "visitor-42"): ("local-customer",),
                    ("instagram", "ig-user-42"): ("local-customer",),
                },
            )
        )
        return self.workflow.run_next()

    def worker(self, provider=None):
        port = provider or self.provider
        return DeliveryWorker(self.engine, self.settings, port, port, clock=self.clock)

    def rows(self, sql):
        with self.engine.connect() as connection:
            return connection.execute(text(sql)).mappings().all()

    def scalar(self, sql):
        with self.engine.connect() as connection:
            return connection.scalar(text(sql))


@pytest.fixture
def case(migrated_database, clock):
    return Case(migrated_database[0], clock())


def book(case):
    assert case.turn(HOT)["action"] == "OFFER"
    assert case.worker().run_next()["status"] == "SUCCEEDED"
    assert (
        case.turn("The first offered slot works for me.", "instagram")["action"]
        == "BOOK"
    )
    assert case.worker().run_next()["kind"] == "BOOK"
    assert case.worker().run_next()["kind"] == "CONFIRM"


def test_booking_confirmation_and_duplicate_selection(case):
    book(case)
    [meeting] = case.rows(
        "SELECT state, timezone, provider_reference, join_url FROM meetings"
    )
    assert meeting["state"] == "CONFIRMED" and meeting["timezone"] == "Asia/Kolkata"
    assert (
        meeting["provider_reference"].startswith("simulated-book-")
        and meeting["join_url"] is None
    )
    offer, confirmation = case.rows(
        "SELECT message FROM simulated_effects WHERE kind = 'SEND' ORDER BY message"
    )
    assert "11:00" in offer["message"] and "15:00" in offer["message"]
    assert "simulated consultation is confirmed" in confirmation["message"]
    assert "http" not in confirmation["message"]
    assert case.turn("First slot please.", "instagram")["action"] == "NONE"
    assert case.worker().run_next()["status"] == "IDLE"
    assert case.scalar("SELECT count(*) FROM meetings") == 1


@pytest.mark.parametrize(
    "command,replacement",
    [("Cancel my meeting.", False), ("Reschedule my meeting.", True)],
)
def test_customer_can_cancel_or_request_replacement_offer(case, command, replacement):
    book(case)
    assert case.turn(command)["action"] == "CANCEL_BOOKING"
    assert case.worker().run_next()["status"] == "SUCCEEDED"
    assert case.scalar("SELECT state FROM meetings") == "CANCELLED"
    assert case.scalar("SELECT cancelled FROM simulated_effects WHERE kind = 'BOOK'")
    expected_state = "BOOKING" if replacement else "PARKED"
    assert case.scalar("SELECT state FROM leads") == expected_state
    assert case.worker().run_next()["status"] == (
        "SUCCEEDED" if replacement else "IDLE"
    )


def test_expired_slot_gets_alternatives_without_booking(case):
    case.turn(HOT)
    assert case.worker().run_next()["kind"] == "OFFER"
    case.advance(2 * 24 * 3600)
    assert case.turn("First slot please.", "instagram")["action"] == "BOOK"
    assert case.worker().run_next()["status"] == "ALTERNATIVES"
    assert case.worker().run_next()["kind"] == "OFFER"
    assert (
        case.scalar("SELECT count(*) FROM simulated_effects WHERE kind = 'BOOK'") == 0
    )
    assert (
        case.scalar("SELECT count(*) FROM outbox_actions WHERE kind = 'CONFIRM'") == 0
    )


def test_invalid_zone_cannot_make_availability_claim(case):
    case.turn(HOT)
    with case.engine.begin() as connection:
        connection.execute(
            text("""
            UPDATE outbox_actions SET parameters = parameters || '{"zone":"Asia/Invalid"}'::jsonb
            WHERE kind = 'OFFER'
        """)
        )
    assert case.worker().run_next()["status"] == "FAILED"
    assert case.scalar("SELECT error_code FROM error_queue") == "invalid_action_data"
    assert case.scalar("SELECT count(*) FROM simulated_effects") == 0


def test_ambiguous_calendar_timeout_never_confirms_or_blindly_rebooks(case):
    class TimeoutCalendar(SimulatedProvider):
        def book(self, request):
            raise TimeoutError()

    case.turn(HOT)
    case.worker().run_next()
    case.turn("First slot please.", "instagram")
    assert case.worker(TimeoutCalendar(case.engine)).run_next()["status"] == "RETRY"
    case.advance(5)
    assert case.worker().run_next()["status"] == "UNRESOLVED"
    assert case.scalar("SELECT state FROM meetings") == "UNRESOLVED"
    assert (
        case.scalar("SELECT count(*) FROM outbox_actions WHERE kind = 'CONFIRM'") == 0
    )
    assert case.scalar("SELECT error_code FROM error_queue") == "effect_outcome_unknown"
    assert not replay_failed(
        case.engine,
        case.scalar("SELECT id FROM outbox_actions WHERE kind = 'BOOK'"),
        case.now,
    )


def test_permanent_calendar_failure_opens_review_without_confirmation(case):
    case.turn(HOT)
    case.worker().run_next()
    case.turn("First slot please.", "instagram")
    case.provider.fail_booking = True
    assert case.worker().run_next()["status"] == "FAILED"
    assert case.scalar("SELECT state FROM meetings") == "FAILED"
    assert case.scalar("SELECT reasons FROM reviews") == ["delivery_failed"]
    assert (
        case.scalar("SELECT count(*) FROM outbox_actions WHERE kind = 'CONFIRM'") == 0
    )
    assert case.scalar("SELECT count(*) FROM calendar_slot_claims") == 0


def test_restart_after_claim_and_two_workers_only_send_once(case):
    assert case.turn(WARM)["action"] == "FOLLOW_UP"
    assert claim(case.engine, case.now) is not None
    assert case.worker().run_next()["status"] == "IDLE"
    case.advance(31)
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(
            pool.map(lambda _: case.worker().run_next()["status"], range(2))
        )
    assert sorted(statuses) == ["IDLE", "SUCCEEDED"]
    assert case.scalar("SELECT count(*) FROM effect_attempts") == 1
    assert case.scalar("SELECT count(*) FROM simulated_effects") == 1
    assert case.scalar("SELECT state FROM leads") == "FOLLOW_UP_SENT"


def test_database_ack_failure_reconciles_provider_acceptance(case):
    assert case.turn(WARM)["action"] == "FOLLOW_UP"

    def break_ack(_connection, _cursor, statement, *_):
        if "provider_reference = COALESCE" in statement:
            raise OperationalError(
                None, None, ValueError("synthetic database write failure")
            )

    event.listen(case.engine, "before_cursor_execute", break_ack)
    try:
        with pytest.raises(OperationalError):
            case.worker().run_next()
    finally:
        event.remove(case.engine, "before_cursor_execute", break_ack)
    assert case.scalar("SELECT count(*) FROM simulated_effects") == 1
    assert (
        case.scalar("SELECT state FROM outbox_actions WHERE kind = 'FOLLOW_UP'")
        == "LEASED"
    )
    case.advance(31)
    result = case.worker(SimulatedProvider(case.engine)).run_next()
    assert result["status"] == "SUCCEEDED" and result["reconciled"]
    assert case.scalar("SELECT count(*) FROM simulated_effects") == 1
    assert case.scalar("SELECT count(*) FROM effect_attempts") == 1


def test_booking_recovery_after_opt_out_records_receipt_but_never_confirms(
    case, monkeypatch
):
    from app.effects import worker as worker_module

    case.turn(HOT)
    case.worker().run_next()
    case.turn("First slot please.", "instagram")

    def crash(*args, **kwargs):
        raise RuntimeError("interrupted after booking")

    with monkeypatch.context() as patch:
        patch.setattr(worker_module, "succeed", crash)
        with pytest.raises(RuntimeError, match="interrupted"):
            case.worker().run_next()
    assert (
        case.scalar("SELECT count(*) FROM simulated_effects WHERE kind = 'BOOK'") == 1
    )
    assert case.turn("Stop messaging me.")["action"] == "SUPPRESS"
    case.advance(31)
    recovered = case.worker().run_next()
    assert recovered["status"] == "SUCCEEDED" and recovered["reconciled"]
    assert case.scalar("SELECT state FROM meetings") == "CONFIRMED"
    assert (
        case.scalar("SELECT count(*) FROM outbox_actions WHERE kind = 'CONFIRM'") == 0
    )
    assert (
        case.scalar("SELECT count(*) FROM simulated_effects WHERE kind = 'SEND'") == 1
    )


def test_backoff_exhaustion_and_safe_operator_replay(case):
    class Limited(SimulatedProvider):
        def send(self, request):
            raise ProviderError("rate_limited", "transient")

    case.turn(WARM)
    limiter = Limited(case.engine)
    assert case.worker(limiter).run_next()["status"] == "RETRY"
    case.advance(4)
    assert case.worker(limiter).run_next()["status"] == "IDLE"
    case.advance(1)
    assert case.worker(limiter).run_next()["status"] == "RETRY"
    case.advance(15)
    assert case.worker(limiter).run_next()["status"] == "FAILED"
    assert case.scalar("SELECT error_code FROM error_queue") == "rate_limited"
    assert case.scalar("SELECT count(*) FROM simulated_effects") == 0
    action = case.scalar("SELECT id FROM outbox_actions WHERE kind = 'FOLLOW_UP'")
    assert replay_failed(case.engine, action, case.now)
    assert not replay_failed(case.engine, action, case.now)
    assert case.worker().run_next()["status"] == "SUCCEEDED"
    assert case.scalar("SELECT state FROM error_queue") == "RESOLVED"


@pytest.mark.parametrize("restriction", ["owner", "opt_out", "quota"])
def test_dispatch_rechecks_outreach_restrictions(case, restriction):
    case.turn(WARM)
    if restriction == "opt_out":
        case.turn("Do not contact me again.", "instagram")
        assert case.worker().run_next()["status"] == "IDLE"
    elif restriction == "owner":
        with case.engine.begin() as connection:
            connection.execute(
                text("UPDATE leads SET owner_id = :owner"), {"owner": uuid4()}
            )
        assert case.worker().run_next()["status"] == "CANCELLED"
    else:
        with case.engine.begin() as connection:
            connection.execute(
                text("""
                INSERT INTO action_reservations
                   (action_key, lead_id, decision_id, identity_id, kind, questions, reserved_at)
                SELECT 'earlier-' || n, d.lead_id, d.id, i.id, 'FOLLOW_UP', 0, :now
                FROM decisions d JOIN identities i ON i.lead_id = d.lead_id CROSS JOIN generate_series(1,6) n
            """),
                {"now": case.now},
            )
        assert case.worker().run_next()["reason"] == "quota_exhausted"
    assert case.scalar("SELECT count(*) FROM simulated_effects") == 0


def test_approved_message_does_not_reflect_untrusted_claims(case):
    case.turn(WARM)
    with case.engine.begin() as connection:
        connection.execute(
            text("""
            UPDATE outbox_actions SET parameters = parameters ||
                '{"text":"Guaranteed today. Only INR 999. https://fake.example"}'::jsonb
            WHERE kind = 'FOLLOW_UP'
        """)
        )
    assert case.worker().run_next()["status"] == "SUCCEEDED"
    message = case.scalar("SELECT message FROM simulated_effects")
    assert "next steps" in message and not any(
        x in message for x in ("999", "Guaranteed", "https")
    )


def test_google_adapter_uses_provider_evidence_and_stable_event_id(clock):
    requests = []
    stored = {}

    def google(request):
        import json

        requests.append(request)
        if request.url.path.endswith("/freeBusy"):
            return httpx.Response(
                200, json={"calendars": {"test-calendar": {"busy": []}}}
            )
        if request.method == "POST":
            payload = json.loads(request.content)
            assert request.url.params["sendUpdates"] == "none"
            assert "attendees" not in payload
            stored.update(payload)
            stored.update(
                status="confirmed", hangoutLink="https://meet.google.com/abc-defg-hij"
            )
            return httpx.Response(200, json=stored)
        return httpx.Response(200, json=stored)

    adapter = GoogleCalendar(
        "test-calendar",
        SecretStr("synthetic-token"),
        transport=httpx.MockTransport(google),
    )
    slot = candidate_slots(clock(), "Asia/Kolkata")[0]
    assert adapter.is_available(slot, clock())
    receipt = adapter.book(BookingRequest(slot, "route-one"))
    assert receipt == adapter.lookup("route-one")
    assert requests[-1].url.path.endswith(receipt.reference)
    assert safe_join_url(receipt.join_url) == "https://meet.google.com/abc-defg-hij"
    assert safe_join_url("https://meet.google.com.example/x") is None
