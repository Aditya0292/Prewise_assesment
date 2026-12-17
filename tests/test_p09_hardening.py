from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import text

from app.decisions.workflow import ConversationWorkflow
from app.effects.providers import SimulatedProvider
from app.effects.worker import DeliveryWorker
from app.intake import Intake
from app.qualification.provider import OfflineModel
from app.qualification.service import Qualifier
from app.settings import Settings
from app.webhooks import normalize_event


def send(engine, clock, key, body):
    return Intake(engine, clock).accept(
        normalize_event(
            "website",
            {"submission_id": key, "visitor_id": "local-buyer", "message": body},
            {("website", "local-buyer"): ("verified-buyer",)},
        )
    )


@pytest.mark.parametrize("repeat", range(3))
def test_reply_racing_timeout_is_single_and_fenced(migrated_database, clock, repeat):
    from datetime import timedelta

    engine, _ = migrated_database
    settings = Settings(_env_file=None)
    now = [clock()]
    time = lambda: now[0]  # noqa: E731

    def workflow():
        return ConversationWorkflow(
            engine, settings, Qualifier(OfflineModel()), clock=time
        )

    send(engine, time, "one", "We want to buy a website for orders.")
    assert workflow().run_next()["action"] == "CLARIFY"
    port = SimulatedProvider(engine)
    assert (
        DeliveryWorker(engine, settings, port, port, clock=time).run_next()["status"]
        == "SUCCEEDED"
    )
    now[0] += timedelta(hours=24)
    barrier = Barrier(2)

    def reply():
        barrier.wait()
        send(engine, time, "two", "Budget INR 300000. Start in 10 days.")

    def expire():
        barrier.wait()
        workflow().run_next()

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(reply), pool.submit(expire)]
        for future in futures:
            future.result()
    for _ in range(5):
        if workflow().run_next()["status"] == "IDLE":
            break
    with engine.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM clarification_timers WHERE state='WAITING'")
            )
            == 0
        )
        assert connection.scalar(text("SELECT count(*) FROM clarification_timers")) == 1
        assert (
            connection.scalar(
                text("SELECT count(*) FROM outbox_actions WHERE kind='CLARIFY'")
            )
            == 1
        )
        assert connection.scalar(text("SELECT count(*) FROM inbound_events")) == 2
        assert connection.scalar(text("SELECT count(*) FROM decisions")) in (2, 3)


def test_model_result_after_human_takeover_is_stale(migrated_database, clock):
    engine, _ = migrated_database
    settings = Settings(_env_file=None)
    send(
        engine,
        clock,
        "one",
        "I own the shop. We want to buy ERP for inventory. Budget INR 200000. Start in 20 days.",
    )

    class Takeover(OfflineModel):
        def extract(self, request):
            with engine.begin() as connection:
                connection.execute(
                    text("""
                    UPDATE leads SET state='HUMAN_REVIEW',owner_id=gen_random_uuid(),
                        conversation_version=conversation_version+1
                """)
                )
            return super().extract(request)

    result = ConversationWorkflow(
        engine, settings, Qualifier(Takeover()), clock=clock
    ).run_next()
    assert result["status"] == "STALE"
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT state FROM leads")) == "HUMAN_REVIEW"
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM outbox_actions WHERE kind<>'PROCESS_INBOUND'"
                )
            )
            == 0
        )
        assert connection.scalar(text("SELECT count(*) FROM decisions")) == 1
