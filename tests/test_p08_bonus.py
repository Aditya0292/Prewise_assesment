import asyncio
import json
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text

from app import telemetry
from app.decisions.workflow import ConversationWorkflow
from app.effects.providers import SimulatedProvider
from app.effects.worker import DeliveryWorker
from app.main import create_app
from app.qualification.context import scoped_context
from app.qualification.evidence import offline_proposal
from app.qualification.provider import OfflineModel
from app.qualification.service import Qualifier
from app.runtime import Turn
from app.safety import detect_safety
from app.settings import Settings

ADMIN = UUID("00000000-0000-4000-8000-000000000041")
OTHER = UUID("00000000-0000-4000-8000-000000000042")
TOKEN = "synthetic-phase08-reviewer"
CANARY = "private-p08@example.test"
BODY = "We want to buy a website to handle orders. Budget INR 30000. Start in 45 days."


def configuration():
    return Settings(
        _env_file=None,
        simulator_token="synthetic-intake",
        reviewer_tokens={ADMIN: TOKEN, OTHER: "synthetic-other-reviewer"},
        policy_admin_ids={ADMIN},
    )


def client_for(app, token=TOKEN):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1234)),
        base_url="http://local.test",
        headers={"Authorization": f"Bearer {token}"},
    )


async def submit(client, message, identity="visitor-42", event=None):
    return await client.post(
        "/webhooks/website",
        headers={"X-LeadPilot-Simulator-Token": "synthetic-intake"},
        json={
            "submission_id": event or str(uuid4()),
            "visitor_id": identity,
            "message": message,
        },
    )


def test_feedback_approval_comparison_promotion_and_review_scope(
    migrated_database, clock
):
    engine, _ = migrated_database
    settings = configuration()
    app = create_app(settings, engine, clock=clock)
    workflow = ConversationWorkflow(
        engine, settings, Qualifier(OfflineModel()), clock=clock
    )

    async def run():
        async with (
            client_for(app) as client,
            client_for(app, "synthetic-other-reviewer") as other,
        ):
            assert (
                await submit(client, BODY + " I have a complaint. Contact " + CANARY)
            ).status_code == 202
            assert workflow.run_next()["label"] == "WARM"
            queue = (await client.get("/reviewer/reviews")).json()
            [review] = queue
            claim = await client.post(
                f"/reviewer/reviews/{review['id']}/claim",
                json={"expected_version": review["conversation_version"]},
            )
            assert claim.status_code == 200, claim.text
            lead_id = review["lead_id"]
            path = f"/reviewer/leads/{lead_id}"
            detail = (await client.get(path)).json()
            assert detail["decision"]["score"] == 58
            payload = {
                "decision_id": detail["decision"]["id"],
                "expected_version": detail["conversation_version"],
                "corrected_label": "HOT",
                "reason": "Reviewer verified near-term commercial fit.",
            }
            assert (
                await other.post(path + "/feedback", json=payload)
            ).status_code == 404
            response = await client.post(path + "/feedback", json=payload)
            assert response.status_code == 200, response.text
            feedback = response.json()
            assert (
                await client.post(path + "/feedback", json=payload)
            ).status_code == 409
            assert (await client.get(path)).json()["decision"]["label"] == "WARM"
            assert (await client.get("/reviewer/dashboard")).json()["policy"][
                "version"
            ] == "v1"
            candidate = (
                await client.post(
                    "/reviewer/policies", json={"warm_min": 40, "hot_min": 55}
                )
            ).json()
            assert candidate["support"] == 0
            assert (
                await client.post(f"/reviewer/policies/{candidate['version']}/promote")
            ).status_code == 409
            approved = await client.post(
                f"/reviewer/feedback/{feedback['feedback_id']}/approve",
                json={"expected_version": feedback["conversation_version"]},
            )
            assert approved.status_code == 200, approved.text
            candidate = (
                await client.post(
                    "/reviewer/policies", json={"warm_min": 40, "hot_min": 55}
                )
            ).json()
            assert (
                candidate["baseline_correct"],
                candidate["candidate_correct"],
                candidate["support"],
            ) == (0, 1, 1)
            assert (
                await other.post(f"/reviewer/policies/{candidate['version']}/promote")
            ).status_code == 403
            assert (
                await client.post(f"/reviewer/policies/{candidate['version']}/promote")
            ).status_code == 200
            assert (await client.get("/reviewer/dashboard")).json()["policy"][
                "version"
            ] == candidate["version"]
            assert CANARY not in (await other.get("/reviewer/dashboard")).text
            assert (await other.get(path)).status_code == 404
            assert (await submit(client, BODY, "new-synthetic")).status_code == 202
            result = workflow.run_next()
            assert (
                result["label"] == "HOT"
                and result["policy_version"] == candidate["version"]
            )
            assert (await client.get(path)).json()["decision"]["label"] == "WARM"

    asyncio.run(run())
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM feedback_regressions")) == 1
        assert (
            conn.scalar(text("SELECT count(*) FROM scoring_policies WHERE active")) == 1
        )
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM scoring_policies WHERE version='v1' AND NOT active"
                )
            )
            == 1
        )


def test_trace_allowlist_and_failure_nonblocking(migrated_database, clock, monkeypatch):
    engine, _ = migrated_database
    settings = configuration()
    app = create_app(settings, engine, clock=clock)
    workflow = ConversationWorkflow(
        engine, settings, Qualifier(OfflineModel()), clock=clock
    )
    provider = SimulatedProvider(engine)
    records = []
    monkeypatch.setattr(telemetry, "local_sink", records.append)

    async def seed():
        async with client_for(app) as client:
            response = await submit(client, BODY + " Contact " + CANARY)
            assert response.status_code == 202
            return response.json()["receipt_id"]

    receipt = asyncio.run(seed())
    workflow.run_next()
    assert (
        DeliveryWorker(engine, settings, provider, provider, clock=clock).run_next()[
            "status"
        ]
        == "SUCCEEDED"
    )
    assert {
        "input_gate",
        "extraction",
        "validation",
        "scoring",
        "routing",
        "delivery",
    } <= {item["stage"] for item in records}
    assert {item["correlation_id"] for item in records} == {receipt}
    serialized = json.dumps(records)
    assert (
        CANARY not in serialized and BODY not in serialized and TOKEN not in serialized
    )

    class Exporter:
        def __init__(self):
            self.calls = []

        def create_run(self, **kwargs):
            self.calls.append(kwargs)

    exporter = Exporter()
    injected = {**records[0], "message": CANARY, "output": TOKEN, "error": CANARY}
    assert telemetry.export_langsmith(exporter, [injected], "synthetic") == 1
    assert CANARY not in str(exporter.calls) and TOKEN not in str(exporter.calls)

    def broken(_row):
        raise OSError("private trace error")

    monkeypatch.setattr(telemetry, "local_sink", broken)
    asyncio.run(seed())
    assert workflow.run_next()["status"] == "DECIDED"


LANGUAGES = [
    (
        "en",
        "I own the shop. I want to buy ERP for inventory. Budget INR 200000. Start in 20 days.",
        "Available consultation",
    ),
    ("hi", "मैं मालिक हूँ। मुझे ERP खरीदना है। बजट ₹२ लाख है। २० दिनों में शुरू करना है।", "परामर्श"),
    (
        "mr",
        "मी मालक आहे। मला ERP खरेदी करायचे आहे। बजेट ₹२ लाख आहे। २० दिवसांत हवे आहे।",
        "सल्लामसलतीसाठी",
    ),
    (
        "hi-Latn",
        "Main malik hoon. Mujhe ERP chahiye. Budget ₹2 lakh. 20 din mein shuru karna hai. ERP kharidna hai.",
        "Paramarsh",
    ),
    (
        "mr-Latn",
        "Mi malak aahe. Mala ERP pahije. Budget ₹2 lakh aahe. 20 divsat pahije. ERP kharedi karayche aahe.",
        "Sallamasalatisathi",
    ),
]


@pytest.mark.parametrize("language,body,template", LANGUAGES)
def test_multilingual_delivery_equivalence(
    migrated_database, clock, language, body, template
):
    engine, _ = migrated_database
    settings = configuration()
    app = create_app(settings, engine, clock=clock)

    async def seed():
        async with client_for(app) as client:
            assert (await submit(client, body)).status_code == 202

    asyncio.run(seed())
    facts = offline_proposal(scoped_context((Turn("test", body),), clock().date()))
    assert facts.language == language
    assert (
        facts.budget.value.min_amount == 200000 and facts.budget.value.currency == "INR"
    )
    assert facts.timeline.value.min_days == 20
    assert (
        facts.authority.value == "decision_maker" and facts.intent.value == "purchase"
    )
    result = ConversationWorkflow(
        engine, settings, Qualifier(OfflineModel()), clock=clock
    ).run_next()
    assert result["label"] == "HOT" and result["action"] == "OFFER"
    provider = SimulatedProvider(engine)
    assert (
        DeliveryWorker(engine, settings, provider, provider, clock=clock).run_next()[
            "status"
        ]
        == "SUCCEEDED"
    )
    with engine.connect() as conn:
        assert template in conn.scalar(text("SELECT message FROM simulated_effects"))


def test_regional_safety():
    assert detect_safety("मुझे message मत करो।").suppress
    assert "complaint" in detect_safety("माझी तक्रार आहे।").review_reasons


def test_dashboard_shell_and_disabled_live_ingress(migrated_database, clock):
    engine, _ = migrated_database
    app = create_app(configuration(), engine, clock=clock)

    async def run():
        async with client_for(app) as client:
            shell = await client.get("/dashboard")
            assert shell.status_code == 200 and TOKEN not in shell.text
            assert "script-src 'self'" in shell.headers["Content-Security-Policy"]
            js = await client.get("/dashboard/dashboard.js")
            assert (
                js.status_code == 200
                and "textContent" in js.text
                and "innerHTML" not in js.text
            )
            request = {
                "message_id": "provider-event-1",
                "sender_id": "ig-user-42",
                "text": "Hello",
            }
            denied = await client.post(
                "/webhooks/instagram",
                json=request,
                headers={"X-Hub-Signature-256": "sha256=bad"},
            )
            assert denied.status_code == 403
            r = await submit(client, "Hello", event="repeat-one")
            repeated = await submit(client, "Hello", event="repeat-one")
            assert r.status_code == 202 and repeated.status_code == 200
            assert r.json()["receipt_id"] == repeated.json()["receipt_id"]

    asyncio.run(run())
    with pytest.raises(ValueError):
        Settings(_env_file=None, live_enabled=True)


def test_concurrent_local_sink_writes_valid_jsonl(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    trace_file = tmp_path / "concurrent-traces.jsonl"
    monkeypatch.setenv("LEADPILOT_TRACE_PATH", str(trace_file))
    cid = uuid4()

    def write_one(i):
        telemetry.emit("scoring", cid, status="success", score=i, mode="offline")

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write_one, range(64)))
    lines = trace_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 64
    parsed = [json.loads(line) for line in lines]
    assert {item["score"] for item in parsed} == set(range(64))


def test_admin_can_approve_other_reviewers_correction(migrated_database, clock):
    engine, _ = migrated_database
    settings = configuration()
    app = create_app(settings, engine, clock=clock)
    workflow = ConversationWorkflow(
        engine, settings, Qualifier(OfflineModel()), clock=clock
    )

    async def run():
        async with (
            client_for(app, "synthetic-other-reviewer") as reviewer_client,
            client_for(app, TOKEN) as admin_client,
        ):
            assert (
                await submit(reviewer_client, BODY + " I have a complaint.")
            ).status_code == 202
            assert workflow.run_next()["label"] == "WARM"
            [review] = (await reviewer_client.get("/reviewer/reviews")).json()
            claim = await reviewer_client.post(
                f"/reviewer/reviews/{review['id']}/claim",
                json={"expected_version": review["conversation_version"]},
            )
            assert claim.status_code == 200
            detail = (
                await reviewer_client.get(f"/reviewer/leads/{review['lead_id']}")
            ).json()
            fb = await reviewer_client.post(
                f"/reviewer/leads/{review['lead_id']}/feedback",
                json={
                    "decision_id": detail["decision"]["id"],
                    "expected_version": detail["conversation_version"],
                    "corrected_label": "HOT",
                    "reason": "Reviewer verified budget flexibility.",
                },
            )
            assert fb.status_code == 200
            approved = await admin_client.post(
                f"/reviewer/feedback/{fb.json()['feedback_id']}/approve",
                json={"expected_version": fb.json()["conversation_version"]},
            )
            assert approved.status_code == 200, approved.text

    asyncio.run(run())
