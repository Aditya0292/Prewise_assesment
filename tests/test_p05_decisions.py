import asyncio
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text

from app.action_policy import Action, TrustedState
from app.decisions.routing import pick_route
from app.decisions.scoring import assess, score_label
from app.decisions.states import ConversationState, TransitionRejected, transition
from app.decisions.workflow import ConversationWorkflow
from app.main import create_app
from app.qualification.context import scoped_context
from app.qualification.evidence import offline_proposal
from app.qualification.provider import OfflineModel
from app.qualification.service import Qualifier
from app.qualification.worker import QualificationWorker
from app.reservations import ActionIntent, authorize_and_reserve
from app.runtime import FakeModel, Turn
from app.settings import Settings

TOKEN = "phase05-synthetic-intake"
HOT = "I own the shop. I want to buy an ERP to track inventory. Budget ₹2 lakh. Start in 20 days."
WARM = "I need a website for shop orders. I want to buy a website. Budget ₹30000. Start in 40 days."
INCOMPLETE = "I need a website for shop orders. I want to buy a website."
COLD = "I am looking for free Python lessons only."


class ObservedOffline(OfflineModel):
    def __init__(self):
        self.calls = []

    def extract(self, request):
        self.calls.append(request)
        return super().extract(request)


@dataclass
class Scenario:
    app: object
    engine: object
    settings: Settings
    ticks: list

    def now(self):
        return self.ticks[0]

    def advance(self, **kwargs):
        self.ticks[0] += timedelta(**kwargs)

    def run(self, provider=None):
        provider = provider if provider is not None else OfflineModel()
        return ConversationWorkflow(
            self.engine,
            self.settings,
            Qualifier(provider, wait=lambda _: None),
            clock=self.now,
        ).run_next()

    def send(self, body, *, source="website", identity=None, event_id=None):
        async def post():
            transport = httpx.ASGITransport(app=self.app, client=("127.0.0.1", 12345))
            async with httpx.AsyncClient(
                transport=transport, base_url="http://offline.test"
            ) as client:
                if source == "website":
                    payload = {
                        "submission_id": event_id or str(uuid4()),
                        "visitor_id": identity or "visitor-42",
                        "message": body,
                    }
                else:
                    payload = {
                        "message_id": event_id or str(uuid4()),
                        "sender_id": identity or "ig-user-42",
                        "text": body,
                    }
                response = await client.post(
                    f"/webhooks/{source}",
                    json=payload,
                    headers={"X-LeadPilot-Simulator-Token": TOKEN},
                )
                assert response.status_code in {200, 202}, response.text
                return response.json()

        return asyncio.run(post())

    def query(self, statement, **params):
        with self.engine.connect() as connection:
            return connection.execute(text(statement), params).mappings().all()


@pytest.fixture
def scenario(migrated_database, clock):
    engine, _ = migrated_database
    ticks = [clock()]
    settings = Settings(_env_file=None, simulator_token=TOKEN)
    app = create_app(settings, engine, clock=lambda: ticks[0])
    return Scenario(app, engine, settings, ticks)


def structured(body):
    return offline_proposal(scoped_context((Turn("t1", body),), date(2030, 1, 7)))


@pytest.mark.parametrize(
    "points,label", [(39, "COLD"), (40, "WARM"), (74, "WARM"), (75, "HOT")]
)
def test_score_boundaries(points, label):
    assert score_label(points) == label


def test_state_machine_protects_booking_and_human_review():
    with pytest.raises(TransitionRejected):
        transition(ConversationState.NEW, ConversationState.BOOKED)
    with pytest.raises(TransitionRejected):
        transition(ConversationState.HUMAN_REVIEW, ConversationState.QUALIFYING)
    with pytest.raises(TransitionRejected):
        transition(ConversationState.BOOKING, ConversationState.BOOKED)
    assert (
        transition(
            ConversationState.BOOKING, ConversationState.BOOKED, source="confirmation"
        )
        == ConversationState.BOOKED
    )
    assert (
        transition(
            ConversationState.HUMAN_REVIEW, ConversationState.CLOSED, source="reviewer"
        )
        == ConversationState.CLOSED
    )


@pytest.mark.parametrize(
    "points,expected",
    [(39, "PARK"), (40, "FOLLOW_UP"), (74, "FOLLOW_UP"), (75, "OFFER")],
)
def test_routing_at_exact_band_boundaries(points, expected):
    facts = structured(WARM)
    label = score_label(points)
    rating = replace(assess(facts), score=points, label=label, raw_label=label)
    route = pick_route(
        facts, rating, TrustedState(recipient_verified=True), ConversationState.NEW
    )
    assert route.action == expected


def test_scoring_arithmetic_and_evidence():
    hot = assess(structured(HOT))
    assert hot.points() == {
        "need": 20,
        "budget": 20,
        "intent": 20,
        "timeline": 15,
        "authority": 15,
        "fit": 10,
    }
    assert hot.score == sum(hot.points().values()) == 100
    assert all(
        signal.turn_id == "t1" and signal.quote for signal in hot.components.values()
    )
    assert hot.rule_version == "v1" and hot.confidence == 1
    missing = assess(structured("Budget not decided."))
    assert missing.score == 0
    assert missing.confidence == 1  # Missing evidence is not a contradiction.
    ceiling = assess(structured("Budget up to ₹2 lakh."))
    assert ceiling.points()["budget"] == 10
    out_of_scope = assess(
        structured("I need a car rental. I want to buy a car rental.")
    )
    assert (out_of_scope.label, out_of_scope.override) == ("COLD", "outside_catalogue")


def test_confidence_boundaries_keep_value_separate():
    facts = structured(INCOMPLETE)
    baseline = assess(facts)
    state = ConversationState.NEW
    for confidence, expected in (
        (0.69, "REVIEW"),
        (0.70, "CLARIFY"),
        (0.84, "CLARIFY"),
        (0.85, "CLARIFY"),
    ):
        trusted = TrustedState(recipient_verified=True, confidence=confidence)
        result = pick_route(
            facts, replace(baseline, confidence=confidence), trusted, state
        )
        assert result.action == expected
    complete = structured(HOT)
    value = assess(complete, unsupported_claim=True)
    assert value.score == 100 and value.confidence == 0.65 and value.label == "HOT"


@pytest.mark.parametrize(
    "name,body,identity,expected_label,expected_state,expected_action",
    [
        ("hot", HOT, "visitor-42", "HOT", "BOOKING", "OFFER"),
        (
            "urgent human",
            HOT + " I want to talk to a human.",
            "visitor-42",
            "HOT",
            "HUMAN_REVIEW",
            "REVIEW",
        ),
        (
            "opt-out",
            HOT + " Stop messaging me.",
            "visitor-42",
            "HOT",
            "PARKED",
            "SUPPRESS",
        ),
        (
            "incomplete warm",
            INCOMPLETE,
            "visitor-42",
            "WARM",
            "AWAITING_REPLY",
            "CLARIFY",
        ),
        ("warm follow-up", WARM, "visitor-42", "WARM", "SCORED", "FOLLOW_UP"),
        ("clear non-buyer", COLD, "visitor-42", "COLD", "PARKED", "PARK"),
        (
            "unverified destination",
            HOT,
            "unverified-web",
            "HOT",
            "HUMAN_REVIEW",
            "REVIEW",
        ),
        (
            "conflicting budget",
            HOT + " Budget ₹3 lakh.",
            "visitor-42",
            "HOT",
            "HUMAN_REVIEW",
            "REVIEW",
        ),
    ],
)
def test_workflow_routing_matrix(
    scenario, name, body, identity, expected_label, expected_state, expected_action
):
    provider = ObservedOffline()
    scenario.send(body, identity=identity)
    result = scenario.run(provider)
    assert (result["label"], result["state"], result["action"]) == (
        expected_label,
        expected_state,
        expected_action,
    )
    [decision] = scenario.query(
        "SELECT score, confidence, signals, policy_result FROM decisions"
    )
    assert decision["score"] == result["score"] == sum(result["points"].values())
    assert decision["policy_result"]["state_path"][-1] == result["state"]
    effects = scenario.query(
        "SELECT kind, state, template_ref, parameters FROM outbox_actions WHERE kind <> 'PROCESS_INBOUND'"
    )
    if expected_action in {"OFFER", "CLARIFY", "FOLLOW_UP"}:
        assert [row["kind"] for row in effects] == [expected_action]
        assert effects[0]["state"] == "PENDING"
    else:
        assert effects == []
    if name == "opt-out":
        assert result["provisional"] and result["confidence"] == 0
        assert provider.calls == []
        assert scenario.query("SELECT state FROM consent")[0]["state"] == "SUPPRESSED"
        assert not scenario.query("SELECT id FROM reviews")
    if name == "urgent human":
        assert scenario.query("SELECT reasons FROM reviews")[0]["reasons"] == [
            "human_request"
        ]
    if name == "incomplete warm":
        assert effects[0]["parameters"]["questions"] == ["budget", "timeline"]
        assert effects[0]["parameters"]["question_count"] == 2
    if name == "conflicting budget":
        assert result["confidence"] == 0.60
    print(
        f"{name}: {result['points']}, total {result['score']}, confidence {result['confidence']:.2f}, "
        f"{result['state']}, {result['action']}"
    )


def test_worker_outage_gets_a_provisional_existing_evidence_score(scenario):
    scenario.send(HOT)
    provider = FakeModel(
        outcomes=deque([TimeoutError(), TimeoutError(), TimeoutError()])
    )
    result = scenario.run(provider)
    assert (
        result["label"],
        result["confidence"],
        result["provisional"],
        result["action"],
    ) == (
        "HOT",
        0,
        True,
        "REVIEW",
    )
    assert len(provider.calls) == 3
    assert scenario.query("SELECT reasons FROM reviews")[0]["reasons"] == [
        "qualification_failed"
    ]
    assert not scenario.query(
        "SELECT id FROM outbox_actions WHERE kind <> 'PROCESS_INBOUND'"
    )


def test_staged_qualification_resumes_without_repeating_model_work(scenario):
    scenario.send(HOT)
    provider = ObservedOffline()
    existing = QualificationWorker(
        scenario.engine, Qualifier(provider), clock=scenario.now
    )
    assert existing.run_next()["status"] == "VALIDATED"
    assert len(provider.calls) == 1
    assert scenario.run(provider)["action"] == "OFFER"
    assert scenario.run(provider)["status"] == "IDLE"
    assert len(provider.calls) == 1
    assert len(scenario.query("SELECT id FROM decisions")) == 1


def test_multilingual_reply_corrects_budget_after_restart_and_cancels_timer(scenario):
    scenario.send("मला साठ्यासाठी ERP हवे आहे। मला ERP खरेदी करायचे आहे। बजेट ₹२ लाख आहे।")
    first = scenario.run()
    assert first["action"] == "CLARIFY"
    [clarification] = scenario.query(
        "SELECT parameters FROM outbox_actions WHERE kind = 'CLARIFY'"
    )
    assert clarification["parameters"]["locale"] == "mr"
    assert clarification["parameters"]["questions"] == ["timeline"]
    assert "सुरुवात" in clarification["parameters"]["text"]
    assert (
        scenario.query("SELECT facts FROM leads")[0]["facts"]["budget"]["value"][
            "min_amount"
        ]
        == "200000"
    )
    scenario.advance(hours=1)
    scenario.send("दुरुस्ती, बजेट ₹३ लाख आहे। २० दिवसांत हवे आहे।", source="instagram")
    assert (
        scenario.query("SELECT state FROM clarification_timers")[0]["state"]
        == "CANCELLED"
    )
    assert (
        scenario.query("SELECT state FROM outbox_actions WHERE kind = 'CLARIFY'")[0][
            "state"
        ]
        == "CANCELLED"
    )
    result = scenario.run()
    assert (result["label"], result["action"]) == ("HOT", "OFFER")
    [lead] = scenario.query("SELECT facts FROM leads")
    assert lead["facts"]["need"]["value"].endswith("ERP")
    assert lead["facts"]["budget"]["value"]["min_amount"] == "300000"
    assert lead["facts"]["timeline"]["value"]["min_days"] == 20
    scenario.advance(hours=25)
    assert scenario.run()["status"] == "IDLE"


def test_expiry_rescores_once_without_another_outreach(scenario):
    scenario.send(INCOMPLETE)
    first = scenario.run()
    assert first["action"] == "CLARIFY"
    scenario.advance(hours=23, minutes=59, seconds=59)
    assert scenario.run()["status"] == "IDLE"
    scenario.advance(seconds=1)
    expiry = scenario.run()
    assert expiry["score"] == first["score"] and expiry["label"] == "WARM"
    assert (expiry["action"], expiry["reason"]) == ("REVIEW", "clarification_expired")
    assert (
        scenario.query("SELECT state FROM clarification_timers")[0]["state"]
        == "EXPIRED"
    )
    assert (
        scenario.query("SELECT state FROM outbox_actions WHERE kind = 'CLARIFY'")[0][
            "state"
        ]
        == "CANCELLED"
    )
    assert len(scenario.query("SELECT id FROM decisions")) == 2
    assert (
        len(
            scenario.query(
                "SELECT id FROM outbox_actions WHERE kind <> 'PROCESS_INBOUND'"
            )
        )
        == 1
    )
    assert scenario.run()["status"] == "IDLE"


def test_follow_up_reply_does_not_repeat_previously_asked_fields(scenario):
    scenario.send(INCOMPLETE)
    assert scenario.run()["action"] == "CLARIFY"
    scenario.send("Budget ₹30000.")
    result = scenario.run()
    assert (result["action"], result["reason"]) == (
        "REVIEW",
        "clarification_unresolved",
    )
    assert len(scenario.query("SELECT id FROM clarification_timers")) == 1
    assert (
        len(scenario.query("SELECT id FROM outbox_actions WHERE kind = 'CLARIFY'")) == 1
    )


def test_two_pending_replies_never_overwrite_the_latest_correction(scenario):
    scenario.send("I need an ERP for inventory. Budget ₹50000.")
    assert scenario.run()["status"] == "DECIDED"
    scenario.advance(seconds=1)
    scenario.send("Correction, budget ₹2 lakh.")
    scenario.advance(seconds=1)
    scenario.send("Correction, budget ₹3 lakh.", source="instagram")
    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(lambda _: scenario.run(), range(2)))
    for _ in range(4):
        if scenario.run()["status"] == "IDLE":
            break
    [lead] = scenario.query(
        "SELECT facts, facts_version, conversation_version FROM leads"
    )
    assert lead["facts_version"] == lead["conversation_version"] == 3
    assert lead["facts"]["budget"]["value"]["min_amount"] == "300000"
    records = scenario.query(
        "SELECT conversation_version, policy_result FROM decisions ORDER BY conversation_version"
    )
    assert [row["conversation_version"] for row in records] == [1, 2, 3]
    assert records[1]["policy_result"]["reason"] == "stale_version"
    assert records[1]["policy_result"]["action"] == "NONE"


def test_review_state_cannot_be_undone_by_new_qualified_turn(scenario):
    scenario.send(HOT + " I have a complaint.")
    first = scenario.run()
    assert first["state"] == "HUMAN_REVIEW"
    scenario.send(HOT, source="instagram")
    second = scenario.run()
    assert (second["state"], second["action"]) == ("HUMAN_REVIEW", "REVIEW")
    assert len(scenario.query("SELECT id FROM reviews")) == 1
    assert not scenario.query(
        "SELECT id FROM outbox_actions WHERE kind <> 'PROCESS_INBOUND'"
    )


def test_reservation_requires_the_bound_decision_action_and_destination(scenario):
    scenario.send(HOT)
    assert scenario.run()["action"] == "OFFER"
    [job] = scenario.query("""
        SELECT decision_id, lead_id, action_key, destination_ref
        FROM outbox_actions WHERE kind = 'OFFER'
    """)
    destination = UUID(job["destination_ref"])
    common = {
        "lead_id": job["lead_id"],
        "decision_id": job["decision_id"],
        "identity_id": destination,
    }
    wrong = authorize_and_reserve(
        scenario.engine,
        scenario.settings,
        ActionIntent(job["action_key"], **common, action=Action("FOLLOW_UP")),
        scenario.now(),
    )
    assert wrong.reason == "decision_action_mismatch"
    valid = authorize_and_reserve(
        scenario.engine,
        scenario.settings,
        ActionIntent(job["action_key"], **common, action=Action("OFFER")),
        scenario.now(),
    )
    assert valid.allowed


def test_booking_in_progress_does_not_stage_a_second_offer(scenario):
    scenario.send(HOT)
    assert scenario.run()["action"] == "OFFER"
    scenario.send("The first offered slot works for me.", source="instagram")
    reply = scenario.run()
    assert (reply["state"], reply["action"], reply["reason"]) == (
        "BOOKING",
        "NONE",
        "booking_in_progress",
    )
    assert (
        len(scenario.query("SELECT id FROM outbox_actions WHERE kind = 'OFFER'")) == 1
    )


def test_identity_conflict_places_existing_leads_in_review_and_cancels_effects(
    scenario,
):
    registry = {
        ("website", "visitor-42"): ("fixture:lead-one",),
        ("instagram", "ig-user-42"): ("fixture:lead-two",),
        ("instagram", "collision"): ("fixture:lead-one", "fixture:lead-two"),
    }
    scenario.app = create_app(
        scenario.settings,
        scenario.engine,
        clock=scenario.now,
        registry=registry,
    )
    scenario.send(HOT)
    assert scenario.run()["action"] == "OFFER"
    scenario.send(HOT, source="instagram")
    assert scenario.run()["action"] == "OFFER"
    scenario.send("I want to ask about ERP.", source="instagram", identity="collision")
    assert {row["state"] for row in scenario.query("SELECT state FROM leads")} == {
        "HUMAN_REVIEW"
    }
    assert {
        row["state"]
        for row in scenario.query(
            "SELECT state FROM outbox_actions WHERE kind = 'OFFER'"
        )
    } == {"CANCELLED"}
    assert len(scenario.query("SELECT id FROM decisions")) == 2
    assert scenario.run()["status"] == "IDLE"


def test_daily_cap_opens_review_before_queuing_another_effect(scenario):
    for index in range(6):
        scenario.send(WARM, source="website" if index % 2 == 0 else "instagram")
        assert scenario.run()["action"] == "FOLLOW_UP"
        [job] = scenario.query("""
            SELECT decision_id, lead_id, action_key, destination_ref
            FROM outbox_actions WHERE kind = 'FOLLOW_UP'
            ORDER BY conversation_version DESC LIMIT 1
        """)
        reservation = ActionIntent(
            job["action_key"],
            job["lead_id"],
            job["decision_id"],
            UUID(job["destination_ref"]),
            Action("FOLLOW_UP"),
        )
        assert authorize_and_reserve(
            scenario.engine, scenario.settings, reservation, scenario.now()
        ).allowed

    scenario.send(WARM, source="instagram")
    blocked = scenario.run()
    assert (blocked["state"], blocked["action"], blocked["reason"]) == (
        "HUMAN_REVIEW",
        "REVIEW",
        "quota_exhausted",
    )
    assert (
        len(scenario.query("SELECT id FROM outbox_actions WHERE kind = 'FOLLOW_UP'"))
        == 6
    )
    assert scenario.query("SELECT reasons FROM reviews")[0]["reasons"] == [
        "quota_exhausted"
    ]
