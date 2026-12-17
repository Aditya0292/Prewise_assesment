import json
import re
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class DesignContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = json.loads(
            (ROOT / "contracts/policy.json").read_text(encoding="utf-8")
        )
        cls.contracts = (ROOT / "docs/contracts.md").read_text(encoding="utf-8")

    def test_policy_weights_and_thresholds(self):
        weights = self.policy["weights"]
        self.assertEqual(
            set(weights), {"need", "budget", "intent", "timeline", "authority", "fit"}
        )
        self.assertTrue(
            all(type(weight) is int and weight > 0 for weight in weights.values())
        )
        self.assertEqual(sum(weights.values()), 100)
        thresholds = self.policy["thresholds"]
        self.assertTrue(
            0
            == thresholds["cold_min"]
            < thresholds["warm_min"]
            < thresholds["hot_min"]
            <= 100
        )
        confidence = self.policy["confidence"]
        self.assertTrue(
            0 < confidence["review_below"] < confidence["clarify_below"] <= 1
        )

    def test_action_limits_and_priority(self):
        limits = self.policy["limits"]
        self.assertEqual(
            set(limits),
            {
                "outbound_per_decision",
                "automated_messages_per_window",
                "unsolicited_reminders_per_window",
                "rolling_window_hours",
                "clarification_questions_per_qualification",
                "clarification_no_reply_hours",
            },
        )
        self.assertTrue(
            all(type(limit) is int and limit > 0 for limit in limits.values())
        )
        self.assertEqual(limits["outbound_per_decision"], 1)
        self.assertLessEqual(limits["clarification_questions_per_qualification"], 2)
        self.assertEqual(
            self.policy["routing_precedence"][:3],
            [
                "apply_suppression",
                "create_independent_urgent_review",
                "enforce_outreach_blocks",
            ],
        )
        self.assertIn("human_request", self.policy["urgent_review_reasons"])
        self.assertIn("suppressed", self.policy["outreach_blocks"])

    def test_json_examples_link_channels_without_reusing_event_ids(self):
        examples = re.findall(
            r"^```json\n(.*?)^```$", self.contracts, re.MULTILINE | re.DOTALL
        )
        self.assertEqual(len(examples), 5)
        website, instagram, records, qualification, decision = map(json.loads, examples)
        web_record, ig_record = records
        self.assertEqual(
            (web_record["source"], ig_record["source"]), ("website", "instagram")
        )
        self.assertEqual(web_record["provider_event_id"], website["submission_id"])
        self.assertEqual(ig_record["provider_event_id"], instagram["message_id"])
        self.assertNotEqual(
            web_record["provider_event_id"], ig_record["provider_event_id"]
        )
        self.assertEqual(
            web_record["verified_identity_key"], ig_record["verified_identity_key"]
        )
        self.assertTrue(web_record["verified_identity_key"].startswith("synthetic-"))
        self.assertNotIn("verified_identity_key", website)
        self.assertNotIn("verified_identity_key", instagram)
        self.assertEqual(web_record["message"], website["message"])
        self.assertEqual(ig_record["message"], instagram["text"])

        evidence_fields = {
            "need",
            "company",
            "location",
            "budget",
            "timeline",
            "authority",
            "intent",
        }
        self.assertEqual(
            set(qualification),
            evidence_fields | {"language", "risk_flags", "missing_fields", "conflicts"},
        )
        for field in evidence_fields - set(qualification["missing_fields"]):
            fact = qualification[field]
            self.assertEqual(fact["turn_id"], web_record["turn_id"])
            self.assertTrue(fact["quote"])
            self.assertIn(fact["quote"], web_record["message"])
        self.assertEqual(
            set(qualification["missing_fields"]),
            {field for field in evidence_fields if qualification[field] is None},
        )
        self.assertEqual(decision["score"], sum(decision["signal_points"].values()))
        self.assertGreaterEqual(decision["score"], self.policy["thresholds"]["hot_min"])
        self.assertEqual(decision["label"], "HOT")

    def test_every_rubric_requirement_has_one_evidence_target(self):
        rubric_path = ROOT / "leadpilot-kit/RUBRIC.md"
        acceptance = (ROOT / "docs/acceptance.md").read_text(encoding="utf-8")
        id_pattern = r"^\|\s*([RB]\d{2})\s*\|"
        rubric_ids = [
            "R01",
            "R02",
            "R03",
            "R04",
            "R05",
            "R06",
            "R07",
            "B01",
            "B02",
            "B03",
            "B04",
            "B05",
        ]
        if rubric_path.is_file():
            rubric = rubric_path.read_text(encoding="utf-8")
            self.assertEqual(
                Counter(re.findall(id_pattern, rubric, re.MULTILINE)),
                Counter(rubric_ids),
            )
        acceptance_ids = re.findall(id_pattern, acceptance, re.MULTILINE)
        self.assertEqual(Counter(acceptance_ids), Counter(rubric_ids))
        for line in acceptance.splitlines():
            match = re.match(id_pattern, line)
            if match:
                with self.subTest(requirement=match[1]):
                    row = [cell.strip() for cell in line.strip("|").split("|")]
                    self.assertEqual(len(row), 5)
                    self.assertTrue(all(row))
                    self.assertRegex(row[-1], r"`[\w.-]+(?:/[\w.-]+)*\.[\w]+`")
