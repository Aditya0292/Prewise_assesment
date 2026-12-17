import json
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.decisions.scoring import score_label
from app.runtime import new_id


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    decision_id: Annotated[UUID, Field(strict=False)]
    expected_version: Annotated[int, Field(ge=0)]
    corrected_label: Literal["HOT", "WARM", "COLD"]
    reason: Annotated[
        str, StringConstraints(min_length=5, max_length=500, strip_whitespace=True)
    ]


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    warm_min: Annotated[int, Field(gt=0, lt=100)]
    hot_min: Annotated[int, Field(gt=0, le=100)]

    @model_validator(mode="after")
    def check_order(self):
        if self.warm_min >= self.hot_min:
            raise ValueError("Warm threshold must be lower than Hot")
        return self


def active_policy(connection: Connection):
    return connection.execute(
        text("""
        SELECT version, warm_min, hot_min FROM scoring_policies WHERE active
    """)
    ).one()


def thresholds(policy):
    return {"cold_min": 0, "warm_min": policy.warm_min, "hot_min": policy.hot_min}


def compare(connection: Connection, baseline, candidate):
    rows = connection.execute(
        text("""
        SELECT feedback_id, score, override, expected_label FROM feedback_regressions ORDER BY feedback_id
    """)
    ).all()
    results = []
    for row in rows:
        before = (
            "COLD" if row.override else score_label(row.score, thresholds(baseline))
        )
        after = (
            "COLD" if row.override else score_label(row.score, thresholds(candidate))
        )
        results.append(
            {
                "feedback_id": str(row.feedback_id),
                "expected": row.expected_label,
                "baseline": before,
                "candidate": after,
            }
        )
    return {
        "support": len(results),
        "baseline_version": baseline.version,
        "baseline_correct": sum(r["expected"] == r["baseline"] for r in results),
        "candidate_correct": sum(r["expected"] == r["candidate"] for r in results),
        "regressions": sum(
            r["expected"] == r["baseline"] and r["expected"] != r["candidate"]
            for r in results
        ),
        "cases": results,
    }


def propose(connection: Connection, candidate: Candidate, actor: UUID, now: datetime):
    baseline = active_policy(connection)
    comparison = compare(connection, baseline, candidate)
    version = f"candidate-{new_id().hex}"
    connection.execute(
        text("""
        INSERT INTO scoring_policies (version,warm_min,hot_min,comparison,proposed_by,created_at)
        VALUES (:version,:warm,:hot,CAST(:comparison AS jsonb),:actor,:now)
    """),
        {
            "version": version,
            "warm": candidate.warm_min,
            "hot": candidate.hot_min,
            "comparison": json.dumps(comparison),
            "actor": actor,
            "now": now,
        },
    )
    return {"version": version, **comparison}


def promote(connection: Connection, version: str, actor: UUID):
    # Serialize approvals and policy promotion in a single transaction.
    connection.execute(text("LOCK TABLE scoring_policies IN SHARE ROW EXCLUSIVE MODE"))
    connection.execute(text("LOCK TABLE feedback_regressions IN SHARE MODE"))
    baseline = active_policy(connection)
    candidate = connection.execute(
        text("""
        SELECT version,warm_min,hot_min,comparison FROM scoring_policies
        WHERE version = :version AND NOT active AND promoted_by IS NULL AND proposed_by IS NOT NULL
    """),
        {"version": version},
    ).one_or_none()
    if candidate is None:
        return None
    measured = compare(connection, baseline, candidate)
    if (
        measured != candidate.comparison
        or measured["regressions"]
        or measured["candidate_correct"] <= measured["baseline_correct"]
    ):
        return None
    connection.execute(text("UPDATE scoring_policies SET active = FALSE WHERE active"))
    connection.execute(
        text("""
        UPDATE scoring_policies SET active = TRUE, promoted_by = :actor WHERE version = :version
    """),
        {"actor": actor, "version": version},
    )
    return measured
