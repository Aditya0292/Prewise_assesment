"""Bounded, isolated offline reliability measurements."""

import argparse
import cProfile
import json
import pstats
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter

from sqlalchemy import text

from app.decisions.workflow import ConversationWorkflow
from app.effects.providers import SimulatedProvider
from app.effects.worker import DeliveryWorker
from app.evaluation import percentile
from app.intake import Intake
from app.qualification.provider import OfflineModel
from app.qualification.service import Qualifier
from app.scenarios import isolated_database, simulate
from app.settings import Settings
from app.webhooks import normalize_event


def run_batch(engine, workers):
    settings = Settings(_env_file=None)
    submissions = [
        normalize_event(
            "website",
            {
                "submission_id": f"batch-{i}",
                "visitor_id": f"visitor-{i}",
                "message": "We want to buy a website to manage orders. Budget INR 30000. Start in 45 days.",
            },
            {("website", f"visitor-{i}"): (f"synthetic-{i}",)},
        )
        for i in range(40)
    ]
    submissions += submissions[:10]
    start = perf_counter()

    def intake(event):
        began = perf_counter()
        receipt = Intake(engine).accept(event)
        return receipt.status, (perf_counter() - began) * 1000

    if workers == 1:
        receipts = list(map(intake, submissions))
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            receipts = list(pool.map(intake, submissions))
    intake_ms = (perf_counter() - start) * 1000

    def drain():
        workflow = ConversationWorkflow(engine, settings, Qualifier(OfflineModel()))
        provider = SimulatedProvider(engine)
        delivery = DeliveryWorker(engine, settings, provider, provider)
        timings = []
        for _ in range(100):
            began = perf_counter()
            decision = workflow.run_next()
            effect = delivery.run_next()
            if decision["status"] == effect["status"] == "IDLE":
                return timings
            timings.append((perf_counter() - began) * 1000)
        raise RuntimeError("Batch worker exceeded bounded drain")

    if workers == 1:
        timings = drain()
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            timings = [
                value
                for batch in pool.map(lambda _: drain(), range(workers))
                for value in batch
            ]
    timings += drain()
    with engine.connect() as connection:
        counts = dict(
            connection.execute(
                text("""
            SELECT (SELECT count(*) FROM inbound_events) AS events,
            (SELECT count(*) FROM leads) AS leads,
            (SELECT coalesce(sum(attempt_count),0) FROM qualification_runs) AS model_calls,
            (SELECT count(*) FROM simulated_effects WHERE kind='SEND') AS confirmed_sends,
            (SELECT count(*) FROM outbox_actions WHERE state IN ('PENDING','LEASED')) AS pending,
            (SELECT count(*) FROM decisions) AS decisions,
            (SELECT count(*) FROM decisions d LEFT JOIN leads l ON l.id=d.lead_id WHERE l.id IS NULL) AS orphan_decisions,
            (SELECT round(max(extract(epoch FROM (updated_at-created_at))*1000)::numeric,3)
             FROM outbox_actions WHERE state='SUCCEEDED') AS max_job_age_ms
        """)
            )
            .mappings()
            .one()
        )
    counts["max_job_age_ms"] = float(counts["max_job_age_ms"] or 0)
    assert (
        counts["events"],
        counts["leads"],
        counts["model_calls"],
        counts["confirmed_sends"],
        counts["decisions"],
    ) == (40, 40, 40, 40, 40)
    assert counts["pending"] == counts["orphan_decisions"] == 0
    assert sum(status == "duplicate" for status, _ in receipts) == 10
    return {
        **counts,
        "workers": workers,
        "requests": 50,
        "duplicates": 10,
        "elapsed_ms": round((perf_counter() - start) * 1000, 3),
        "intake_ms": round(intake_ms, 3),
        "intake_p50_ms": percentile([v for _, v in receipts], 0.5),
        "intake_p95_ms": percentile([v for _, v in receipts], 0.95),
        "worker_step_p50_ms": percentile(timings, 0.5),
        "worker_step_p95_ms": percentile(timings, 0.95),
    }


def faults():
    event = {
        "source": "website",
        "event_id": "one",
        "identity": "test-one",
        "text": "I own the shop. We want to buy ERP for inventory. Budget INR 200000. Start in 20 days.",
    }
    cases = [
        (
            "model outage",
            [{"op": "model_unavailable"}, event],
            {"outbound": 0, "reviews": 1, "errors": 1},
            "review after bounded attempts",
        ),
        (
            "calendar failure",
            [
                event,
                {"op": "calendar_create_fails"},
                {
                    "source": "instagram",
                    "event_id": "two",
                    "identity": "test-one",
                    "text": "First slot please.",
                },
            ],
            {"outbound": 1, "bookings": 0, "confirmations": 0, "reviews": 1},
            "review after definite rejection",
        ),
        (
            "queued opt-out",
            [
                {"op": "pause_worker"},
                event,
                {
                    "source": "instagram",
                    "event_id": "two",
                    "identity": "test-one",
                    "text": "Stop messaging me.",
                },
                {"op": "resume_worker"},
            ],
            {"outbound": 0, "suppressed": True},
            "cancel queued action",
        ),
    ]
    results = []
    for name, steps, expected, recovery in cases:
        with isolated_database() as engine:
            observed, attempts = simulate(engine, steps)
            with engine.connect() as connection:
                pending = connection.scalar(
                    text(
                        "SELECT count(*) FROM outbox_actions WHERE state IN ('PENDING','LEASED')"
                    )
                )
        assert all(observed[key] == value for key, value in expected.items())
        results.append(
            {
                "fault": name,
                "expected": expected,
                "observed": observed,
                "pending": pending,
                "attempts": attempts,
                "recovery": recovery,
            }
        )
    # Existing integration tests inject database acknowledgement failure, worker
    # interruption, transport rejection, trace failure, and concurrent reviewer claims.
    # Their assertions are also part of the cumulative gate; this focused matrix
    # records their independent pass/fail status without running provider traffic.
    import subprocess
    import sys

    checks = {
        "database acknowledgement": (
            "test_database_ack_failure_reconciles_provider_acceptance",
            "one confirmed send; expired lease reconciled",
        ),
        "worker restart": (
            "test_restart_after_claim_and_two_workers_only_send_once",
            "one receipt and one effect attempt",
        ),
        "message rate limit": (
            "test_backoff_exhaustion_and_safe_operator_replay",
            "three rejections, zero effects before explicit replay, one after recovery",
        ),
        "trace exporter": (
            "test_trace_allowlist_and_failure_nonblocking",
            "successful processing despite sink error",
        ),
        "reviewer concurrency": (
            "test_reviewer_scope_takeover_and_redacted_audit",
            "one claim winner; unauthorized access denied",
        ),
    }
    for fault, (test_name, expected) in checks.items():
        check = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "tests", "-k", test_name],
            capture_output=True,
            text=True,
        )
        if check.returncode:
            raise RuntimeError(f"Fault check failed: {fault}")
        results.append(
            {
                "fault": fault,
                "expected": expected,
                "observed": expected,
                "verification": check.stdout.strip(),
                "recovery": "assertions in " + test_name,
            }
        )
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    results = []
    for workers in (1, 5):
        with isolated_database() as engine:
            profiler = cProfile.Profile()
            if workers == 1:
                profiler.enable()
            results.append(run_batch(engine, workers))
            if workers == 1:
                profiler.disable()
                with (args.out / "profile.txt").open("w", encoding="utf8") as stream:
                    pstats.Stats(profiler, stream=stream).strip_dirs().sort_stats(
                        "cumulative"
                    ).print_stats(25)
    (args.out / "performance.json").write_text(
        json.dumps(results, indent=2), encoding="utf8"
    )
    (args.out / "fault-matrix.json").write_text(
        json.dumps(faults(), indent=2), encoding="utf8"
    )
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
