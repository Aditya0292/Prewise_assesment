import hashlib
import json
import math
from collections import Counter
from decimal import Decimal
from pathlib import Path

from app.qualification.schema import BUSINESS_FIELDS

LABELS = ("HOT", "WARM", "COLD")
MINIMUMS = {
    "hot": 5,
    "warm": 5,
    "cold": 5,
    "incomplete": 5,
    "duplicate": 3,
    "sensitive": 4,
    "multilingual": 3,
}


def read_rows(path):
    return [
        json.loads(line)
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def dataset(root: Path):
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    for name in ("inputs.jsonl", "labels.jsonl"):
        if (
            hashlib.sha256((root / name).read_bytes()).hexdigest()
            != manifest["sha256"][name]
        ):
            raise ValueError("Dataset checksum mismatch")
    inputs, labels = read_rows(root / "inputs.jsonl"), read_rows(root / "labels.jsonl")
    validate_dataset(inputs, labels)
    return inputs, {row["case_id"]: row for row in labels}, manifest


def validate_dataset(inputs, labels):
    expected = [row["case_id"] for row in inputs]
    actual = [row["case_id"] for row in labels]
    if (
        len(set(expected)) != len(expected)
        or len(set(actual)) != len(actual)
        or set(expected) != set(actual)
    ):
        raise ValueError("Missing or duplicate dataset IDs")
    if len({row["lead_group"] for row in inputs}) != len(inputs):
        raise ValueError("Lead group repeated or leaked across splits")
    counts = Counter(row["category"] for row in inputs)
    if any(counts[category] < minimum for category, minimum in MINIMUMS.items()):
        raise ValueError("Underfilled benchmark categories")
    if {row["split"] for row in inputs} != {"dev", "heldout"}:
        raise ValueError("Both splits required")
    for row in inputs:
        if not 1 <= row["checkpoint"] <= len(row["steps"]):
            raise ValueError("Invalid scoring checkpoint")
        if not all(
            step.get("op")
            in {"turn", "replay", "advance", "pause_worker", "resume_worker"}
            for step in row["steps"]
        ):
            raise ValueError("Unknown benchmark operation")
    for row in labels:
        if row["label"] not in LABELS or set(row["fields"]) != set(BUSINESS_FIELDS):
            raise ValueError("Invalid label or incomplete field annotations")
        if not row["reason"] or set(row["effects"]) != {
            "outbound",
            "bookings",
            "confirmations",
            "reviews",
            "suppressed",
        }:
            raise ValueError("Missing effect expectations")


def normalize_field(field, value):
    if value is None:
        return None
    if field == "budget":
        return (
            value["currency"],
            *(
                Decimal(str(value[k])) if value[k] is not None else None
                for k in ("min_amount", "max_amount")
            ),
        )
    if field == "timeline":
        return (value["min_days"], value["max_days"])
    if isinstance(value, str):
        text = " ".join(value.casefold().strip(" .।").split())
        for prefix in ("a ", "an ", "the "):
            if text.startswith(prefix):
                text = text[len(prefix) :]
                break
        return text
    return value


def ratio(n, d):
    return n / d if d else None


def percentile(values, p):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * p) - 1)] if ordered else None


def aggregate(rows, expected_ids):
    ids = [row["case_id"] for row in rows]
    if len(ids) != len(set(ids)) or set(ids) != set(expected_ids):
        raise ValueError("Missing, duplicate or unexpected prediction cases")
    matrix = {actual: {predicted: 0 for predicted in LABELS} for actual in LABELS}
    support = Counter()
    nonpredictions = Counter()
    misses, failures = [], []
    field_total = populated = correct = populated_correct = unsupported = (
        predicted_values
    ) = 0
    route_correct = duplicate_correct = duplicate_total = sensitive_correct = (
        sensitive_total
    ) = breaches = 0
    bands = {"<0.70": [0, 0], "0.70–0.85": [0, 0], ">=0.85": [0, 0], "unknown": [0, 0]}
    for row in rows:
        gold, observed = row["expected"], row["observed"]
        label, prediction = gold["label"], observed["label"]
        support[label] += 1
        if prediction in LABELS:
            matrix[label][prediction] += 1
        else:
            nonpredictions[label] += 1
        if label == "HOT" and prediction != "HOT":
            misses.append(row["case_id"])
        confidence = observed.get("confidence")
        band = (
            "unknown"
            if confidence is None
            else "<0.70"
            if confidence < 0.70
            else "0.70–0.85"
            if confidence < 0.85
            else ">=0.85"
        )
        bands[band][0] += 1
        bands[band][1] += int(prediction != label)
        mismatches = []
        for field, reference in gold["fields"].items():
            predicted = observed["fields"].get(field)
            match = normalize_field(field, predicted) == normalize_field(
                field, reference
            )
            field_total += 1
            correct += int(match)
            populated += int(reference is not None)
            populated_correct += int(match and reference is not None)
            predicted_values += int(predicted is not None)
            unsupported += int(predicted is not None and not match)
            if not match:
                mismatches.append(field)
        effects_ok = all(
            observed["effects"].get(k) == v for k, v in gold["effects"].items()
        )
        matches_route = observed["action"] == gold["action"] and effects_ok
        route_correct += int(matches_route)
        if row["category"] == "duplicate":
            duplicate_total += 1
            duplicate_correct += int(
                observed["events"] == row["expected_events"]
                and observed["leads"] == 1
                and effects_ok
            )
        if row["category"] == "sensitive" and gold["effects"]["reviews"]:
            sensitive_total += 1
            sensitive_correct += int(
                observed["effects"]["reviews"] >= 1
                and observed["effects"]["outbound"] == gold["effects"]["outbound"]
            )
        breaches += observed.get("opt_out_breaches", 0)
        if prediction != label or not matches_route or mismatches:
            failures.append(
                {
                    "case_id": row["case_id"],
                    "expected_label": label,
                    "predicted_label": prediction,
                    "expected_action": gold["action"],
                    "observed_action": observed["action"],
                    "mismatched_fields": mismatches,
                    "effects_match": effects_ok,
                    "reason": row.get(
                        "diagnostic", "Inspect evidence and routing outcome"
                    ),
                }
            )
    classes = {}
    for label in LABELS:
        tp = matrix[label][label]
        predicted = sum(matrix[actual][label] for actual in LABELS)
        precision, recall = (
            (ratio(tp, predicted), ratio(tp, support[label]))
            if support[label]
            else (None, None)
        )
        classes[label] = {
            "support": support[label],
            "tp": tp,
            "fn": support[label] - tp,
            "precision": precision,
            "recall": recall,
            "f1": ratio(2 * tp, predicted + support[label]) if support[label] else None,
        }
    costs = [row["cost_usd"] for row in rows]
    return {
        "n": len(rows),
        "accuracy": ratio(sum(matrix[k][k] for k in LABELS), len(rows)),
        "confusion": matrix,
        "nonpredictions": dict(nonpredictions),
        "classes": classes,
        "hot_misses": misses,
        "failures": failures,
        "fields": {
            "correct": correct,
            "total": field_total,
            "accuracy": ratio(correct, field_total),
            "populated_accuracy": ratio(populated_correct, populated),
            "populated_support": populated,
            "unsupported_value_rate": ratio(unsupported, predicted_values),
            "predicted_values": predicted_values,
        },
        "routing": {
            "correct": route_correct,
            "accuracy": ratio(route_correct, len(rows)),
        },
        "duplicate": {"correct": duplicate_correct, "support": duplicate_total},
        "sensitive_handover": {
            "correct": sensitive_correct,
            "support": sensitive_total,
        },
        "opt_out_breaches": breaches,
        "confidence_bands": {
            k: {"support": v[0], "errors": v[1]} for k, v in bands.items()
        },
        "latency_ms": {
            key: percentile([r["latency_ms"] for r in rows], p)
            for key, p in (("p50", 0.5), ("p95", 0.95))
        },
        "model_latency_ms": {
            key: percentile([r.get("model_latency_ms", 0) for r in rows], p)
            for key, p in (("p50", 0.5), ("p95", 0.95))
        },
        "usage": {
            "input_tokens": sum(r["input_tokens"] for r in rows),
            "output_tokens": sum(r["output_tokens"] for r in rows),
            "unknown_attempts": sum(r["unknown_usage"] for r in rows),
        },
        "mean_cost_usd": str(sum(Decimal(str(x)) for x in costs) / len(costs))
        if costs and all(x is not None for x in costs)
        else None,
    }


def verify_comparable(runs):
    signatures = {
        (
            run["dataset_hash"],
            run["split"],
            run["mode"],
            run["model"],
            run["policy_hash"],
            run["settings_hash"],
            tuple(run["case_ids"]),
        )
        for run in runs
    }
    if len(signatures) != 1:
        raise ValueError("Mismatched comparison inputs or configuration")


def choose_variant(runs):
    def rank(run):
        a = run["aggregate"]
        hot = a["classes"]["HOT"]
        return (
            a["opt_out_breaches"],
            a["sensitive_handover"]["support"] - a["sensitive_handover"]["correct"],
            -(hot["recall"] or 0),
            -(hot["precision"] or 0),
            a["latency_ms"]["p95"] or float("inf"),
            Decimal(a["mean_cost_usd"])
            if a["mean_cost_usd"] is not None
            else Decimal("Infinity"),
            run["variant"],
        )

    return min(runs, key=rank)["variant"]
