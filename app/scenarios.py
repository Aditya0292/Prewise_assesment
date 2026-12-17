import argparse
import json
import os
import sys
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from alembic import command
from alembic.config import Config
from dotenv import dotenv_values
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.decisions.workflow import ConversationWorkflow
from app.effects.providers import SimulatedProvider
from app.effects.worker import DeliveryWorker
from app.intake import Intake
from app.qualification.provider import OfflineModel
from app.qualification.service import Qualifier
from app.runtime import FakeModel
from app.settings import Settings, local_database_url
from app.webhooks import normalize_event

ROOT = Path(__file__).resolve().parents[1]
START = datetime(2030, 1, 7, 3, 30, tzinfo=UTC)


@contextmanager
def isolated_database():
    variable = "LEADPILOT_TEST_DATABASE_URL"
    raw = os.environ.get(variable) or dotenv_values(
        ROOT / ".env", interpolate=False
    ).get(variable)
    if not raw:
        raise ValueError(f"Set {variable} to the disposable test database")
    url = local_database_url(raw)
    if url.database != "leadpilot_test" or url.username != "leadpilot_test":
        raise ValueError("Scenario database and user must both be leadpilot_test")
    schema = f"lp_scenario_{uuid4().hex}"
    opts = {"hostaddr": url.host, "sslmode": "disable", "connect_timeout": 2}
    admin = create_engine(url, connect_args=opts, hide_parameters=True)
    try:
        with admin.begin() as connection:
            if tuple(
                connection.execute(
                    text("SELECT current_database(), current_user")
                ).one()
            ) != ("leadpilot_test", "leadpilot_test"):
                raise ValueError("Unexpected test database identity")
            connection.execute(text(f"CREATE SCHEMA {schema}"))
        engine = create_engine(
            url,
            connect_args={
                **opts,
                "options": f"-c timezone=UTC -c search_path={schema}",
            },
            hide_parameters=True,
        )
        try:
            config = Config(ROOT / "alembic.ini")
            with engine.connect() as connection:
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
            yield engine
        finally:
            engine.dispose()
            with admin.begin() as connection:
                connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
    finally:
        admin.dispose()


def simulate(
    engine,
    steps: list[dict],
    *,
    qualifier=None,
    variant="B",
    checkpoint=None,
    snapshot=None,
) -> tuple[dict, dict]:
    now = START
    clock = lambda: now  # noqa: E731

    def advance(seconds):
        nonlocal now
        now += timedelta(seconds=seconds)

    settings = Settings(_env_file=None, automation_paused=False)
    provider = SimulatedProvider(engine)
    workflow = ConversationWorkflow(
        engine,
        settings,
        qualifier or Qualifier(OfflineModel()),
        clock=clock,
        variant=variant,
        evaluation=qualifier is not None,
    )
    worker = DeliveryWorker(engine, settings, provider, provider, clock=clock)
    sequence = 0

    def next_id():
        nonlocal sequence
        sequence += 1
        return uuid5(NAMESPACE_URL, f"leadpilot-synthetic-{sequence}")

    intake = Intake(engine, clock, next_id)
    seen = {}
    paused = False

    def drain(run):
        for _ in range(40):
            if run()["status"] == "IDLE":
                return
        raise ValueError("Scenario exceeded the immediate job budget")

    for index, step in enumerate(steps, 1):
        operation = step.get("op")
        if not operation:
            source, evt, identity = step["source"], step["event_id"], step["identity"]
            if source == "website":
                payload = {
                    "submission_id": evt,
                    "visitor_id": identity,
                    "message": step["text"],
                    "contact": {"email": f"{identity.lower()}@example.test"},
                }
            elif source == "instagram":
                payload = {
                    "message_id": evt,
                    "sender_id": identity,
                    "text": step["text"],
                }
            else:
                raise ValueError("Unknown scenario provider")
            event = normalize_event(
                source, payload, {(source, identity): (f"synthetic:{identity}",)}
            )
            seen[evt] = event
            intake.accept(event)
            drain(workflow.run_next)
        elif operation == "replay":
            for _ in range(step["times"]):
                intake.accept(seen[step["event_id"]])
            drain(workflow.run_next)
        elif operation == "pause_worker":
            paused = True
        elif operation == "resume_worker":
            paused = False
        elif operation == "model_unavailable":
            workflow = ConversationWorkflow(
                engine, settings, Qualifier(FakeModel(), wait=advance), clock=clock
            )
        elif operation == "calendar_create_fails":
            provider.fail_booking = True
        elif operation == "advance":
            advance(step["seconds"])
            drain(workflow.run_next)
        else:
            raise ValueError("Unknown scenario control")
        if not paused:
            drain(worker.run_next)
        if index == checkpoint and snapshot is not None:
            snapshot(engine)
    return observe(engine)


def observe(engine) -> tuple[dict, dict]:
    with engine.connect() as connection:
        counts = dict(
            connection.execute(
                text("""
            SELECT (SELECT count(*) FROM leads) AS leads,
                   (SELECT count(*) FROM inbound_events) AS events,
                   (SELECT count(*) FROM outbox_actions WHERE kind IN ('OFFER','CLARIFY','FOLLOW_UP','CONFIRM')
                       AND state = 'SUCCEEDED') AS outbound,
                   (SELECT COALESCE(sum((parameters ->> 'question_count')::int),0)
                       FROM outbox_actions WHERE kind = 'CLARIFY' AND state = 'SUCCEEDED') AS questions,
                   (SELECT count(*) FROM meetings WHERE state = 'CONFIRMED') AS bookings,
                   (SELECT count(*) FROM outbox_actions WHERE kind = 'CONFIRM' AND state = 'SUCCEEDED') AS confirmations,
                   (SELECT count(*) FROM reviews) AS reviews,
                   (SELECT count(*) FROM error_queue) AS errors,
                   EXISTS (SELECT FROM consent WHERE state = 'SUPPRESSED') AS suppressed
        """)
            )
            .mappings()
            .one()
        )
        decision = connection.execute(
            text("""
            SELECT label, policy_result ->> 'action' AS action FROM decisions
            ORDER BY conversation_version DESC, created_at DESC LIMIT 1
        """)
        ).one()
        last = connection.scalar(
            text("""
            SELECT kind FROM outbox_actions WHERE state = 'SUCCEEDED'
            AND kind IN ('OFFER','CLARIFY','FOLLOW_UP','CONFIRM')
            ORDER BY conversation_version DESC, (kind = 'CONFIRM') DESC, updated_at DESC LIMIT 1
        """)
        )
        counts["label"] = decision.label
        counts["action"] = (
            "REVIEW"
            if counts["reviews"]
            else "SUPPRESS"
            if counts["suppressed"]
            else last or decision.action
        )
        totals = dict(
            connection.execute(
                text("""
            SELECT count(*) FILTER (WHERE a.kind IN ('BOOK','CANCEL_BOOKING')) AS calendar_attempts,
                   count(*) FILTER (WHERE a.kind NOT IN ('BOOK','CANCEL_BOOKING')) AS message_attempts
            FROM effect_attempts t JOIN outbox_actions a ON a.id = t.action_id
        """)
            )
            .mappings()
            .one()
        )
        return counts, totals


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run synthetic black-box scenarios in disposable schemas"
    )
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = []
    totals = {}
    try:
        for line in args.input.read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            with isolated_database() as engine:
                counts, attempts = simulate(engine, case["steps"])
            output.append(json.dumps({"case_id": case["case_id"], **counts}))
            for key, value in attempts.items():
                totals[key] = totals.get(key, 0) + value
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text("\n".join(output) + "\n", encoding="utf-8")
    except (SQLAlchemyError, OSError, ValueError, KeyError):
        print(
            "Scenario run failed. Check input and the disposable PostgreSQL configuration.",
            file=sys.stderr,
        )
        return 2
    print(json.dumps({"cases": len(output), **totals}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
