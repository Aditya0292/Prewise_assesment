import json
from dataclasses import dataclass
from pathlib import Path

POLICY = json.loads(
    (Path(__file__).resolve().parents[1] / "contracts/policy.json").read_text(
        encoding="utf-8"
    )
)
TEMPLATES = {
    "OFFER": "offer",
    "FOLLOW_UP": "warm",
    "CLARIFY": "clarify",
    "CONFIRM": "confirmed",
    "REMINDER": "reminder",
    "BOOK": None,
    "CANCEL_BOOKING": None,
}


@dataclass(frozen=True)
class Action:
    kind: str
    questions: int = 0


@dataclass(frozen=True)
class TrustedState:
    suppressed: bool = False
    automation_paused: bool = False
    identity_conflict: bool = False
    human_owned: bool = False
    review_pending: bool = False
    recipient_verified: bool = False
    retry_exhausted: bool = False
    confidence: float = 1.0
    booking_confirmed: bool = False


@dataclass(frozen=True)
class Permission:
    allowed: bool
    reason: str
    template: str | None = None


def evaluate_action(state: TrustedState, action: Action) -> Permission:
    if action.kind == "REVIEW":
        return Permission(True, "internal_review")
    if action.kind not in TEMPLATES:
        return Permission(False, "unknown_action")
    blocks = (
        (state.suppressed, "suppressed"),
        (state.automation_paused, "automation_paused"),
        (state.identity_conflict, "identity_conflict"),
        (state.human_owned, "human_owned"),
        (state.review_pending, "review_pending"),
        (not state.recipient_verified, "unsafe_recipient"),
        (state.retry_exhausted, "retry_exhausted"),
        (
            not POLICY["confidence"]["review_below"] <= state.confidence <= 1,
            "low_confidence",
        ),
        (
            action.kind == "CONFIRM" and not state.booking_confirmed,
            "booking_unverified",
        ),
    )
    for blocked, reason in blocks:
        if blocked:
            return Permission(False, reason)
    if type(action.questions) is not int:
        return Permission(False, "invalid_question_count")
    max_questions = POLICY["limits"]["clarification_questions_per_qualification"]
    valid_questions = (
        1 <= action.questions <= max_questions
        if action.kind == "CLARIFY"
        else action.questions == 0
    )
    if not valid_questions:
        return Permission(False, "invalid_question_count")
    return Permission(True, "allowed", TEMPLATES[action.kind])
