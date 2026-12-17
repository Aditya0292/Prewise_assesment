"""Allowlisted local traces. Business processing never depends on this sink."""

import json
import math
import os
import re
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

STAGES = {"input_gate", "extraction", "validation", "scoring", "routing", "delivery"}
STATUSES = {
    "accepted",
    "duplicate",
    "conflict",
    "rejected",
    "validated",
    "fallback",
    "failed",
    "success",
    "cancelled",
    "retry",
    "unresolved",
    "stale",
    "deferred",
    "started",
}
ACTIONS = {
    "OFFER",
    "CLARIFY",
    "FOLLOW_UP",
    "CONFIRM",
    "BOOK",
    "CANCEL_BOOKING",
    "REVIEW",
    "PARK",
    "SUPPRESS",
    "NONE",
}
ERRORS = {
    "invalid_json",
    "invalid_schema",
    "citation_mismatch",
    "conflict_mismatch",
    "unsupported_evidence",
    "output_too_large",
    "deadline_exceeded",
    "provider_timeout",
    "provider_unavailable",
    "provider_auth",
    "provider_request_rejected",
    "provider_response_invalid",
    "provider_refusal",
    "policy_hold",
    "worker_interrupted",
    "lease_lost",
    "storage_unavailable",
    "rate_limited",
    "event_payload_conflict",
    "effect_outcome_unknown",
    "calendar_rejected",
    "slot_unavailable",
    "calendar_unavailable",
    "meeting_unconfirmed",
    "invalid_action_data",
    "invalid_provider_receipt",
    "messenger_rejected",
    "unknown",
    "live_ingress_disabled",
    "simulator_unauthorized",
    "loopback_required",
    "invalid_payload",
    "invalid_content_length",
    "body_too_large",
    "malformed_json",
    "json_required",
    "unsupported_encoding",
}
NUMBERS = {
    "duration_ms",
    "score",
    "confidence",
    "input_tokens",
    "output_tokens",
    "attempt",
    "questions",
}
PATH = Path(__file__).resolve().parents[1] / "artifacts" / "traces.jsonl"
_SINK_LOCK = threading.Lock()


def sanitize(row: dict) -> dict:
    stage = row.get("stage")
    if stage not in STAGES:
        raise ValueError("Unknown trace stage")
    correlation = str(UUID(str(row["correlation_id"])))
    result = {"stage": stage, "correlation_id": correlation}
    for key, choices in {
        "status": STATUSES,
        "action": ACTIONS,
        "label": {"HOT", "WARM", "COLD"},
        "mode": {"offline", "benchmark", "sandbox"},
        "source": {"website", "instagram"},
    }.items():
        if isinstance(row.get(key), str) and row[key] in choices:
            result[key] = row[key]
    error = row.get("error")
    if error:
        result["error"] = (
            error if isinstance(error, str) and error in ERRORS else "unknown"
        )
    for key in NUMBERS:
        item = row.get(key)
        if type(item) in (int, float) and math.isfinite(item) and 0 <= item <= 10**9:
            result[key] = item
    for key in ("prompt_version", "policy_version", "schema_version"):
        value = row.get(key)
        if isinstance(value, str) and re.fullmatch(
            r"(?:[AB]-v\d{1,4}|v\d{1,4}|\d{1,4}\.\d{1,4}|candidate-[a-f0-9]{32})", value
        ):
            result[key] = value
    try:
        result["timestamp"] = (
            datetime.fromisoformat(str(row["timestamp"])).astimezone(UTC).isoformat()
        )
    except (KeyError, ValueError, TypeError):
        result["timestamp"] = datetime.now(UTC).isoformat()
    return result


def local_sink(row: dict) -> None:
    path = Path(os.environ.get("LEADPILOT_TRACE_PATH", str(PATH)))
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = (json.dumps(row, separators=(",", ":")) + "\n").encode()
    # Serialize appends across threads/workers independent of any PostgreSQL transaction.
    with _SINK_LOCK:
        with path.open("ab", buffering=0) as handle:
            handle.write(encoded)


def emit(stage: str, correlation_id, **fields) -> None:
    try:
        local_sink(
            sanitize({"stage": stage, "correlation_id": correlation_id, **fields})
        )
    except Exception:
        # Never include the failed payload or exception in another log.
        pass


def export_langsmith(client, rows, project: str) -> int:
    count = 0
    for row in rows:
        safe = sanitize(row)
        end = datetime.fromisoformat(safe["timestamp"])
        client.create_run(
            name=f"leadpilot.{safe['stage']}",
            run_type="chain",
            inputs={"correlation_id": safe["correlation_id"]},
            outputs={
                key: value
                for key, value in safe.items()
                if key not in {"correlation_id", "timestamp", "stage"}
            },
            project_name=project,
            start_time=end - timedelta(milliseconds=safe.get("duration_ms", 0)),
            end_time=end,
        )
        count += 1
    return count
