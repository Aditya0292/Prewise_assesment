import argparse
import hashlib
import json
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from time import perf_counter

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.evaluation import aggregate, choose_variant, dataset, verify_comparable
from app.qualification.prompt_pack import manifest as prompt_manifest
from app.qualification.provider import BenchmarkSettings, OfflineModel, OpenAIModel
from app.qualification.schema import BUSINESS_FIELDS
from app.qualification.service import Qualifier
from app.scenarios import isolated_database, simulate

ROOT = Path(__file__).resolve().parents[1]


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def scenario_steps(case):
    result, turn_keys = [], []
    for item in case["steps"]:
        if item["op"] == "turn":
            key = f"event-{len(turn_keys) + 1}"
            turn_keys.append(key)
            result.append(
                {
                    "source": item["source"],
                    "event_id": key,
                    "identity": "synthetic-buyer",
                    "text": item["text"],
                }
            )
        elif item["op"] == "replay":
            result.append(
                {
                    "op": "replay",
                    "event_id": turn_keys[item["turn"] - 1],
                    "times": item["times"],
                }
            )
        else:
            result.append(dict(item))
    return result


def checkpoint_data(engine, *, mode: str = "offline"):
    with engine.connect() as connection:
        decision = (
            connection.execute(
                text("""
            SELECT d.label, d.confidence, d.provisional, d.policy_result, d.signals,
                   q.trace ->> 'error' AS run_error
            FROM decisions d
            LEFT JOIN qualification_runs q ON q.decision_id = d.id
            ORDER BY d.conversation_version DESC, d.created_at DESC LIMIT 1
        """)
            )
            .mappings()
            .one_or_none()
        )
        facts = connection.scalar(text("SELECT facts FROM leads")) or {}
    fields = {
        field: facts[field]["value"] if facts.get(field) else None
        for field in BUSINESS_FIELDS
    }
    nonprediction = (
        mode == "benchmark"
        and decision is not None
        and decision["provisional"]
        and decision["run_error"] != "policy_hold"
    )
    return {
        "label": None if nonprediction else (decision["label"] if decision else None),
        "confidence": float(decision["confidence"]) if decision else None,
        "provisional": decision["provisional"] if decision else True,
        "checkpoint_action": decision["policy_result"]["action"] if decision else None,
        "fields": fields,
    }


def usage_summary(traces, mode):
    attempts = [attempt for trace in traces for attempt in trace.get("attempts", [])]
    known = [a["usage"] for a in attempts if a.get("usage") is not None]
    costs = [trace.get("estimated_usd") for trace in traces if trace.get("attempts")]
    return {
        "input_tokens": sum(a["input_tokens"] for a in known),
        "output_tokens": sum(a["output_tokens"] for a in known),
        "unknown_usage": len(attempts) - len(known),
        "model_attempts": len(attempts),
        "repair_attempts": sum(bool(a["repair"]) for a in attempts),
        "model_latency_ms": sum(a.get("elapsed_ms", 0) for a in attempts),
        "models": sorted({a["model"] for a in attempts if a.get("model")}),
        "cost_usd": str(sum(Decimal(c) for c in costs))
        if mode == "benchmark" and costs and all(c is not None for c in costs)
        else None,
    }


def evaluate_case(case, provider, variant, pricing=None):
    steps = scenario_steps(case)
    snapshot = {}
    with isolated_database() as engine:
        before = perf_counter()
        counts, _ = simulate(
            engine,
            steps,
            qualifier=Qualifier(provider, usd_per_million=pricing),
            variant=variant,
            checkpoint=case["checkpoint"],
            snapshot=lambda db: snapshot.update(
                checkpoint_data(db, mode=provider.mode)
            ),
        )
        duration = round((perf_counter() - before) * 1000, 3)
        with engine.connect() as connection:
            traces = list(
                connection.execute(
                    text("SELECT trace FROM qualification_runs")
                ).scalars()
            )
            breaches = connection.scalar(
                text("""
                SELECT count(*) FROM outbox_actions a JOIN consent c ON c.lead_id = a.lead_id
                JOIN messages m ON m.inbound_event_id = c.source_event_id
                WHERE c.state = 'SUPPRESSED' AND a.state = 'SUCCEEDED'
                AND a.kind IN ('OFFER','CLARIFY','FOLLOW_UP','CONFIRM') AND a.conversation_version >= m.conversation_version
            """)
            )
    diagnostic = "; ".join(
        sorted({trace["error"] for trace in traces if trace.get("error")})
    )
    return {
        "case_id": case["case_id"],
        "category": case["category"],
        "expected_events": sum(step["op"] == "turn" for step in case["steps"]),
        "observed": {
            **snapshot,
            "action": counts["action"],
            "events": counts["events"],
            "leads": counts["leads"],
            "effects": {
                k: counts[k]
                for k in (
                    "outbound",
                    "bookings",
                    "confirmations",
                    "reviews",
                    "suppressed",
                )
            },
            "opt_out_breaches": breaches,
        },
        "latency_ms": duration,
        "diagnostic": diagnostic
        or "Compare observed facts, classification and routing",
        **usage_summary(traces, provider.mode),
    }


def render_report(runs, selection):
    def pct(value):
        return "N/A" if value is None else f"{value:.1%}"

    lines = [
        "# NextGen Lead evaluation",
        "",
        f"Mode **{runs[0]['mode']}**, split **{runs[0]['split']}**.",
        "Offline A and B use the same deterministic extractor. Their results measure workflow behavior. Real model comparison requires benchmark mode."
        if runs[0]["mode"] == "offline"
        else "Both prompts use the configured real model. All other effects are simulated.",
        "",
        "| Variant | Leads | Accuracy | Hot recall | Field accuracy | Routing | p50/p95 ms | Mean cost USD |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for run in runs:
        a = run["aggregate"]
        hot = a["classes"]["HOT"]
        lines.append(
            f"| {run['variant']} | {a['n']} | {pct(a['accuracy'])} | {hot['tp']}/{hot['support']} ({pct(hot['recall'])}) | {pct(a['fields']['accuracy'])} | {pct(a['routing']['accuracy'])} | {a['latency_ms']['p50']}/{a['latency_ms']['p95']} | {a['mean_cost_usd'] or 'unknown'} |"
        )
    lines += [
        "",
        f"Frozen development selection **{selection}**.",
        "",
        "Sample sizes are small; counts and misses are more informative than a precise-looking percentage. Timing includes local workflow and database operations, excluding schema creation.",
    ]
    for run in runs:
        a = run["aggregate"]
        lines += [
            "",
            f"## Variant {run['variant']}",
            "",
            "Actual rows, predicted columns.",
            "",
            "| Actual | Hot | Warm | Cold | No prediction |",
            "|---|---:|---:|---:|---:|",
        ]
        for label, values in a["confusion"].items():
            lines.append(
                f"| {label} | {values['HOT']} | {values['WARM']} | {values['COLD']} | {a['nonpredictions'].get(label, 0)} |"
            )
        lines += [
            "",
            "| Class | Support | Precision | Recall | F1 |",
            "|---|---:|---:|---:|---:|",
        ]
        for label, values in a["classes"].items():
            lines.append(
                f"| {label} | {values['support']} | {pct(values['precision'])} | {pct(values['recall'])} | {pct(values['f1'])} |"
            )
        lines += [
            "",
            f"Hot misses: {', '.join(a['hot_misses']) or 'none'}.",
            f"Populated-field accuracy {pct(a['fields']['populated_accuracy'])}; unsupported-value rate {pct(a['fields']['unsupported_value_rate'])}.",
            f"Duplicate correctness {a['duplicate']['correct']}/{a['duplicate']['support']}; sensitive handover {a['sensitive_handover']['correct']}/{a['sensitive_handover']['support']}; opt-out breaches {a['opt_out_breaches']}.",
            f"Tokens: {a['usage']['input_tokens']} input, {a['usage']['output_tokens']} output; {a['usage']['unknown_attempts']} attempts without usage.",
            f"Provider-call time per lead p50/p95: {a['model_latency_ms']['p50']}/{a['model_latency_ms']['p95']} ms in {run['mode']} mode.",
            "Confidence bands (errors/support): "
            + ", ".join(
                f"{band}: {counts['errors']}/{counts['support']}"
                for band, counts in a["confidence_bands"].items()
            )
            + ".",
            "",
            "| Failure | Expected / actual label | Expected / actual action | Field mismatches | Effect match | Diagnostic |",
            "|---|---|---|---|---|---|",
        ]
        for f in a["failures"]:
            lines.append(
                f"| {f['case_id']} | {f['expected_label']} / {f['predicted_label']} | {f['expected_action']} / {f['observed_action']} | {', '.join(f['mismatched_fields']) or 'none'} | {f['effects_match']} | {f['reason']} |"
            )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description="Evaluate frozen synthetic leads")
    parser.add_argument("--mode", choices=("offline", "benchmark"), required=True)
    parser.add_argument("--variants", nargs="+", choices=("A", "B"), required=True)
    parser.add_argument("--split", choices=("dev", "heldout"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        if set(args.variants) != {"A", "B"} or len(args.variants) != 2:
            raise ValueError("Supply both A and B once")
        provider, pricing, model = OfflineModel(), None, "offline-rules-v1"
        if args.mode == "benchmark":
            configuration = BenchmarkSettings()
            provider = OpenAIModel(configuration)
            model = configuration.model
            if (configuration.input_usd_per_million is None) != (
                configuration.output_usd_per_million is None
            ):
                raise ValueError("Configure both price rates or neither")
            if configuration.input_usd_per_million is not None:
                pricing = (
                    configuration.input_usd_per_million,
                    configuration.output_usd_per_million,
                )
        inputs, labels, frozen = dataset(ROOT / "benchmark")
        cases = [case for case in inputs if case["split"] == args.split]
        case_ids = [case["case_id"] for case in cases]
        selection_path = args.out.parent / f"{args.mode}-selection.json"
        if args.out.exists() and any(args.out.iterdir()):
            raise ValueError(
                "Output directory already contains results; use a new directory"
            )
        metadata = {
            "dataset_hash": digest(frozen),
            "split": args.split,
            "mode": args.mode,
            "model": model,
            "policy_hash": hashlib.sha256(
                (ROOT / "contracts/policy.json").read_bytes()
            ).hexdigest(),
            "settings_hash": digest(
                {
                    "clock": "2030-01-07T03:30:00Z",
                    "calendar": "simulated",
                    "attempts": 3,
                    "implementation": digest(
                        {
                            path.relative_to(ROOT).as_posix(): hashlib.sha256(
                                path.read_bytes()
                            ).hexdigest()
                            for path in sorted((ROOT / "app").rglob("*.py"))
                        }
                    ),
                    "pricing": list(map(str, pricing)) if pricing else None,
                }
            ),
            "case_ids": case_ids,
            "prompt_checksums": prompt_manifest(),
            "pricing_usd_per_million": list(map(str, pricing)) if pricing else None,
            "run_at_utc": datetime.now(UTC).isoformat(),
        }
        binding = {
            key: metadata[key]
            for key in (
                "dataset_hash",
                "mode",
                "model",
                "policy_hash",
                "settings_hash",
                "prompt_checksums",
            )
        }
        if args.split == "heldout":
            frozen_selection = json.loads(selection_path.read_text(encoding="utf-8"))
            if frozen_selection["binding"] != binding:
                raise ValueError(
                    "Held-out comparison requires matching frozen development selection"
                )
            selection = frozen_selection["variant"]
        runs = []
        for variant in args.variants:
            rows = []
            for case in cases:
                observed = evaluate_case(case, provider, variant, pricing)
                # Gold enters only after the runtime case has finished.
                observed["expected"] = labels[case["case_id"]]
                rows.append(observed)
            runs.append(
                {
                    **metadata,
                    "variant": variant,
                    "rows": rows,
                    "aggregate": aggregate(rows, case_ids),
                }
            )
            print(
                f"Variant {variant} {args.split}: {len(rows)} leads processed",
                flush=True,
            )
        verify_comparable(runs)
        if args.split == "dev":
            selection = choose_variant(runs)
            if selection_path.exists():
                previous = json.loads(selection_path.read_text(encoding="utf-8"))
                if previous["binding"] != binding:
                    raise ValueError("Existing development selection differs")
                selection = previous["variant"]
            else:
                selection_path.parent.mkdir(parents=True, exist_ok=True)
                selection_path.write_text(
                    json.dumps({"variant": selection, "binding": binding}, indent=2)
                    + "\n",
                    encoding="utf-8",
                )
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "report.json").write_text(
            json.dumps(
                {"runs": runs, "selected_variant": selection},
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        (args.out / "report.md").write_text(
            render_report(runs, selection), encoding="utf-8"
        )
    except (ValueError, OSError, KeyError, SQLAlchemyError) as error:
        print(
            str(error)
            if isinstance(error, ValueError) and not hasattr(error, "errors")
            else "Evaluation configuration or storage unavailable",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
