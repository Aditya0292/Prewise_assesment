import re
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Literal

from app.action_policy import POLICY
from app.qualification.numbers import normalized
from app.qualification.schema import Qualification

Label = Literal["HOT", "WARM", "COLD"]
FIT = {
    "erp": r"\berp\b|ईआरपी|ई आर पी",
    "website": r"\b(?:web\s?site|web (?:app|store)|e-?commerce)\b|वेबसाइट|वेबसाईट|संकेतस्थळ",
    "business_software": r"\b(?:business software|crm|inventory software|billing software)\b|व्यावसायिक सॉफ्टवेयर",
    "automation": r"\b(?:ai automation|automation|automate|chatbot)\b|स्वचालन|ऑटोमेशन",
    "integrations": r"\b(?:integration|integrate|integrations|api)\b|इंटीग्रेशन|एकत्रीकरण",
}
EXPLICIT_OUT_OF_SCOPE = re.compile(
    r"\b(?:car rental|flight ticket|hotel booking|home cleaning|medical appointment|"
    r"matrimonial service|free (?:python )?(?:lessons|training)|tuition only)\b"
    r"|(?:मुफ्त पाठ|मोफत शिकवणी)"
)
GENERIC = re.compile(
    r"\b(?:a|an|the|new|basic|simple|good|some|of|for|my|our|company|business|system|"
    r"service|solution|software|app|project|erp|website|automation|integration|support|help)\b"
    r"|(?:एक|नवीन|साधी|माझ्या|आमच्या|साठी|के लिए|एखादी|चांगली)"
)
MATERIAL_FIELDS = frozenset({"need", "budget", "intent", "timeline", "authority"})


@dataclass(frozen=True)
class Component:
    points: int
    turn_id: str | None = None
    quote: str | None = None


@dataclass(frozen=True)
class Assessment:
    components: dict[str, Component]
    score: int
    raw_label: Label
    label: Label
    override: str | None
    reason: str
    confidence: float
    confidence_factors: tuple[str, ...]
    provisional: bool
    service: str | None
    rule_version: str

    def points(self) -> dict[str, int]:
        return {name: result.points for name, result in self.components.items()}

    def signals(self) -> dict:
        return {
            "components": {
                key: asdict(value) for key, value in self.components.items()
            },
            "confidence_factors": self.confidence_factors,
            "override": self.override,
            "service": self.service,
        }


def score_label(points: int, thresholds: dict | None = None) -> Label:
    thresholds = thresholds or POLICY["thresholds"]
    if not thresholds["cold_min"] <= points <= sum(POLICY["weights"].values()):
        raise ValueError("Score exceeds rubric bounds")
    if points >= thresholds["hot_min"]:
        return "HOT"
    return "WARM" if points >= thresholds["warm_min"] else "COLD"


def budget_points(budget) -> int:
    if budget is None:
        return 0
    floor = POLICY["budget_floor"]
    threshold = Decimal(floor["amount"])
    if budget.currency != floor["currency"]:
        return 10
    if budget.min_amount is not None and budget.min_amount >= threshold:
        return 20
    if budget.max_amount is not None and budget.max_amount < threshold:
        return 0
    return 10


def timeline_points(timeline) -> int:
    if timeline is None or timeline.max_days is None or timeline.max_days > 90:
        return 0
    return 15 if timeline.max_days <= 30 else 8


def assess(
    facts: Qualification,
    *,
    provisional: bool = False,
    unsupported_claim: bool = False,
    thresholds: dict | None = None,
    rule_version: str = POLICY["version"],
) -> Assessment:
    need = normalized(facts.need.value) if facts.need else ""
    service = next(
        (name for name, pattern in FIT.items() if re.search(pattern, need)), None
    )
    outside = bool(EXPLICIT_OUT_OF_SCOPE.search(need)) and service is None
    intent = facts.intent.value if facts.intent else None
    authority = facts.authority.value if facts.authority else None
    known_need = bool(need and GENERIC.sub("", need).strip(" -,.") or service)
    specific = known_need and bool(
        re.search(
            r"[\w\u0900-\u097f]{2,}",
            GENERIC.sub("", re.sub(FIT.get(service, r"(?!)"), "", need)),
        )
    )
    points = {
        "need": 20 if specific else 10 if known_need else 0,
        "budget": budget_points(facts.budget.value if facts.budget else None),
        "intent": {"purchase": 20, "exploring": 10}.get(intent, 0),
        "timeline": timeline_points(facts.timeline.value if facts.timeline else None),
        "authority": {"decision_maker": 15, "recommender": 8}.get(authority, 0),
        "fit": 10 if service else 5 if known_need and not outside else 0,
    }
    weights = POLICY["weights"]
    components = {}
    for signal, raw in points.items():
        evidence = getattr(facts, "need" if signal == "fit" else signal)
        components[signal] = Component(
            min(raw, weights[signal]),
            evidence.turn_id if evidence is not None else None,
            evidence.quote if evidence is not None else None,
        )
    score = sum(component.points for component in components.values())
    raw_label = score_label(score, thresholds)
    override = (
        "clear_non_buyer"
        if intent == "non_buyer"
        else "outside_catalogue"
        if outside
        else None
    )
    factors = tuple(
        name
        for name, applies in (
            (
                "material_contradiction",
                any(conflict.field in MATERIAL_FIELDS for conflict in facts.conflicts),
            ),
            ("unsupported_critical_claim", unsupported_claim),
            ("ambiguous_intent", intent == "unclear"),
            ("low_language_certainty", facts.language == "und"),
        )
        if applies
    )
    penalties = POLICY["confidence"]["penalties"]
    confidence = (
        0.0
        if provisional
        else round(max(0.0, 1.0 - sum(penalties[name] for name in factors)), 2)
    )
    if override:
        reason = (
            "Explicit non-buying intent"
            if override == "clear_non_buyer"
            else "Requested work is outside the service catalogue"
        )
    elif provisional:
        reason = (
            "Provisional score from available evidence pending qualification review"
        )
    else:
        reason = {
            "HOT": "Evidence meets the Hot qualification threshold",
            "WARM": "Evidence meets the Warm qualification threshold",
            "COLD": "Available evidence is below the Warm qualification threshold",
        }[raw_label]
    return Assessment(
        components,
        score,
        raw_label,
        "COLD" if override else raw_label,
        override,
        reason,
        confidence,
        ("qualification_provisional", *factors) if provisional else factors,
        provisional,
        service,
        rule_version,
    )
