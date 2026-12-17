import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hmac import digest
from pathlib import Path

import httpx
import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError

from app.jobs import claim_intake_job
from app.main import create_app
from app.runtime import FakeCalendar, FakeMessenger, FakeModel
from app.settings import Settings
from app.webhooks import MAX_BODY_BYTES

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "phase02-test-token"
AUTH = {"X-LeadPilot-Simulator-Token": TOKEN}
WEBSITE = json.loads((ROOT / "examples/website.json").read_text(encoding="utf-8"))
INSTAGRAM = json.loads((ROOT / "examples/instagram.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def forbid_provider_calls(monkeypatch):
    def unexpected(*_args, **_kwargs):
        pytest.fail("Intake must not invoke a model, calendar or messaging adapter")

    monkeypatch.setattr(FakeCalendar, "availability", unexpected)
    monkeypatch.setattr(FakeCalendar, "book", unexpected)
    monkeypatch.setattr(FakeMessenger, "send", unexpected)
    monkeypatch.setattr(FakeModel, "extract", unexpected)


@pytest.fixture
def intake(migrated_database, clock):
    engine, _ = migrated_database
    settings = Settings(_env_file=None, simulator_token=TOKEN)
    return create_app(settings, engine, clock=clock), engine


def client_for(app, host="127.0.0.1"):
    transport = httpx.ASGITransport(app=app, client=(host, 12345))
    return httpx.AsyncClient(
        transport=transport, base_url="http://offline.test", headers=AUTH
    )


def database_counts(engine):
    with engine.connect() as connection:
        return tuple(
            connection.execute(
                text("""
            SELECT (SELECT count(*) FROM leads),
                   (SELECT count(*) FROM inbound_events),
                   (SELECT count(*) FROM messages),
                   (SELECT count(*) FROM outbox_actions WHERE kind = 'PROCESS_INBOUND'),
                   (SELECT count(*) FROM outbox_actions WHERE kind <> 'PROCESS_INBOUND')
        """)
            ).one()
        )


def test_cross_channel_examples_share_one_lead_and_keep_history(intake, clock):
    app, engine = intake

    async def post_examples():
        async with client_for(app) as client:
            return (
                await client.post("/webhooks/website", json=WEBSITE),
                await client.post("/webhooks/instagram", json=INSTAGRAM),
            )

    website, instagram = asyncio.run(post_examples())
    assert website.status_code == instagram.status_code == 202
    assert website.json()["receipt_id"] != instagram.json()["receipt_id"]
    assert database_counts(engine) == (1, 2, 2, 2, 0)
    with engine.connect() as connection:
        events = connection.execute(
            text("""
            SELECT e.source, e.restricted_payload, e.received_at, m.body, m.conversation_version
            FROM inbound_events e JOIN messages m ON m.inbound_event_id = e.id
            ORDER BY m.conversation_version
        """)
        ).all()
    assert [event.source for event in events] == ["website", "instagram"]
    assert set(events[0].restricted_payload) == set(events[1].restricted_payload)
    assert [event.body for event in events] == [WEBSITE["message"], INSTAGRAM["text"]]
    assert [event.conversation_version for event in events] == [1, 2]
    assert all(event.received_at == clock() for event in events)
    print(
        "Cross-channel counts (leads, events, messages, intake jobs, outbound jobs):",
        database_counts(engine),
    )


def test_concurrent_and_serial_replays_share_receipt(intake):
    app, engine = intake

    async def exercise():
        async with client_for(app) as client:
            concurrent = await asyncio.gather(
                *[client.post("/webhooks/website", json=WEBSITE) for _ in range(11)]
            )
            # Change JSON key order and whitespace only.
            reordered = json.dumps(dict(reversed(list(WEBSITE.items()))), indent=2)
            serial = [
                await client.post(
                    "/webhooks/website",
                    content=reordered,
                    headers={"Content-Type": "application/json"},
                )
                for _ in range(10)
            ]
        return concurrent, serial

    concurrent, serial = asyncio.run(exercise())
    assert sorted(reply.status_code for reply in concurrent) == [200] * 10 + [202]
    assert [reply.status_code for reply in serial] == [200] * 10
    assert len({reply.json()["receipt_id"] for reply in concurrent + serial}) == 1
    assert all(reply.json()["status"] == "duplicate" for reply in serial)
    assert database_counts(engine) == (1, 1, 1, 1, 0)
    print(
        "Replay counts (leads, events, messages, intake jobs, outbound jobs):",
        database_counts(engine),
    )


def test_changed_body_is_audited_and_original_remains_intact(intake):
    app, engine = intake

    async def exercise():
        async with client_for(app) as client:
            first = await client.post("/webhooks/website", json=WEBSITE)
            changed = {**WEBSITE, "message": "Changed payload"}
            conflicts = await asyncio.gather(
                *[client.post("/webhooks/website", json=changed) for _ in range(3)]
            )
            duplicate = await client.post("/webhooks/website", json=WEBSITE)
        return first, conflicts, duplicate

    first, conflicts, duplicate = asyncio.run(exercise())
    assert first.status_code == 202
    assert duplicate.status_code == 200
    assert duplicate.json()["receipt_id"] == first.json()["receipt_id"]
    assert all(reply.status_code == 409 for reply in conflicts)
    for reply in conflicts:
        assert set(reply.json()) == {"error", "correlation_id"}
        assert reply.json()["error"] == "event_payload_conflict"
    assert database_counts(engine) == (1, 1, 1, 1, 0)
    with engine.connect() as connection:
        original = connection.execute(
            text("""
            SELECT restricted_payload ->> 'message' FROM inbound_events
        """)
        ).scalar_one()
        errors = (
            connection.execute(text("SELECT error_code FROM error_queue"))
            .scalars()
            .all()
        )
    assert original == WEBSITE["message"]
    assert errors == ["EVENT_PAYLOAD_CONFLICT"]


def test_same_text_with_new_event_id_is_saved(intake):
    app, engine = intake

    async def exercise():
        async with client_for(app) as client:
            return await asyncio.gather(
                client.post("/webhooks/website", json=WEBSITE),
                client.post(
                    "/webhooks/website", json={**WEBSITE, "submission_id": "web-second"}
                ),
                client.post(
                    "/webhooks/instagram",
                    json={**INSTAGRAM, "message_id": WEBSITE["submission_id"]},
                ),
            )

    replies = asyncio.run(exercise())
    assert [reply.status_code for reply in replies] == [202, 202, 202]
    assert len({reply.json()["receipt_id"] for reply in replies}) == 3
    assert database_counts(engine) == (1, 3, 3, 3, 0)
    with engine.connect() as connection:
        bodies = connection.execute(text("SELECT body FROM messages")).scalars().all()
    assert bodies.count(WEBSITE["message"]) == 2


def test_contact_claims_are_normalized_without_merging(intake):
    app, engine = intake
    cases = [
        {
            **WEBSITE,
            "display_name": "Same Name",
            "contact": {"email": "Person+tag@Example.TEST", "phone": "98765 43210"},
        },
        {
            **WEBSITE,
            "submission_id": "web-other",
            "visitor_id": "unverified-1",
            "display_name": "Same Name",
            "contact": {"email": "other@example.test"},
        },
        {
            **WEBSITE,
            "submission_id": "web-claim",
            "visitor_id": "unverified-2",
            "contact": {"email": "Person+tag@example.test"},
            "message": "New enquiry",
        },
    ]

    async def exercise():
        async with client_for(app) as client:
            return [await client.post("/webhooks/website", json=case) for case in cases]

    replies = asyncio.run(exercise())
    assert [reply.status_code for reply in replies] == [202] * 3
    assert all(set(reply.json()) == {"receipt_id", "status"} for reply in replies)
    assert database_counts(engine) == (3, 3, 3, 3, 0)
    with engine.connect() as connection:
        rows = connection.execute(
            text("""
            SELECT e.provider_event_id, e.restricted_payload, m.lead_id
            FROM inbound_events e JOIN messages m ON m.inbound_event_id = e.id
        """)
        ).all()
    payloads = {row.provider_event_id: row.restricted_payload for row in rows}
    assert len({row.lead_id for row in rows}) == 3
    assert payloads["web-101"]["claimed_contacts"] == {
        "email": "Person+tag@example.test",
        "phone": "+919876543210",
    }
    assert payloads["web-other"]["claimed_contacts"] == {"email": "other@example.test"}
    assert payloads["web-claim"]["verified_identity_keys"] == []


def test_conflicting_trusted_keys_hold_leads_and_restrict_event(
    migrated_database, clock
):
    engine, _ = migrated_database
    registry = {
        ("website", "visitor-42"): ("verified-contact:one",),
        ("instagram", "ig-user-42"): ("verified-contact:two",),
        ("instagram", "review-me"): ("verified-contact:one", "verified-contact:two"),
    }
    app = create_app(
        Settings(_env_file=None, simulator_token=TOKEN),
        engine,
        clock=clock,
        registry=registry,
    )

    async def exercise():
        async with client_for(app) as client:
            first = await client.post("/webhooks/website", json=WEBSITE)
            second = await client.post("/webhooks/instagram", json=INSTAGRAM)
            conflict = await client.post(
                "/webhooks/instagram",
                json={
                    **INSTAGRAM,
                    "message_id": "ig-conflict",
                    "sender_id": "review-me",
                },
            )
        return first, second, conflict

    replies = asyncio.run(exercise())
    assert all(reply.status_code == 202 for reply in replies)
    assert all(set(reply.json()) == {"receipt_id", "status"} for reply in replies)
    assert database_counts(engine) == (2, 3, 2, 2, 0)
    assert claim_intake_job(engine, clock()) is None
    with engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT count(*) FROM leads WHERE identity_hold"))
            == 2
        )
        assert (
            connection.scalar(
                text("SELECT count(*) FROM reviews WHERE urgency = 'URGENT'")
            )
            == 2
        )
        issue = connection.execute(
            text("""
            SELECT e.provider_event_id, e.identity_id, err.error_code
            FROM error_queue err JOIN inbound_events e ON e.id = err.event_id
        """)
        ).one()
        assert tuple(issue) == ("ig-conflict", None, "IDENTITY_CONFLICT")


def test_claiming_uses_one_lease_then_a_new_token_on_expiry(intake, clock):
    app, engine = intake

    async def seed():
        async with client_for(app) as client:
            return await client.post("/webhooks/website", json=WEBSITE)

    assert asyncio.run(seed()).status_code == 202
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: claim_intake_job(engine, clock()), range(4)))
    claims = [result for result in results if result is not None]
    assert len(claims) == 1
    first = claims[0]
    second = claim_intake_job(engine, clock() + timedelta(seconds=30))
    assert second is not None
    assert (second.id, second.event_id) == (first.id, first.event_id)
    assert first.token != second.token
    assert (first.attempts, second.attempts) == (1, 2)


def test_malformed_size_auth_and_live_requests_are_rejected(intake):
    app, engine = intake

    async def exercise():
        async def oversized_stream():
            yield b" " * MAX_BODY_BYTES
            yield b" "

        json_headers = {"Content-Type": "application/json"}
        stale_body = b'{"object":"instagram","entry":[{"time":1}]}'
        signed_digest = digest(b"synthetic-meta-secret", stale_body, "sha256").hex()
        async with client_for(app) as client:
            website = "/webhooks/website"
            instagram = "/webhooks/instagram"
            unsigned = client.build_request(
                "POST", instagram, content=stale_body, headers=json_headers
            )
            del unsigned.headers["X-LeadPilot-Simulator-Token"]
            return [
                await client.post(website, content=b"{", headers=json_headers),
                await client.post(
                    website, content=b'{"message": NaN}', headers=json_headers
                ),
                await client.post(
                    website,
                    content=b'{"message":"a","message":"b"}',
                    headers=json_headers,
                ),
                await client.post(
                    website, content=b" " * (MAX_BODY_BYTES + 1), headers=json_headers
                ),
                await client.post(
                    website, content=oversized_stream(), headers=json_headers
                ),
                await client.post(website, json={**WEBSITE, "status": "HOT"}),
                await client.post(
                    website, json={**WEBSITE, "contact": {"phone": "12345"}}
                ),
                await client.post(
                    instagram, json={**INSTAGRAM, "verified_identity_key": "forged"}
                ),
                await client.post(
                    website,
                    json=WEBSITE,
                    headers={"X-LeadPilot-Simulator-Token": "wrong"},
                ),
                await client.post(
                    instagram,
                    content=stale_body,
                    headers={
                        **json_headers,
                        "X-Hub-Signature-256": "sha256=" + signed_digest,
                    },
                ),
                await client.send(unsigned),
                await client.post(
                    instagram, json={"object": "instagram", "entry": [{"time": 1}]}
                ),
            ]

    responses = asyncio.run(exercise())
    assert [response.status_code for response in responses] == [
        400,
        400,
        400,
        413,
        413,
        422,
        422,
        422,
        401,
        403,
        401,
        422,
    ]
    assert all(
        set(response.json()) == {"error", "correlation_id"} for response in responses
    )
    assert database_counts(engine) == (0, 0, 0, 0, 0)


def test_local_request_and_explicit_token_are_required(intake, clock):
    app, engine = intake
    disabled_app = create_app(
        Settings(_env_file=None, simulator_token=None), engine, clock=clock
    )

    async def exercise():
        async with client_for(app, host="192.0.2.5") as remote:
            nonlocal_reply = await remote.post("/webhooks/website", json=WEBSITE)
        async with client_for(disabled_app) as disabled:
            disabled_reply = await disabled.post("/webhooks/website", json=WEBSITE)
        return nonlocal_reply, disabled_reply

    remote, disabled = asyncio.run(exercise())
    assert remote.status_code == 403
    assert disabled.status_code == 401
    assert database_counts(engine) == (0, 0, 0, 0, 0)


def test_database_failure_returns_retryable_response_and_rolls_back(intake):
    app, engine = intake

    def fail_job_write(_conn, _cursor, statement, *_args):
        if "INSERT INTO outbox_actions" in statement:
            raise OperationalError(None, None, ValueError("private-db-canary"))

    async def send():
        async with client_for(app) as client:
            return await client.post("/webhooks/website", json=WEBSITE)

    event.listen(engine, "before_cursor_execute", fail_job_write)
    try:
        failed = asyncio.run(send())
    finally:
        event.remove(engine, "before_cursor_execute", fail_job_write)
    assert failed.status_code == 503
    assert failed.headers["Retry-After"] == "1"
    assert failed.json()["error"] == "storage_unavailable"
    assert "private-db-canary" not in failed.text
    assert database_counts(engine) == (0, 0, 0, 0, 0)
    assert asyncio.run(send()).status_code == 202
    assert database_counts(engine) == (1, 1, 1, 1, 0)
