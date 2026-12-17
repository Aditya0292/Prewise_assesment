from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest

from app.evaluate import evaluate_case, scenario_steps, usage_summary
from app.evaluation import (
    aggregate,
    dataset,
    normalize_field,
    validate_dataset,
    verify_comparable,
)
from app.qualification.context import scoped_context
from app.qualification.evidence import offline_proposal
from app.qualification.provider import OfflineModel
from app.runtime import Turn

ROOT = Path(__file__).resolve().parents[1]


def row(index, expected, actual):
    return {
        "case_id": str(index),
        "category": "hot",
        "expected_events": 1,
        "expected": {
            "label": expected,
            "action": "PARK",
            "fields": {"budget": None},
            "effects": {"outbound": 0},
        },
        "observed": {
            "label": actual,
            "action": "PARK",
            "fields": {"budget": None},
            "effects": {"outbound": 0},
            "confidence": 1,
            "events": 1,
            "leads": 1,
        },
        "cost_usd": None,
        "input_tokens": 0,
        "output_tokens": 0,
        "unknown_usage": 0,
        "latency_ms": index,
    }


@pytest.mark.parametrize("second", ["WARM", None])
def test_toy_confusion_includes_missing_predictions(second):
    rows = [
        row(i, gold, result)
        for i, (gold, result) in enumerate(
            zip(("HOT", "HOT", "WARM", "COLD"), ("HOT", second, "WARM", "COLD"))
        )
    ]
    report = aggregate(rows, [r["case_id"] for r in rows])
    assert report["accuracy"] == 0.75
    assert report["classes"]["HOT"]["recall"] == 0.5
    assert report["classes"]["HOT"]["precision"] == 1
    assert report["classes"]["WARM"]["precision"] == (0.5 if second else 1)
    assert report["hot_misses"] == ["1"]
    assert (
        sum(sum(values.values()) for values in report["confusion"].values())
        + sum(report["nonpredictions"].values())
        == 4
    )


def test_dataset_freeze_and_rejections():
    cases, gold, _ = dataset(ROOT / "benchmark")
    labels = list(gold.values())
    with pytest.raises(ValueError, match="Underfilled"):
        validate_dataset(cases[1:], labels[1:])
    with pytest.raises(ValueError, match="duplicate"):
        validate_dataset(cases + cases[:1], labels)
    changed = deepcopy(cases)
    changed[-1]["lead_group"] = changed[0]["lead_group"]
    with pytest.raises(ValueError, match="group"):
        validate_dataset(changed, labels)
    assert set(cases[0]) == {
        "case_id",
        "lead_group",
        "split",
        "category",
        "checkpoint",
        "steps",
    }
    assert len(cases) == 30


def test_missing_predictions_and_incompatible_runs():
    with pytest.raises(ValueError, match="Missing"):
        aggregate([row(1, "HOT", "HOT")], ["1", "2"])
    run = {
        "dataset_hash": "a",
        "split": "dev",
        "mode": "offline",
        "model": "fake",
        "policy_hash": "p",
        "settings_hash": "s",
        "case_ids": ["1"],
    }
    verify_comparable([run, dict(run)])
    with pytest.raises(ValueError, match="Mismatched"):
        verify_comparable([run, {**run, "model": "other"}])


def test_normalized_amounts_and_false_non_null():
    first = {"currency": "INR", "min_amount": "250000.00", "max_amount": 250000}
    second = {"currency": "INR", "min_amount": 250000, "max_amount": "250000"}
    assert normalize_field("budget", first) == normalize_field("budget", second)
    item = row(1, "HOT", "HOT")
    item["observed"]["fields"]["budget"] = first
    assert aggregate([item], ["1"])["fields"]["unsupported_value_rate"] == 1


def test_retry_tokens_and_unknown_cost():
    trace = {
        "attempts": [
            {"usage": {"input_tokens": 10, "output_tokens": 2}, "repair": False},
            {"usage": {"input_tokens": 25, "output_tokens": 5}, "repair": True},
        ],
        "estimated_usd": "0.0002",
    }
    result = usage_summary([trace], "benchmark")
    assert result["input_tokens"] == 35 and result["output_tokens"] == 7
    assert result["model_attempts"] == 2 and result["repair_attempts"] == 1
    assert result["cost_usd"] == "0.0002"
    trace["attempts"].append({"usage": None, "repair": False})
    trace["estimated_usd"] = None
    assert usage_summary([trace], "benchmark")["cost_usd"] is None
    assert usage_summary([trace], "offline")["cost_usd"] is None


def test_runtime_steps_exclude_label_metadata_and_preserve_replay():
    case = {
        "case_id": "private-gold",
        "label": "HOT",
        "action": "OFFER",
        "steps": [
            {"op": "turn", "text": "Need ERP.", "source": "website"},
            {"op": "replay", "turn": 1, "times": 3},
            {"op": "turn", "text": "Budget ₹2 lakh.", "source": "instagram"},
        ],
    }
    steps = scenario_steps(case)
    assert steps[0]["event_id"] == steps[1]["event_id"]
    assert steps[0]["identity"] == steps[2]["identity"]
    assert steps[0]["event_id"] != steps[2]["event_id"]
    assert "private-gold" not in str(steps) and "HOT" not in str(steps)


def test_explicit_planned_purchase_extracts_need():
    facts = offline_proposal(
        scoped_context(
            (
                Turn(
                    "turn-1", "We plan to buy an integration to unify supplier updates."
                ),
            ),
            date(2030, 1, 7),
        )
    )
    assert facts.need.value == "an integration to unify supplier updates"
    assert facts.intent.value == "purchase"


def test_variants_replay_same_evidence_without_gold_or_case_id(migrated_database):
    class Observed(OfflineModel):
        def __init__(self):
            self.requests = []

        def extract(self, request):
            self.requests.append(request)
            return super().extract(request)

    case = {
        "case_id": "gold-secret-marker",
        "category": "duplicate",
        "checkpoint": 2,
        "steps": [
            {
                "op": "turn",
                "text": "I need ERP for inventory. Budget INR 200000.",
                "source": "website",
            },
            {"op": "replay", "turn": 1, "times": 2},
        ],
    }
    first, second = Observed(), Observed()
    a = evaluate_case(case, first, "A")
    b = evaluate_case(case, second, "B")
    assert a["observed"] == b["observed"]
    assert len(first.requests) == len(second.requests) == 1
    assert first.requests[0].data_json == second.requests[0].data_json
    assert first.requests[0].system != second.requests[0].system
    assert "gold-secret-marker" not in first.requests[0].data_json
    assert a["observed"]["events"] == 1
    assert a["cost_usd"] is None


def test_benchmark_fallback_counts_as_nonprediction(migrated_database):
    class FailingBenchmark:
        mode = "benchmark"

        def extract(self, _request):
            raise TimeoutError()

    case = {
        "case_id": "bench-timeout",
        "category": "hot",
        "checkpoint": 1,
        "steps": [
            {
                "op": "turn",
                "text": "I own the shop. I want to buy ERP. Budget INR 200000. Start in 15 days.",
                "source": "website",
            }
        ],
    }
    observed = evaluate_case(case, FailingBenchmark(), "B")
    assert observed["observed"]["provisional"] is True
    assert observed["observed"]["label"] is None
    assert observed["observed"]["action"] == "REVIEW"
    summary = aggregate(
        [
            {
                **observed,
                "expected": {
                    "label": "HOT",
                    "action": "OFFER",
                    "fields": {field: None for field in observed["observed"]["fields"]},
                    "effects": {
                        "outbound": 1,
                        "bookings": 0,
                        "confirmations": 0,
                        "reviews": 0,
                        "suppressed": False,
                    },
                },
            }
        ],
        ["bench-timeout"],
    )
    assert summary["nonpredictions"] == {"HOT": 1}
    assert summary["classes"]["HOT"]["recall"] == 0.0
