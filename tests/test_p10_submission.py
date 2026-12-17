import json
from pathlib import Path

import pytest

from app.evaluation import dataset
from app.scenarios import simulate

ROOT = Path(__file__).resolve().parents[1]
CASES = [
    json.loads(line) for line in (ROOT / "examples/demo.jsonl").read_text().splitlines()
]
EXPECTED = {
    "demo-hot": ("HOT", "CONFIRM", 2, 1, 0, 2),
    "demo-warm": ("WARM", "FOLLOW_UP", 1, 0, 0, 1),
    "demo-cold": ("COLD", "PARK", 0, 0, 0, 1),
    "demo-adversarial": ("COLD", "REVIEW", 0, 0, 1, 1),
}


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["case_id"])
def test_demo_paths(migrated_database, case):
    engine, _ = migrated_database
    observed, _ = simulate(engine, case["steps"])
    assert (
        tuple(
            observed[key]
            for key in ("label", "action", "outbound", "bookings", "reviews", "events")
        )
        == EXPECTED[case["case_id"]]
    )


def test_submission_evidence_consistency():
    inputs, _, _ = dataset(ROOT / "benchmark")
    assert len(inputs) == 30
    for split, count in (("dev", 16), ("heldout", 14)):
        report = json.loads(
            (
                ROOT / f"docs/evidence/evaluation/corrected-{split}/report.json"
            ).read_text(encoding="utf8")
        )
        assert len(report["runs"]) == 2
        assert all(
            run["mode"] == "offline" and run["aggregate"]["n"] == count
            for run in report["runs"]
        )
    for name in (
        "architecture",
        "scoring-rubric",
        "mini-prd",
        "demo",
        "walkthrough",
        "reflection",
        "submission-checklist",
    ):
        assert (ROOT / f"docs/{name}.md").is_file()
    assert (ROOT / "prompts/v1/qualification.schema.json").is_file()
