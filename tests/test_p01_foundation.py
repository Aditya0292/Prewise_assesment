import asyncio
from datetime import UTC, timedelta
from uuid import uuid4

import httpx
import pytest
from conftest import migrate, validated_test_database_url
from pydantic import ValidationError
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError, OperationalError

from app.db import INITIAL_REVISION
from app.main import create_app
from app.runtime import (
    BookingRequest,
    ExtractionRequest,
    FakeProviderError,
    MessageRequest,
    Slot,
    Turn,
    new_id,
    utc_now,
)
from app.settings import Settings


def schema_signature(engine, schema):
    inspector = inspect(engine)
    signature = {}
    for table in inspector.get_table_names(schema=schema):
        signature[table] = {
            "columns": [
                (row["name"], str(row["type"]), row["nullable"])
                for row in inspector.get_columns(table, schema=schema)
            ],
            "unique": {
                row["name"]: tuple(row["column_names"])
                for row in inspector.get_unique_constraints(table, schema=schema)
            },
            "foreign": {
                row["name"]: (tuple(row["constrained_columns"]), row["referred_table"])
                for row in inspector.get_foreign_keys(table, schema=schema)
            },
            "checks": {
                row["name"]: row["sqltext"]
                for row in inspector.get_check_constraints(table, schema=schema)
            },
            "indexes": {
                row["name"] for row in inspector.get_indexes(table, schema=schema)
            },
        }
    return signature


def test_fresh_migration_repeat_and_recreate(new_test_schema):
    with new_test_schema() as (engine, schema):
        migrate(engine, INITIAL_REVISION)
        initial = schema_signature(engine, schema)
        migrate(engine, INITIAL_REVISION)
        assert schema_signature(engine, schema) == initial
        with engine.connect() as connection:
            revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            )
            assert revision.scalar_one() == INITIAL_REVISION
    with new_test_schema() as (engine, schema):
        migrate(engine, INITIAL_REVISION)
        assert schema_signature(engine, schema) == initial
    assert set(initial) == {
        "alembic_version",
        "leads",
        "identities",
        "inbound_events",
        "messages",
        "qualifications",
        "decisions",
        "activity_history",
        "consent",
        "reviews",
        "outbox_actions",
        "meetings",
        "error_queue",
        "feedback",
    }
    assert initial["inbound_events"]["unique"]["uq_inbound_events_source_event"] == (
        "source",
        "provider_event_id",
    )
    assert initial["outbox_actions"]["unique"]["uq_outbox_action_key"] == (
        "action_key",
    )
    assert "ix_outbox_due" in initial["outbox_actions"]["indexes"]
    assert "ix_identities_verified_key" in initial["identities"]["indexes"]
    assert "ck_meetings_confirmed_reference" in initial["meetings"]["checks"]
    assert "ck_decisions_score" in initial["decisions"]["checks"]
    assert (("lead_id",), "leads") in initial["activity_history"]["foreign"].values()
    assert ("created_at", "TIMESTAMP", False) in initial["leads"]["columns"]


def insert_lead(session, lead_id):
    session.execute(
        text("INSERT INTO leads (id, original_source) VALUES (:id, 'website')"),
        {"id": lead_id},
    )


def test_failed_transaction_rolls_back_lead_and_activity(sessions):
    lead_id = uuid4()
    with pytest.raises(IntegrityError), sessions() as session, session.begin():
        insert_lead(session, lead_id)
        for kind in ("accepted", None):
            session.execute(
                text(
                    "INSERT INTO activity_history (id, lead_id, kind) VALUES (:id, :lead_id, :kind)"
                ),
                {"id": uuid4(), "lead_id": lead_id, "kind": kind},
            )
    with sessions() as session:
        assert session.scalar(text("SELECT count(*) FROM leads")) == 0
        assert session.scalar(text("SELECT count(*) FROM activity_history")) == 0


@pytest.mark.parametrize(
    "statement, constraint",
    [
        (
            """
            INSERT INTO inbound_events
            (id, source, provider_event_id, payload_digest, channel_identity, restricted_payload)
            VALUES (:id, 'instagram', 'receipt-1', 'digest', 'sender-1', '{}')
            """,
            "uq_inbound_events_source_event",
        ),
        (
            """
            INSERT INTO outbox_actions (id, lead_id, action_key, kind, scheduled_at)
            VALUES (:id, :lead_id, 'action-1', 'OFFER', :now)
            """,
            "uq_outbox_action_key",
        ),
    ],
)
def test_duplicate_keys_rejected_across_sessions(
    sessions, clock, statement, constraint
):
    lead_id = uuid4()
    with sessions() as session, session.begin():
        insert_lead(session, lead_id)
        session.execute(
            text(statement), {"id": uuid4(), "lead_id": lead_id, "now": clock()}
        )
    with pytest.raises(IntegrityError) as error, sessions() as session, session.begin():
        session.execute(
            text(statement), {"id": uuid4(), "lead_id": lead_id, "now": clock()}
        )
    assert error.value.orig.diag.constraint_name == constraint


def get_health(engine):
    async def request():
        app = create_app(Settings(_env_file=None), engine=engine)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://offline.test"
        ) as client:
            return await client.get("/health")

    return asyncio.run(request())


def test_readiness_against_migrated_database(migrated_database):
    engine, _ = migrated_database
    response = get_health(engine)
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "mode": "offline"}


def test_readiness_masks_database_failure():
    class UnavailableDatabase:
        def connect(self):
            raise OperationalError(
                None, None, ValueError("secret-password@example.test")
            )

    response = get_health(UnavailableDatabase())
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "mode": "offline"}


@pytest.mark.parametrize(
    "overrides",
    [
        {"mode": "unknown"},
        {"mode": "sandbox"},
        {"mode": "benchmark"},
        {"live_enabled": True},
        {"database_url": "postgresql+psycopg2://user:canary@example.test:5432/db"},
        {"database_url": "postgresql+psycopg2://u@127.0.0.1:5432/db?host=example.test"},
    ],
)
def test_configuration_fails_closed(overrides):
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, **overrides)
    assert "user:canary" not in str(error.value)


@pytest.mark.parametrize(
    "url",
    [
        None,
        "postgresql+psycopg2://leadpilot_test@127.0.0.1:5432/leadpilot",
        "postgresql+psycopg2://leadpilot@127.0.0.1:5432/leadpilot_test",
        "postgresql+psycopg2://leadpilot_test@example.test:5432/leadpilot_test",
    ],
)
def test_guard_refuses_non_test_databases(url):
    with pytest.raises(ValueError):
        validated_test_database_url(url)


def test_offline_fakes_use_no_network(fakes, clock):
    model, calendar, messenger = fakes
    assert Settings(_env_file=None).live_enabled is False
    request = ExtractionRequest((Turn("t1", "Synthetic enquiry"),), "A-v1")
    model.outcomes.extend(["{}", FakeProviderError("Synthetic timeout")])
    assert model.extract(request) == "{}"
    with pytest.raises(FakeProviderError):
        model.extract(request)
    assert model.calls == [request, request]

    now = clock()
    slot = Slot("slot-1", now + timedelta(hours=2), now + timedelta(hours=1))
    calendar.slots = (slot,)
    assert calendar.availability(now) == (slot,)
    booking = BookingRequest(slot, "book-1")
    assert calendar.book(booking) == calendar.book(booking) == "simulated-booking-1"
    assert calendar.availability_calls == [now]
    assert calendar.booking_calls == [booking, booking]
    assert len(calendar.bookings) == 1

    message = MessageRequest("synthetic-contact", "Synthetic reply", "message-1")
    messenger.fail_send = True
    with pytest.raises(FakeProviderError):
        messenger.send(message)
    messenger.fail_send = False
    assert messenger.send(message) == "simulated-message-1"
    assert messenger.calls == [message, message]
    assert len(messenger.deliveries) == 1
    assert utc_now().tzinfo is UTC
    assert new_id() != new_id()
