from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.action_policy import POLICY, Action, TrustedState, evaluate_action
from app.decisions.scoring import Assessment
from app.decisions.states import ConversationState as State
from app.qualification.schema import Qualification

if TYPE_CHECKING:
    from app.effects.appointments import Appointment

QUESTIONS = {
    "en": {
        "need": "What would you like the project to achieve?",
        "budget": "What budget range do you have in mind?",
        "currency": "What currency is that budget in?",
        "timeline": "When would you like to get started?",
    },
    "hi": {
        "need": "आप इस प्रोजेक्ट से क्या हासिल करना चाहते हैं?",
        "budget": "आपने कितना बजट तय किया है?",
        "currency": "यह बजट किस मुद्रा में है?",
        "timeline": "आप कब शुरू करना चाहेंगे?",
    },
    "mr": {
        "need": "या प्रकल्पातून तुम्हाला काय साध्य करायचे आहे?",
        "budget": "तुमची अंदाजित बजेट मर्यादा किती आहे?",
        "currency": "हे बजेट कोणत्या चलनात आहे?",
        "timeline": "तुम्हाला कधी सुरुवात करायची आहे?",
    },
    "hi-Latn": {
        "need": "Aap is project se kya haasil karna chahte hain?",
        "budget": "Aapka andazee budget kya hai?",
        "currency": "Yeh budget kis currency mein hai?",
        "timeline": "Aap kab shuru karna chahenge?",
    },
    "mr-Latn": {
        "need": "Ya projectmadhun tumhala kay sadhya karayche aahe?",
        "budget": "Tumche andajit budget kiti aahe?",
        "currency": "He budget kontya chalanat aahe?",
        "timeline": "Tumhala kadhi suruvat karaychi aahe?",
    },
}
FOLLOW_UP = {
    "en": "Thanks for sharing your project plans. Would you like to discuss the next steps?",
    "hi": "अपनी योजना साझा करने के लिए धन्यवाद। क्या आप अगले कदमों पर बात करना चाहेंगे?",
    "mr": "तुमची योजना सांगितल्याबद्दल धन्यवाद. पुढील टप्प्यांबद्दल बोलायला आवडेल का?",
    "hi-Latn": "Apni yojana batane ke liye dhanyavaad. Kya aap agle kadmon par baat karna chahenge?",
    "mr-Latn": "Tumchi yojana sangitlyabaddal dhanyavad. Pudhil tappyanbaddal bolayla avadel ka?",
}


@dataclass(frozen=True)
class Route:
    action: str
    target: State
    reason: str
    template: str | None = None
    questions: tuple[str, ...] = ()
    review_reason: str | None = None
    appointment: "Appointment | None" = None

    def parameters(self, facts: Qualification, assessment: Assessment) -> dict:
        locale = facts.language if facts.language in QUESTIONS else "en"
        result = {
            "locale": locale,
            "service": assessment.service,
            "question_count": len(self.questions),
        }
        if self.questions:
            result["questions"] = self.questions
            result["text"] = " ".join(
                QUESTIONS[locale][field] for field in self.questions
            )
        elif self.action == "FOLLOW_UP":
            result["text"] = FOLLOW_UP[locale]
        return result


def missing_for_routing(facts: Qualification) -> tuple[str, ...]:
    fields = []
    if facts.need is None:
        fields.append("need")
    if facts.budget is None:
        fields.append("budget")
    elif facts.budget.value.currency is None:
        fields.append("currency")
    if facts.timeline is None or facts.timeline.value.max_days is None:
        fields.append("timeline")
    return tuple(fields)


def pick_route(
    facts: Qualification,
    assessment: Assessment,
    trusted: TrustedState,
    current: State,
    *,
    asked: frozenset[str] = frozenset(),
    timed_out: bool = False,
) -> Route:
    if current == State.CLOSED:
        return Route("NONE", current, "conversation_closed")
    if (
        trusted.review_pending
        or trusted.identity_conflict
        or trusted.human_owned
        or current == State.HUMAN_REVIEW
    ):
        reason = "identity_conflict" if trusted.identity_conflict else "handover_active"
        return Route(
            "REVIEW",
            State.HUMAN_REVIEW,
            reason,
            review_reason="identity_conflict"
            if trusted.identity_conflict and not trusted.review_pending
            else None,
        )
    if trusted.suppressed:
        return Route(
            "SUPPRESS",
            current if current == State.BOOKED else State.PARKED,
            "suppressed",
        )
    if facts.risk_flags or facts.conflicts:
        return Route(
            "REVIEW",
            State.HUMAN_REVIEW,
            "unresolved_risk",
            review_reason="routing_uncertainty",
        )
    if (
        assessment.provisional
        or assessment.confidence < POLICY["confidence"]["review_below"]
    ):
        return Route(
            "REVIEW",
            State.HUMAN_REVIEW,
            "low_confidence",
            review_reason="routing_uncertainty",
        )
    if current == State.BOOKED:
        return Route("NONE", current, "meeting_already_booked")
    if assessment.override:
        return Route("PARK", State.PARKED, assessment.override)

    missing = missing_for_routing(facts)
    low_band = assessment.confidence < POLICY["confidence"]["clarify_below"]
    purchase = facts.intent is not None and facts.intent.value == "purchase"
    promising = (
        assessment.label in {"HOT", "WARM"} or purchase or bool(assessment.service)
    )
    if timed_out:
        if missing or low_band:
            return Route(
                "REVIEW",
                State.HUMAN_REVIEW,
                "clarification_expired",
                review_reason="clarification_expired",
            )
        return Route("PARK", State.PARKED, "clarification_expired")

    questions = ()
    if promising and ((assessment.label != "HOT" and missing) or low_band):
        questions = tuple(field for field in missing if field not in asked)[
            : POLICY["limits"]["clarification_questions_per_qualification"]
        ]
        if not questions:
            priority = purchase and assessment.score >= POLICY["thresholds"]["warm_min"]
            return Route(
                "REVIEW",
                State.HUMAN_REVIEW,
                "clarification_unresolved",
                review_reason="priority_qualification"
                if priority
                else "routing_uncertainty",
            )
    if questions:
        kind, target = "CLARIFY", State.AWAITING_REPLY
    elif assessment.label == "HOT":
        if current == State.BOOKING:
            return Route("NONE", current, "booking_in_progress")
        kind, target = "OFFER", State.BOOKING
    elif assessment.label == "WARM":
        kind, target = "FOLLOW_UP", State.SCORED
    else:
        return Route("PARK", State.PARKED, "below_warm_threshold")
    permission = evaluate_action(trusted, Action(kind, len(questions)))
    if not permission.allowed:
        if permission.reason == "automation_paused":
            return Route("PARK", State.PARKED, permission.reason)
        return Route(
            "REVIEW",
            State.HUMAN_REVIEW,
            permission.reason,
            review_reason="routing_uncertainty",
        )
    return Route(kind, target, permission.reason, permission.template, questions)
